"""ADR-0015: shared-credential HTTP Basic Auth, implemented as an ASGI middleware
(BasicAuthMiddleware, wired once in main.py:create_app via app.add_middleware) — wraps every
request before routing happens, so it covers the dashboard, /api/*, and FastAPI's own
auto-generated /docs/openapi.json uniformly, not just routes that go through Depends(). Disabled
by default (empty AUTH_PASSWORD); every other test in this suite already proves that case works
by never sending credentials and never getting a 401."""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.config import Settings
from psycortex.main import app

client = TestClient(app)


def test_auth_disabled_by_default_allows_dashboard_and_api_without_credentials():
    ensure_project("default")  # don't depend on another test module having created it first

    assert client.get("/legacy").status_code == 200
    assert client.get("/api/demands").status_code == 200


def test_auth_enabled_rejects_requests_without_credentials(monkeypatch):
    monkeypatch.setattr("psycortex.interface.auth.get_settings", lambda: Settings(auth_username="admin", auth_password="s3cret"))

    response = client.get("/legacy")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Basic"


def test_auth_enabled_accepts_correct_credentials(monkeypatch):
    ensure_project("default")
    monkeypatch.setattr("psycortex.interface.auth.get_settings", lambda: Settings(auth_username="admin", auth_password="s3cret"))

    dashboard = client.get("/legacy", auth=("admin", "s3cret"))
    api = client.get("/api/demands", auth=("admin", "s3cret"))

    assert dashboard.status_code == 200
    assert api.status_code == 200


def test_auth_enabled_rejects_wrong_credentials(monkeypatch):
    monkeypatch.setattr("psycortex.interface.auth.get_settings", lambda: Settings(auth_username="admin", auth_password="s3cret"))

    assert client.get("/legacy", auth=("admin", "wrong-password")).status_code == 401
    assert client.get("/legacy", auth=("someone-else", "s3cret")).status_code == 401


def test_auth_enabled_also_gates_the_auto_generated_docs(monkeypatch):
    """The middleware wraps every request before routing — proves /docs (a plain Starlette route
    FastAPI registers internally, not through Depends()) is covered too, not just the routes we
    wrote. A FastAPI(dependencies=[Depends(...)]) approach would NOT catch this (verified while
    building this feature — see ADR-0015)."""
    monkeypatch.setattr("psycortex.interface.auth.get_settings", lambda: Settings(auth_username="admin", auth_password="s3cret"))

    assert client.get("/docs").status_code == 401
    assert client.get("/docs", auth=("admin", "s3cret")).status_code == 200
