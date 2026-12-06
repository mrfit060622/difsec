"""In-memory rate limiting — good enough for this deployment model (one shared credential, one
process, no horizontal scaling; see docs/decisions/0015-shared-credential-http-basic-auth.md).
A distributed limiter (Redis) would only matter behind multiple app instances, which this
platform doesn't run. Resets on process restart — an accepted, documented limitation, not an
oversight.

Two separate limits:
- A general per-IP ceiling, protecting against runaway/looping clients and against a leaked
  Basic Auth credential being used to rack up AI provider cost by hammering the API.
- A stricter, separate per-IP ceiling on failed-auth (401) responses specifically — the actual
  brute-force protection for BasicAuthMiddleware's shared password, which otherwise has no limit
  on guess attempts at all.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp

_REQUEST_WINDOW_SECONDS = 60.0
_MAX_REQUESTS_PER_WINDOW = 120

_AUTH_FAILURE_WINDOW_SECONDS = 300.0
_MAX_AUTH_FAILURES_PER_WINDOW = 8


def _prune(timestamps: deque[float], now: float, window_seconds: float) -> None:
    while timestamps and now - timestamps[0] > window_seconds:
        timestamps.popleft()


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp):
        super().__init__(app)
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._auth_failures: dict[str, deque[float]] = defaultdict(deque)

    @staticmethod
    def _client_key(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    async def dispatch(self, request: Request, call_next):
        now = time.monotonic()
        key = self._client_key(request)

        failures = self._auth_failures[key]
        _prune(failures, now, _AUTH_FAILURE_WINDOW_SECONDS)
        if len(failures) >= _MAX_AUTH_FAILURES_PER_WINDOW:
            return JSONResponse(status_code=429, content={"detail": "Muitas tentativas de autenticação com falha. Tente novamente mais tarde."})

        requests = self._requests[key]
        _prune(requests, now, _REQUEST_WINDOW_SECONDS)
        if len(requests) >= _MAX_REQUESTS_PER_WINDOW:
            return JSONResponse(status_code=429, content={"detail": "Muitas requisições. Tente novamente em breve."})
        requests.append(now)

        response = await call_next(request)

        if response.status_code == 401:
            failures.append(now)

        return response
