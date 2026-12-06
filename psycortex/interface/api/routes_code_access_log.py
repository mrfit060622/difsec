"""Log de auditoria das pesquisas em código-fonte — read-only. Same tenant-scoping shape as
routes_secret_scans.py/routes_audits.py: every resource lives under /projects/{slug}. Nothing
here writes — entries are only ever created by application/code_access_log_service.py's own
call sites (Context Engine, git-diff review, Auditor, Secret Scanner).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application.code_access_log_service import list_code_access_log
from psycortex.container import get_repository_provider

router = APIRouter(prefix="/projects/{slug}/code-access-log", tags=["code-access-log"])


@router.get("")
def list_log(slug: str) -> JSONResponse:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(slug)
        if project is None:
            raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return JSONResponse(content=jsonable_encoder(list_code_access_log(project.id)))
