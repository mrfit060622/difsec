"""JSON API surface added to support a decoupled frontend: metrics, decisions, knowledge-graph,
learning, evolution, mentor-review and the project list — each route is a thin wrapper around an
application/*_service function the HTML dashboard (web.routes_dashboard/routes_mentor_review)
already calls, so these tests only need to confirm the JSON shape and the same 404/tenant-scoping
contract the HTML routes already have, not re-verify the underlying service logic.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from psycortex.application.demand_service import ensure_project
from psycortex.main import app


def _client() -> TestClient:
    return TestClient(app)


def _unique_slug(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def test_list_projects_includes_seeded_project():
    ensure_project("default")
    response = _client().get("/api/projects")
    assert response.status_code == 200
    slugs = [p["slug"] for p in response.json()]
    assert "default" in slugs


def test_metrics_endpoint_returns_shape_for_known_project_and_404_for_unknown():
    ensure_project("default")
    client = _client()

    ok = client.get("/api/projects/default/metrics")
    assert ok.status_code == 200
    body = ok.json()
    assert "demand_counts_by_status" in body
    assert "total_cost_usd" in body

    missing = client.get("/api/projects/does-not-exist/metrics")
    assert missing.status_code == 404


def test_decisions_endpoint_returns_empty_list_for_fresh_project():
    slug = _unique_slug("decisions-tenant")
    ensure_project(slug)
    client = _client()

    response = client.get(f"/api/projects/{slug}/decisions")
    assert response.status_code == 200
    assert response.json() == []

    missing = client.get("/api/projects/does-not-exist/decisions")
    assert missing.status_code == 404


class _RaisingGraphMemory:
    def get_recent_facts(self, project_id: int, limit: int = 200):
        raise RuntimeError("Neo4j unreachable")


def test_knowledge_graph_endpoint_survives_graph_memory_failure(monkeypatch):
    # Same "never block on a non-essential dependency" contract as
    # test_demand_service.py::test_get_demand_trace_survives_graph_memory_failure — this
    # project-wide endpoint talks to the real Graphiti adapter directly (no fake), so it must not
    # depend on Neo4j being reachable in this environment either.
    monkeypatch.setattr("psycortex.interface.api.routes_knowledge.get_graph_memory", lambda: _RaisingGraphMemory())
    slug = _unique_slug("kg-tenant")
    ensure_project(slug)

    response = _client().get(f"/api/projects/{slug}/knowledge-graph")
    assert response.status_code == 200
    assert response.json() == []

    assert _client().get("/api/projects/does-not-exist/knowledge-graph").status_code == 404


def test_learning_endpoint_responds_for_known_project():
    slug = _unique_slug("learning-tenant")
    ensure_project(slug)
    client = _client()

    learning = client.get(f"/api/projects/{slug}/learning")
    assert learning.status_code == 200
    assert learning.json() == []

    assert client.get("/api/projects/does-not-exist/learning").status_code == 404


def test_evolution_endpoints_round_trip_for_fresh_project():
    slug = _unique_slug("evolution-tenant")
    ensure_project(slug)
    client = _client()

    listed = client.get(f"/api/projects/{slug}/evolution")
    assert listed.status_code == 200
    assert listed.json() == []

    analyzed = client.post(f"/api/projects/{slug}/evolution/analyze")
    assert analyzed.status_code == 201
    assert analyzed.json() == []  # no Committee history yet for this fresh project

    review_missing = client.post(f"/api/projects/{slug}/evolution/999999/review", json={"status": "accepted"})
    assert review_missing.status_code == 404

    assert client.get("/api/projects/does-not-exist/evolution").status_code == 404


def test_mentor_review_endpoints_404_when_no_review_exists_yet():
    slug = _unique_slug("mentor-tenant")
    ensure_project(slug)
    client = _client()

    pending = client.get(f"/api/projects/{slug}/mentor-reviews")
    assert pending.status_code == 200
    assert pending.json() == []

    missing_review = client.get(f"/api/projects/{slug}/demands/1/mentor-review")
    assert missing_review.status_code == 404
