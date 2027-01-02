import asyncio
import logging
import math
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable, AsyncIterator

from fastapi import FastAPI, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db import make_session_factory
from app.dispatch.router import router as dispatch_router
from app.geocode_cache import GeocodeCacheStore
from app.live_matching import (
    EmbeddedDispatcher,
    ExternalDispatcher,
    relay_matches_forever,
)
from app.logging_config import bind_request_id, configure_logging, reset_request_id
from app.matching.engine import MatchingEngine
from app.rate_limit import RateLimiter
from app.reports import ReportStore
from app.router import router as requests_router
from app.settings import Settings
from app.store import RequestStore

access_logger = logging.getLogger("app.access")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Read fresh at startup, not once at import time: two create_app()
    # instances in the same process (tests/test_live_matching_replicas.py
    # builds exactly this, two API replicas sharing one database) each
    # get their own lifespan() call, and nothing should stop them reading
    # a MATCHER_MODE that was changed in between.
    #
    # "embedded" (default, unchanged from before Phase 3): this process
    # runs its own matching pipeline, exactly as it always has -- every
    # existing test runs this way, and it's still what a single
    # `docker compose up` replica needs. "external" (docs/BUILD_PLAN.md's
    # Phase 3): matching runs in the separate app/matcher_main.py worker
    # instead, so more than one API replica can share one live matching
    # pool -- see app/live_matching.py's own docstring and
    # docs/ARCHITECTURE.md for the full design.
    settings = Settings()
    matcher_mode = settings.matcher_mode

    # Fresh per app instance (not a module-level singleton) so each
    # `with TestClient(app) as client:` in tests starts from an empty,
    # in-memory matching pool instead of leaking state across tests. The
    # store (TASKS.md #9) is Postgres-backed and DATABASE_URL-driven, so
    # unlike the pool it deliberately does *not* reset per app instance --
    # that's the whole point, a request posted in one process is still
    # there in the next.
    session_factory = make_session_factory(settings.database_url)
    app.state.session_factory = session_factory
    app.state.store = RequestStore(session_factory)
    # Still constructed in both modes: even in MATCHER_MODE=external this
    # engine never pools or scores anything itself (nothing ever calls
    # its submit()/run_forever()), but app/router.py's /matches WebSocket
    # still needs *a* subscribe()/unsubscribe()/_subscribers registry for
    # this replica's own connections, and relay_matches_forever() below is
    # what feeds it in that mode instead of run_forever().
    app.state.engine = MatchingEngine(store=app.state.store)
    # Abuse/harassment reports (TASKS.md #16) -- its own store, own table,
    # but the same database as the request store above, so it reuses that
    # store's session_factory/Engine (and therefore its connection pool)
    # rather than calling make_session_factory() a second time, which
    # would open a second, needless pool of real Postgres connections
    # against the same database for no functional reason.
    app.state.report_store = ReportStore(session_factory)
    # Phase 7's geocode cache (docs/BUILD_PLAN.md) -- same reasoning as
    # report_store just above: reuses this same session_factory/Engine
    # rather than opening a second connection pool against the same
    # database.
    app.state.geocode_cache = GeocodeCacheStore(session_factory)

    # TASKS.md #93 (BUILD_PLAN.md Phase 7): one RateLimiter per rate-limited
    # route, each with its own bucket_prefix/limit -- see app/rate_limit.py's
    # own docstring for why this is Postgres-backed (shared across replicas)
    # rather than a process-local counter, and why each route gets its own
    # instance instead of one shared by both.
    app.state.request_rate_limiter = RateLimiter(
        session_factory,
        bucket_prefix="create_request",
        limit=settings.rate_limit_max_requests_per_window,
        window_seconds=settings.rate_limit_window_seconds,
    )
    app.state.report_rate_limiter = RateLimiter(
        session_factory,
        bucket_prefix="report_request",
        limit=settings.rate_limit_max_reports_per_window,
        window_seconds=settings.rate_limit_window_seconds,
    )

    background_task: "asyncio.Task[None]"
    if matcher_mode == "external":
        app.state.dispatcher = ExternalDispatcher(session_factory)
        background_task = asyncio.create_task(
            relay_matches_forever(app.state.engine, settings.database_url)
        )
    else:
        app.state.dispatcher = EmbeddedDispatcher(app.state.engine)
        # run_forever() is the incremental-matching pipeline from TASKS.md
        # #5 -- started here, per that module's own docstring, so POST
        # /requests can just submit() and let this task do the matching
        # in the background.
        background_task = asyncio.create_task(app.state.engine.run_forever())
    try:
        yield
    finally:
        background_task.cancel()


