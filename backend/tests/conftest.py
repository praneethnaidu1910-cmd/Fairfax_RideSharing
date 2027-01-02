"""Test-session setup for TASKS.md #9's Postgres-backed store.

Sets DATABASE_URL (if the environment hasn't already) to the local test
Postgres database this sandbox stood up, applies the real Alembic
migrations against it once per session -- not `Base.metadata.create_all()`,
since the point is proving the migrations themselves work, not just the
ORM models -- and truncates `ride_requests`/`abuse_reports`/`geocode_cache`/
`rate_limit_buckets` after each test so one test's leftover rows (a rate
limiter's own bucket included -- TASKS.md #93) can't affect another's.
"""

import os
from pathlib import Path

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg2://fairfax_app:fairfax_app@127.0.0.1:5432/fairfax_ridesharing_test",
)

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.logging_config import configure_logging

BACKEND_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def _migrated_database():
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(config, "head")
    # migrations/env.py's fileConfig(alembic.ini) call above -- correct and
    # unremarkable for a real, standalone `alembic upgrade head` -- has a
    # real side effect when alembic is instead driven in-process like this,
    # in the same interpreter that already configured app/logging_config.py's
    # JSON root handler at collection time (app/main.py's module-level
    # `app = create_app()`, imported by nearly every test module before any
    # fixture runs): fileConfig() unconditionally replaces the root
    # logger's level/handlers with alembic.ini's own ([logger_root] level =
    # WARNING, a plain stderr StreamHandler) and, via its default
    # disable_existing_loggers=True, sets `.disabled = True` on every
    # logger that already existed and isn't one of alembic.ini's own
    # (app.access, app.matching.engine's, ...). Re-running
    # configure_logging() here, once, right after the one-time migration
    # this session-scoped fixture runs, restores the app's own JSON
    # handler/level and leaves every other logger's `.disabled` as it
    # should be, for the rest of the session.
    configure_logging()


@pytest.fixture(autouse=True)
def _clean_ride_requests(_migrated_database):
    yield
    engine = create_engine(os.environ["DATABASE_URL"], future=True)
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE TABLE ride_requests, abuse_reports, geocode_cache, "
                "rate_limit_buckets"
            )
        )
    engine.dispose()
