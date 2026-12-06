"""JSON counterpart of web.routes_dashboard's evolution_* routes (Módulo 15, ADR-0016) — lists
detected Committee-pattern suggestions, triggers on-demand analysis, and records a human review
decision. Never applies a suggestion automatically; `review_suggestion` only ever records
accepted/dismissed on the row itself.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application.evolution_service import analyze_committee_patterns, list_suggestions, review_suggestion
from psycortex.container import get_repository_provider
from psycortex.interface.api.schemas import ReviewEvolutionSuggestionRequest

router = APIRouter(prefix="/projects/{slug}/evolution", tags=["evolution"])


def _get_project_or_404(repos, slug: str):
    project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return project


@router.get("")
def get_evolution_suggestions(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        _get_project_or_404(repos, slug)
    return JSONResponse(content=jsonable_encoder(list_suggestions(slug)))


@router.post("/analyze", status_code=201)
def analyze_now(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
    suggestions = analyze_committee_patterns(project.id)
    return JSONResponse(content=jsonable_encoder(suggestions), status_code=201)


@router.post("/{suggestion_id}/review")
def review(slug: str, suggestion_id: int, payload: ReviewEvolutionSuggestionRequest) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
    try:
        result = review_suggestion(suggestion_id, project.id, payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Sugestão de evolução não encontrada")
    return JSONResponse(content=jsonable_encoder(result))
