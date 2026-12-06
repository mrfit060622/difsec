"""GET /api/system-warnings — Plano de Saneamento M6 (2026-10-10). Global, not project-scoped."""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.application.system_warning_service import record_system_warning
from psycortex.main import app


def test_list_system_warnings_returns_recorded_entries():
    record_system_warning("test.api_route_check", "a non-fatal failure happened")

    response = TestClient(app).get("/api/system-warnings")

    assert response.status_code == 200
    body = response.json()
    assert any(w["source"] == "test.api_route_check" and w["message"] == "a non-fatal failure happened" for w in body)


def test_list_system_warnings_honors_the_limit_param():
    for i in range(3):
        record_system_warning("test.limit_check", f"warning {i}")

    response = TestClient(app).get("/api/system-warnings", params={"limit": 1})

    assert response.status_code == 200
    assert len(response.json()) <= 1
