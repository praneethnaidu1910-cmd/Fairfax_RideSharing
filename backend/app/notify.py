"""Postgres LISTEN/NOTIFY, used to fan work and matches out across
processes once matching isn't confined to a single app instance anymore
(docs/BUILD_PLAN.md's Phase 3, docs/ARCHITECTURE.md). No new infra and no
second database driver: this app already depends on psycopg2-binary for
every other Postgres access, and LISTEN/NOTIFY is a feature of that one
connection, not a separate service.

Three channels, each used in exactly one direction:

- NEW_REQUEST_CHANNEL: an API replica -> the matcher, "a new request was
  just stored, go score it" (payload: the request's id).
- REQUEST_CANCELLED_CHANNEL: an API replica -> the matcher, "drop this id
  from the live pool" (payload: the request's id).
- MATCH_FOUND_CHANNEL: the matcher -> every API replica, "this pair just
  matched" (payload: the MatchGroup, as JSON -- small and self-contained,
  so a replica never has to call back into the store just to relay it to
  its own WebSocket subscribers).
"""

import asyncio
import logging
from typing import AsyncIterator, Optional

import psycopg2
import psycopg2.extensions
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

logger = logging.getLogger(__name__)

NEW_REQUEST_CHANNEL = "fairfax_new_request"
REQUEST_CANCELLED_CHANNEL = "fairfax_request_cancelled"
MATCH_FOUND_CHANNEL = "fairfax_match_found"


def notify(session_factory: sessionmaker, channel: str, payload: str) -> None:
    """Fire-and-forget NOTIFY on `channel` with `payload`, through the same
    SQLAlchemy session factory every other write in this app already
    uses -- no second connection pool just to send one. NOTIFY only ever
    reaches a connection that's LISTENing *right now* (Postgres never
    queues or replays one for a listener that connects later, or that
    briefly dropped its connection) -- callers that can't tolerate losing
    one outright (the matcher worker, app/matcher_main.py) pair this with
    their own periodic reconciliation against the store rather than
    trusting NOTIFY alone to never miss anything.
    """
    with session_factory() as session:
        session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": channel, "payload": payload},
        )
        session.commit()


def _raw_dsn(database_url: str) -> str:
    """psycopg2.connect() takes a plain `postgresql://` DSN, not
    SQLAlchemy's `postgresql+psycopg2://` driver-qualified URL -- this
    module talks to Postgres directly (LISTEN needs a single long-lived
    connection in autocommit mode, not a pooled SQLAlchemy session), so it
    needs the driver suffix stripped before handing the URL to psycopg2."""
    return database_url.replace("postgresql+psycopg2://", "postgresql://", 1)


class PostgresListener:
    """One psycopg2 connection, LISTENing on `channels` for its whole
    lifetime, bridged onto asyncio via `loop.add_reader` on the
    connection's own socket -- the standard way to wait for a NOTIFY
    without either polling or pulling in a second, async-native driver
    (asyncpg) alongside the sync psycopg2 this app already depends on
    everywhere else.

        async with PostgresListener(url, [CHANNEL]) as listener:
            async for channel, payload in listener.messages():
                ...

    `messages()` yields forever until the connection drops or this context
    exits; a caller that needs to survive a dropped connection re-enters a
    fresh `PostgresListener` rather than expecting this one to reconnect
    itself (see app/matcher_main.py's and app/live_matching.py's own
    outer retry loops).
    """

    def __init__(self, database_url: str, channels: list[str]) -> None:
        self._database_url = database_url
        self._channels = channels
        self._connection: Optional["psycopg2.extensions.connection"] = None

    async def __aenter__(self) -> "PostgresListener":
        connection = await asyncio.to_thread(
            psycopg2.connect, _raw_dsn(self._database_url)
        )
        connection.set_isolation_level(psycopg2.extensions.ISOLATION_LEVEL_AUTOCOMMIT)
        cursor = connection.cursor()
        try:
            for channel in self._channels:
                # Channel names are fixed module constants above, never
                # caller/user-supplied, so building this with an f-string
                # (LISTEN doesn't accept a bound parameter for the channel
                # name) carries no injection risk.
                cursor.execute(f"LISTEN {channel};")
        finally:
            cursor.close()
        self._connection = connection
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._connection is not None:
            await asyncio.to_thread(self._connection.close)
            self._connection = None

    async def messages(self) -> AsyncIterator[tuple[str, str]]:
        assert self._connection is not None, "use 'async with PostgresListener(...)'"
        connection = self._connection
        loop = asyncio.get_running_loop()
        while True:
            fd = connection.fileno()
            readable: "asyncio.Future[None]" = loop.create_future()

            def _on_readable() -> None:
                loop.remove_reader(fd)
                if not readable.done():
                    readable.set_result(None)

            loop.add_reader(fd, _on_readable)
            try:
                await readable
            finally:
                try:
                    loop.remove_reader(fd)
                except (ValueError, OSError):
                    pass
            # poll() is what actually reads the socket and populates
            # connection.notifies -- readability alone only means "there's
            # something to read," not that a full NOTIFY has arrived yet.
            await asyncio.to_thread(connection.poll)
            while connection.notifies:
                raw = connection.notifies.pop(0)
                yield raw.channel, raw.payload
