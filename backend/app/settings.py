"""Every env var this process reads, in one `pydantic-settings` model
(TASKS.md #93 / BUILD_PLAN.md Phase 7), instead of the `os.environ.get()`/
`os.environ[...]` calls that used to be scattered across app/main.py and
app/matcher_main.py. Each one still gets validated and defaulted in one
place, with one clear startup error if something required is missing,
rather than a bare KeyError wherever that var first happens to get read.

Deliberately a plain class, not a module-level singleton: construct a
fresh `Settings()` at the same place each of those `os.environ` reads used
to happen (app/main.py's `lifespan()`/`create_app()`, app/matcher_main.py's
`main()`), never once at import time. app/main.py's own lifespan()
docstring already explains why -- tests build more than one independent
app instance in the same process (tests/test_live_matching_replicas.py's
two replicas; tests/test_cors.py's `importlib.reload()`), and some
monkeypatch an env var in between. A singleton read once at import time
would freeze the first value it ever saw instead of reflecting that.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None)

    # Required in every mode: app/db.py's make_session_factory() needs it
    # for the request/report store regardless of MATCHER_MODE, so there's
    # no real "unset" case to default -- same invariant as before this
    # file existed, just checked once at startup instead of wherever the
    # first `os.environ["DATABASE_URL"]` happened to run.
    database_url: str

    # "embedded" (single process matches its own requests) or "external"
    # (app/matcher_main.py's standalone worker does, so more than one API
    # replica can share one live matching pool) -- see
    # app/live_matching.py's docstring and docs/ARCHITECTURE.md.
    matcher_mode: str = "embedded"

    # Comma-separated origins for CORSMiddleware; parsed by
    # app/main.py's parse_allowed_origins(), kept as its own small, already
    # directly-tested pure function rather than folded in here. Empty by
    # default -- restrictive until a deployment sets it, never a silent
    # wildcard.
    allowed_origins: str = ""

    log_level: str = "INFO"

    # TASKS.md #93 (BUILD_PLAN.md Phase 7): per-IP rate limiting on POST
    # /requests and the report endpoint -- see app/rate_limit.py's own
    # docstring for the Postgres-backed, shared-across-replicas design.
    # One fixed window shared by both routes; each gets its own request
    # budget within it. Defaults are a judgment call, not a measurement:
    # generous enough that one rider posting/reporting a handful of times
    # in a minute (SCOPE.md's actual traffic) never sees a 429, tight
    # enough to stop a scripted loop from flooding either endpoint.
    rate_limit_window_seconds: int = 60
    rate_limit_max_requests_per_window: int = 20
    rate_limit_max_reports_per_window: int = 10
