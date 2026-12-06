from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application import review_outcome_service
from psycortex.application.code_review_service import submit_pasted_diff_review
from psycortex.application.correction_service import CORRECTABLE_STATUSES, submit_correction_demand
from psycortex.application.demand_service import (
    approve_and_resume_demand,
    create_demand,
    get_demand_trace,
    incomplete_round_approval_error,
    pause_demand,
    redo_analysis,
    reject_demand,
    reopen_demand,
    resend_decision_to_azure_devops,
    resume_demand,
    run_pipeline_for_demand,
    set_business_notes,
)
from psycortex.container import get_repository_provider
from psycortex.domain.enums import DemandStatus
from psycortex.interface.api.schemas import (
    ApproveDemandRequest,
    CreateCorrectionRequest,
    CreateDemandRequest,
    DemandCreatedResponse,
    PauseDemandRequest,
    RejectDemandRequest,
    UpdateBusinessNotesRequest,
)

router = APIRouter(prefix="/demands", tags=["demands"])

# ADR-0010: demand-by-id and trace are project-scoped resources — nested under /projects/{slug}
# so a caller must state which project it's asking about, and the route enforces the fetched
# demand actually belongs to it. A separate router (rather than folding these into `router`
# above) keeps the already-correctly-scoped POST/list routes untouched.
detail_router = APIRouter(prefix="/projects/{slug}/demands", tags=["demands"])


def _get_project_or_404(repos, slug: str):
    project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return project


@router.post("", response_model=DemandCreatedResponse)
def submit_demand(payload: CreateDemandRequest, background_tasks: BackgroundTasks) -> DemandCreatedResponse:
    # A pasted before/after diff only makes sense when the repository isn't being consulted —
    # if consult_repository is True, before_code/after_code are ignored (the toggle in the UI
    # only ever renders those fields when it's off, but the API stays defensive regardless).
    pasted_diff = not payload.consult_repository and payload.before_code and payload.after_code
    try:
        if pasted_diff:
            demand = submit_pasted_diff_review(
                payload.project_slug, payload.title, payload.description,
                payload.before_code, payload.after_code, payload.file_path or "",
                payload.submitted_by, payload.submitted_by_level,
            )
        else:
            demand = create_demand(
                payload.project_slug, payload.title, payload.description, payload.submitted_by,
                payload.consult_repository, payload.submitted_by_level,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(run_pipeline_for_demand, demand.id)
    return DemandCreatedResponse(demand_id=demand.id, status=str(demand.status))


@router.get("")
def list_demands(project_slug: str = "default") -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, project_slug)
        demands = repos.demands.list_for_project(project.id)
    return JSONResponse(content=jsonable_encoder(demands))


@detail_router.get("/{demand_id}")
def get_demand(slug: str, demand_id: int) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    # A demand that exists but belongs to a different project reads as 404, not 403 — this
    # endpoint must never confirm a cross-tenant id's existence to a caller scoped to `slug`.
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    return JSONResponse(content=jsonable_encoder(demand))


@detail_router.patch("/{demand_id}/business-notes")
def update_business_notes_route(slug: str, demand_id: int, payload: UpdateBusinessNotesRequest) -> JSONResponse:
    """See application/demand_service.py:set_business_notes — editable at any status, no approval
    workflow involved; it's context, not a decision."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")

    try:
        updated = set_business_notes(demand_id, payload.business_notes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=jsonable_encoder(updated))


@detail_router.get("/{demand_id}/trace")
def get_trace(slug: str, demand_id: int) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
    trace = get_demand_trace(demand_id, project.id)
    if trace is None:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    return JSONResponse(content=jsonable_encoder(trace))


@detail_router.post("/{demand_id}/approve")
def approve_demand(slug: str, demand_id: int, payload: ApproveDemandRequest, background_tasks: BackgroundTasks) -> JSONResponse:
    """Human override for a demand stuck in DemandStatus.NEEDS_HUMAN_REVIEW — see
    application/demand_service.py:approve_and_resume_demand. Validated synchronously (so a bad
    request — wrong status, unknown demand — fails fast with the right HTTP code); the actual
    resume (documentation -> knowledge_registration -> mentor, real LLM calls) runs as a
    background task exactly like demand submission does, so this request doesn't block on it."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
        incomplete_round_error = incomplete_round_approval_error(repos, demand_id) if demand is not None else None
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    if demand.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
        raise HTTPException(
            status_code=409,
            detail=f"Demanda não está aguardando revisão humana (status atual: {demand.status}).",
        )
    if incomplete_round_error:
        raise HTTPException(status_code=409, detail=incomplete_round_error)
    if not payload.approved_by.strip() or not payload.justification.strip():
        raise HTTPException(status_code=400, detail="approved_by e justification são obrigatórios.")

    background_tasks.add_task(approve_and_resume_demand, demand_id, payload.approved_by, payload.justification)
    return JSONResponse(content=jsonable_encoder({"demand_id": demand_id, "status": str(DemandStatus.RUNNING)}))


