"""Regression test for the lifespan hang fixed alongside the frontend JSON API work: startup
called get_graph_memory().build_indices_and_constraints() with no try/except, so an unreachable
Neo4j didn't just log a warning like every other Graphiti call site in this codebase — it hung
`uvicorn --reload` in the neo4j driver's own retry loop, and the app never finished
"Waiting for application startup." TestClient only runs the lifespan when used as a context
manager (`with TestClient(app) as client`), which the rest of the suite deliberately avoids —
this is the one file that needs it, to prove startup actually completes.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from psycortex.main import app


class _RaisingGraphMemory:
    def build_indices_and_constraints(self):
        raise RuntimeError("Neo4j unreachable")


def test_app_starts_and_serves_when_graphiti_indices_cannot_be_built(monkeypatch):
    monkeypatch.setattr("psycortex.main.get_graph_memory", lambda: _RaisingGraphMemory())

    with TestClient(app) as client:
        response = client.get("/api/projects")

    assert response.status_code == 200
