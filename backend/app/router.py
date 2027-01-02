"""Structured intake + privacy-safe read API (TASKS.md #6).

engine and store live on app.state (set up in app/main.py's lifespan), not
as module-level singletons here -- that way each `with TestClient(app) as
client:` block in tests gets a fresh engine/store instead of leaking
matched state between tests.
"""

import asyncio
from datetime import datetime
from typing import Optional
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from app.geocoding import PlaceNotFoundError, geocode_place
from app.privacy import to_list_item, to_public
from app.rate_limit import RateLimiter, get_client_ip
from app.schemas import (
    AbuseReport,
    AbuseReportCreate,
    Location,
    RequestStatus,
    RideRequest,
    RideRequestCreate,
    RideRequestListItem,
    RideRequestPublic,
)

router = APIRouter()

# How long stream_matches() below waits for a freshly-opened connection to
# send its registration message before giving up on it. A real
# WebSocket client sends its id immediately once the socket opens, so a real browser client
# clears this in milliseconds -- this is only ever hit by a connection that
# never registers at all (a dropped client, a stalled script, or anyone
# just opening the endpoint and going quiet, which SCOPE.md's open-join/no-
# auth model lets anyone do with nothing more than a raw WebSocket client).
REGISTRATION_TIMEOUT_SECONDS = 10.0


def _enforce_rate_limit(request: Request, limiter: RateLimiter) -> None:
    """Shared by create_request/report_request below -- see
    app/rate_limit.py's own docstring for the Postgres-backed, per-route
    design this calls into. Raises a 429 with a Retry-After header
    (RFC 9110 ss 10.2.3) telling the caller exactly when this same
    window's budget resets, rather than a bare 429 that leaves them to
    guess."""
    result = limiter.hit(get_client_ip(request))
    if not result.allowed:
        raise HTTPException(
            status_code=429,
            detail="too many requests -- try again shortly",
            headers={"Retry-After": str(result.retry_after_seconds)},
        )


@router.get("/geocode", response_model=Location)
def geocode(q: str, request: Request) -> Location:
    """Turns a free-text place name into coordinates (TASKS.md #10) -- the
    thing a client calls *before* POST /requests, not a change to that
    endpoint's shape. 404s with a clear message on no match rather than
    guessing a location.

    geocode_place() itself deliberately lets a real HTTP failure from
    Nominatim (a non-2xx response, a timeout, a dropped connection)
    propagate as a raw httpx exception instead of swallowing it into a
    silently wrong match (see tests/test_geocoding.py's
    test_geocode_place_propagates_http_errors_instead_of_a_silent_wrong_match)
    -- that part is intentional and untouched here. But this route only
    ever caught PlaceNotFoundError, so that propagated exception had
    nowhere to land: it reached the caller as a bare, uninformative 500,
    identical to an actual server bug, instead of a clear "the geocoding
    service is temporarily unavailable" the caller could tell apart from
    "that place doesn't exist" and reasonably retry. Confirmed real, not
    theoretical, with a live TestClient call before this fix: mocking
    Nominatim returning a 503, and separately a connection timeout, both
    came back as an unhandled 500 through this exact endpoint -- and
    Nominatim is a free, rate-limited third-party service with no SLA
    (this module's own MIN_SECONDS_BETWEEN_REQUESTS rate limiter already
    treats it as one), so a transient 429/503 or timeout is a real,
    expected failure mode in production, not a hypothetical one.
    httpx.HTTPError is the common base for both a bad status
    (HTTPStatusError, from raise_for_status()) and a transport failure
    (TimeoutException/ConnectError, both RequestError subclasses), so one
    clause covers everything geocode_place() can actually propagate beyond
    PlaceNotFoundError.

    Passes app.state.geocode_cache (Phase 7, docs/BUILD_PLAN.md) through to
    geocode_place() so a repeat query for the same place name is a
    Postgres read, not a fresh call against Nominatim.
    """
    try:
        return geocode_place(q, cache=request.app.state.geocode_cache)
    except PlaceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=503,
            detail="geocoding service is temporarily unavailable -- try again shortly",
        ) from exc


