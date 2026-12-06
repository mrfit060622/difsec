"""Inbound webhook endpoints — today just the Azure DevOps PR Service Hook. Deliberately outside
interface/auth.py's shared-credential HTTP Basic Auth (Azure DevOps's own webhook caller can
never supply that password): this router's own path prefix is excluded in BasicAuthMiddleware,
and the `{secret}` path segment below is this route's own authentication instead.
"""

from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse

from psycortex.application.azure_devops_webhook_service import handle_pull_request_created, parse_pull_request_event
from psycortex.application.demand_service import run_pipeline_for_demand
from psycortex.config import get_settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/azure-devops", tags=["webhooks"])

_CREATED_EVENT_TYPE = "git.pullrequest.created"


@router.post("/{project_slug}/{secret}/pull-request")
async def receive_pull_request_webhook(project_slug: str, secret: str, request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
    settings = get_settings()
    # hmac.compare_digest, not ==: constant-time, same rationale as interface/auth.py's own
    # credential check. An unconfigured secret (empty string) always 404s — never compares equal
    # to anything, including another empty string a caller might send.
    if not settings.azure_devops_webhook_secret or not hmac.compare_digest(secret, settings.azure_devops_webhook_secret):
        # 404, never 401/403: never reveal to an unauthenticated caller whether project_slug or
        # the secret format is even on the right track.
        raise HTTPException(status_code=404)

    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="corpo da requisição não é JSON válido") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="corpo da requisição não é um objeto JSON")

    event = parse_pull_request_event(payload)
    if event is None:
        logger.warning("webhook azure-devops project=%s: payload malformado ou incompleto", project_slug)
        raise HTTPException(status_code=400, detail="payload de webhook malformado ou incompleto")

    if event.event_type != _CREATED_EVENT_TYPE:
        # 200, never 400/500: Azure DevOps treats a non-2xx response as a delivery failure and
        # may retry or eventually flag the subscription unhealthy. A subscription that (today, by
        # configuration choice) only fires on "created" still has to tolerate receiving some other
        # eventType gracefully if the subscription is ever widened later.
        return JSONResponse({"status": "ignored", "eventType": event.event_type}, status_code=200)

    try:
        demand, created = handle_pull_request_created(project_slug, event)
    except ValueError as exc:
        logger.warning("webhook azure-devops project=%s: %s", project_slug, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if created:
        # A redelivered event must never re-trigger the pipeline on a demand that's already
        # running or already decided — only a genuinely new demand gets queued.
        background_tasks.add_task(run_pipeline_for_demand, demand.id)
    return JSONResponse({"status": "accepted", "demand_id": demand.id, "created": created}, status_code=200)
