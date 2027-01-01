"""Postgres-backed per-IP rate limiting (TASKS.md #93 / BUILD_PLAN.md's
Phase 7 bullet: "Rate-limit POST /requests and the report endpoint per
IP").

Postgres, not an in-process counter: `api` runs 2 Fargate tasks/k8s
replicas behind one ALB/Ingress (Phase 4/5), so a counter kept only in
this process's memory would catch just whichever replica happened to
answer a given request, splitting a would-be abuser's traffic across
replicas instead of actually stopping it -- the exact design question
TASKS.md #93 flagged rather than guessed at, and the same reasoning
app/reports.py's ReportStore and app/geocode_cache.py's GeocodeCacheStore
already use this same database for instead of keeping anything in
memory. Went with Postgres over Redis/ElastiCache (new infra/cost
docs/BUILD_PLAN.md never asked for) or AWS WAF rate-based rules (real
money, the same cost reasoning infra/terraform/modules/alb's own
`checkov:skip` on `CKV2_AWS_28` already gave for leaving WAF out).

One atomic UPSERT per hit, not a read-then-write: two concurrent requests
from the same IP landing on two different replicas at once is exactly
the case a read-then-check-then-write would race on (both read "0 so
far," both write "1"), the same TOCTOU shape app/store.py's
save_if_open() docstring already covers for cancel_request(). Postgres'
own `ON CONFLICT ... DO UPDATE` is a single statement, so there's no gap
between two replicas' writes to race in.

Fixed window, not a sliding one or a real token bucket: the simplest
thing that actually stops a burst, and BUILD_PLAN.md's own bullet doesn't
ask for anything smoother. `window_start` is computed from
`window_seconds` itself (`now // window_seconds * window_seconds`), not
a fixed calendar boundary, so it isn't the kind of wall-clock-dependent
check TASKS.md #54 already flagged a test against.
"""

import time
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import sessionmaker

from app.models import RateLimitBucketORM


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    retry_after_seconds: int


def get_client_ip(request: Request) -> str:
    """The IP address a hit is billed against.

    Trusts the *last* entry of `X-Forwarded-For`, not the first: the only
    proxy ever directly in front of this service in a real single-hop
    deployment -- the ALB in front of `api`'s Fargate tasks (Phase 5,
    infra/terraform/modules/alb; there's no nginx in that path at all,
    frontend is CloudFront/S3), or `frontend/nginx.conf`'s reverse proxy
    in front of Docker Compose -- always appends the address it actually
    observed as the *last* entry (AWS's own documented ALB behavior;
    nginx's `$proxy_add_x_forwarded_for`), never the first. Nothing
    upstream of that one hop strips an incoming `X-Forwarded-For` before
    it appends, so trusting the first entry instead would let a caller
    simply set its own `X-Forwarded-For` to a fresh value on every
    request and never be rate-limited at all.

    This is deliberately *not* correct behind Kubernetes' own Ingress
    (Phase 4: ingress-nginx, then `frontend/nginx.conf`'s `web` Service,
    two hops before `api`) -- the last entry there is `web`'s own pod,
    not the real visitor, so every real visitor behind one Ingress
    collapses onto one shared bucket. Flagged in docs/KNOWN_ISSUES.md
    rather than guessed at: the real fix is a configurable trusted-hop
    count, which only matters once k8s is an actual traffic path rather
    than a portfolio/demo deployment (Phase 5's AWS path is the one this
    project is actually aimed at going live on -- TASKS.md #91).

    Falls back to the direct connection's own address
    (`request.client.host`) when there's no `X-Forwarded-For` at all --
    every test in tests/test_rate_limit.py, a bare `uvicorn` with nothing
    in front of it, and Starlette's own TestClient all land here.
    """
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        last_hop = forwarded.rsplit(",", 1)[-1].strip()
        if last_hop:
            return last_hop
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """One instance per rate-limited route (app/main.py's lifespan()
    constructs one for POST /requests and one for the report endpoint,
    each with its own limit/window from app/settings.py), not one shared
    instance keyed by route name -- so a change to one route's limit can
    never accidentally share a bucket, and therefore a budget, with the
    other's.
    """

    def __init__(
        self,
        session_factory: sessionmaker,
        bucket_prefix: str,
        limit: int,
        window_seconds: int,
    ) -> None:
        self._session_factory = session_factory
        self._bucket_prefix = bucket_prefix
        self._limit = limit
        self._window_seconds = window_seconds

    def hit(self, client_ip: str) -> RateLimitResult:
        now = time.time()
        window_start = int(now // self._window_seconds) * self._window_seconds
        key = f"{self._bucket_prefix}:{client_ip}"

        insert_stmt = pg_insert(RateLimitBucketORM).values(
            key=key, window_start=window_start, count=1
        )
        upsert_stmt = insert_stmt.on_conflict_do_update(
            index_elements=[RateLimitBucketORM.key],
            set_={
                "count": case(
                    (
                        RateLimitBucketORM.window_start
                        == insert_stmt.excluded.window_start,
                        RateLimitBucketORM.count + 1,
                    ),
                    else_=1,
                ),
                "window_start": insert_stmt.excluded.window_start,
            },
        ).returning(RateLimitBucketORM.count)

        with self._session_factory() as session:
            count = session.execute(upsert_stmt).scalar_one()
            session.commit()

        retry_after = max(1, window_start + self._window_seconds - int(now))
        return RateLimitResult(
            allowed=count <= self._limit, retry_after_seconds=retry_after
        )
