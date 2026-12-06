"""Adds a baseline set of security response headers to every response this app returns — the
ones a browser acts on regardless of whether this deployment already sits behind TLS
(clickjacking, MIME sniffing, referrer leakage, cross-origin permissions, framing). Cost nothing
to set unconditionally, so there's no reason to gate them behind an environment flag the way
FORCE_HTTPS is (see config.py) — HSTS in particular is simply ignored by browsers when a
response arrives over plain HTTP, so shipping it now costs nothing and needs no code change the
day a TLS-terminating reverse proxy is added in front.

CSP is scoped to what this app actually loads: same-origin scripts/styles plus the one CDN
script the legacy Jinja dashboard uses (mermaid.js) — no 'unsafe-inline' for script-src, since
the dashboard's own inline script was moved to /static/mermaid-init.js specifically so this
policy could stay strict there.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.types import ASGIApp

_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp):
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
        response.headers["Content-Security-Policy"] = _CONTENT_SECURITY_POLICY
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response