@detail_router.post("/{demand_id}/reject")
def reject_demand_route(slug: str, demand_id: int, payload: RejectDemandRequest) -> JSONResponse:
    """The "reprovar" counterpart to approve_demand above — see
    application/demand_service.py:reject_demand. Runs synchronously (no background task): unlike
    approval, rejection never calls an LLM, only renders the committee opinion document."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    if demand.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
        raise HTTPException(
            status_code=409,
            detail=f"Demanda não está aguardando revisão humana (status atual: {demand.status}).",
        )
    if not payload.rejected_by.strip() or not payload.justification.strip():
        raise HTTPException(status_code=400, detail="rejected_by e justification são obrigatórios.")

    try:
        reject_demand(demand_id, payload.rejected_by, payload.justification)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse(content=jsonable_encoder({"demand_id": demand_id, "status": str(DemandStatus.REJECTED)}))


@detail_router.post("/{demand_id}/pause")
def pause_demand_route(slug: str, demand_id: int, payload: PauseDemandRequest) -> JSONResponse:
    """See application/demand_service.py:pause_demand — pure bookkeeping, no background task."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    if demand.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
        raise HTTPException(
            status_code=409,
            detail=f"Demanda não está aguardando revisão humana (status atual: {demand.status}).",
        )
    if not payload.paused_by.strip():
        raise HTTPException(status_code=400, detail="paused_by é obrigatório.")

    try:
        pause_demand(demand_id, payload.paused_by)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse(content=jsonable_encoder({"demand_id": demand_id, "status": str(DemandStatus.PAUSED)}))


@detail_router.post("/{demand_id}/resume")
def resume_demand_route(slug: str, demand_id: int) -> JSONResponse:
    """See application/demand_service.py:resume_demand — pure bookkeeping, no background task."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    if demand.status != str(DemandStatus.PAUSED):
        raise HTTPException(status_code=409, detail=f"Demanda não está pausada (status atual: {demand.status}).")

    try:
        resume_demand(demand_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse(content=jsonable_encoder({"demand_id": demand_id, "status": str(DemandStatus.NEEDS_HUMAN_REVIEW)}))


@detail_router.post("/{demand_id}/reopen")
def reopen_demand_route(slug: str, demand_id: int) -> JSONResponse:
    """See application/demand_service.py:reopen_demand — pure bookkeeping, no background task,
    no new AI call: reuses the last committee analysis already on record."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    if demand.status not in (str(DemandStatus.COMPLETED), str(DemandStatus.REJECTED)):
        raise HTTPException(
            status_code=409,
            detail=f"Demanda não está concluída nem reprovada (status atual: {demand.status}).",
        )

    try:
        reopen_demand(demand_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse(content=jsonable_encoder({"demand_id": demand_id, "status": str(DemandStatus.NEEDS_HUMAN_REVIEW)}))


@detail_router.post("/{demand_id}/redo")
def redo_analysis_route(slug: str, demand_id: int, background_tasks: BackgroundTasks) -> JSONResponse:
    """See application/demand_service.py:redo_analysis — for a demand whose conclusion an
    infrastructure failure (provider outage, rate limit) made unreliable: wipes everything
    derived from the discarded run and reprocesses from scratch, same title/description/context.
    Validated synchronously (404/409 fail fast); the actual reprocessing runs as a background
    task, same pattern as original submission."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")

    try:
        redo_analysis(demand_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    background_tasks.add_task(run_pipeline_for_demand, demand_id)
    return JSONResponse(content=jsonable_encoder({"demand_id": demand_id, "status": str(DemandStatus.PENDING)}))


@detail_router.post("/{demand_id}/corrections", status_code=201)
def create_correction_route(slug: str, demand_id: int, payload: CreateCorrectionRequest, background_tasks: BackgroundTasks) -> JSONResponse:
    """See application/correction_service.py — creates a *new* demand linked to this one, with this
    demand's committee findings as context and the fix's diff as the code under review; this demand
    itself is left untouched. Runs the pipeline as a background task, same as demand submission."""
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    if demand.status not in CORRECTABLE_STATUSES:
        raise HTTPException(status_code=409, detail=f"Demanda ainda não tem análise final para corrigir (status atual: {demand.status}).")

    try:
        correction = submit_correction_demand(
            slug, demand_id, payload.head_ref, payload.base_ref, payload.before_code, payload.after_code,
            payload.file_path, payload.note, payload.submitted_by, payload.submitted_by_level,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(run_pipeline_for_demand, correction.id)
    return JSONResponse(
        content=jsonable_encoder({"demand_id": correction.id, "status": str(correction.status), "origin_demand_id": demand_id}),
        status_code=201,
    )


def _demand_of_project_or_404(slug: str, demand_id: int):
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    return demand


@detail_router.get("/{demand_id}/difsec")
def get_difsec_outcome(slug: str, demand_id: int) -> JSONResponse:
    """PLANO-DIFSEC E6: the rules' and the AI's findings for the human reviewer, the technical
    recommendation (never a decision), the human decision and the actions taken on Azure DevOps."""
    _demand_of_project_or_404(slug, demand_id)
    outcome = review_outcome_service.demand_outcome(demand_id)
    if outcome is None:
        raise HTTPException(status_code=404, detail="Demanda sem review registrado no DifSec")
    return JSONResponse(content=jsonable_encoder(outcome))


@detail_router.post("/{demand_id}/azure/reenviar")
def resend_decision_route(slug: str, demand_id: int) -> JSONResponse:
    """PLANO-DIFSEC E6: carries the human decision already recorded out on Azure DevOps again —
    only the steps not done yet (difsec.AcaoAzure), so repeating it is safe."""
    _demand_of_project_or_404(slug, demand_id)
    try:
        pendente = resend_decision_to_azure_devops(demand_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return JSONResponse(content=jsonable_encoder({"demand_id": demand_id, "pendente": pendente}))