@router.post("/requests", response_model=RideRequestPublic, status_code=201)
async def create_request(
    payload: RideRequestCreate, request: Request
) -> RideRequestPublic:
    # Same "blocking call -> asyncio.to_thread()" reasoning as store.add()
    # below: RateLimiter.hit() is a real Postgres round trip too (its own
    # atomic UPSERT), and this route is `async def`, so calling it
    # directly here would block this process's one event loop -- every
    # other request and every in-flight match -- for the length of that
    # round trip, exactly the bug this file's own store.add() comment
    # already documents fixing once, for a different call.
    await asyncio.to_thread(
        _enforce_rate_limit, request, request.app.state.request_rate_limiter
    )
    ride_request = RideRequest(**payload.model_dump())
    # store.add() is a synchronous, blocking call -- a real network round
    # trip to Postgres (app/store.py's RequestStore.add(), psycopg2 under
    # SQLAlchemy, neither of which is async). Every other route in this
    # file that touches the store (list_requests, get_request,
    # cancel_request, report_request) is a plain `def`, which Starlette
    # already dispatches to a threadpool worker for exactly this reason --
    # but this route is `async def` (it also needs to `await
    # engine.submit()` below), so calling store.add() directly here ran
    # that same blocking call straight on this process's one asyncio event
    # loop instead, with nothing to hand it off to a thread. That's the
    # same single event loop engine.run_forever() runs its real-time
    # matching pipeline on (TASKS.md #5) and every open `/matches`
    # WebSocket's own message-forwarding loop runs on (stream_matches()
    # below) -- so a slow-but-entirely-ordinary write (a loaded Postgres
    # instance, real network latency, nothing malicious or even unusual
    # under SCOPE.md's actual ~1,000-person-deployment traffic) blocked
    # *every* other coroutine in the process for the write's whole
    # duration: no other request could be served, and no match for anyone
    # else could be found or delivered, until this one write finished.
    # Confirmed real, not theoretical, with a live script before this fix:
    # monkeypatching RequestStore.add() to sleep for 1.5s on one specific
    # POST, then -- 0.3s into that sleep, from the same process's event
    # loop -- posting two other, perfectly compatible requests on a second
    # connection; those two didn't even start being handled until the full
    # 1.5s blocking call finished, even though nothing about them should
    # have taken any real time at all. Directly contradicts docs/
    # MATCHING_ALGORITHM.md's own stated point of this pipeline ("this is
    # the detail that proves 'real-time,' not polling").
    # Fix: run the blocking call in a worker thread via asyncio.to_thread()
    # instead of directly on this coroutine -- the same "hand blocking I/O
    # to a thread instead of the event loop" fix Starlette already applies
    # for free to every sync `def` route in this file, just applied
    # explicitly here since this route has to stay `async def` for the
    # engine.submit() call right below it.
    await asyncio.to_thread(request.app.state.store.add, ride_request)
    # Hands off to app.state.dispatcher rather than app.state.engine
    # directly (docs/BUILD_PLAN.md's Phase 3) -- in the default
    # MATCHER_MODE=embedded this still just queues onto the engine's own
    # real-time pipeline (TASKS.md #5), exactly as before: run_forever()
    # (started at app startup) picks it up and publishes any match to
    # every subscribe()'d queue for /matches to stream (stream_matches()
    # below subscribes once per connection). Under MATCHER_MODE=external
    # it instead notifies the separate matcher worker over Postgres
    # LISTEN/NOTIFY -- see app/live_matching.py.
    await request.app.state.dispatcher.submit_new(ride_request)
    return to_public(ride_request)


