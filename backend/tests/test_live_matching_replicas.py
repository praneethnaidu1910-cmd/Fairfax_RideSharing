"""Phase 3's own acceptance test (docs/BUILD_PLAN.md, TASKS.md #89,
docs/ARCHITECTURE.md): a rider connected to one API replica and a rider
connected to a *different* API replica both receive their match, with the
actual matching happening in a third, separate process -- the matcher
worker (app/matcher_main.py) -- not in either replica.

What "separate process" means here: two independent FastAPI apps built
by app.main.create_app() (so two real, independent app.state dicts --
two engines, two dispatchers, two background relay tasks, exactly what
two containers behind a load balancer would each have), plus the real
app.matcher_main.run() coroutine, run on its own thread with its own
asyncio event loop (see _run_matcher_in_background() below) so it runs
genuinely concurrently with both apps' own event loops rather than
sharing one. All three talk to nothing but the one real test Postgres
database (tests/conftest.py's DATABASE_URL) -- the same LISTEN/NOTIFY
channels, the same store, that real separate containers would use. What
this test doesn't exercise is container/process *boundary* mechanics
(three real OS processes instead of threads) -- docker-compose.yml wires
up the real three-process topology for `make up`/CI's docker.yml to
exercise instead; see that file's own comments.
"""

import asyncio
import os
import threading
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import matcher_main
from app.db import make_session_factory
from app.main import create_app
from app.matching.engine import MatchingEngine
from app.store import RequestStore

FAIRFAX = (38.8462, -77.3064)
NEAR_FAIRFAX = (38.8500, -77.3100)
ALDIE = (38.9757, -77.6122)


def _one_off_payload(
    rider_id, origin, destination, minutes_from_now, duration_minutes, contact
):
    earliest = datetime.utcnow() + timedelta(minutes=minutes_from_now)
    latest = earliest + timedelta(minutes=duration_minutes)
    return {
        "rider_id": rider_id,
        "origin": {"lat": origin[0], "lng": origin[1]},
        "destination": {"lat": destination[0], "lng": destination[1]},
        "schedule": {
            "earliest_departure": earliest.isoformat(),
            "latest_departure": latest.isoformat(),
        },
        "seats_needed": 1,
        "contact": contact,
    }


class _BackgroundMatcher:
    """Runs app.matcher_main.run() on its own thread/event loop, the same
    way a real matcher *process* runs independently of any API replica's
    own event loop -- started before the two API replicas in a test so a
    NOTIFY either replica sends has something listening by the time it's
    sent (Postgres never queues or replays a NOTIFY for a listener that
    connects later; see app/notify.py's own docstring). stop() cancels the
    running task and tears the loop down cleanly, the same shutdown shape
    app/main.py's lifespan() already uses for the embedded pipeline.
    """

    def __init__(self) -> None:
        self.store = RequestStore(make_session_factory())
        self.engine = MatchingEngine(store=self.store)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._task: "asyncio.Task[None] | None" = None

    def start(self) -> None:
        self._thread.start()
        session_factory = self.store._session_factory
        future = asyncio.run_coroutine_threadsafe(
            self._make_task(session_factory), self._loop
        )
        self._task = future.result(timeout=5)

    async def _make_task(self, session_factory) -> "asyncio.Task[None]":
        return asyncio.create_task(
            matcher_main.run(
                self.engine, self.store, session_factory, os.environ["DATABASE_URL"]
            )
        )

    def stop(self) -> None:
        assert self._task is not None

        async def _cancel_and_wait() -> None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

        # Schedules the cancel *and waits for run() to actually finish
        # unwinding* on the matcher's own loop/thread before stopping that
        # loop -- run()'s own cleanup (PostgresListener.__aexit__ closing
        # its connection via asyncio.to_thread(), the finally block
        # cancelling its reconciliation task) needs a running loop to
        # finish on. Calling loop.stop() right after task.cancel() without
        # waiting for this left that cleanup mid-flight when the loop
        # actually stopped processing callbacks, which surfaced as a
        # "RuntimeError: Event loop is closed" / "no running event loop"
        # from code trying to keep running after its own loop had already
        # stopped -- harmless (this is test-only teardown, not a real
        # shutdown path), but noisy enough in pytest's own output to fix
        # rather than ignore.
        future = asyncio.run_coroutine_threadsafe(_cancel_and_wait(), self._loop)
        future.result(timeout=5)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
        self._loop.close()


