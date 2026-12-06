"""Points the whole test session at an isolated, throwaway SQLite file instead of the real
`data/psycortex.db` from `.env` — tests were previously writing fixture rows (fake demands,
fake specialist executions) straight into the same database a real local run would use, with
no separation between "the app's data" and "what pytest happened to leave behind."

Must set DATABASE_URL and clear the settings cache before anything imports
`psycortex.infrastructure.db.base` (which builds the SQLAlchemy engine at import time from
`get_settings()`), so this has to happen at collection time, ahead of every test module's own
imports — that's what makes this a root-level conftest.py rather than a fixture.
"""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

import pytest

_TEST_DB_DIR = Path(__file__).resolve().parent / ".tmp_test_db"
_TEST_DB_PATH = _TEST_DB_DIR / f"test_{uuid.uuid4().hex}.db"
_TEST_DB_DIR.mkdir(exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_PATH.as_posix()}"

# Since ADR-0022, credentials may live only in the encrypted `credenciais` table rather than
# .env — but this throwaway test DB (just created above) never has that table populated, so
# get_settings() falls back to whatever's in .env. Most tests substitute a FakeAIProvider and
# never call out to a real Anthropic/OpenAI API, but container wiring still eagerly constructs
# an `openai.AsyncOpenAI` client (Graphiti's embedder), which raises unless *some* non-empty
# api_key is present — setdefault so a real key exported for the opt-in `graphiti_memory`
# fixture (see below) still takes priority.
os.environ.setdefault("OPENAI_API_KEY", "sk-test-dummy-key-for-offline-tests")

# Several tests assert the *default* (off) behavior of platform-wide toggles that live only in
# .env (never in this throwaway test DB) — e.g. test_pipeline_orchestrator.py's
# "...disabled_by_default..." case for ADR-0020's selective triage. A real deployment's .env may
# have opted in for its own use, which must never leak into what "default" means for the suite —
# same isolation principle as OPENAI_API_KEY above, forced (not setdefault) since the whole point
# is to override whatever a real .env happens to say.
os.environ["COMMITTEE_SELECTIVE_TRIAGE_ENABLED"] = "false"

# Same isolation for the LLM provider: a real .env may select claude_bridge (ADR-0027), which
# would make any test that runs the app lifespan spawn the local bridge process.
os.environ["AI_PROVIDER"] = "anthropic"

# PLANO-DIFSEC E6: the app's lifespan never starts the Azure DevOps PR polling thread in tests.
os.environ["PR_POLLING_THREAD"] = "false"

from psycortex.config import get_settings  # noqa: E402

get_settings.cache_clear()

from psycortex.infrastructure.db import models  # noqa: E402, F401 — registers every table on Base.metadata
from psycortex.infrastructure.db.base import Base, engine  # noqa: E402
from psycortex.infrastructure.db.difsec_models import DifSecBase  # noqa: E402
from sqlalchemy import event  # noqa: E402

# PLANO-DIFSEC tables live in the `difsec` schema; in SQLite that is an attached database of the
# same name, so the post-review hooks (baseline, catalog, E6's decision ledger) run here for real.
_DIFSEC_DB_PATH = _TEST_DB_DIR / f"{_TEST_DB_PATH.stem}_difsec.db"


@event.listens_for(engine, "connect")
def _attach_difsec_schema(dbapi_connection, _record):
    dbapi_connection.execute(f"ATTACH DATABASE '{_DIFSEC_DB_PATH.as_posix()}' AS difsec")


Base.metadata.create_all(engine)
DifSecBase.metadata.create_all(engine)


@pytest.fixture(autouse=True, scope="session")
def _dispose_test_database():
    yield
    engine.dispose()
    shutil.rmtree(_TEST_DB_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def _reset_rate_limit_state():
    """The module-level `app` is shared by the whole session and every TestClient request comes
    from the same client IP, so the general per-IP ceiling (interface/rate_limit.py, 120/min) is
    eventually crossed by the suite as a whole and later tests get spurious 429s. Clearing the
    limiter's counters between tests keeps each test independent of how many ran before it."""
    yield
    from psycortex.interface.rate_limit import RateLimitMiddleware
    from psycortex.main import app

    node = app.middleware_stack
    while node is not None:
        if isinstance(node, RateLimitMiddleware):
            node._requests.clear()
            node._auth_failures.clear()
            break
        node = getattr(node, "app", None)


@pytest.fixture
def graphiti_memory():
    """Yields a real GraphitiMemoryAdapter backed by whatever Neo4j/API keys are configured in
    the environment, or skips the test outright — Graphiti has no in-memory/embedded fake to
    substitute here (pipeline-level tests use tests.fakes.FakeGraphMemory instead; this fixture
    is only for the small number of tests that need to exercise Graphiti's real entity
    extraction/resolution). Not run in CI by default: requires NEO4J_URI reachable plus real
    ANTHROPIC_API_KEY and OPENAI_API_KEY, same opt-in spirit as scripts/smoke_test_anthropic.py.

    Cleans up everything written under its group_id afterwards via graphiti_core's clear_data,
    rather than requiring a dedicated Neo4j database per test run.
    """
    import uuid

    from psycortex.config import get_settings
    from psycortex.infrastructure.graph.graphiti_adapter import GraphitiMemoryAdapter

    settings = get_settings()
    if not (settings.anthropic_api_key and settings.openai_api_key):
        pytest.skip("ANTHROPIC_API_KEY/OPENAI_API_KEY not configured — skipping real Graphiti test")

    try:
        from neo4j import GraphDatabase

        driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password))
        driver.verify_connectivity()
        driver.close()
    except Exception:
        pytest.skip("Neo4j not reachable at NEO4J_URI — skipping real Graphiti test")

    adapter = GraphitiMemoryAdapter(
        neo4j_uri=settings.neo4j_uri,
        neo4j_user=settings.neo4j_user,
        neo4j_password=settings.neo4j_password,
        anthropic_api_key=settings.anthropic_api_key,
        openai_api_key=settings.openai_api_key,
    )
    adapter.build_indices_and_constraints()
    test_project_id = uuid.uuid4().int % 1_000_000_000

    try:
        yield adapter, test_project_id
    finally:
        from graphiti_core.utils.maintenance.graph_data_operations import clear_data

        # Route through the adapter's own persistent loop (adapter._run), not a fresh
        # asyncio.run() — the Neo4j async driver's connection-pool state is bound to whichever
        # loop first touched it (adapter._loop, via build_indices_and_constraints() above); a
        # second, independent asyncio.run() call reusing the same adapter._client.driver fails
        # with "attached to a different loop" (found 2026-08-23, the same bug already fixed in
        # GraphitiMemoryAdapter itself — see its docstring).
        adapter._run(clear_data(adapter._client.driver, group_ids=[f"project-{test_project_id}"]))  # noqa: SLF001 — test-only reach into the adapter's client for cleanup
        adapter.close()