@router.get("/requests", response_model=list[RideRequestListItem])
def list_requests(request: Request) -> list[RideRequestListItem]:
    """The open-requests list an anonymous browser scrolls -- deliberately
    never includes `id` (see RideRequestListItem's own docstring: this
    used to be a real, exploitable privacy hole, not a defense-in-depth
    nicety -- an uninvolved caller could scrape every open request's id
    straight off this endpoint, no auth required, then use two of them
    to pull a full post-match reveal through GET /requests/{id}
    ?viewer_request_id= once they vanished from this same list together).
    """
    return [to_list_item(r) for r in request.app.state.store.list_open()]


@router.get("/requests/{request_id}")
def get_request(
    request_id: UUID, request: Request, viewer_request_id: Optional[UUID] = None
):
    """Coarse/redacted (same shape as GET /requests) for anyone, except the
    matched counterpart, who gets the precise Location + contact (TASKS.md
    #7, SCOPE.md: "exact pickup point and contact info are exchanged only
    between two people after they mutually match").

    There's no login/session system here (SCOPE.md: no SMS/OTP for the
    MVP), so `viewer_request_id` is the caller's own request id -- handed
    back to them by POST /requests, unguessable, and never displayed to
    anyone else -- doubling as their one proof of "I'm the other half of
    this match." Same open trust model SCOPE.md already accepts for
    contact exchange, just applied to who gets to ask.
    """
    store = request.app.state.store
    target = store.get(request_id)
    if target is None:
        raise HTTPException(status_code=404, detail="request not found")

    if target.matched_with is not None and viewer_request_id == target.matched_with:
        return target
    return to_public(target)


@router.get("/requests/{request_id}/mine")
def get_own_request_status(request_id: UUID, request: Request) -> dict:
    """JSON equivalent of `/mine/{request_id}` (app/web.py's
    my_request_status(), the Jinja "my request" page) -- the request id in
    the URL is this caller's own proof of ownership, the same trust model
    `POST /requests/{id}/cancel` already uses.

    The React "My request" page (TASKS.md #87) needs this because
    GET /requests/{id} above never exposes `matched_with` to anyone, not
    even a request's own owner -- only to the matched counterpart, by
    design (see get_request()'s own docstring). That's fine for a rider who
    is live on `/matches` when their MatchGroup event arrives: the event
    itself carries both ids, so the client already knows its counterpart's
    id and can call GET /requests/{counterpart_id}?viewer_request_id=
    directly. But a rider who reconnects after missing that one event (a
    dropped WebSocket, a backgrounded tab, or just opening `/mine/{id}`
    fresh after already having matched) has no way to learn who they
    matched with from the public API at all -- the Jinja page sidesteps
    this entirely by reading app.state.store directly, server-side, which
    a JSON API client can't do. Reuses store.get() + to_public(), the same
    two calls my_request_status() already makes -- not a second privacy or
    matching code path.
    """
    store = request.app.state.store
    mine = store.get(request_id)
    if mine is None:
        raise HTTPException(status_code=404, detail="request not found")

    reveal = None
    if mine.matched_with is not None:
        reveal = store.get(mine.matched_with)
    return {"status": to_public(mine).status.value, "reveal": reveal}


