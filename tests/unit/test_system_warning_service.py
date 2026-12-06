"""application/system_warning_service.py — Plano de Saneamento M6 (2026-10-10): the aggregated
counterpart to the non-fatal failures swallowed on purpose across this codebase.
"""

from __future__ import annotations

from psycortex.application.system_warning_service import list_recent_system_warnings, record_system_warning
from psycortex.domain.entities import Demand, Project
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandRepository, SqlProjectRepository


def test_record_and_list_a_global_warning_with_no_project_or_demand():
    record_system_warning("test.module.function", "something non-fatal broke")
    warnings = list_recent_system_warnings(limit=50)
    assert any(w.source == "test.module.function" and w.message == "something non-fatal broke" for w in warnings)


def test_record_a_warning_scoped_to_a_real_project_and_demand():
    with session_scope() as session:
        projects = SqlProjectRepository(session)
        demands = SqlDemandRepository(session)
        project = projects.create(Project(id=None, slug="test-system-warning", name="Test"))
        demand = demands.create(Demand(id=None, project_id=project.id, title="x", description="y"))

    record_system_warning("test.module.scoped", "scoped failure", project_id=project.id, demand_id=demand.id)
    warnings = list_recent_system_warnings(limit=50)
    [match] = [w for w in warnings if w.source == "test.module.scoped"]
    assert match.project_id == project.id
    assert match.demand_id == demand.id
    assert match.created_at is not None


def test_record_system_warning_never_raises_even_if_persistence_fails(monkeypatch):
    class ExplodingRepos:
        def __enter__(self):
            raise RuntimeError("DB unreachable")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("psycortex.application.system_warning_service.get_repository_provider", lambda: ExplodingRepos())
    record_system_warning("test.module.will_not_raise", "irrelevant")  # must not raise
