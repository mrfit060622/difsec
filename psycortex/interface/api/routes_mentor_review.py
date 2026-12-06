"""JSON counterpart of web.routes_mentor_review (Modo Mentor) — same
application.mentor_review_service calls, no HTML/form handling. Every route 404s when no review
exists yet for the given demand (mode off, generation still pending, or skipped) — expected and
silent, never an error condition, same contract as the HTML pages.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application import mentor_review_service
from psycortex.container import get_repository_provider
from psycortex.interface.api.schemas import SubmitMentorQuizRequest

router = APIRouter(tags=["mentor-review"])


def _resolve_project_and_demand(slug: str, demand_id: int):
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
        demand = repos.demands.get(demand_id)
    if demand is None or demand.project_id != project.id:
        raise HTTPException(status_code=404, detail="Demanda não encontrada")
    return project, demand


@router.get("/projects/{slug}/demands/{demand_id}/mentor-review")
def get_mentor_review(slug: str, demand_id: int) -> JSONResponse:
    project, _demand = _resolve_project_and_demand(slug, demand_id)
    review = mentor_review_service.get_review_for_demand(demand_id, project.id)
    if review is None:
        raise HTTPException(status_code=404, detail="Nenhuma revisão do Modo Mentor disponível para esta demanda.")
    return JSONResponse(content=jsonable_encoder(review))


@router.post("/projects/{slug}/demands/{demand_id}/mentor-review")
def submit_mentor_review(slug: str, demand_id: int, payload: SubmitMentorQuizRequest) -> JSONResponse:
    project, _demand = _resolve_project_and_demand(slug, demand_id)
    review = mentor_review_service.get_review_for_demand(demand_id, project.id)
    if review is None:
        raise HTTPException(status_code=404, detail="Nenhuma revisão do Modo Mentor disponível para esta demanda.")
    updated = mentor_review_service.submit_quiz_answers(
        demand_id, project.id, payload.answers, payload.answered_by, payload.answered_by_level
    )
    return JSONResponse(content=jsonable_encoder(updated))


@router.get("/projects/{slug}/mentor-reviews")
def get_mentor_reviews_pending(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    reviews = mentor_review_service.list_needing_observation(project.id)
    return JSONResponse(content=jsonable_encoder(reviews))


@router.get("/projects/{slug}/skills")
def get_skill_summary(slug: str) -> JSONResponse:
    """Per-analyst tally of Modo Mentor quizzes answered (application.mentor_review_service.
    list_skill_summary) — the data behind the Skills screen."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    summary = mentor_review_service.list_skill_summary(project.id)
    return JSONResponse(content=jsonable_encoder(summary))
