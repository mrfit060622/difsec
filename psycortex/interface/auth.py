"""Shared-credential HTTP Basic Auth gating the whole app — one username/password per
deployment, not per-user accounts. Implemented as an ASGI middleware (wired once in main.py via
app.add_middleware), not a FastAPI Depends() — FastAPI(dependencies=[...]) only covers routes
added through its own routing/dependency-injection path; it does NOT cover /docs, /redoc, and
/openapi.json, which FastAPI registers as plain Starlette routes outside that path. A middleware
wraps every request before routing happens at all, so it covers literally everything (dashboard,
/api/*, /docs, /static) uniformly, with no per-route exceptions to remember.
"""

from __future__ import annotations

import base64
import secrets

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from psycortex.config import get_settings


def _credentials_are_valid(auth_header: str, username: str, password: str) -> bool:
    if not auth_header.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(auth_header[len("Basic "):]).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    given_username, sep, given_password = decoded.partition(":")
    if not sep:
        return False
    # compare_digest: constant-time comparison, avoids leaking credential length/prefix via
    # response-time differences.
    return secrets.compare_digest(given_username, username) and secrets.compare_digest(given_password, password)


class BasicAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp):
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):
        # Azure DevOps's own webhook caller can never supply this app's shared Basic Auth
        # credential — interface/api/routes_webhooks.py does its own shared-secret verification
        # instead (secrets.compare_digest, same constant-time contract as _credentials_are_valid
        # below), scoped to its own path prefix only. Every other route is unaffected.
        if request.url.path.startswith("/api/webhooks/"):
            return await call_next(request)

        settings = get_settings()
        if not settings.auth_password:
            return await call_next(request)

        if _credentials_are_valid(request.headers.get("authorization", ""), settings.auth_username, settings.auth_password):
            return await call_next(request)

        return Response(status_code=401, headers={"WWW-Authenticate": "Basic"})