@pytest.fixture
def two_replicas_one_matcher(monkeypatch):
    """Yields (client_a, client_b): TestClients for two independent API
    replicas, both in MATCHER_MODE=external, with a real matcher worker
    already running and LISTENing before either replica accepts a
    request."""
    monkeypatch.setenv("MATCHER_MODE", "external")
    matcher = _BackgroundMatcher()
    matcher.start()
    try:
        app_a = create_app()
        app_b = create_app()
        with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
            yield client_a, client_b
    finally:
        matcher.stop()


def test_riders_on_two_different_api_replicas_both_see_their_match(
    two_replicas_one_matcher,
):
    client_a, client_b = two_replicas_one_matcher
    payload_a = _one_off_payload(
        "rider-replica-a", FAIRFAX, ALDIE, 120, 30, contact="555-0901"
    )
    payload_b = _one_off_payload(
        "rider-replica-b", NEAR_FAIRFAX, ALDIE, 125, 30, contact="555-0902"
    )

    # Posted to *different* replicas -- client_a never talks to app_b's
    # engine or dispatcher, and vice versa. The only thing that can
    # possibly connect them is the shared database and the matcher's own
    # NOTIFY fan-out, which is exactly the thing this test exists to
    # prove.
    with client_a.websocket_connect("/matches") as tab_a:
        a = client_a.post("/requests", json=payload_a).json()
        tab_a.send_json({"request_id": a["id"]})

        with client_b.websocket_connect("/matches") as tab_b:
            b = client_b.post("/requests", json=payload_b).json()
            tab_b.send_json({"request_id": b["id"]})

            match_seen_by_a = tab_a.receive_json()
            match_seen_by_b = tab_b.receive_json()

    assert set(match_seen_by_a["request_ids"]) == {a["id"], b["id"]}
    assert set(match_seen_by_b["request_ids"]) == {a["id"], b["id"]}


def test_a_request_posted_before_the_matcher_starts_still_gets_matched(
    monkeypatch,
):
    """The "restart" half of Phase 3's acceptance criterion, from the
    matcher's own side: a request posted while no matcher is running yet
    (e.g. the matcher container is mid-restart) isn't stranded forever --
    the next matcher to start reconciles every still-OPEN request against
    its own, freshly-built pool (app.matcher_main._reconcile_pool()) before
    it ever looks at a single NOTIFY. Posts both requests, each to its own
    API replica, with *no* matcher running at all, then starts one and
    confirms both still match."""
    monkeypatch.setenv("MATCHER_MODE", "external")
    app_a = create_app()
    app_b = create_app()
    payload_a = _one_off_payload(
        "rider-restart-a", FAIRFAX, ALDIE, 120, 30, contact="555-0911"
    )
    payload_b = _one_off_payload(
        "rider-restart-b", NEAR_FAIRFAX, ALDIE, 125, 30, contact="555-0912"
    )

    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        with client_a.websocket_connect("/matches") as tab_a:
            a = client_a.post("/requests", json=payload_a).json()
            tab_a.send_json({"request_id": a["id"]})

            with client_b.websocket_connect("/matches") as tab_b:
                b = client_b.post("/requests", json=payload_b).json()
                tab_b.send_json({"request_id": b["id"]})

                # Neither post above could have reached a matcher -- there
                # isn't one running yet. Only now does one start, on its
                # own pool built from scratch, seeded entirely from the
                # store (both requests are already durably OPEN rows by
                # this point, posted above).
                matcher = _BackgroundMatcher()
                matcher.start()
                try:
                    match_seen_by_a = tab_a.receive_json()
                    match_seen_by_b = tab_b.receive_json()
                finally:
                    matcher.stop()

    assert set(match_seen_by_a["request_ids"]) == {a["id"], b["id"]}
    assert set(match_seen_by_b["request_ids"]) == {a["id"], b["id"]}
