"""interface/rate_limit.py — protects the shared Basic Auth credential from unlimited guess
attempts, and protects the app in general from a runaway/looping client, without needing any
external dependency (Redis, etc.) for this single-instance deployment model.
"""

from __future__ import annotations

from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from psycortex.interface.rate_limit import RateLimitMiddleware, _MAX_AUTH_FAILURES_PER_WINDOW, _MAX_REQUESTS_PER_WINDOW


def _make_app(status_code: int = 200) -> Starlette:
    async def endpoint(request):
        return PlainTextResponse("ok", status_code=status_code)

    app = Starlette(routes=[Route("/x", endpoint)])
    app.add_middleware(RateLimitMiddleware)
    return app


def test_requests_under_the_limit_all_succeed():
    client = TestClient(_make_app())

    for _ in range(5):
        assert client.get("/x").status_code == 200


def test_exceeding_the_general_request_limit_returns_429():
    client = TestClient(_make_app())

    for _ in range(_MAX_REQUESTS_PER_WINDOW):
        client.get("/x")

    response = client.get("/x")
    assert response.status_code == 429


def test_repeated_auth_failures_from_the_same_client_get_blocked():
    client = TestClient(_make_app(status_code=401))

    for _ in range(_MAX_AUTH_FAILURES_PER_WINDOW):
        response = client.get("/x")
        assert response.status_code == 401

    blocked = client.get("/x")
    assert blocked.status_code == 429
    assert "autenticação" in blocked.json()["detail"]


def test_successful_requests_never_count_as_auth_failures():
    client = TestClient(_make_app(status_code=200))

    for _ in range(_MAX_AUTH_FAILURES_PER_WINDOW + 5):
        assert client.get("/x").status_code == 200
