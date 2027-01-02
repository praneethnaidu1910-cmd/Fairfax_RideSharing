"""TASKS.md #16: a rider can report a problem with a specific request, the
report is stored durably (not just logged to stdout), and never surfaced
in any public response.
"""

from datetime import datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.db import make_session_factory
from app.main import app
from app.models import AbuseReportORM
from app.reports import ReportStore
from app.schemas import AbuseReport

FAIRFAX = (38.8462, -77.3064)
ALDIE = (38.9757, -77.6122)


def _one_off_payload(rider_id, contact):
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


def _row_count(session_factory: sessionmaker, reported_request_id) -> int:
    with session_factory() as session:
        return (
            session.query(AbuseReportORM)
            .filter(AbuseReportORM.reported_request_id == reported_request_id)
            .count()
        )


def test_report_store_add_persists_across_a_simulated_restart():
    report = AbuseReport(
        reported_request_id=uuid4(), reason="posted a home address in the open thread"
    )

    ReportStore(make_session_factory()).add(report)

    # A brand-new session factory -- nothing shares a Python object with
    # the store above, so this only passes if Postgres actually persisted
    # the row (mirrors tests/test_store_persistence.py's own pattern).
    assert _row_count(make_session_factory(), report.reported_request_id) == 1


def test_post_report_on_an_existing_request_is_stored_durably():
    payload = _one_off_payload("rider-report-target", contact="555-0601")

    with TestClient(app) as client:
        created = client.post("/requests", json=payload).json()
        response = client.post(
            f"/requests/{created['id']}/report",
            json={"reason": "showed up with three strangers, not one"},
        )

    assert response.status_code == 201
    assert response.json() == {"status": "received"}
    assert _row_count(make_session_factory(), created["id"]) == 1


def test_post_report_includes_reporter_request_id_when_given():
    payload_a = _one_off_payload("rider-report-reporter-a", contact="555-0602")

    with TestClient(app) as client:
        created = client.post("/requests", json=payload_a).json()
        reporter_id = str(uuid4())
        client.post(
            f"/requests/{created['id']}/report",
            json={"reason": "no-show", "reporter_request_id": reporter_id},
        )

    with make_session_factory()() as session:
        row = (
            session.query(AbuseReportORM)
            .filter(AbuseReportORM.reported_request_id == created["id"])
            .one()
        )
        assert str(row.reporter_request_id) == reporter_id


def test_post_report_on_unknown_request_returns_404_and_stores_nothing():
    unknown_id = uuid4()

    with TestClient(app) as client:
        response = client.post(
            f"/requests/{unknown_id}/report", json={"reason": "spam"}
        )

    assert response.status_code == 404
    assert _row_count(make_session_factory(), unknown_id) == 0


def test_post_report_with_empty_reason_is_rejected():
    payload = _one_off_payload("rider-report-empty-reason", contact="555-0603")

    with TestClient(app) as client:
        created = client.post("/requests", json=payload).json()
        response = client.post(f"/requests/{created['id']}/report", json={"reason": ""})

    assert response.status_code == 422
    assert _row_count(make_session_factory(), created["id"]) == 0


def test_post_report_with_whitespace_only_reason_is_rejected():
    # Same gap as app/schemas.py's RideRequestCreate fields -- a
    # whitespace-only reason has length >= 1, so a plain min_length=1
    # constraint doesn't catch it, even though it's exactly as useless as
    # the empty string the test above already rejects.
    payload = _one_off_payload("rider-report-blank-reason", contact="555-0605")

    with TestClient(app) as client:
        created = client.post("/requests", json=payload).json()
        response = client.post(
            f"/requests/{created['id']}/report", json={"reason": "   "}
        )

    assert response.status_code == 422
    assert _row_count(make_session_factory(), created["id"]) == 0


