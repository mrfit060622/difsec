"""Módulo 09 (Auditor, ADR-0011): HTTP surface for proactive audit runs — every route lives
under /api/projects/{slug}/audits, so tenant scoping is structural (also covered by
tests/integration/test_route_tenant_scoping.py), not just handler-level. This file verifies the
actual behavior: create/list/detail, unknown project, and cross-tenant isolation."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.main import app
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository

FINDING_RESPONSE = """```json
{"findings": [{"severity": "high", "category": "quality", "location": "app/main.py",
  "description": "No input validation.", "recommendation": "Add a validator.", "confidence": 0.6}]}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        return CompletionResult(text=FINDING_RESPONSE, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _prepare_default_project(tmp_path: Path) -> None:
    project = ensure_project("default")
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        projects.update_repository_path(project.id, str(tmp_path))
        projects.upsert_specialist(
            SpecialistDefinition(
                id=None, project_id=project.id, key="security-engineer", role="Security Engineer",
                system_prompt_body="Paranoid by default.", is_committee_eligible=True,
            )
        )


def test_start_list_and_get_audit_run(tmp_path: Path, monkeypatch):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    _prepare_default_project(tmp_path)
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: FakeAIProvider())
    # "default" accumulates specialists seeded by other test modules across the shared test
    # session — pin the roster so this test's finding count doesn't depend on run order.
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    client = TestClient(app)

    created = client.post("/api/projects/default/audits")
    assert created.status_code == 201
    run_id = created.json()["audit_run_id"]
    assert created.json()["status"] == "pending"

    listed = client.get("/api/projects/default/audits")
    assert listed.status_code == 200
    assert any(r["id"] == run_id for r in listed.json())

    detail = client.get(f"/api/projects/default/audits/{run_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["run"]["status"] == "completed"
    assert len(body["findings"]) == 1
    assert body["findings"][0]["severity"] == "high"


def test_unknown_project_returns_404_on_every_route():
    client = TestClient(app)

    assert client.post("/api/projects/does-not-exist/audits").status_code == 404
    assert client.get("/api/projects/does-not-exist/audits").status_code == 404
    assert client.get("/api/projects/does-not-exist/audits/1").status_code == 404


def test_audit_run_is_not_visible_from_a_different_project(monkeypatch):
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: FakeAIProvider())
    other_slug = f"audit-tenant-b-{uuid.uuid4().hex[:8]}"
    ensure_project(other_slug)

    client = TestClient(app)

    created = client.post("/api/projects/default/audits")
    assert created.status_code == 201
    run_id = created.json()["audit_run_id"]

    cross_tenant = client.get(f"/api/projects/{other_slug}/audits/{run_id}")
    assert cross_tenant.status_code == 404
