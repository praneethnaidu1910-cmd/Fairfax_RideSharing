"""TASKS.md #93 (BUILD_PLAN.md Phase 7): every response gets a fixed set
of browser-hardening headers -- X-Content-Type-Options, X-Frame-Options,
Referrer-Policy, Cache-Control: no-store (this API returns SCOPE.md's
coarse-area/fuzzed-time and, post-match, exact-contact data -- nothing a
cache should hold onto), and HSTS for when a real browser reaches this
over TLS."""

from fastapi.testclient import TestClient

from app.main import SECURITY_HEADERS, app


def test_security_headers_present_on_a_plain_get():
    with TestClient(app) as client:
        response = client.get("/healthz")
    for header, value in SECURITY_HEADERS.items():
        assert response.headers.get(header) == value


def test_security_headers_present_on_a_404():
    with TestClient(app) as client:
        response = client.get("/no-such-route")
    assert response.status_code == 404
    for header, value in SECURITY_HEADERS.items():
        assert response.headers.get(header) == value


def test_security_headers_present_on_a_422_validation_error():
    with TestClient(app) as client:
        # POST /requests with an empty body fails FastAPI's own request
        # validation, which main.py handles with a custom exception
        # handler (_validation_exception_handler) rather than Starlette's
        # default -- confirming that path still gets the same headers.
        response = client.post("/requests", json={})
    assert response.status_code == 422
    for header, value in SECURITY_HEADERS.items():
        assert response.headers.get(header) == value
