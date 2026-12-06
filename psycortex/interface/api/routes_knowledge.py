"""JSON counterparts of web.routes_dashboard:knowledge_graph/learning_history — project-scoped
views of the same Graphiti-backed memory graph and Mentor learning history the HTML dashboard
already renders per-project. Returns raw `GraphFact` rows (not a pre-rendered Mermaid string) so a
frontend can build its own interactive visualization instead of embedding a static diagram.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.container import get_graph_memory, get_repository_provider

logger = logging.getLogger(__name__)

knowledge_graph_router = APIRouter(prefix="/projects/{slug}/knowledge-graph", tags=["knowledge-graph"])
learning_router = APIRouter(prefix="/projects/{slug}/learning", tags=["learning"])


def _get_project_or_404(repos, slug: str):
    project = repos.projects.get_by_slug(slug)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return project


@knowledge_graph_router.get("")
def get_knowledge_graph(slug: str, limit: int = 200) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
    # Same "Neo4j unreachable must not break the read" contract as
    # application.demand_service.get_demand_trace's graph_facts try/except — this project-wide
    # view has no other data to fall back on, so it degrades to an empty list rather than a 500.
    try:
        facts = get_graph_memory().get_recent_facts(project.id, limit=limit)
    except Exception:  # noqa: BLE001
        logger.warning("project=%s could not read graph facts (Neo4j unreachable?), returning empty list", slug, exc_info=True)
        facts = []
    return JSONResponse(content=jsonable_encoder(facts))


@learning_router.get("")
def get_learning_history(slug: str, q: str | None = None) -> JSONResponse:
    with get_repository_provider() as repos:
        project = _get_project_or_404(repos, slug)
        entries = repos.mentor.list_learning_history(project.id, theme_like=q or None)
    return JSONResponse(content=jsonable_encoder(entries))
