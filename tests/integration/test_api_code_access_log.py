"""GET /api/projects/{slug}/code-access-log — the JSON route behind the audit-log screen
(application/code_access_log_service.py). Also covers the real end-to-end wiring: a demand
pipeline run against a configured repository must produce exactly one CONTEXT_ENGINE entry.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from psycortex.application.demand_service import create_demand, ensure_project, run_pipeline_for_demand
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository
from psycortex.main import app
from tests.fakes import FakeGraphMemory

APPROVE_JSON = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""
IMPLEMENTER_JSON = """```json
{"analysis": "Implemented.", "components_researched": [], "decision_candidate": null}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = IMPLEMENTER_JSON if "Software Engineer" in request.system_prompt else APPROVE_JSON
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_code_access_log_endpoint_404s_for_unknown_project():
    response = TestClient(app).get("/api/projects/does-not-exist/code-access-log")
    assert response.status_code == 404


def test_code_access_log_endpoint_empty_for_a_fresh_project():
    ensure_project("code-access-log-empty-test")
    response = TestClient(app).get("/api/projects/code-access-log-empty-test/code-access-log")
    assert response.status_code == 200
    assert response.json() == []


def test_demand_pipeline_with_repository_configured_logs_exactly_one_context_engine_entry(tmp_path: Path, monkeypatch):
    fake_repo = tmp_path / "fake_repo"
    fake_repo.mkdir()
    (fake_repo / "requirements.txt").write_text("acme-widget-sdk-v9==1.0\n", encoding="utf-8")

    slug = f"code-access-log-wiring-{uuid.uuid4().hex[:8]}"
    project = ensure_project(slug)
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        projects.update_repository_path(project.id, str(fake_repo))
        projects.upsert_specialist(
            SpecialistDefinition(
                id=None, project_id=project.id, key="software-engineer", role="Software Engineer",
                system_prompt_body="Implements the smallest change.", trigger_keywords=["implement", "add", "endpoint"],
            )
        )

    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: FakeGraphMemory())

    demand = create_demand(slug, "Add input validation", "Add input validation to the endpoint.")
    run_pipeline_for_demand(demand.id)

    response = TestClient(app).get(f"/api/projects/{slug}/code-access-log")
    assert response.status_code == 200
    [entry] = response.json()
    assert entry["source"] == "context_engine"
    assert entry["repository_path"] == str(fake_repo)
    assert entry["demand_id"] == demand.id