@router.post("/requests/{request_id}/cancel", response_model=RideRequestPublic)
def cancel_request(request_id: UUID, request: Request) -> RideRequestPublic:
    """Poster-initiated withdrawal (TASKS.md #15) -- SCOPE.md's "live
    status" item implies a way to stop being matched before a window
    passes or a match happens, and nothing provided that until now.

    Only an OPEN request can be cancelled: a MATCHED request already
    revealed contact info to its counterpart (there's no unmatch flow), an
    EXPIRED one is already unmatchable, and a second cancel on an
    already-CANCELLED one has nothing left to do. All three 409 rather
    than silently no-op, so a caller can tell a real cancel happened from
    one that didn't.

    Checks the same *computed* status to_public() reports (via
    to_public(target).status), not the raw stored value -- an EXPIRED
    one-off request's stored status never actually becomes "expired"
    (TASKS.md #14: that's a read-time computation, nothing ever writes it
    back), so comparing against the raw stored status let a caller cancel
    an already-expired request and get a 200 instead of the 409 this
    docstring has always described. That wasn't just a status-code mismatch:
    it flipped status_changed_at to "now," which is also what
    app/retention.py's terminal_at() reads to decide when a request became
    retention-eligible -- so "cancelling" an already-expired request reset
    its 30-day anonymization clock to start over from the cancel instead of
    from the window's own latest_departure, needlessly extending how long
    its precise location/contact sat around unredacted.

    Writes the cancellation with store.save_if_open() -- a single
    conditional `UPDATE ... WHERE status = 'open'`, not a separate
    read-then-write -- instead of trusting the read from the top of this
    function. This is a sync route, which Starlette dispatches to a
    threadpool worker, not the asyncio event loop that engine.run_forever()
    (and the on_new_request() it calls) runs on -- so a real match for
    this exact request can land in the gap between any read this function
    does and its own write.

    This used to guard against that by re-reading and re-checking the
    store a second time, right before writing -- "recheck right before the
    point of no return," the same pattern on_new_request() uses from the
    opposite direction. That narrowed the race, but didn't close it: there
    was still a real (if small) gap between that second re-read returning
    and the write landing, and a match could still land in it. Confirmed
    real, not theoretical, with a live script before this fix: paused
    cancel_request() right after its own second re-read/recheck (both
    still OPEN), ran the real on_new_request() against the same request
    from a concurrent thread in that exact gap (a genuine match, flipping
    its stored status to MATCHED), then let the stale cancel resume into
    its write -- it still overwrote the real match with CANCELLED and
    matched_with=None, while the matched counterpart's own row kept
    pointing back at it as MATCHED. Checking the status first and writing
    second is a TOCTOU gap no amount of rechecking before the write closes,
    because there's always something between the last check and the write
    itself.
    save_if_open()'s single conditional UPDATE has no such gap -- see its
    own docstring (app/store.py) for why a single SQL statement actually
    closes this instead of narrowing it.
    """
    store = request.app.state.store
    target = store.get(request_id)
    if target is None:
        raise HTTPException(status_code=404, detail="request not found")
    effective_status = to_public(target).status
    if effective_status != RequestStatus.OPEN:
        raise HTTPException(
            status_code=409,
            detail=f"cannot cancel a request with status '{effective_status.value}'",
        )

    target.status = RequestStatus.CANCELLED
    # TASKS.md #17 reads this to know when a cancelled request became
    # retention-eligible -- same role as the matched_at stamp engine.py
    # writes on a match.
    target.status_changed_at = datetime.utcnow()
    if not store.save_if_open(target):
        # Lost a real race to a concurrent writer that reached the store
        # between the read above and this conditional write -- save_if_open()'s
        # own WHERE clause is what actually caught it, not this read, which
        # is only here to report an accurate reason.
        current = store.get(request_id)
        effective_status = (
            to_public(current).status
            if current is not None
            else RequestStatus.CANCELLED
        )
        raise HTTPException(
            status_code=409,
            detail=f"cannot cancel a request with status '{effective_status.value}'",
        )
    # store.get() above returned a fresh instance, not whatever object the
    # live matching pool may hold for this id -- this is what actually
    # stops it from winning a future match, not the status flip alone.
    # Same dispatcher indirection as create_request()'s submit_new() above:
    # embedded mode drops it from this process's own engine pool directly;
    # external mode notifies the separate matcher worker to do the same.
    request.app.state.dispatcher.cancel(target.id)
    return to_public(target)


@router.post("/requests/{request_id}/report", status_code=201)
def report_request(
    request_id: UUID, payload: AbuseReportCreate, request: Request
) -> dict[str, str]:
    """A rider flagging a problem with a specific request/counterpart
    (TASKS.md #16, SCOPE.md's "some way to handle harassment/abuse
    reports"). Durably stored, never surfaced in any public response --
    there's deliberately no GET for this, and no moderation workflow or
    admin UI to build yet; the minimal scope here is just making sure a
    report isn't lost.

    This route is a plain `def`, not `async def` -- Starlette already
    dispatches it to a threadpool worker, so _enforce_rate_limit()'s own
    Postgres round trip (same as create_request()'s) never touches the
    event loop here, no asyncio.to_thread() needed.
    """
    _enforce_rate_limit(request, request.app.state.report_rate_limiter)

    store = request.app.state.store
    if store.get(request_id) is None:
        raise HTTPException(status_code=404, detail="request not found")

    report = AbuseReport(
        reported_request_id=request_id,
        reporter_request_id=payload.reporter_request_id,
        reason=payload.reason,
    )
    request.app.state.report_store.add(report)
    return {"status": "received"}


