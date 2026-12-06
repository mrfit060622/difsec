"""get_demand_trace must degrade gracefully when the graph memory backend (Neo4j/Graphiti) is
unreachable — regression test for the bug found in 2026-08-22 real-API validation, where an
unhandled exception from graph_memory.get_recent_facts crashed the whole trace read instead of
returning the rest of the trace without graph facts (the same "never block on a non-essential
dependency" discipline every pipeline stage already follows, see pipeline_orchestrator.py).
"""

from __future__ import annotations

from psycortex.application.demand_service import create_demand, ensure_project, get_demand_trace


class _RaisingGraphMemory:
    def get_recent_facts(self, project_id: int, limit: int = 50):
        raise RuntimeError("Neo4j unreachable")


def test_get_demand_trace_survives_graph_memory_failure(monkeypatch):
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: _RaisingGraphMemory())

    project = ensure_project("demand-service-graph-failure-test")
    demand = create_demand(project.slug, "Some demand", "Some description")

    trace = get_demand_trace(demand.id, project.id)

    assert trace is not None
    assert trace["graph_facts"] == []
    assert trace["demand"].id == demand.id
