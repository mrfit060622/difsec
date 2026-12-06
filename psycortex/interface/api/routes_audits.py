from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application.audit_service import compute_audit_cost_summary, get_audit_run_detail, list_audit_runs, run_audit, start_audit_run
from psycortex.container import get_repository_provider
from psycortex.interface.api.schemas import AuditRunCreatedResponse

# Módulo 09 (Auditor, ADR-0011): every audit resource is project-scoped by construction (no
# top-level unscoped route exists here, unlike routes_demands.py) — the whole router lives under
# /projects/{slug}, which satisfies tests/integration/test_route_tenant_scoping.py without a
# separate detail_router.
router = APIRouter(prefix="/projects/{slug}/audits", tags=["audits"])


def _get_project_or_404(repos, slug: str):
    project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return project


@router.post("", response_model=AuditRunCreatedResponse, status_code=201)
def start_audit(slug: str, background_tasks: BackgroundTasks) -> AuditRunCreatedResponse:
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)

    try:
        run = start_audit_run(slug)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    background_tasks.add_task(run_audit, run.id)
    return AuditRunCreatedResponse(audit_run_id=run.id, status=str(run.status))


@router.get("")
def list_audits(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)
    return JSONResponse(content=jsonable_encoder(list_audit_runs(slug)))


@router.get("/{run_id}")
def get_audit(slug: str, run_id: int) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
    detail = get_audit_run_detail(run_id, project.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Execução de auditoria não encontrada")
    # Parity with web.routes_dashboard:audit_run_detail, which already includes this — a JSON
    # consumer needs the same "actual vs. would-be-without-batch" cost answer the HTML page shows.
    body = {**detail, "cost_summary": compute_audit_cost_summary(run_id)}
    return JSONResponse(content=jsonable_encoder(body))
