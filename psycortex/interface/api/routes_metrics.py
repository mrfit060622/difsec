"""JSON counterpart of web.routes_dashboard:project_metrics — same
application.metrics_service.compute_project_metrics call, no template rendering. Built so the
frontend (or any other API consumer) can read the Módulo 13 / AI-cost-orchestration metrics
without scraping the server-rendered dashboard.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from psycortex.application.metrics_service import compute_project_metrics

router = APIRouter(prefix="/projects/{slug}/metrics", tags=["metrics"])


@router.get("")
def get_project_metrics(slug: str) -> JSONResponse:
    metrics = compute_project_metrics(slug)
    if metrics is None:
        raise HTTPException(status_code=404, detail=f"Projeto desconhecido: '{slug}'")
    return JSONResponse(content=jsonable_encoder(metrics))
