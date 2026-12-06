"""Phase 6 acceptance check: both dashboard pages render 200 against real pipeline data, reading
the same trace the API exposes — not a separate code path."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.domain.entities import CommitteeDecision, Demand, IndividualVerdict, PipelineRun, Project, SpecialistDefinition
from psycortex.domain.enums import CommitteeVerdict
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlEvolutionRepository, SqlPipelineRepository, SqlProjectRepository
from tests.fakes import FakeGraphMemory

IMPLEMENTER_RESPONSE = """```json
{"analysis": "Added input validation.", "components_researched": [], "decision_candidate": null}
```"""

VERDICT = """```json
{"status": "aprovado", "findings": "OK", "risks": "", "recommendations": "", "justification": "Meets checklist."}
```"""


class FakeAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        text = IMPLEMENTER_RESPONSE if "Software Engineer" in request.system_prompt else VERDICT
        return CompletionResult(text=text, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_dashboard_list_and_detail_pages_render(monkeypatch):
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    # A single shared instance: run_pipeline_for_demand() writes through it, get_demand_trace()
    # (called separately, when the detail page renders) must read back the same one.
    graph_memory = FakeGraphMemory()
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: graph_memory)

    from psycortex.main import app

    client = TestClient(app)

    response = client.post(
        "/api/demands",
        json={"project_slug": "default", "title": "Add input validation for dashboard test", "description": "Add input validation to the registration endpoint."},
    )
    assert response.status_code == 200
    demand_id = response.json()["demand_id"]

    list_page = client.get("/legacy")
    assert list_page.status_code == 200
    assert "Add input validation for dashboard test" in list_page.text

    detail_page = client.get(f"/projects/default/demands/{demand_id}")
    assert detail_page.status_code == 200
    assert "Add input validation for dashboard test" in detail_page.text
    assert "committee_opinion" in detail_page.text
    assert detail_page.text.count("flowchart TD") == 1  # single unified Graphiti-backed graph
    assert "Knowledge Graph" in detail_page.text


def test_demand_title_with_html_is_escaped_not_injected(monkeypatch):
    """Regression test: templates are named `*.html.j2`, which Jinja2's select_autoescape()
    does not recognize (it only matches .html/.htm/.xml) — that silently left autoescape off
    for the whole dashboard until routes_dashboard.py started building its Environment with
    autoescape=True explicitly. A demand title is public, unauthenticated, user-submitted text,
    so this is a stored-XSS check, not just a formatting nicety."""
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: FakeGraphMemory())

    from psycortex.application.demand_service import create_demand, ensure_project
    from psycortex.main import app

    ensure_project("default")
    client = TestClient(app)
    payload = "<script>alert(1)</script>"
    demand = create_demand("default", payload, "description")

    list_page = client.get("/legacy")
    assert payload not in list_page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in list_page.text

    detail_page = client.get(f"/projects/default/demands/{demand.id}")
    assert payload not in detail_page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in detail_page.text


def test_decision_trail_page_renders_and_escapes_demand_title(monkeypatch):
    """ADR-0009 (Auditor): the /projects/{slug}/decisions page is denormalized, plain-language
    read data, but demand_title still ultimately traces back to public, unauthenticated,
    user-submitted text — same XSS surface as the demand list/detail pages, same fix
    (Environment(autoescape=True) in routes_dashboard.py) must cover this template too."""
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: FakeGraphMemory())

    from psycortex.main import app

    client = TestClient(app)
    payload = "<script>alert(1)</script>"
    response = client.post("/api/demands", json={"project_slug": "default", "title": payload, "description": "Add input validation."})
    assert response.status_code == 200

    page = client.get("/projects/default/decisions")
    assert page.status_code == 200
    assert payload not in page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text

    filtered = client.get("/projects/default/decisions", params={"role": "software"})
    assert filtered.status_code == 200

    searched = client.get("/projects/default/decisions", params={"q": "validation"})
    assert searched.status_code == 200

    missing_project = client.get("/projects/does-not-exist/decisions")
    assert missing_project.status_code == 404


AUDIT_FINDING_RESPONSE = """```json
{"findings": [{"severity": "medium", "category": "consistency", "location": "app/main.py",
  "description": "Inconsistent naming.", "recommendation": "Rename for consistency.", "confidence": 0.5}]}
```"""


class FakeAuditAIProvider:
    def complete(self, request: CompletionRequest) -> CompletionResult:
        return CompletionResult(text=AUDIT_FINDING_RESPONSE, model="fake-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={})


def test_metrics_knowledge_graph_and_learning_pages_render(monkeypatch):
    """Módulo 13 (Dashboard Avançado, ADR-0013): the three new project-scoped pages render 200,
    each reusing an already-exercised data path (metrics_service, render_graph_mermaid,
    MentorRepository.list_learning_history) rather than a new one."""
    monkeypatch.setattr("psycortex.application.demand_service.get_ai_provider", lambda: FakeAIProvider())
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: FakeGraphMemory())
    # routes_dashboard.py's knowledge-graph page imports get_graph_memory from container
    # directly (its own binding, not demand_service's) — must be patched separately or it
    # constructs a real GraphitiMemoryAdapter and fails on missing Neo4j/OpenAI credentials.
    monkeypatch.setattr("psycortex.interface.web.routes_dashboard.get_graph_memory", lambda: FakeGraphMemory())
    ensure_project("default")  # don't depend on another test module having created it first

    from psycortex.main import app

    client = TestClient(app)

    response = client.post(
        "/api/demands",
        json={"project_slug": "default", "title": "Add input validation for metrics test", "description": "Add input validation to the profile endpoint."},
    )
    assert response.status_code == 200

    metrics_page = client.get("/projects/default/metrics")
    assert metrics_page.status_code == 200
    assert "Demands by status" in metrics_page.text

    graph_page = client.get("/projects/default/knowledge-graph")
    assert graph_page.status_code == 200
    assert "flowchart TD" in graph_page.text

    learning_page = client.get("/projects/default/learning")
    assert learning_page.status_code == 200
    assert "Learning History" in learning_page.text

    assert client.get("/projects/does-not-exist/metrics").status_code == 404
    assert client.get("/projects/does-not-exist/knowledge-graph").status_code == 404
    assert client.get("/projects/does-not-exist/learning").status_code == 404


def test_audit_runs_and_audit_run_detail_pages_render(tmp_path: Path, monkeypatch):
    """Módulo 09 (Auditor, ADR-0011): /projects/{slug}/audits (list + start form) and
    /projects/{slug}/audits/{run_id} (findings) render 200 against a real audit run."""
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("print('hi')\n", encoding="utf-8")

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
    monkeypatch.setattr("psycortex.application.audit_service.get_ai_provider", lambda: FakeAuditAIProvider())
    monkeypatch.setattr("psycortex.application.audit_service.load_audit_roster", lambda *a, **k: ["security-engineer"])

    from psycortex.main import app

    client = TestClient(app)

    started = client.post("/projects/default/audits", follow_redirects=False)
    assert started.status_code == 303
    run_url = started.headers["location"]

    detail_page = client.get(run_url)
    assert detail_page.status_code == 200
    assert "Inconsistent naming." in detail_page.text
    assert "medium" in detail_page.text

    list_page = client.get("/projects/default/audits")
    assert list_page.status_code == 200
    assert "completed" in list_page.text


def test_evolution_suggestions_page_renders_analyzes_and_reviews():
    """Módulo 15 (Inteligência Evolutiva): seeds 5 clean-approval Committee rounds directly (no
    LLM call needed — pattern detection is pure SQL aggregation), then exercises the dashboard
    page, the on-demand "Analyze now" action, and the accept/dismiss review action end-to-end.
    Uses a dedicated project slug, not "default" — same isolation lesson as ADR-0014 (a test
    that seeds project-scoped data other tests don't expect should never reuse the shared
    "default" project)."""
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug="evolution-dashboard-test", name="Evolution Dashboard Test"))
        demands = SqlDemandRepository(session)
        pipelines = SqlPipelineRepository(session)
        for _ in range(5):
            demand = demands.create(Demand(id=None, project_id=project.id, title="t", description="d"))
            run = pipelines.create_run(PipelineRun(id=None, demand_id=demand.id))
            pipelines.create_committee_decision(
                CommitteeDecision(
                    id=None,
                    pipeline_run_id=run.id,
                    round_number=1,
                    change_types=["code_change"],
                    participating_specialist_ids=[],
                    individual_verdicts=[
                        IndividualVerdict(
                            specialist_id=1, specialist_key="security-engineer", status=CommitteeVerdict.APROVADO,
                            findings="ok", risks="", recommendations="", justification="",
                        )
                    ],
                    consolidated_verdict=CommitteeVerdict.APROVADO,
                    summary="test",
                )
            )

    from psycortex.main import app

    client = TestClient(app)

    empty_page = client.get("/projects/evolution-dashboard-test/evolution")
    assert empty_page.status_code == 200
    assert "No evolution suggestions yet" in empty_page.text

    analyzed = client.post("/projects/evolution-dashboard-test/evolution/analyze", follow_redirects=False)
    assert analyzed.status_code == 303

    filled_page = client.get("/projects/evolution-dashboard-test/evolution")
    assert filled_page.status_code == 200
    assert "security-engineer" in filled_page.text
    assert "proposed" in filled_page.text

    with session_scope() as session:
        [suggestion] = SqlEvolutionRepository(session).list_for_project(project.id)

    reviewed = client.post(
        f"/projects/evolution-dashboard-test/evolution/{suggestion.id}/review", data={"status": "accepted"}, follow_redirects=False
    )
    assert reviewed.status_code == 303

    reviewed_page = client.get("/projects/evolution-dashboard-test/evolution")
    assert "accepted" in reviewed_page.text

    assert client.get("/projects/does-not-exist/evolution").status_code == 404


class _RaisingGraphMemory:
    def get_recent_facts(self, project_id: int, limit: int = 200):
        raise RuntimeError("Neo4j unreachable")


def test_knowledge_graph_page_survives_graph_memory_failure(monkeypatch):
    """Same 'never block on a non-essential dependency' contract as
    test_demand_service.py::test_get_demand_trace_survives_graph_memory_failure — this
    project-wide page had never gotten that fix (it calls get_graph_memory() directly, unlike
    the per-demand trace read), so it 500'd whenever Neo4j was unreachable instead of rendering
    with an empty graph."""
    monkeypatch.setattr("psycortex.interface.web.routes_dashboard.get_graph_memory", lambda: _RaisingGraphMemory())
    ensure_project("kg-page-failure-test")

    from psycortex.main import app

    client = TestClient(app)
    response = client.get("/projects/kg-page-failure-test/knowledge-graph")

    assert response.status_code == 200
