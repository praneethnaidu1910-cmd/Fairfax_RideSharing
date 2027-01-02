"""TASKS.md #93 (BUILD_PLAN.md Phase 7): "rate-limit POST /requests and
the report endpoint per IP."

Covers app/rate_limit.py's get_client_ip() (which X-Forwarded-For entry
wins, and the fallback) and RateLimiter.hit() (the allow/block boundary,
per-IP and per-route isolation, window reset) directly, then the two
routes that actually call into it through a real TestClient, including
the Retry-After header a blocked caller needs to know when to come back.
"""

import os
import time
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from starlette.requests import Request

from app.db import make_session_factory
from app.main import app
from app.rate_limit import RateLimiter, get_client_ip

FAIRFAX = (38.8462, -77.3064)
ALDIE = (38.9757, -77.6122)


def _one_off_payload(rider_id: str, contact: str) -> dict:
    earliest = datetime.utcnow() + timedelta(hours=2)
    return {
        "rider_id": rider_id,
        "origin": {"lat": FAIRFAX[0], "lng": FAIRFAX[1]},
        "destination": {"lat": ALDIE[0], "lng": ALDIE[1]},
        "schedule": {
            "earliest_departure": earliest.isoformat(),
            "latest_departure": (earliest + timedelta(minutes=30)).isoformat(),
        },
        "seats_needed": 1,
        "contact": contact,
    }


def _request(headers: dict, client: tuple[str, int] | None = ("10.0.0.5", 12345)):
    scope = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": client,
    }
    return Request(scope)


def _fresh_limiter(prefix: str, limit: int, window_seconds: int = 60) -> RateLimiter:
    return RateLimiter(
        make_session_factory(os.environ["DATABASE_URL"]), prefix, limit, window_seconds
    )


# --- get_client_ip ----------------------------------------------------


def test_get_client_ip_uses_the_last_forwarded_for_entry():
    # Not the first: a client can put anything it likes ahead of the one
    # entry this service's own proxy (nginx/the ALB) actually appended --
    # see get_client_ip()'s own docstring for why trusting the first entry
    # would let a caller dodge the limit just by setting its own header.
    request = _request({"X-Forwarded-For": "attacker-controlled, 2.2.2.2"})
    assert get_client_ip(request) == "2.2.2.2"


def test_get_client_ip_falls_back_to_the_direct_connection_with_no_header():
    request = _request({})
    assert get_client_ip(request) == "10.0.0.5"


def test_get_client_ip_falls_back_when_forwarded_for_is_blank():
    request = _request({"X-Forwarded-For": "   "})
    assert get_client_ip(request) == "10.0.0.5"


def test_get_client_ip_handles_a_single_forwarded_for_entry():
    request = _request({"X-Forwarded-For": "3.3.3.3"})
    assert get_client_ip(request) == "3.3.3.3"


# --- RateLimiter.hit ----------------------------------------------------


def test_hit_allows_up_to_the_limit_then_blocks():
    limiter = _fresh_limiter("test_allow_then_block", limit=2)
    assert limiter.hit("1.2.3.4").allowed
    assert limiter.hit("1.2.3.4").allowed
    blocked = limiter.hit("1.2.3.4")
    assert not blocked.allowed
    assert blocked.retry_after_seconds > 0


def test_hit_tracks_each_ip_independently():
    limiter = _fresh_limiter("test_per_ip", limit=1)
    assert limiter.hit("1.1.1.1").allowed
    # A second, unrelated IP gets its own fresh budget -- not the first
    # caller's.
    assert limiter.hit("2.2.2.2").allowed
    assert not limiter.hit("1.1.1.1").allowed


def test_two_rate_limiters_do_not_share_a_budget_even_for_the_same_ip():
    # app/main.py's lifespan() constructs one RateLimiter per route
    # (create_request, report_request) rather than one shared instance --
    # this is what actually keeps them from sharing a budget.
    session_factory = make_session_factory(os.environ["DATABASE_URL"])
    bucket_a = RateLimiter(session_factory, "test_bucket_a", limit=1, window_seconds=60)
    bucket_b = RateLimiter(session_factory, "test_bucket_b", limit=1, window_seconds=60)

    assert bucket_a.hit("5.5.5.5").allowed
    assert not bucket_a.hit("5.5.5.5").allowed
    assert bucket_b.hit("5.5.5.5").allowed


def test_hit_resets_once_the_window_elapses():
    limiter = _fresh_limiter("test_window_reset", limit=1, window_seconds=1)
    assert limiter.hit("6.6.6.6").allowed
    assert not limiter.hit("6.6.6.6").allowed
    time.sleep(1.1)
    assert limiter.hit("6.6.6.6").allowed


# --- POST /requests, through the real route ------------------------------


def test_create_request_is_rate_limited_per_ip_after_the_configured_count():
    # Exercises app/settings.py's real default (20/60s), not a monkeypatched
    # tiny limit -- confirms the actual configured behavior, same as this
    # suite's own established habit of confirming a fix against a live
    # call rather than assuming the code reads right.
    with TestClient(app) as client:
        statuses = [
            client.post(
                "/requests", json=_one_off_payload(f"rider-ratelimit-{i}", "555-0700")
            ).status_code
            for i in range(20)
        ]
        blocked = client.post(
            "/requests", json=_one_off_payload("rider-ratelimit-20", "555-0700")
        )

    assert statuses == [201] * 20
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
    assert int(blocked.headers["Retry-After"]) > 0


def test_create_request_rate_limit_is_keyed_per_ip_not_globally():
    with TestClient(app) as client:
        for i in range(20):
            response = client.post(
                "/requests",
                json=_one_off_payload(f"rider-ratelimit-ip-a-{i}", "555-0701"),
            )
            assert response.status_code == 201
        exhausted = client.post(
            "/requests", json=_one_off_payload("rider-ratelimit-ip-a-20", "555-0701")
        )
        assert exhausted.status_code == 429

        # A different caller's own IP still has its own, untouched budget.
        other_ip = client.post(
            "/requests",
            json=_one_off_payload("rider-ratelimit-ip-b", "555-0702"),
            headers={"X-Forwarded-For": "198.51.100.42"},
        )
        assert other_ip.status_code == 201


# --- POST /requests/{id}/report, through the real route -------------------


def test_report_request_is_rate_limited_per_ip_after_the_configured_count():
    with TestClient(app) as client:
        created = client.post(
            "/requests", json=_one_off_payload("rider-report-ratelimit", "555-0703")
        ).json()

        statuses = [
            client.post(
                f"/requests/{created['id']}/report", json={"reason": f"reason {i}"}
            ).status_code
            for i in range(10)
        ]
        blocked = client.post(
            f"/requests/{created['id']}/report", json={"reason": "one too many"}
        )

    assert statuses == [201] * 10
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
