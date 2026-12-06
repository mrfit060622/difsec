"""Read-only view over the platform-wide configuration (psycortex/config.py, model_tiers.yaml) —
not project-scoped, since none of this is per-project. User decision (2026-09-12): global config
(.env-backed, one process-lifetime Settings singleton via config.get_settings()) is display-only
here — editing it always means editing .env and restarting, never a request through this API.
Secrets (API keys, DB/Neo4j passwords, the shared auth password) are never returned, not even
partially — only a `*_configured` boolean. Per-project settings that already live in the
database (Modo Mentor, repository_path, github_repo) are a different concern — see
routes_projects.py's PATCH /projects/{slug}/settings.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from psycortex.config import get_settings
from psycortex.container import get_model_tier_table
from psycortex.infrastructure.net.url_redaction import redact_url_credentials as _redact_url_credentials

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("")
def get_platform_settings() -> JSONResponse:
    settings = get_settings()
    tiers = get_model_tier_table()
    tiers_by_provider: dict[str, dict[str, str]] = {}
    for (provider, tier), model in tiers.items():
        tiers_by_provider.setdefault(provider, {})[tier] = model

    body = {
        "ai": {
            "provider": settings.ai_provider,
            "anthropic_model": settings.anthropic_model,
            "openai_model": settings.openai_model,
            "anthropic_api_key_configured": bool(settings.anthropic_api_key),
            "openai_api_key_configured": bool(settings.openai_api_key),
            "model_tiers": tiers_by_provider,
        },
        "committee": {
            "round_cap": settings.committee_round_cap,
            "selective_triage_enabled": settings.committee_selective_triage_enabled,
        },
        "audit": {
            "batch_poll_interval_seconds": settings.audit_batch_poll_interval_seconds,
            "batch_poll_timeout_seconds": settings.audit_batch_poll_timeout_seconds,
        },
        "mentor": {
            "review_timeout_seconds": settings.mentor_review_timeout_seconds,
        },
        "database": {
            "url_redacted": _redact_url_credentials(settings.database_url),
        },
        "graph_memory": {
            "neo4j_uri": _redact_url_credentials(settings.neo4j_uri),
            "neo4j_user": settings.neo4j_user,
            "neo4j_password_configured": bool(settings.neo4j_password),
        },
        "integrations": {
            "github_token_configured": bool(settings.github_token),
        },
        "auth": {
            "enabled": bool(settings.auth_password),
            "username": settings.auth_username,
        },
    }
    return JSONResponse(content=body)
