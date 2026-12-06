"""Server-rendered dashboard (Jinja2, same FastAPI app, no SPA build). Functionality over
design, per the MVP's explicit priority — two pages: demand list (with a submit form) and
demand detail (the full pipeline trace: stages, specialists, committee, docs, knowledge, learning).
"""

from __future__ import annotations

import logging
from pathlib import Path

import jinja2
from fastapi import APIRouter, BackgroundTasks, Form, HTTPException
from fastapi.requests import Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from psycortex.application.audit_service import compute_audit_cost_summary, get_audit_run_detail, list_audit_runs, run_audit, start_audit_run
from psycortex.application.demand_service import create_demand, get_demand_trace, list_demands, run_pipeline_for_demand
from psycortex.application.evolution_service import analyze_committee_patterns, list_suggestions, review_suggestion
from psycortex.application.mentor_review_service import get_review_for_demand as get_mentor_review_for_demand
from psycortex.application.metrics_service import compute_project_metrics
from psycortex.container import get_graph_memory, get_repository_provider
from psycortex.infrastructure.docgen.engine import render_graph_mermaid

router = APIRouter(tags=["dashboard"])
_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
# Template files use the `.html.j2` suffix, which Jinja2's select_autoescape() does not
# recognize (it only matches .html/.htm/.xml) — that left autoescape silently off for every
# page, including LLM-generated and user-submitted text. Force autoescape on explicitly.
_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=True,
)
templates = Jinja2Templates(env=_env)
logger = logging.getLogger(__name__)


@router.get("/legacy")
def index(request: Request, project_slug: str = "default"):
    demands = list_demands(project_slug)
    return templates.TemplateResponse(
        request, "demand_list.html.j2", {"demands": demands, "project_slug": project_slug}
    )


@router.post("/demands")
def submit_demand_form(
    background_tasks: BackgroundTasks,
    project_slug: str = Form(...),
    title: str = Form(...),
    description: str = Form(...),
):
    try:
        demand = create_demand(project_slug, title, description)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(run_pipeline_for_demand, demand.id)
    return RedirectResponse(url=f"/projects/{project_slug}/demands/{demand.id}", status_code=303)


@router.get("/projects/{slug}/demands/{demand_id}")
def demand_detail(request: Request, slug: str, demand_id: int):
    """ADR-0010: nested under /projects/{slug} — the old /demands/{demand_id} path resolved by
    raw id with no ownership check, letting any caller read any project's full trace (prompts,
    LLM output, committee verdicts) by guessing/enumerating ids. See
    docs/decisions/0010-multi-tenant-isolation-audit-and-partner-poc-deployment.md."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")

    trace = get_demand_trace(demand_id, project.id)
    if trace is None:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")

    run = trace["pipeline_run"]
    execution_time = "n/a"
    if run and run.started_at and run.finished_at:
        execution_time = f"{(run.finished_at - run.started_at).total_seconds():.1f}s"

    context = {
        **trace,
        "project_slug": slug,
        "execution_time": execution_time,
        "graph_mermaid": render_graph_mermaid(trace["graph_facts"]),
        # Modo Mentor: only looked up when this project opted in — zero extra query otherwise,
        # same "read the flag off the already-loaded project row" guard as the generation hook in
        # application/demand_service.py.
        "mentor_review": get_mentor_review_for_demand(demand_id, project.id) if project.mentor_review_mode_enabled else None,
    }
    return templates.TemplateResponse(request, "demand_detail.html.j2", context)


@router.get("/projects/{slug}/decisions")
def decision_trail(request: Request, slug: str, role: str | None = None, q: str | None = None):
    """ADR-0009 (Auditor): project-centric, plain-language decision trail — a different surface
    from the demand-centric dashboard/`/trace` API, meant for a non-dev external auditor. No raw
    prompts or JSON ever reach this page; DecisionRecordView is denormalized to plain text
    upstream in SqlDecisionLedgerQueryRepository. Filtering by `role` and searching by `q` are
    mutually exclusive query modes (search takes precedence) rather than composable — keeps the
    query surface obvious for a non-technical reader.
    """
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
        ledger = repos.decision_ledger
        records = ledger.search_decisions(project.id, q) if q else ledger.get_decision_trail(project.id, specialist_role=role or None)
    return templates.TemplateResponse(
        request, "decisions.html.j2", {"project_slug": slug, "records": records, "role": role or "", "q": q or ""}
    )


@router.get("/projects/{slug}/audits")
def audit_runs(request: Request, slug: str):
    """Módulo 09 (Auditor, ADR-0011): lists this project's proactive audit runs plus a form to
    start a new one — same get_repository_provider()-resolve-project-404-if-missing shape as
    decision_trail."""
    with get_repository_provider() as repos:
        if repos.projects.get_by_slug(slug) is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return templates.TemplateResponse(request, "audit_runs.html.j2", {"project_slug": slug, "runs": list_audit_runs(slug)})


@router.post("/projects/{slug}/audits")
def start_audit_form(background_tasks: BackgroundTasks, slug: str):
    try:
        run = start_audit_run(slug)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    background_tasks.add_task(run_audit, run.id)
    return RedirectResponse(url=f"/projects/{slug}/audits/{run.id}", status_code=303)


@router.get("/projects/{slug}/audits/{run_id}")
def audit_run_detail(request: Request, slug: str, run_id: int):
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")

    detail = get_audit_run_detail(run_id, project.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Execução de auditoria não encontrada")

    cost_summary = compute_audit_cost_summary(run_id)
    return templates.TemplateResponse(
        request,
        "audit_run_detail.html.j2",
        {"project_slug": slug, "run": detail["run"], "findings": detail["findings"], "cost_summary": cost_summary},
    )


@router.get("/projects/{slug}/metrics")
def project_metrics(request: Request, slug: str):
    """Módulo 13 (Dashboard Avançado, ADR-0013): project-scoped, not the roadmap's originally
    unscoped `/metrics` — every project-data page lives under /projects/{slug}/... since ADR-0010."""
    metrics = compute_project_metrics(slug)
    if metrics is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return templates.TemplateResponse(request, "metrics.html.j2", {"project_slug": slug, "metrics": metrics})


@router.get("/projects/{slug}/knowledge-graph")
def knowledge_graph(request: Request, slug: str):
    """Módulo 13: the same Graphiti-backed Mermaid rendering demand_detail.html.j2 already shows
    per-demand, surfaced here at project scope instead."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")

    # Same "Neo4j unreachable must not break the read" contract as
    # application.demand_service.get_demand_trace's graph_facts try/except (this project-wide
    # page never got that fix originally — it has no other data to fall back on either).
    try:
        facts = get_graph_memory().get_recent_facts(project.id, limit=200)
    except Exception:  # noqa: BLE001
        logger.warning("project=%s could not read graph facts (Neo4j unreachable?), rendering without them", slug, exc_info=True)
        facts = []
    return templates.TemplateResponse(
        request, "knowledge_graph.html.j2", {"project_slug": slug, "graph_mermaid": render_graph_mermaid(facts)}
    )


