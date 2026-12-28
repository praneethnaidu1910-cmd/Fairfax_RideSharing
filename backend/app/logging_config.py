"""Structured JSON logging with a per-request ID (TASKS.md #93 /
BUILD_PLAN.md Phase 7). A plain `logging.basicConfig()` text line (what
app/matcher_main.py's `main()` used before this) doesn't survive being
shipped off this box: a real deployment's logs end up in CloudWatch/`kubectl
logs` as one free-text string per line, with no reliable way to filter
"every line this one request produced" or alert on "rate of ERROR lines"
without re-parsing prose. One JSON object per line, correlated by a
`request_id` that's the same for every line one HTTP request produces, is
the minimum a real log pipeline needs -- and it's the one piece every
`logging.getLogger(__name__)` already in app/matching/engine.py,
app/live_matching.py, app/notify.py and app/matcher_main.py was missing:
none of them had any handler actually configured on the API's request
path, so their own INFO-level calls were silently dropped there (root
logger's own "handler of last resort" only ever prints WARNING and
above).
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)


def get_request_id() -> str | None:
    return _request_id.get()


def bind_request_id(request_id: str) -> contextvars.Token:
    """Returns a token for reset_request_id() -- same pattern as
    contextvars.ContextVar.set()/reset() itself, so a caller (app/main.py's
    request middleware) can always restore the previous value, not just
    clear it, however requests happen to nest."""
    return _request_id.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    _request_id.reset(token)


class _RequestIdFilter(logging.Filter):
    """Stamps every record with whichever request (if any) is live on this
    task right now, so app/matching/engine.py's own logger.info() calls --
    made from inside the same request that triggered them -- get the same
    request_id as the access log line app/main.py's middleware emits for
    it. None outside any request: app/matcher_main.py's standalone worker,
    and this API's own background tasks (run_forever()/relay_matches_forever()
    in app/main.py's lifespan())."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line: timestamp, level, logger name, message,
    request_id, and exception info when there is one. Deliberately not a
    third-party JSON logging library -- this is a handful of fixed fields,
    not worth a new dependency for."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging(level: str = "INFO") -> None:
    """Points the root logger at one JSON-to-stdout handler, so every
    module's existing `logging.getLogger(__name__)` call ends up structured
    without each of those modules changing anything. Idempotent -- clears
    whatever handlers are already on the root logger first, so calling it
    more than once (app/main.py's create_app() runs per test, per
    tests/test_live_matching_replicas.py's two replicas and
    tests/test_cors.py's importlib.reload()) never stacks duplicate
    handlers and never leaves an older level/format live.

    Also re-enables every already-created logger. Harmless when nothing
    disabled one -- but something did, in this exact test suite:
    tests/conftest.py drives Alembic's migrations in-process, and
    migrations/env.py's own `fileConfig(alembic.ini)` call (correct and
    unremarkable for a real, standalone `alembic upgrade head`) defaults to
    `disable_existing_loggers=True`, which sets `.disabled = True` on every
    logger that already existed and wasn't one of alembic.ini's own --
    app.access and every `logging.getLogger(__name__)` already in
    app/matching/engine.py, app/live_matching.py, app/notify.py included.
    Clearing that here, rather than in migrations/env.py or alembic.ini,
    keeps this the one place "the app's logging is now however
    configure_logging() left it" is actually true, however it got called
    in between."""
    root = logging.getLogger()
    root.setLevel(level.upper())
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(_RequestIdFilter())
    root.addHandler(handler)
    for logger in logging.root.manager.loggerDict.values():
        if isinstance(logger, logging.Logger):
            logger.disabled = False
