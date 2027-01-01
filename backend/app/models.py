"""SQLAlchemy ORM model backing app/store.py's RequestStore (TASKS.md #9).

One table, `ride_requests`, mirrors app/schemas.py's RideRequest field for
field, except the schedule union: `schedule_type` ("one_off"/"recurring")
plus a JSON `schedule` column stand in for Pydantic's
`Union[OneOffSchedule, RecurringSchedule]`, since a SQL column can't be a
union -- app/store.py's `_to_orm`/`_from_orm` are the one place that
conversion happens.
"""

import uuid

from sqlalchemy import Column, DateTime, Float, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID

from app.db import Base


class RideRequestORM(Base):
    __tablename__ = "ride_requests"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rider_id = Column(String, nullable=False)
    origin_lat = Column(Float, nullable=False)
    origin_lng = Column(Float, nullable=False)
    destination_lat = Column(Float, nullable=False)
    destination_lng = Column(Float, nullable=False)
    schedule_type = Column(String, nullable=False)
    schedule = Column(JSONB, nullable=False)
    seats_needed = Column(Integer, nullable=False, default=1)
    contact = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open")
    posted_at = Column(DateTime(timezone=False), nullable=False)
    matched_with = Column(PGUUID(as_uuid=True), nullable=True)
    # TASKS.md #17 (data retention): when `status` last moved away from
    # "open", and when anonymize_stale() last overwrote this row's precise
    # location/contact. Both nullable/unset for an ordinary open, not-yet-
    # anonymized request.
    status_changed_at = Column(DateTime(timezone=False), nullable=True)
    anonymized_at = Column(DateTime(timezone=False), nullable=True)


class AbuseReportORM(Base):
    """Backs app/reports.py's ReportStore (TASKS.md #16 -- "stored durably,
    visible nowhere publicly"). No FK constraint on reported_request_id:
    a report should still be stored even if the reported request is later
    deleted/expired, and this table is never joined back into any public
    response."""

    __tablename__ = "abuse_reports"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reported_request_id = Column(PGUUID(as_uuid=True), nullable=False)
    # The reporter's own request id, same no-login "proof of involvement"
    # as app/router.py's viewer_request_id (TASKS.md #7) -- optional, since
    # someone browsing the public list without ever posting a request of
    # their own can still see something worth reporting.
    reporter_request_id = Column(PGUUID(as_uuid=True), nullable=True)
    reason = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=False), nullable=False)


class GeocodeCacheORM(Base):
    """Backs app/geocode_cache.py's GeocodeCacheStore (docs/BUILD_PLAN.md's
    Phase 7 bullet: "cache geocode results in Postgres"). Keyed by a
    normalized place name (app.geocode_cache.normalize_place_name()), not
    the raw query string, so "GMU", " gmu ", and "Gmu" all hit the same
    row instead of each paying for -- and separately rate-limiting against
    -- their own real Nominatim call."""

    __tablename__ = "geocode_cache"

    normalized_query = Column(String, primary_key=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=False), nullable=False)


class RateLimitBucketORM(Base):
    """Backs app/rate_limit.py's RateLimiter (TASKS.md #93 / BUILD_PLAN.md
    Phase 7: "rate-limit POST /requests and the report endpoint per IP").
    One row per (route, client IP) pair, holding a fixed window's own
    start and this window's count so far -- a plain Python/in-process
    counter would only ever see its own replica's share of one IP's
    traffic (`api` runs 2 Fargate tasks/k8s replicas behind one ALB/
    Ingress, Phase 4/5), so Postgres is the shared store every replica
    already has a connection to, same reasoning app/reports.py's
    ReportStore and app/geocode_cache.py's GeocodeCacheStore already use
    this database instead of process memory for."""

    __tablename__ = "rate_limit_buckets"

    key = Column(String, primary_key=True)
    window_start = Column(Integer, nullable=False)
    count = Column(Integer, nullable=False)
