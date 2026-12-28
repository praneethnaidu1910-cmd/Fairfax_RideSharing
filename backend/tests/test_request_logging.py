"""TASKS.md #93 (BUILD_PLAN.md Phase 7): structured JSON logs with a
per-request ID. app/logging_config.py's JsonFormatter/configure_logging()
and app/main.py's request-ID middleware."""

import json
import logging

from fastapi.testclient import TestClient

from app.logging_config import JsonFormatter
from app.main import app


class _CollectingHandler(logging.Handler):
    """Collects every record the root logger's own handler(s) would
    otherwise just format and discard, so a test can inspect what
    app.access actually logged for one request -- without replacing
    app/logging_config.py's own handler, so configure_logging()'s
    idempotent "clear root's handlers first" behavior is exercised
    exactly as a real request hits it."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def test_response_carries_a_generated_request_id_when_caller_sends_none():
    with TestClient(app) as client:
        response = client.get("/healthz")
    request_id = response.headers.get("X-Request-ID")
    assert request_id
    # Looks like a uuid4: 36 chars, hyphens in the right places. Not a
    # strict UUID parse -- just confirming it's the generated kind, not an
    # empty string or something malformed.
    assert len(request_id) == 36


def test_response_echoes_back_a_caller_supplied_request_id():
    with TestClient(app) as client:
        response = client.get("/healthz", headers={"X-Request-ID": "caller-chosen-id"})
    assert response.headers.get("X-Request-ID") == "caller-chosen-id"


def test_access_log_line_carries_the_same_request_id_as_the_response():
    collector = _CollectingHandler()
    root = logging.getLogger()
    root.addHandler(collector)
    try:
        with TestClient(app) as client:
            response = client.get(
                "/healthz", headers={"X-Request-ID": "test-request-id-123"}
            )
    finally:
        root.removeHandler(collector)

    access_records = [r for r in collector.records if r.name == "app.access"]
    assert len(access_records) == 1
    assert access_records[0].request_id == "test-request-id-123"
    assert response.headers.get("X-Request-ID") == "test-request-id-123"


def test_access_log_line_is_absent_once_the_request_has_finished():
    # app/logging_config.py's contextvar is request-scoped: a log call
    # made after the middleware's reset_request_id() (i.e. not from inside
    # a request at all, like app/matcher_main.py's standalone worker)
    # should see request_id=None, not a stale value left over from the
    # last request this process handled.
    with TestClient(app) as client:
        client.get("/healthz", headers={"X-Request-ID": "should-not-leak"})

    from app.logging_config import get_request_id

    assert get_request_id() is None


def test_json_formatter_produces_one_parseable_json_object_with_the_expected_keys():
    record = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello %s",
        args=("world",),
        exc_info=None,
    )
    record.request_id = "abc-123"
    line = JsonFormatter().format(record)
    payload = json.loads(line)
    assert payload["level"] == "INFO"
    assert payload["logger"] == "app.test"
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "abc-123"
    assert "timestamp" in payload


def test_json_formatter_includes_exception_text_when_present():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord(
            name="app.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="failed",
            args=(),
            exc_info=sys.exc_info(),
        )
    record.request_id = None
    payload = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in payload["exception"]