def _json_safe(value: Any) -> Any:
    """Recursively replaces a NaN/+-Infinity float with its str() -- the
    one thing FastAPI's own default RequestValidationError handler
    doesn't do, which crashes the response for it rather than 422ing.

    `Location.lat`/`lng` (here and in app/dispatch/schemas.py) already
    reject an out-of-range coordinate with Field(ge=.., le=..) -- but
    Python's own `json.loads()` (what Starlette's Request.json() uses to
    parse the body) accepts the non-standard `NaN`/`Infinity`/`-Infinity`
    tokens as valid float literals, unlike strict JSON. That value then
    reaches pydantic as a real `float('nan')`, correctly fails the ge/le
    check (any comparison against NaN is False, so it's never mistaken
    for a valid number), and pydantic's own error object faithfully
    echoes the bad value back as `error['input']` -- exactly what every
    other validation error already does, so a caller can see what it
    sent. The crash isn't in any of that: it's that FastAPI's default
    handler builds the 422 body with `jsonable_encoder(exc.errors())`,
    which leaves a NaN/Infinity float untouched (confirmed directly:
    `jsonable_encoder(float('nan'))` returns right back `nan`, not a
    string), and Starlette's JSONResponse renders with
    `json.dumps(..., allow_nan=False)` -- deliberately strict, since a
    literal NaN/Infinity isn't valid JSON for any other parser to read
    back. Confirmed real, not theoretical, with a live TestClient call
    before this fix: POST /requests with
    `{"origin": {"lat": NaN, "lng": -77.3}, ...}` (valid Python-flavored
    JSON, parses cleanly) 500'd -- not even a clean 500, the connection
    itself reset mid-response, since the crash happened *while building*
    the error response, after the status line may already have gone out.
    POST /match (app/dispatch/router.py) hits the identical crash through
    its own Location, since it has the same Field(ge=.., le=..) shape.
    Sanitizing just the one thing that can't survive `allow_nan=False` --
    recursively, since a nested model's error can bury the bad float
    several levels into `error['input']`/`error['ctx']` -- turns this into
    the same clean 422 every other bad coordinate already gets."""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


# TASKS.md #93 (BUILD_PLAN.md Phase 7): a fixed set of browser-hardening
# headers on every response, same "explicit, not whatever the framework
# happens to do" reasoning parse_allowed_origins()/the CORS block below
# already use for origins. This is a JSON API with no HTML of its own to
# render, so there's no legitimate reason for a browser to frame, sniff,
# or cache a response -- and SCOPE.md's privacy rules (coarse area +
# fuzzed time pre-match, exact address/contact only to the two matched
# parties) are exactly the kind of body that shouldn't sit in a shared or
# browser cache either. HSTS here is for the ALB/CloudFront-terminated
# deployment (Phase 5) where this response reaches a real browser; it's a
# no-op for the plain-HTTP compose/kind setups nothing reads it in.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Strict-Transport-Security": "max-age=63072000; includeSubDomains",
}


