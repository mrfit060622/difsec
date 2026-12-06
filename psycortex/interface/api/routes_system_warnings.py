"""Plano de Saneamento M6 (2026-10-10) — read-only, global (not project-scoped, like
routes_settings.py: several warning sources aren't tied to any one project). Nothing here
writes — entries are only ever created by application/system_warning_service.py's own call sites.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application.system_warning_service import list_recent_system_warnings

router = APIRouter(prefix="/system-warnings", tags=["system-warnings"])


@router.get("")
def list_system_warnings(limit: int = 200) -> JSONResponse:
    return JSONResponse(content=jsonable_encoder(list_recent_system_warnings(limit)))