@router.websocket("/matches")
async def stream_matches(websocket: WebSocket) -> None:
    """Streams each MatchGroup involving *this connection's own* request --
    never every match that happens, no matter who's watching.

    Each connection gets its own queue from engine.subscribe() (TASKS.md
    #12) instead of reading engine.matches directly, so N simultaneous
    connections each receive a copy of every match rather than splitting
    them competing-consumer style -- the two-browser-tabs case #12's
    acceptance criterion needs.

    Used to forward every one of those copies straight to the client with
    no filtering at all -- which meant a completely uninvolved connection,
    one that never posted a request of its own, received both parties'
    request ids for *every* match anyone made, just by opening this
    endpoint (no auth gates it, SCOPE.md: no SMS/OTP for the MVP). That's
    not a theoretical leak: app/router.py's own get_request() treats
    knowing a request's id as the *only* proof needed to view that
    request's precise origin/destination/contact once it's matched (its
    own docstring: the id is "unguessable... and never displayed to
    anyone else -- doubling as proof"). Confirmed real with a live
    TestClient script before writing this fix: a third connection that
    posted nothing received a real match's two ids straight off this
    endpoint, then called GET /requests/{id}?viewer_request_id=<the other
    id from that event> and got back a stranger's full precise pickup/
    dropoff and contact -- exactly the thing SCOPE.md says gets
    "exchanged only between two people after they mutually match -- never
    broadcast," broadcast to a party that was never one of the two.
    Nothing about that exploit needed guessing either id; this endpoint
    handed both of them over for free.

    Fix: the first message a connection sends after opening is the id of
    the one request it's actually watching (a real client sends it
    right after the socket opens -- by the time that page exists, the
    rider's own id is already known, it was handed back by POST
    /requests). Only a MatchGroup that actually names that id gets
    forwarded; everything else is drained from this connection's own
    queue and dropped. Subscribing to the engine happens *before* waiting
    for that id, not after -- a match involving this connection's own
    request can be produced essentially immediately (scored against
    whatever's already pooled, inside the same event-loop hop that
    processes a brand-new POST), so subscribing first means nothing
    racing in that gap is lost; it just sits in this connection's own
    queue, still in order, until the id arrives and the loop below starts
    checking against it.

    The wait for that registration message is itself bounded by
    REGISTRATION_TIMEOUT_SECONDS. Before this fix it wasn't: a connection
    that opened and then sent nothing at all -- not malformed, just silent,
    which SCOPE.md's no-auth/open-join model lets anyone do with a bare
    WebSocket client, no browser required -- sat in
    `await websocket.receive_json()` forever. engine.subscribe() above had
    already handed it a real queue, and every match found from then on got
    `put()` onto that queue by run_forever() same as any other subscriber's
    -- but with the receive loop permanently stuck waiting on a message
    that was never coming, nothing ever called queue.get() to drain it, so
    every one of those matches just sat there, undelivered and
    undeliverable, for as long as the connection (and the process) stayed
    up. Confirmed real, not theoretical, with a live TestClient script
    before writing this fix: a connection opened and left registered with
    nothing, while three unrelated matches were made elsewhere -- all three
    piled up in that connection's own queue (`qsize() == 3`), and the
    connection itself was still sitting in `engine._subscribers`, neither
    of which a correctly-behaving connection should ever accumulate.

    The timeout above only ever covers the registration wait. Once past
    it, this used to be a single `while True: match = await queue.get()`
    loop -- which never calls `websocket.receive()` again for the rest of
    the connection's life, and a real client never sends a second
    message anyway. That's exactly how an ASGI server like uvicorn learns
    a client actually disconnected: it delivers a `websocket.disconnect`
    message the *next* time the app calls `receive()`, it doesn't cancel
    the app's task on its own just because the underlying TCP connection
    dropped. A connection that registers and then genuinely goes away --
    the rider closes the tab, loses network, or (the common case once
    they've already matched) just navigates off `/mine/<id>` -- never
    calls receive() again on this endpoint, so that disconnect message
    never gets read, and this loop sits in `queue.get()` forever: still in
    `engine._subscribers`, still handed a `put()` for every future match
    anyone else makes (`run_forever()` iterates every subscriber for every
    match), for as long as the process runs. The only thing that ever
    cleaned one of these up before this fix was a match actually landing
    for that exact connection's own registered id afterward -- at which
    point `send_json()` on the now-dead socket finally raised and this
    function's own `finally` ran -- but that's the rare case, not the
    common one: most connections close either before ever matching, or
    right after (nothing else will ever match that id again). Confirmed
    real, not theoretical, with a live script against a real uvicorn
    server (not just this suite's TestClient, which cancels the server
    task outright on its own `with` block's exit -- not representative of
    how a real ASGI server handles a dropped connection): opened a raw
    socket, completed the WebSocket handshake and registration by hand,
    then aborted the TCP connection with no close handshake at all (same
    as a lost network or a killed browser tab) -- `engine._subscribers`
    still held that connection's queue, unchanged, for as long as the
    server kept running afterward with no further match for its id.
    Fix: a second task (`_watch_for_disconnect`) runs alongside the match-
    forwarding loop for the rest of the connection's life, doing nothing
    but calling `receive()` in a loop so a real disconnect is actually
    noticed the moment it happens, not only if a match happens to arrive
    afterward. Whichever of the two finishes first -- a real disconnect,
    or (on correctly-behaving code) nothing, since match-forwarding runs
    forever -- the other is cancelled and this function returns, running
    the same `finally: engine.unsubscribe(queue)` as before.
    """
    await websocket.accept()
    engine = websocket.app.state.engine
    queue = engine.subscribe()
    try:
        try:
            registration = await asyncio.wait_for(
                websocket.receive_json(), timeout=REGISTRATION_TIMEOUT_SECONDS
            )
            my_request_id = UUID(str(registration["request_id"]))
        except WebSocketDisconnect:
            return
        except Exception:
            # Malformed/missing registration, or the timeout above firing
            # because none ever arrived -- close rather than leave this
            # connection (and its queue) sitting around forever.
            await websocket.close(code=1008)
            return

        async def _forward_matches() -> None:
            while True:
                match = await queue.get()
                if my_request_id in match.request_ids:
                    await websocket.send_json(match.model_dump(mode="json"))

        async def _watch_for_disconnect() -> None:
            # A real client never sends a second message after
            # registration, so nothing here is ever acted on except the
            # one message that actually matters: the ASGI disconnect
            # notification that only ever arrives on the *next* receive()
            # call -- see this function's own docstring for why nothing
            # else here ever triggers that on its own.
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    raise WebSocketDisconnect(
                        message.get("code", 1000), message.get("reason")
                    )

        forward_task = asyncio.ensure_future(_forward_matches())
        disconnect_task = asyncio.ensure_future(_watch_for_disconnect())
        try:
            await asyncio.wait(
                {forward_task, disconnect_task}, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            forward_task.cancel()
            disconnect_task.cancel()
            for task in (forward_task, disconnect_task):
                try:
                    await task
                except (Exception, asyncio.CancelledError):
                    # Either side can end with an exception on the way
                    # out -- a real disconnect, send_json() failing on a
                    # socket that's already gone, or our own cancel()
                    # above -- none of which is this function's job to
                    # report; cleanup is the finally block below.
                    pass
    finally:
        engine.unsubscribe(queue)
