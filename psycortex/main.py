"""FastAPI app factory. Run with: uvicorn psycortex.main:app --reload"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette._utils import get_route_path
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.httpsredirect import HTTPSRedirectMiddleware

from psycortex.config import get_settings
from psycortex.container import get_graph_memory
from psycortex.infrastructure.llm.bridge_launcher import start_bridge_if_needed, stop_bridge
from psycortex.interface.api.routes_audits import router as audits_router
from psycortex.interface.api.routes_secret_scans import router as secret_scans_router
from psycortex.interface.api.routes_code_access_log import router as code_access_log_router
from psycortex.interface.api.routes_code_reviews import router as code_reviews_router
from psycortex.interface.api.routes_decisions import router as decisions_api_router
from psycortex.interface.api.routes_demands import detail_router as demands_detail_router
from psycortex.interface.api.routes_demands import router as demands_router
from psycortex.interface.api.routes_deployments import router as deployments_api_router
from psycortex.interface.api.routes_evolution import router as evolution_api_router
from psycortex.interface.api.routes_knowledge import knowledge_graph_router as knowledge_graph_api_router
from psycortex.interface.api.routes_knowledge import learning_router as learning_api_router
from psycortex.interface.api.routes_mentor_review import router as mentor_review_api_router
from psycortex.interface.api.routes_metrics import router as metrics_api_router
from psycortex.interface.api.routes_projects import router as projects_router
from psycortex.interface.api.routes_rule_catalog import router as rule_catalog_router
from psycortex.interface.api.routes_settings import router as settings_api_router
from psycortex.interface.api.routes_system_warnings import router as system_warnings_router
from psycortex.interface.api.routes_webhooks import router as webhooks_router
from psycortex.interface.auth import BasicAuthMiddleware
from psycortex.interface.rate_limit import RateLimitMiddleware
from psycortex.interface.security_headers import SecurityHeadersMiddleware
from psycortex.interface.web.routes_dashboard import router as dashboard_router
from psycortex.interface.web.routes_mentor_review import router as mentor_review_router
from psycortex.logging_config import configure_logging

_STATIC_DIR = Path(__file__).resolve().parent / "interface" / "web" / "static"
_FRONTEND_DIST_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"
logger = logging.getLogger(__name__)


class _SPAStaticFiles(StaticFiles):
    """Serves the built React SPA (frontend/dist) and falls back to index.html for any path
    that isn't a real static asset — that's what lets a hard refresh on a client-side route
    like /p/default/demands work instead of 404ing. Mounted at "/" last, so it only catches
    requests no earlier router (/api, /legacy, /static) already claimed.

    That "already claimed" guarantee only holds for paths a concrete route actually matches
    (e.g. GET /api/demands) — a *mistyped or removed* endpoint (GET /api/does-not-exist) matches
    nothing earlier and falls all the way down here too, since this Mount's path prefix ("/")
    matches everything. Without this exclusion list, such a request would 404 internally, hit
    the except below, and get "successfully" rewritten into a 200 index.html — masking a real
    broken endpoint as if the SPA shell were a valid response. Only paths with no reserved
    prefix are genuine client-side routes and get the fallback.
    """

    _RESERVED_PREFIXES = ("api/", "legacy/", "static/")

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            # `path` here is OS-path-joined by the base class (backslashes on Windows), so it
            # can't be prefix-checked against "api/" directly — recompute the raw URL path
            # (always "/"-separated) instead of trusting that argument for this check.
            route_path = get_route_path(scope).lstrip("/")
            if exc.status_code == 404 and not route_path.startswith(self._RESERVED_PREFIXES):
                return await super().get_response("index.html", scope)
            raise


@asynccontextmanager
async def _lifespan(app: FastAPI):
    settings = get_settings()
    bridge_process = None
    if settings.ai_provider == "claude_bridge":
        bridge_process = await asyncio.to_thread(start_bridge_if_needed, settings.claude_bridge_url, settings.claude_bridge_dir)
    # Idempotent — safe to call on every startup, mirrors `scripts/init_graphiti.py` for local dev.
    # GraphitiMemoryAdapter's methods are sync (asyncio.run() internally — see its own docstring),
    # which is safe from every other caller in this codebase (FastAPI route handlers here are
    # `def`, not `async def`, so they run on Starlette's threadpool with no event loop of their
    # own). This lifespan handler is the one genuinely `async def` caller (FastAPI's lifespan
    # protocol requires it) and already runs inside uvicorn's own event loop — calling straight
    # through would nest asyncio.run() inside a running loop and raise. Route it through a thread
    # instead, so the nested asyncio.run() gets a loop-free thread to run in.
    #
    # Same "non-essential dependency must never block" contract as every other Graphiti call site
    # (get_demand_trace's graph_facts read, the knowledge-graph routes) — but this one previously
    # had no try/except at all, so an unreachable Neo4j didn't just log a warning, it hung the
    # whole app in the neo4j driver's own connection retry loop and `uvicorn --reload` never
    # finished "Waiting for application startup." A local dev run with no Neo4j configured (the
    # README's own default) must still serve traffic; only the knowledge-graph features degrade.
    #
    # `get_graph_memory()` itself must also run inside the thread, not just `build_indices_and_
    # constraints()` — this is the *first* call anywhere in the app, so it's what actually
    # constructs the singleton GraphitiMemoryAdapter (and the Graphiti/neo4j driver objects
    # inside it). Evaluating `get_graph_memory().build_indices_and_constraints` here (outside the
    # thread, as a plain attribute access) would construct that singleton while uvicorn's own
    # event loop is the ambient running loop — any asyncio lock the neo4j driver lazily binds at
    # that moment binds to *that* loop, not the adapter's own persistent `self._loop` (see
    # GraphitiMemoryAdapter.__init__), and every later query fails with "bound to a different
    # event loop" even against a perfectly reachable Neo4j (reproduced against a local instance,
    # not just AuraDB — this is unrelated to network reachability). Wrapping the whole expression
    # in a lambda defers that first construction into the thread `to_thread` runs it on, which has
    # no ambient event loop of its own for anything to bind to prematurely.
    try:
        await asyncio.to_thread(lambda: get_graph_memory().build_indices_and_constraints())
    except Exception:  # noqa: BLE001
        logger.warning("Could not build Graphiti indices/constraints at startup (Neo4j unreachable?) — continuing without them.", exc_info=True)
    # PLANO-DIFSEC E6: the Azure DevOps PR polling thread (application/pr_polling_service.py).
    # Each cycle does nothing while ConfiguracaoReview.PollingPrsAtivo is off.
    polling = None
    if settings.pr_polling_thread:
        from psycortex.application.pr_polling_service import start_polling_thread

        polling = start_polling_thread()
    try:
        yield
    finally:
        if polling is not None:
            polling[1].set()
        stop_bridge(bridge_process)


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(
        title="DifSec",
        description="Plataforma de Engenharia Cognitiva para Engenharia de Software. Orquestra "
        "agentes de IA especializados ao longo do ciclo de vida de desenvolvimento de software.",
        lifespan=_lifespan,
    )
    # Order matters: Starlette executes the most-recently-added middleware first (outermost), so
    # this list runs, top to bottom, as SecurityHeaders -> RateLimit -> [HTTPSRedirect] ->
    # BasicAuth -> route. SecurityHeaders is added last precisely so it decorates every response
    # this app returns, including a 429 from RateLimit or a 401 from BasicAuth, not just a 200
    # from a route handler.
    #
    # ASGI middleware, not FastAPI Depends() — wraps every request before routing happens, so it
    # covers dashboard, /api/*, /static, and FastAPI's own auto-generated /docs/redoc/openapi.json
    # uniformly. A no-op unless AUTH_PASSWORD is configured (see interface/auth.py).
    app.add_middleware(BasicAuthMiddleware)
    if get_settings().force_https:
        # Off by default — redirecting to https:// is meaningless (and breaks local dev) without
        # a TLS-terminating reverse proxy already in front of this process. Turn on once one
        # exists; SecurityHeadersMiddleware's HSTS header is already safe to ship unconditionally.
        app.add_middleware(HTTPSRedirectMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(demands_router, prefix="/api")
    app.include_router(demands_detail_router, prefix="/api")
    app.include_router(projects_router, prefix="/api")
    app.include_router(audits_router, prefix="/api")
    app.include_router(secret_scans_router, prefix="/api")
    app.include_router(code_access_log_router, prefix="/api")
    app.include_router(code_reviews_router, prefix="/api")
    app.include_router(deployments_api_router, prefix="/api")
    app.include_router(metrics_api_router, prefix="/api")
    app.include_router(decisions_api_router, prefix="/api")
    app.include_router(knowledge_graph_api_router, prefix="/api")
    app.include_router(learning_api_router, prefix="/api")
    app.include_router(evolution_api_router, prefix="/api")
    app.include_router(mentor_review_api_router, prefix="/api")
    app.include_router(rule_catalog_router, prefix="/api")
    app.include_router(settings_api_router, prefix="/api")
    app.include_router(system_warnings_router, prefix="/api")
    app.include_router(webhooks_router, prefix="/api")
    app.include_router(dashboard_router)
    app.include_router(mentor_review_router)
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
    # Registered last so /api, /legacy (the old server-rendered dashboard) and /static above
    # always win first — this only catches what nothing else claimed. Skipped entirely when
    # frontend/dist doesn't exist (no `npm run build` run yet) rather than failing to start —
    # same "non-essential/not-yet-provisioned dependency never blocks startup" contract used
    # for Graphiti in _lifespan above.
    if _FRONTEND_DIST_DIR.is_dir():
        app.mount("/", _SPAStaticFiles(directory=str(_FRONTEND_DIST_DIR), html=True), name="frontend")
    else:
        logger.warning(
            "Frontend build not found at %s — run `npm run build` in frontend/ to serve the SPA at \"/\". "
            "The legacy dashboard remains available at /legacy in the meantime.",
            _FRONTEND_DIST_DIR,
        )
    return app


app = create_app()
