from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application.secret_scan_service import get_secret_scan_run_detail, list_secret_scan_runs, run_secret_scan, start_secret_scan
from psycortex.container import get_repository_provider
from psycortex.interface.api.schemas import SecretScanRunCreatedResponse

# Módulo Scanner de Segredos: same tenant-scoping shape as routes_audits.py — every resource
# lives under /projects/{slug}, no top-level unscoped route.
router = APIRouter(prefix="/projects/{slug}/secret-scans", tags=["secret-scans"])


def _get_project_or_404(repos, slug: str):
    project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return project


@router.post("", response_model=SecretScanRunCreatedResponse, status_code=201)
def start_scan(slug: str, background_tasks: BackgroundTasks) -> SecretScanRunCreatedResponse:
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)

    try:
        run = start_secret_scan(slug)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    background_tasks.add_task(run_secret_scan, run.id)
    return SecretScanRunCreatedResponse(scan_run_id=run.id, status=str(run.status))


@router.get("")
def list_scans(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)
    return JSONResponse(content=jsonable_encoder(list_secret_scan_runs(slug)))


@router.get("/{run_id}")
def get_scan(slug: str, run_id: int) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
    detail = get_secret_scan_run_detail(run_id, project.id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Execução de scan de segredos não encontrada")
    return JSONResponse(content=jsonable_encoder(detail))
