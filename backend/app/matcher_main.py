"""The standalone matcher worker, MATCHER_MODE=external's other process
(docs/BUILD_PLAN.md's Phase 3, docs/ARCHITECTURE.md): the one place a real
MatchingEngine actually pools and scores requests once there's more than
one API replica. Run as `python -m app.matcher_main`, exactly one replica
at a time -- nothing here partitions work between two matchers, so a
second one would just race the first over the same pool and double-score
everything, the same single-writer assumption app/matching/engine.py's
own MatchingEngine has always had.

Learns about work two ways, not one, so a dropped Postgres NOTIFY (which
Postgres never queues or replays -- see app/notify.py's own docstring)
can't strand a request forever:

- Immediately, over `NEW_REQUEST_CHANNEL`/`REQUEST_CANCELLED_CHANNEL`
  (app/live_matching.py's ExternalDispatcher sends these the moment an
  API replica stores a new request or a cancel) -- this is what makes
  matching still feel real-time, not polling, the same point
  docs/MATCHING_ALGORITHM.md already makes about the embedded pipeline.
- Periodically, by re-scanning store.list_open() for any OPEN request
  this process's own pool doesn't already have (RECONCILE_INTERVAL_SECONDS)
  -- the safety net for a NOTIFY this process missed (a connection drop
  mid-reconnect, or this process itself only just starting/restarting and
  needing to resume matching requests posted before it existed).

Every match this process finds is already durably committed by
MatchingEngine.on_new_request()/match_batch() (store.save_pair_if_both_open(),
same as the embedded pipeline) by the time it's published here -- the
NOTIFY on MATCH_FOUND_CHANNEL only ever tells every API replica "go relay
this to your own WebSocket clients," it's never the only record of the
match existing.
"""

import asyncio
import json
import logging
from uuid import UUID

from sqlalchemy.orm import sessionmaker

from app.db import make_session_factory
from app.logging_config import configure_logging
from app.matching.engine import MatchingEngine
from app.notify import (
    MATCH_FOUND_CHANNEL,
    NEW_REQUEST_CHANNEL,
    REQUEST_CANCELLED_CHANNEL,
    PostgresListener,
    notify,
)
from app.schemas import MatchGroup, RequestStatus
from app.settings import Settings
from app.store import RequestStore

logger = logging.getLogger(__name__)

# How often _reconcile_forever() below re-scans the store for an OPEN
# request this process's own pool doesn't have yet. Short enough that a
# missed NOTIFY is still a minor, bounded delay rather than "stuck until
# the next unrelated request happens to come in" -- long enough that it's
# a cheap background safety net, not this worker's main way of finding
# work (NEW_REQUEST_CHANNEL above is).
RECONCILE_INTERVAL_SECONDS = 15.0

# Same reasoning as app/live_matching.py's own LISTENER_RECONNECT_DELAY_SECONDS
# -- a dropped connection to this process's own database, not a client
# backing off from an overloaded server.
LISTENER_RECONNECT_DELAY_SECONDS = 2.0


async def _publish_match(session_factory: sessionmaker, match: MatchGroup) -> None:
    await asyncio.to_thread(
        notify,
        session_factory,
        MATCH_FOUND_CHANNEL,
        json.dumps(match.model_dump(mode="json")),
    )


async def _reconcile_pool(
    engine: MatchingEngine, store: RequestStore
) -> list[MatchGroup]:
    """Feeds every currently-OPEN request this process's own pool doesn't
    already hold through on_new_request(), one at a time -- same as a
    fresh arrival, just discovered by scanning the store instead of a
    NOTIFY. Used both at startup (the pool starts empty, so this seeds it
    with everything posted before this process existed) and periodically
    thereafter (the safety net described in this module's own docstring).

    Skips anything engine.pool_ids() already reports as pooled:
    on_new_request() would otherwise score that request against a pool
    that already contains the literal same object, which nothing in this
    engine is built to handle (it's only ever called today with a request
    that isn't pooled yet).
    """
    already_pooled = engine.pool_ids()
    matches: list[MatchGroup] = []
    for request in await asyncio.to_thread(store.list_open):
        if request.id in already_pooled:
            continue
        matches.extend(await asyncio.to_thread(engine.on_new_request, request))
    return matches


async def _reconcile_forever(
    engine: MatchingEngine, store: RequestStore, session_factory: sessionmaker
) -> None:
    while True:
        await asyncio.sleep(RECONCILE_INTERVAL_SECONDS)
        try:
            for match in await _reconcile_pool(engine, store):
                await _publish_match(session_factory, match)
        except Exception:
            logger.exception(
                "periodic reconciliation sweep failed -- will retry in %.0fs",
                RECONCILE_INTERVAL_SECONDS,
            )


async def run(
    engine: MatchingEngine,
    store: RequestStore,
    session_factory: sessionmaker,
    database_url: str,
) -> None:
    for match in await _reconcile_pool(engine, store):
        await _publish_match(session_factory, match)

    reconcile_task = asyncio.create_task(
        _reconcile_forever(engine, store, session_factory)
    )
    try:
        while True:
            try:
                async with PostgresListener(
                    database_url, [NEW_REQUEST_CHANNEL, REQUEST_CANCELLED_CHANNEL]
                ) as listener:
                    async for channel, payload in listener.messages():
                        try:
                            if channel == NEW_REQUEST_CHANNEL:
                                request = await asyncio.to_thread(
                                    store.get, UUID(payload)
                                )
                                if (
                                    request is not None
                                    and request.status == RequestStatus.OPEN
                                ):
                                    matches = await asyncio.to_thread(
                                        engine.on_new_request, request
                                    )
                                    for match in matches:
                                        await _publish_match(session_factory, match)
                            elif channel == REQUEST_CANCELLED_CHANNEL:
                                engine.remove_from_pool(UUID(payload))
                        except Exception:
                            logger.exception(
                                "matcher failed handling a %s notification -- "
                                "dropping it, the periodic reconciliation sweep "
                                "will still pick up a missed new request",
                                channel,
                            )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "matcher's Postgres listener dropped -- reconnecting in %.0fs",
                    LISTENER_RECONNECT_DELAY_SECONDS,
                )
                await asyncio.sleep(LISTENER_RECONNECT_DELAY_SECONDS)
    finally:
        reconcile_task.cancel()


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    session_factory = make_session_factory(settings.database_url)
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)
    asyncio.run(run(engine, store, session_factory, settings.database_url))


if __name__ == "__main__":
    main()
