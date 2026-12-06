"""Modo Mentor: the post-delivery explanation + quiz page, and the project-wide "needs
observation" panel. A new, self-contained router (registered once in main.py) rather than adding
routes to routes_dashboard.py — see application/mentor_review_service.py for the generation/
grading logic this only ever calls into, never duplicates.

Every route here 404s for a demand/project that doesn't have a generated review yet — this is
expected and silent whenever Modo Mentor is off, generation hasn't run yet, or it was skipped
(timeout/malformed response/low confidence), never an error condition to report to the user.
"""

from __future__ import annotations

from pathlib import Path

import jinja2
from fastapi import APIRouter, HTTPException
from fastapi.requests import Request
from fastapi.templating import Jinja2Templates

from psycortex.application import mentor_review_service
from psycortex.container import get_repository_provider

router = APIRouter(tags=["mentor-review"])
_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(_TEMPLATES_DIR)), autoescape=True)
templates = Jinja2Templates(env=_env)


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
def mentor_review_page(request: Request, slug: str, demand_id: int):
    project, demand = _resolve_project_and_demand(slug, demand_id)
    review = mentor_review_service.get_review_for_demand(demand_id, project.id)
    if review is None:
        raise HTTPException(status_code=404, detail="Nenhuma revisão do Modo Mentor disponível para esta demanda.")
    return templates.TemplateResponse(
        request, "mentor_review.html.j2", {"project_slug": slug, "demand": demand, "review": review}
    )


@router.post("/projects/{slug}/demands/{demand_id}/mentor-review")
async def submit_mentor_review(request: Request, slug: str, demand_id: int):
    project, demand = _resolve_project_and_demand(slug, demand_id)
    review = mentor_review_service.get_review_for_demand(demand_id, project.id)
    if review is None:
        raise HTTPException(status_code=404, detail="Nenhuma revisão do Modo Mentor disponível para esta demanda.")

    form = await request.form()
    answers = []
    for index in range(len(review.quiz)):
        raw = form.get(f"q{index}")
        answers.append(int(raw) if raw is not None and raw.isdigit() else -1)

    mentor_review_service.submit_quiz_answers(demand_id, project.id, answers)
    return templates.TemplateResponse(
        request,
        "mentor_review.html.j2",
        {"project_slug": slug, "demand": demand, "review": mentor_review_service.get_review_for_demand(demand_id, project.id)},
    )


@router.get("/projects/{slug}/mentor-reviews")
def mentor_reviews_pending(request: Request, slug: str):
    """Módulo "Modo Mentor" monitoring panel: every review across the project that has at least
    one wrong answer — the "ponto de observação" marker, never a block on any demand's status."""
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
        demands_by_id = {d.id: d for d in repos.demands.list_for_project(project.id)}
    reviews = mentor_review_service.list_needing_observation(project.id)
    rows = [(review, demands_by_id.get(review.demand_id)) for review in reviews]
    return templates.TemplateResponse(request, "mentor_reviews_pending.html.j2", {"project_slug": slug, "rows": rows})
