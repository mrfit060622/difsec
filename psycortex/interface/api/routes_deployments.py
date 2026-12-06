"""Módulo de Implantação: the "Implantar" button's backend. A reprovada demand never deploys,
and a latest Committee verdict that is not an approval needs `override_by`/`override_reason`
(application.deployment_service.can_deploy) — checked server-side, not just in the UI, since
this is the one real trust boundary before a real environment actually changes.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from psycortex.application.deployment_service import (
    enabled_targets,
    execute_revert,
    get_deployment_profile,
    plan_deployment,
    run_deployment,
    start_deployment,
    start_revert,
    suggested_targets_for_demand,
    test_database_connection,
    test_database_connection_for_target,
)
from psycortex.container import get_repository_provider

router = APIRouter(prefix="/projects/{slug}", tags=["deployments"])


class TestConnectionRequest(BaseModel):
    # Exactly one of the two: a fresh connection string the human just typed (not yet saved), or
    # the name of an existing database target whose *already-stored* connection string should be
    # tested (used when the form field was left blank, meaning "keep the saved secret" — the
    # frontend never has that real value to send back).
    connection_string: str | None = None
    target_name: str | None = None


def _get_project_or_404(repos, slug: str):
    project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return project


@router.get("/deployment-targets")
def get_deployment_targets(slug: str, demand_id: int | None = Query(default=None)) -> JSONResponse:
    """The checklist of targets available for this project's profile — what the deploy dialog
    offers a human to choose from before any run is created. Only name+type+suggested: the
    dialog needs nothing else (no physical_path/connection_string), and this is a route a human
    can hit without editing rights on the project's settings.

    `demand_id` (ADR-0036, optional): when given, each target also carries `suggested` — whether
    that demand's own text plausibly touched it (see deployment_service.suggest_deployment_
    targets). Purely advisory, used only to pre-check the dialog's checklist; never affects what
    start_deployment allows."""
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)
    profile = get_deployment_profile(slug)
    suggested_names: set[str] = set()
    if demand_id is not None:
        try:
            suggested_names = set(suggested_targets_for_demand(slug, demand_id))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    targets = [{"name": t["name"], "type": t["type"], "suggested": t["name"] in suggested_names} for t in enabled_targets(profile)]
    return JSONResponse(content={"targets": targets})


@router.post("/deployment-targets/test-connection")
def test_deployment_target_connection(slug: str, body: TestConnectionRequest) -> JSONResponse:
    """A cheap, read-only `SELECT 1` against a database target's connection string — called from
    Settings before a human confirms saving it, so a typo, an unreachable server, or a self-
    targeting connection string (see deployment_service._points_at_psycortex_own_database) is
    caught immediately instead of surfacing for the first time during a real deploy."""
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)
    try:
        if body.connection_string:
            result = test_database_connection(body.connection_string)
        elif body.target_name:
            result = test_database_connection_for_target(slug, body.target_name)
        else:
            raise HTTPException(status_code=400, detail="Informe connection_string ou target_name.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={
        "success": result.success, "detail": result.detail, "error": result.error, "self_targeting": result.self_targeting,
    })


@router.get("/demands/{demand_id}/deployment-plan")
def get_deployment_plan(slug: str, demand_id: int, targets: list[str] | None = Query(default=None)) -> JSONResponse:
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)
    try:
        steps, gate = plan_deployment(slug, demand_id, targets)
    except ValueError as exc:
        return JSONResponse(content={"allowed": False, "reason": str(exc), "steps": [], "override_required": False, "verdict": None})
    return JSONResponse(content={
        "allowed": True, "reason": gate.reason, "steps": jsonable_encoder(steps),
        "override_required": gate.override_required, "verdict": gate.verdict,
    })


class DeploymentOverrideRequest(BaseModel):
    # Required only when the demand's latest Committee verdict is not an approval (see
    # deployment_service.DeploymentGate); recorded as the run's first step.
    override_by: str | None = None
    override_reason: str | None = None


@router.post("/demands/{demand_id}/deployments", status_code=201)
def start_deployment_route(
    slug: str,
    demand_id: int,
    background_tasks: BackgroundTasks,
    targets: list[str] | None = Query(default=None),
    body: DeploymentOverrideRequest | None = None,
) -> JSONResponse:
    """`targets` (ADR-0034): which profile-enabled targets (database/iis/windows_service) this
    run should touch — omitting it (or passing none) is refused with a 400 from
    start_deployment's own validation, never silently defaulted to "everything the profile has
    enabled", which is what let a SQL-only deploy run IIS steps in the 2026-09-22 incident."""
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)
    body = body or DeploymentOverrideRequest()
    try:
        run = start_deployment(slug, demand_id, targets, body.override_by, body.override_reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(run_deployment, run.id)
    return JSONResponse(content={"deployment_run_id": run.id, "status": str(run.status)}, status_code=201)


@router.get("/deployments")
def list_deployments(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        runs = repos.deployments.list_runs_for_project(project.id)
    return JSONResponse(content=jsonable_encoder(runs))


@router.get("/deployments/{run_id}")
def get_deployment(slug: str, run_id: int) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        run = repos.deployments.get_run(run_id)
    if run is None or run.project_id != project.id:
        raise HTTPException(status_code=404, detail="Implantação não encontrada.")
    return JSONResponse(content=jsonable_encoder(run))


@router.post("/deployments/{run_id}/revert", status_code=201)
def revert_deployment_route(slug: str, run_id: int, background_tasks: BackgroundTasks) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        run = repos.deployments.get_run(run_id)
    if run is None or run.project_id != project.id:
        raise HTTPException(status_code=404, detail="Implantação não encontrada.")

    try:
        revert_run = start_revert(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(execute_revert, revert_run.id)
    return JSONResponse(content={"deployment_run_id": revert_run.id, "status": str(revert_run.status)}, status_code=201)