def test_post_report_with_a_reason_made_only_of_invisible_characters_is_rejected():
    # Same gap as app/schemas.py's RideRequestCreate fields (rider_id/
    # contact) -- a reason made up of only zero-width/invisible Unicode
    # characters isn't whitespace as far as str.strip() is concerned, so
    # it sailed past the whitespace-only fix just above even though it's
    # exactly as useless as "   " once anyone actually reads this report.
    payload = _one_off_payload("rider-report-invisible-reason", contact="555-0607")

    with TestClient(app) as client:
        created = client.post("/requests", json=payload).json()
        response = client.post(f"/requests/{created['id']}/report", json={"reason": "​﻿"})

    assert response.status_code == 422
    assert _row_count(make_session_factory(), created["id"]) == 0


def test_post_report_with_a_reason_made_only_of_control_characters_is_rejected():
    # Same gap as app/schemas.py's RideRequestCreate fields -- the
    # invisible-characters fix just above only ever covered Unicode
    # category Cf (zero-width space, BOM, ...), not category Cc (the
    # C0/C1 control characters), which renders exactly as invisibly in a
    # real browser but isn't whitespace or Cf. Confirmed this was real
    # before this fix: this exact reason validated cleanly and was durably
    # stored by a real 201.
    payload = _one_off_payload("rider-report-control-reason", contact="555-0609")

    with TestClient(app) as client:
        created = client.post("/requests", json=payload).json()
        response = client.post(
            f"/requests/{created['id']}/report", json={"reason": "\x01\x02\x03"}
        )

    assert response.status_code == 422
    assert _row_count(make_session_factory(), created["id"]) == 0


def test_post_report_with_a_reason_past_the_length_ceiling_is_rejected():
    # Same gap as app/schemas.py's RideRequestCreate fields (rider_id/
    # contact) -- Field(min_length=1) put a floor on `reason` but never a
    # ceiling, and this table's own `reason` column (app/models.py) is a
    # plain SQLAlchemy String (no length) that would have stored whatever
    # came in without complaint. Confirmed real before this fix: this
    # exact 50,000-character reason validated cleanly and was durably
    # stored by a real 201.
    payload = _one_off_payload("rider-report-long-reason", contact="555-0608")

    with TestClient(app) as client:
        created = client.post("/requests", json=payload).json()
        response = client.post(
            f"/requests/{created['id']}/report", json={"reason": "x" * 50_000}
        )

    assert response.status_code == 422
    assert _row_count(make_session_factory(), created["id"]) == 0


def test_post_report_with_a_nul_character_in_reason_is_rejected():
    # Same gap as app/schemas.py's RideRequestCreate fields (rider_id/
    # contact): a NUL byte is neither empty nor whitespace, so it passed
    # both existing checks cleanly, then 500'd inside ReportStore.add()'s
    # session.commit() -- libpq refuses to send a string containing one to
    # Postgres. Confirmed real before the fix: this exact payload crashed
    # with `ValueError: A string literal cannot contain NUL (0x00)
    # characters`, not a 422 from intake.
    payload = _one_off_payload("rider-report-nul-reason", contact="555-0606")

    with TestClient(app, raise_server_exceptions=False) as client:
        created = client.post("/requests", json=payload).json()
        response = client.post(
            f"/requests/{created['id']}/report", json={"reason": "spam\x00"}
        )

    assert response.status_code == 422
    assert _row_count(make_session_factory(), created["id"]) == 0


def test_report_never_appears_in_any_public_response():
    payload = _one_off_payload("rider-report-privacy", contact="555-0604")
    secret_reason = "very-specific-harassment-detail-xyz"

    with TestClient(app) as client:
        created = client.post("/requests", json=payload).json()
        client.post(f"/requests/{created['id']}/report", json={"reason": secret_reason})

        detail = client.get(f"/requests/{created['id']}")
        listing = client.get("/requests")

    assert secret_reason not in detail.text
    assert secret_reason not in listing.text
    assert "report" not in detail.json()
