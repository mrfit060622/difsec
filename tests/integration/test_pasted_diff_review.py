"""POST /api/demands with consult_repository=false + before_code/after_code: the "sem
repositório configurado" counterpart to test_code_review_api.py's real git-diff flow — no git
checkout involved, before/after text is turned into a diff locally and still gets the same
guaranteed code-reviewer/security-engineer/chief-architect Committee roster via the
manual_diff_review change_type (application/code_review_service.py:submit_pasted_diff_review).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository
from psycortex.main import app

VERDICT = """```json
{"status": "aprovado_com_recomendacoes", "findings": "OK", "risks": "Nenhum risco crítico.", "recommendations": "Nenhuma.", "justification": "Diff pequeno e seguro."}
```"""
IMPLEMENTER_RESPONSE = """```json
{"analysis": "Revisão realizada.", "components_researched": [], "decision_candidate": null}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = VERDICT if "Technical Committee" in request.system_prompt else IMPLEMENTER_RESPONSE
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


def test_pasted_diff_review_creates_demand_and_convenes_full_committee_roster(monkeypatch):
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    payload = {
        "project_slug": slug,
        "title": "Revisão manual do endpoint de login",
        "description": "Ajuste rápido pedido pelo time, sem acesso ao repositório configurado.",
        "consult_repository": False,
        "before_code": "def add(a, b):\n    return a + b\n",
        "after_code": "def add(a, b):\n    # fix rounding\n    return a + b\n",
        "file_path": "app/math.py",
    }
    response = client.post("/api/demands", json=payload)
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]

    trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    description = trace["demand"]["description"].lower()
    assert "revisão de código via diff colado manualmente" in description
    assert "fix rounding" in description
    # aprovado_com_recomendacoes still carries a recommendation, so it stops for a human decision
    # instead of auto-completing (ADR-0026) — this test's own point (the roster) is unaffected.
    assert trace["demand"]["status"] == "needs_human_review"

    [decision] = trace["committee_decisions"]
    roster_keys = {v["specialist_key"] for v in decision["individual_verdicts"]}
    assert {"code-reviewer", "security-engineer", "chief-architect"} <= roster_keys


def test_pasted_diff_review_redacts_a_content_level_secret(monkeypatch):
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    payload = {
        "project_slug": slug,
        "title": "Revisão manual",
        "description": "Sem repositório configurado.",
        "consult_repository": False,
        "before_code": "DEBUG = True\n",
        "after_code": "DEBUG = True\nAWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n",
        "file_path": "config/settings.py",
    }
    response = client.post("/api/demands", json=payload)
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]

    trace = client.get(f"/api/projects/{slug}/demands/{demand_id}/trace").json()
    description = trace["demand"]["description"]
    assert "AKIAABCDEFGHIJKLMNOP" not in description
    assert "segredo" in description.lower() or "redigido" in description.lower()


def test_pasted_diff_review_falls_back_to_a_slugified_title_when_file_path_is_blank(monkeypatch):
    """Regression test: an omitted file_path must not block the demand — a name is derived from
    the demand's own title (code_review_service._slugify_title) so the artifact can still be
    materialized and deployed later, per the user's explicit request to make this field optional."""
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    payload = {
        "project_slug": slug,
        "title": "Corrige Procedure de Cálculo!",
        "description": "Sem repositório configurado.",
        "consult_repository": False,
        "before_code": "a = 1\n",
        "after_code": "a = 2\n",
    }
    response = client.post("/api/demands", json=payload)
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]

    from psycortex.infrastructure.db.base import session_scope
    from psycortex.infrastructure.db.repositories import SqlDemandFileArtifactRepository

    with session_scope() as session:
        artifacts = SqlDemandFileArtifactRepository(session).list_for_demand(demand_id)

    assert len(artifacts) == 1
    assert artifacts[0].file_path == "corrige-procedure-de-cálculo.sql"


def test_pasted_diff_review_stores_the_full_after_code_as_a_demand_artifact(monkeypatch):
    """Regression test (ADR-0038): the complete "depois" text — not just the diff hunk embedded
    in the demand's description — must survive as a real, demand-linked artifact."""
    slug = "default"
    _seed_reviewer_roster(slug)
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())

    client = TestClient(app)
    payload = {
        "project_slug": slug,
        "title": "Revisão manual do endpoint de login",
        "description": "Ajuste rápido pedido pelo time.",
        "consult_repository": False,
        "before_code": "def add(a, b):\n    return a + b\n",
        "after_code": "def add(a, b):\n    # fix rounding\n    return a + b\n",
        "file_path": "app/math.py",
    }
    response = client.post("/api/demands", json=payload)
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]

    from psycortex.infrastructure.db.base import session_scope
    from psycortex.infrastructure.db.repositories import SqlDemandFileArtifactRepository

    with session_scope() as session:
        artifacts = SqlDemandFileArtifactRepository(session).list_for_demand(demand_id)

    assert len(artifacts) == 1
    assert artifacts[0].file_path == "app/math.py"
    assert artifacts[0].source == "pasted_diff"
    assert artifacts[0].content == "def add(a, b):\n    # fix rounding\n    return a + b\n"


def test_normal_demand_with_consult_repository_true_ignores_before_after_fields():
    """Defensive: before_code/after_code sent alongside consult_repository=True (shouldn't
    happen from the UI, which only renders those fields when the toggle is off) must not trigger
    the pasted-diff path — it's still a plain demand."""
    slug = "default"
    client = TestClient(app)
    payload = {
        "project_slug": slug,
        "title": "Demanda normal",
        "description": "Descrição normal.",
        "consult_repository": True,
        "before_code": "a",
        "after_code": "b",
    }
    response = client.post("/api/demands", json=payload)
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]

    demand = client.get(f"/api/projects/{slug}/demands/{demand_id}").json()
    assert demand["title"] == "Demanda normal"
    assert demand["description"] == "Descrição normal."