def parse_allowed_origins(raw: str) -> list[str]:
    """`ALLOWED_ORIGINS` is a comma-separated env var, e.g.
    "https://app.example.com,https://www.example.com". Blank entries
    (including an unset/empty env var) are dropped, so the default is an
    empty list -- restrictive until someone sets it, never a silent
    wildcard."""
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app() -> FastAPI:
    """Builds one independent FastAPI instance -- its own app.state
    (store, engine, dispatcher), its own lifespan background task(s).
    Everything in this module used to just be `app = FastAPI(...)` plus a
    handful of calls at import time, which is fine for a process that
    only ever needs one app -- but docs/BUILD_PLAN.md's Phase 3 is
    specifically about more than one API replica sharing one database,
    and tests/test_live_matching_replicas.py needs two real, independent
    app instances (two separate app.state dicts, two separate background
    tasks) to actually exercise that, not one app imported twice (Python
    caches the import; two `from app.main import app` don't give you two
    apps). The module-level `app` below -- what `uvicorn app.main:app`
    and every other existing test still import -- is just this function
    called once, so nothing about single-app usage changes.
    """
    settings = Settings()
    configure_logging(settings.log_level)

    app = FastAPI(title="Ride-Pooling Matching Engine (Demo)", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def _validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": _json_safe(jsonable_encoder(exc.errors()))},
        )

    # TASKS.md #18: CORS has to be an explicit, documented choice, not
    # whatever FastAPI's defaults happen to be (which is "no CORS
    # middleware at all," i.e. browsers block every cross-origin request).
    allowed_origins = parse_allowed_origins(settings.allowed_origins)
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )

    @app.middleware("http")
    async def _add_security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for header, value in SECURITY_HEADERS.items():
            response.headers[header] = value
        return response

    # TASKS.md #93 (BUILD_PLAN.md Phase 7): a request ID, generated here
    # (or carried over from an `X-Request-ID` a caller/load balancer
    # already set) and bound to app/logging_config.py's contextvar for the
    # life of this request, so every log line any module emits while
    # handling it -- including app/matching/engine.py's own logger.info()
    # calls, made from inside this same request for a synchronous match --
    # carries the same ID as the access-log line below. Echoed back on the
    # response so a caller/the browser devtools can quote it when
    # reporting a problem. Added after _add_security_headers so it wraps
    # the same ground that middleware already does -- a plain 200, a 404,
    # and the custom 422 validation-error handler all still reach it,
    # same reasoning tests/test_security_headers.py already covers for
    # that middleware.
    @app.middleware("http")
    async def _add_request_id_and_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = bind_request_id(request_id)
        start = time.monotonic()
        try:
            response = await call_next(request)
            duration_ms = (time.monotonic() - start) * 1000
            response.headers["X-Request-ID"] = request_id
            # Logged while request_id is still bound (not in the finally
            # block below) so this line itself carries it -- the whole
            # point of binding it to the contextvar before reset_request_id()
            # below clears it again.
            access_logger.info(
                "%s %s -> %d (%.2fms)",
                request.method,
                request.url.path,
                response.status_code,
                duration_ms,
            )
            return response
        finally:
            reset_request_id(token)

    app.include_router(dispatch_router)
    app.include_router(requests_router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """TASKS.md #93 (BUILD_PLAN.md Phase 7): liveness only -- is this
        process up and able to answer HTTP at all. Deliberately does not
        touch the database: k8s/base/api-deployment.yaml's own comment
        (and ECS's health-check grace period) already flagged that a
        DB-aware /healthz makes a bad liveness probe, because a Postgres
        blip would restart a perfectly healthy process instead of just
        failing readiness. That's what /readyz below is for. This route
        always returns 200 once the app has started -- there's nothing
        left for it to check."""
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(request: Request, response: Response) -> dict[str, str]:
        """TASKS.md #93: readiness -- can this instance actually serve a
        request right now, i.e. reach Postgres. Returns `200
        {"status": "ok"}` when reachable and `503 {"status": "error",
        ...}` otherwise, which is what an ALB target group / k8s
        readiness probe should poll before routing traffic here. Reads
        `request.app` rather than the module-level `app` global so this
        keeps working correctly regardless of which app instance
        actually served the request -- same reasoning the old /healthz
        docstring gave for this, now carried over."""
        try:
            with request.app.state.session_factory() as session:
                session.execute(text("SELECT 1"))
        except Exception:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "error", "detail": "database unreachable"}
        return {"status": "ok"}

    return app


app = create_app()
