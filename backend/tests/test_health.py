"""TASKS.md #18 added /healthz as a DB-aware check. TASKS.md #93
(BUILD_PLAN.md Phase 7) splits that into a DB-free /healthz (liveness --
is the process up at all) and a DB-aware /readyz (readiness -- can this
instance actually reach Postgres right now), since a Postgres blip should
fail readiness (stop routing traffic here) without restarting an
otherwise-healthy process."""

from fastapi.testclient import TestClient

from app.main import app


def test_healthz_always_ok_even_when_database_unreachable():
    with TestClient(app) as client:

        def _broken_session_factory():
            raise RuntimeError("no connection")

        app.state.session_factory = _broken_session_factory
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_readyz_ok_when_database_reachable():
    with TestClient(app) as client:
        response = client.get("/readyz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_readyz_503_when_database_unreachable():
    with TestClient(app) as client:

        def _broken_session_factory():
            raise RuntimeError("no connection")

        app.state.session_factory = _broken_session_factory
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["status"] == "error"
