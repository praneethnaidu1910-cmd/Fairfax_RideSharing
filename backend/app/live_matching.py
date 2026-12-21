"""How an API replica learns about new/cancelled requests and about
matches, under each of the two MATCHER_MODE settings app/main.py's
lifespan() supports (docs/BUILD_PLAN.md's Phase 3, docs/ARCHITECTURE.md):

- `embedded` (default, unchanged from before Phase 3): this process runs
  its own MatchingEngine.run_forever(), fed directly by engine.submit()/
  engine.remove_from_pool() -- everything TASKS.md #5-#85 already built
  and tested, untouched.
- `external` (Phase 3, for more than one API replica): matching happens
  in the separate app/matcher_main.py worker instead, so this process
  never calls engine.submit()/remove_from_pool() at all -- it only tells
  that worker over Postgres NOTIFY, and separately relays that worker's
  own "a match happened" NOTIFY to whichever of *this* replica's own
  WebSocket clients (engine._subscribers) are watching one of the two ids.

app/router.py's routes call `request.app.state.dispatcher.submit_new()`/
`.cancel()` either way, never app.state.engine directly for those two
things, so the routes don't need to know or care which mode is live --
only app/main.py's lifespan() picks the dispatcher, based on
MATCHER_MODE.
"""

import asyncio
import json
import logging
from uuid import UUID

from sqlalchemy.orm import sessionmaker

from app.matching.engine import MatchingEngine
from app.notify import (
    MATCH_FOUND_CHANNEL,
    NEW_REQUEST_CHANNEL,
    REQUEST_CANCELLED_CHANNEL,
)
from app.notify import PostgresListener, notify
from app.schemas import MatchGroup, RideRequest

logger = logging.getLogger(__name__)

# How long relay_matches_forever() (below) waits before opening a fresh
# PostgresListener after the previous one's connection dropped (a
# Postgres restart/failover, a network blip) -- a fixed, short delay
# rather than exponential backoff: unlike the frontend's own reconnect
# (frontend/src/pages/MyRequest.tsx), a dropped connection here isn't a
# client retrying against a server that might be struggling under load,
# it's one of a handful of long-lived internal connections against the
# app's own database, so there's no "backing off to be polite" case to
# design for.
LISTENER_RECONNECT_DELAY_SECONDS = 2.0


class EmbeddedDispatcher:
    """MATCHER_MODE=embedded -- the pre-Phase-3 path, used by every
    existing test and by default everywhere else: `request` goes straight
    into this process's own MatchingEngine, the same as before this
    module existed at all."""

    def __init__(self, engine: MatchingEngine) -> None:
        self._engine = engine

    async def submit_new(self, request: RideRequest) -> None:
        await self._engine.submit(request)

    def cancel(self, request_id: UUID) -> None:
        self._engine.remove_from_pool(request_id)


class ExternalDispatcher:
    """MATCHER_MODE=external -- this process never pools or scores
    anything itself; app/matcher_main.py is the one process that does.
    `request` is already durably stored by the time submit_new()/cancel()
    run (app/router.py calls store.add()/store.save_if_open() first
    either way) -- these two calls only ever mean "wake the matcher," over
    Postgres NOTIFY rather than an in-process asyncio.Queue, since the
    matcher is a different process (and typically a different container)
    entirely.
    """

    def __init__(self, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    async def submit_new(self, request: RideRequest) -> None:
        # notify() is a blocking DB round trip -- same reasoning as
        # app/router.py's own asyncio.to_thread(store.add, ...) a few
        # lines above every call site of this method.
        await asyncio.to_thread(
            notify, self._session_factory, NEW_REQUEST_CHANNEL, str(request.id)
        )

    def cancel(self, request_id: UUID) -> None:
        # Starlette already runs the sync cancel_request() route (this
        # method's only caller) on a threadpool worker, not the event
        # loop -- see that route's own docstring -- so a direct, blocking
        # call here is the same shape as engine.remove_from_pool() being
        # a plain sync method for the embedded dispatcher above, not a
        # new blocking-the-loop hazard.
        notify(self._session_factory, REQUEST_CANCELLED_CHANNEL, str(request_id))


async def relay_matches_forever(engine: MatchingEngine, database_url: str) -> None:
    """MATCHER_MODE=external's other half of the loop: LISTENs for every
    `MATCH_FOUND_CHANNEL` notification app/matcher_main.py sends (one per
    match, from whichever process actually found it) and republishes it
    to this replica's own WebSocket subscribers via engine.publish() --
    the exact same fan-out run_forever() does in embedded mode, just fed
    by Postgres NOTIFY instead of this process's own matching pipeline.

    Started as a background task by app/main.py's lifespan(), the same
    way embedded mode starts engine.run_forever() -- intended to run for
    the life of the process, cancelled on shutdown.

    A dropped listener connection ends the `async with` block below with
    an exception rather than silently going quiet forever; the outer
    `while True` reopens a fresh one after a short delay instead of
    letting this background task die for good. A match that's actually
    missed during that gap isn't lost: it's already committed in Postgres
    by the time the matcher ever NOTIFYs about it, so the client's own
    fallback status poll (frontend/src/pages/MyRequest.tsx's
    STATUS_POLL_INTERVAL_MS) still picks it up within a few seconds even
    if the live WebSocket push for it never arrives.
    """
    while True:
        try:
            async with PostgresListener(
                database_url, [MATCH_FOUND_CHANNEL]
            ) as listener:
                async for _channel, payload in listener.messages():
                    try:
                        match = MatchGroup(**json.loads(payload))
                    except Exception:
                        logger.exception(
                            "could not parse a match_found notification payload: %r",
                            payload,
                        )
                        continue
                    await engine.publish(match)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "match-relay Postgres listener dropped -- reconnecting in %.0fs",
                LISTENER_RECONNECT_DELAY_SECONDS,
            )
            await asyncio.sleep(LISTENER_RECONNECT_DELAY_SECONDS)
