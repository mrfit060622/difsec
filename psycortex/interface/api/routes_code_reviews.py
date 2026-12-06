"""Git-diff code review — the first concrete "code review" workflow (2026-09-12). Manual trigger
only: POST here with a base/head ref pair, backed by application/code_review_service.py. Same
create-then-background-run shape as routes_demands.py's submit_demand — the HTTP request that
starts the review doesn't block on however many Committee LLM calls the pipeline makes; poll the
resulting demand via the existing GET .../demands/{id}/trace for progress and the final verdict.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import JSONResponse

from psycortex.application.code_review_service import (
    extract_work_item_id_from_branch_name, search_branches, search_review_candidates, submit_git_diff_review,
)
from psycortex.application.demand_service import run_pipeline_for_demand
from psycortex.container import get_repository_provider
from psycortex.interface.api.schemas import SubmitGitDiffReviewRequest

router = APIRouter(prefix="/projects/{slug}/code-reviews", tags=["code-reviews"])


@router.post("", status_code=201)
def start_git_diff_review(slug: str, payload: SubmitGitDiffReviewRequest, background_tasks: BackgroundTasks) -> JSONResponse:
    with get_repository_provider() as repos:
        if repos.projects.get_by_slug(slug) is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")

    try:
        demand = submit_git_diff_review(slug, payload.base_ref, payload.head_ref)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    work_item_ids = payload.work_item_ids
    inferred_from_branch_name = False
    if not work_item_ids:
        # Real incident (demanda #25, 2026-10-07): left blank, this demand never gets its
        # committee opinion attached anywhere — there was no PR/webhook behind it, so nothing
        # else ever sets Demand.external_reference. This project's branch naming convention
        # already encodes the work item number (see code_review_service.py's own docstring on
        # extract_work_item_id_from_branch_name) — only a convenience default, never used when
        # the human already typed something explicitly.
        inferred = extract_work_item_id_from_branch_name(payload.head_ref)
        if inferred is not None:
            work_item_ids = [inferred]
            inferred_from_branch_name = True

    if work_item_ids:
        # Lets a human get the same "always needs human review + evidence posted to the work
        # item on approval" behavior as the Azure DevOps PR webhook (application/
        # azure_devops_webhook_service.py) without that webhook being configured at all —
        # pipeline_orchestrator.run_demand_pipeline's gate and demand_service.py's evidence hook
        # both key off Demand.external_reference being set, regardless of how it got there. No
        # repository_id/pull_request_id here on purpose: there's no real PR behind this review,
        # so application/azure_devops_integration_service.py's PR-comment/completion steps are
        # skipped automatically — only the work-item attachment happens.
        with get_repository_provider() as repos:
            repos.demands.set_external_reference(
                demand.id,
                {"system": "azure_devops", "work_item_ids": work_item_ids, "inferred_from_branch_name": inferred_from_branch_name},
            )

    background_tasks.add_task(run_pipeline_for_demand, demand.id)
    return JSONResponse(content={"demand_id": demand.id, "status": str(demand.status)}, status_code=201)


@router.get("/branches")
def search_git_branches(slug: str, q: str = "") -> JSONResponse:
    """Backs the "buscar branch pelo número do requerimento" field in the frontend's git-diff
    review screen — a real repository's branches are too numerous/inconsistently named to expect
    a human to type exactly (see application/code_review_service.py:search_branches). An empty
    `q` never even touches git: returns an empty list outright rather than listing every branch."""
    if not q.strip():
        return JSONResponse(content=[])
    try:
        branches = search_branches(slug, q)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=branches)


@router.get("/candidates")
def search_git_review_candidates(slug: str, q: str = "") -> JSONResponse:
    """The search the frontend's git-diff review screen actually uses: /branches above plus each
    result's Azure DevOps pull request, also searchable by pull request id (see
    application/code_review_service.py:search_review_candidates). /branches stays as the plain
    list of names."""
    if not q.strip():
        return JSONResponse(content=[])
    try:
        candidates = search_review_candidates(slug, q)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content=candidates)
