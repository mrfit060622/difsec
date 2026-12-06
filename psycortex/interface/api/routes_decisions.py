"""JSON counterpart of web.routes_dashboard:decision_trail (ADR-0009's plain-language decision
ledger). `role`/`q` are mutually exclusive query modes, same as the HTML page — search takes
precedence over role filtering.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.container import get_repository_provider

router = APIRouter(prefix="/projects/{slug}/decisions", tags=["decisions"])


@router.get("")
def list_decisions(slug: str, role: str | None = None, q: str | None = None) -> JSONResponse:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
        ledger = repos.decision_ledger
        records = ledger.search_decisions(project.id, q) if q else ledger.get_decision_trail(project.id, specialist_role=role or None)
    return JSONResponse(content=jsonable_encoder(records))