@router.get("/projects/{slug}/learning")
def learning_history(request: Request, slug: str, q: str | None = None):
    """Módulo 13: project-wide learning history — demand_detail.html.j2 already shows this
    filtered to one demand; this page is the unfiltered, project-scoped view with a theme search."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
        entries = repos.mentor.list_learning_history(project.id, theme_like=q or None)
    return templates.TemplateResponse(request, "learning.html.j2", {"project_slug": slug, "entries": entries, "q": q or ""})


@router.get("/projects/{slug}/evolution")
def evolution_suggestions(request: Request, slug: str):
    """Módulo 15 (Inteligência Evolutiva): lists patterns detected in Committee decision
    history — read-only recommendations, plus an on-demand "Analyze now" trigger for the same
    detection that already runs automatically after every Committee round."""
    with get_repository_provider() as repos:
        if repos.projects.get_by_slug(slug) is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return templates.TemplateResponse(
        request, "evolution.html.j2", {"project_slug": slug, "suggestions": list_suggestions(slug)}
    )


@router.post("/projects/{slug}/evolution/analyze")
def analyze_evolution_now(slug: str):
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    analyze_committee_patterns(project.id)
    return RedirectResponse(url=f"/projects/{slug}/evolution", status_code=303)


@router.post("/projects/{slug}/evolution/{suggestion_id}/review")
def review_evolution_suggestion(slug: str, suggestion_id: int, status: str = Form(...)):
    """ADR-0010 convention: `review_suggestion` requires the resolved project's id, not just the
    raw suggestion_id, so a suggestion belonging to a different project reads as not-found."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    try:
        result = review_suggestion(suggestion_id, project.id, status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Sugestão de evolução não encontrada")
    return RedirectResponse(url=f"/projects/{slug}/evolution", status_code=303)


@router.get("/projects/{slug}/documents/{document_id}/download")
def download_document(slug: str, document_id: int, format: str):
    """ADR-0010: nested under /projects/{slug}, same reasoning as demand_detail above —
    DocumentArtifact.project_id is checked against the resolved project, not just the raw id."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
        document = repos.documents.get_document(document_id)
    if document is None or document.project_id != project.id or format not in document.rendered_formats:
        raise HTTPException(status_code=404, detail="Documento/formato não encontrado")
    return FileResponse(document.rendered_formats[format])
