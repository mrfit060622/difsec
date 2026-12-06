"""POST .../demands/{id}/pause, /resume, /reject, /reopen — the pausar/aprovar/reprovar/reabrir
lifecycle (ADR-0026) exercised end to end through the real HTTP API, same TestClient + FakeAIProvider
pattern as test_pasted_diff_review.py.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.application.demand_service import create_demand, ensure_project
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository
from psycortex.main import app

REJECT_VERDICT = """```json
{"status": "necessita_ajustes", "findings": "Falta tratar o caso de corpo vazio.", "risks": "Caso de borda sem cobertura.",
 "recommendations": "Adicionar um teste para corpo de requisicao vazio.", "justification": "Checklist exige cobertura de caso de borda."}
```"""
IMPLEMENTER_RESPONSE = """```json
{"analysis": "Revisao realizada.", "components_researched": [], "decision_candidate": null}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = REJECT_VERDICT if "Technical Committee" in request.system_prompt else IMPLEMENTER_RESPONSE
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def _seed_reviewer_roster(slug: str) -> None:
    project = ensure_project(slug)
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        for key, role in [
            ("code-reviewer", "Code Reviewer"),
            ("security-engineer", "Security Engineer"),
            ("chief-architect", "Chief Architect"),
        ]:
            projects.upsert_specialist(
                SpecialistDefinition(
                    id=None, project_id=project.id, key=key, role=role,
                    system_prompt_body="x", is_committee_eligible=True, always_include_in_committee_for=[],
                )
            )


def _submit_demand_needing_review(client: TestClient, slug: str) -> int:
    payload = {
        "project_slug": slug,
        "title": "Revisao manual do endpoint de login",
        "description": "Ajuste rapido pedido pelo time, sem acesso ao repositorio configurado.",
        "consult_repository": False,
        "before_code": "def add(a, b):\n    return a + b\n",
        "after_code": "def add(a, b):\n    # fix rounding\n    return a + b\n",
        "file_path": "app/math.py",
    }
    response = client.post("/api/demands", json=payload)
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]
    trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    assert trace["demand"]["status"] == "needs_human_review"
    return demand_id


def test_pause_then_resume_then_approve_reuses_the_same_analysis(monkeypatch):
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    demand_id = _submit_demand_needing_review(client, slug)

    paused = client.post(f"/api/projects/{slug}/demands/{demand_id}/pause", json={"paused_by": "Ana"})
    assert paused.status_code == 200
    assert client.get(f"/api/projects/{slug}/demands/{demand_id}").json()["status"] == "paused"

    resumed = client.post(f"/api/projects/{slug}/demands/{demand_id}/resume")
    assert resumed.status_code == 200
    assert client.get(f"/api/projects/{slug}/demands/{demand_id}").json()["status"] == "needs_human_review"

    approved = client.post(
        f"/api/projects/{slug}/demands/{demand_id}/approve",
        json={"approved_by": "Ana", "justification": "Fix ja aplicado manualmente."},
    )
    assert approved.status_code == 200
    assert client.get(f"/api/projects/{slug}/demands/{demand_id}").json()["status"] == "completed"

    trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    [decision] = trace["committee_decisions"]
    assert decision["paused_by"] == "Ana"
    assert decision["approved_by"] == "Ana"


def test_reject_closes_the_demand_with_only_the_committee_opinion_document(monkeypatch):
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    demand_id = _submit_demand_needing_review(client, slug)

    rejected = client.post(
        f"/api/projects/{slug}/demands/{demand_id}/reject",
        json={"rejected_by": "Bruno", "justification": "Nao atende ao criterio de aceite."},
    )
    assert rejected.status_code == 200

    trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    assert trace["demand"]["status"] == "rejected"
    assert {d["doc_type"] for d in trace["documents"]} == {"committee_opinion"}
    [decision] = trace["committee_decisions"]
    assert decision["rejected_by"] == "Bruno"


def test_reopen_a_rejected_demand_returns_it_to_needs_human_review(monkeypatch):
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    demand_id = _submit_demand_needing_review(client, slug)
    client.post(
        f"/api/projects/{slug}/demands/{demand_id}/reject",
        json={"rejected_by": "Bruno", "justification": "Nao atende ao criterio de aceite."},
    )

    reopened = client.post(f"/api/projects/{slug}/demands/{demand_id}/reopen")
    assert reopened.status_code == 200
    assert client.get(f"/api/projects/{slug}/demands/{demand_id}").json()["status"] == "needs_human_review"


def test_business_notes_can_be_set_and_cleared_regardless_of_status():
    """ADR-0031: editable at any time, no approval workflow — a pending demand (no analysis yet)
    must accept a note just as readily as one already closed."""
    slug = "default"
    client = TestClient(app)
    demand = create_demand(slug, "Faixas de Renda", "d")

    set_response = client.patch(
        f"/api/projects/{slug}/demands/{demand.id}/business-notes",
        json={"business_notes": "Por regra de negocio, o apontamento cobre pessoa principal e relacionado."},
    )
    assert set_response.status_code == 200
    assert set_response.json()["business_notes"] == "Por regra de negocio, o apontamento cobre pessoa principal e relacionado."

    fetched = client.get(f"/api/projects/{slug}/demands/{demand.id}").json()
    assert fetched["business_notes"] == "Por regra de negocio, o apontamento cobre pessoa principal e relacionado."

    clear_response = client.patch(f"/api/projects/{slug}/demands/{demand.id}/business-notes", json={"business_notes": "   "})
    assert clear_response.status_code == 200
    assert clear_response.json()["business_notes"] is None


def test_business_notes_404_for_unknown_demand():
    slug = "default"
    ensure_project(slug)
    client = TestClient(app)

    response = client.patch(f"/api/projects/{slug}/demands/999999/business-notes", json={"business_notes": "x"})
    assert response.status_code == 404


class RecommendationVerdictAIProvider:
    """A stand-in for a bridge that's stopped 500ing — used to prove a redo genuinely
    reprocesses (produces a different, fresh outcome), not just replays the stale one.
    aprovado_com_recomendacoes (not aprovado): still stops at needs_human_review (ADR-0026), so
    this test — like every other one in this suite exercising the real HTTP API/container-wired
    graph_memory — never drives a demand into knowledge_registration, which needs a real reachable
    Neo4j this test environment doesn't guarantee (see tests/conftest.py's own real-Graphiti test,
    explicitly skipped unless NEO4J_URI is reachable)."""

    RECOMMENDATION_VERDICT = """```json
{"status": "aprovado_com_recomendacoes", "findings": "Ok agora.", "risks": "", "recommendations": "Nenhuma pendencia bloqueante.", "justification": "Corrigido."}
```"""

    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = self.RECOMMENDATION_VERDICT if "Technical Committee" in request.system_prompt else IMPLEMENTER_RESPONSE
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_redo_analysis_discards_the_old_run_and_reprocesses_from_scratch(monkeypatch):
    """ADR-0032: a demand whose committee round only produced failed-call fallbacks (simulated
    here with REJECT_VERDICT's necessita_ajustes, standing in for a provider outage) gets a
    completely fresh run after redo — old stages/executions/decisions gone, a new verdict that
    could only have come from actually calling the AI again."""
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    client = TestClient(app)
    demand_id = _submit_demand_needing_review(client, slug)

    original_trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    assert original_trace["committee_decisions"][-1]["consolidated_verdict"] == "necessita_ajustes"

    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: RecommendationVerdictAIProvider())
    redo_response = client.post(f"/api/projects/{slug}/demands/{demand_id}/redo")
    assert redo_response.status_code == 200

    new_trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    assert new_trace["demand"]["status"] == "needs_human_review"
    # Exactly one round of decisions/executions — proves the old ones were actually deleted, not
    # just appended alongside (comparing row ids isn't reliable here: SQLite, used in tests,
    # reuses a table's lowest free rowid once it's fully emptied by delete_run).
    assert len(new_trace["committee_decisions"]) == 1
    assert new_trace["committee_decisions"][-1]["consolidated_verdict"] == "aprovado_com_recomendacoes"
    # The demand's own content (what redo must NOT touch) survives untouched.
    assert new_trace["demand"]["title"] == original_trace["demand"]["title"]
    assert new_trace["demand"]["description"] == original_trace["demand"]["description"]


def test_redo_analysis_404_for_unknown_demand():
    slug = "default"
    ensure_project(slug)
    client = TestClient(app)

    response = client.post(f"/api/projects/{slug}/demands/999999/redo")
    assert response.status_code == 404


def test_redo_analysis_409_for_a_demand_still_pending():
    slug = "default"
    ensure_project(slug)
    client = TestClient(app)
    demand = create_demand(slug, "Ainda nao processada", "d")

    response = client.post(f"/api/projects/{slug}/demands/{demand.id}/redo")
    assert response.status_code == 409


def test_review_actions_404_for_unknown_demand():
    slug = "default"
    ensure_project(slug)
    client = TestClient(app)

    assert client.post(f"/api/projects/{slug}/demands/999999/pause", json={"paused_by": "x"}).status_code == 404
    assert client.post(f"/api/projects/{slug}/demands/999999/reject", json={"rejected_by": "x", "justification": "y"}).status_code == 404
    assert client.post(f"/api/projects/{slug}/demands/999999/resume").status_code == 404
    assert client.post(f"/api/projects/{slug}/demands/999999/reopen").status_code == 404


def test_pause_409s_for_a_demand_not_awaiting_review():
    slug = "default"
    ensure_project(slug)
    client = TestClient(app)
    # Created directly (not via POST /api/demands), so no background pipeline run is scheduled and
    # no real AI provider call happens — the demand simply stays "pending", which is all this test
    # needs: pause requires "needs_human_review".
    demand = create_demand(slug, "Demanda normal", "x")

    assert client.post(f"/api/projects/{slug}/demands/{demand.id}/pause", json={"paused_by": "x"}).status_code == 409
