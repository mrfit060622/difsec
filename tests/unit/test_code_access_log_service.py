"""application/code_access_log_service.py: log_code_access must be best-effort and non-fatal
(same "a logging failure must never break the real operation" contract as every other
best-effort hook in this codebase — Módulo 15's analyze_committee_patterns, Modo Mentor's
generate_review_for_demand) — and list_code_access_log must return exactly what was logged,
scoped per project.
"""

from __future__ import annotations

from psycortex.application.code_access_log_service import list_code_access_log, log_code_access
from psycortex.domain.enums import CodeAccessSource
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlProjectRepository
from psycortex.domain.entities import Project


def _make_project(slug: str) -> int:
    with session_scope() as session:
        return SqlProjectRepository(session).create(Project(id=None, slug=slug, name=slug)).id


def test_log_code_access_persists_a_row_readable_via_list():
    project_id = _make_project("code-access-log-basic-test")

    log_code_access(project_id, CodeAccessSource.CONTEXT_ENGINE, "/repo/path", 5, demand_id=42, detail="some detail")

    [entry] = list_code_access_log(project_id)
    assert entry.source == "context_engine"
    assert entry.repository_path == "/repo/path"
    assert entry.files_touched_count == 5
    assert entry.demand_id == 42
    assert entry.detail == "some detail"


def test_log_code_access_never_raises_even_when_persistence_fails(monkeypatch):
    class _RaisingRepositoryProvider:
        def __enter__(self):
            raise RuntimeError("DB unreachable")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("psycortex.application.code_access_log_service.get_repository_provider", lambda: _RaisingRepositoryProvider())

    log_code_access(1, CodeAccessSource.SECRET_SCAN, "/repo", 0)  # must not raise


def test_list_code_access_log_is_scoped_per_project():
    project_a = _make_project("code-access-log-scope-a")
    project_b = _make_project("code-access-log-scope-b")

    log_code_access(project_a, CodeAccessSource.AUDIT, "/repo/a", 3, detail="Auditoria #1")
    log_code_access(project_b, CodeAccessSource.AUDIT, "/repo/b", 7, detail="Auditoria #2")

    entries_a = list_code_access_log(project_a)
    assert len(entries_a) == 1
    assert entries_a[0].repository_path == "/repo/a"


def test_list_code_access_log_orders_most_recent_first():
    project_id = _make_project("code-access-log-order-test")

    log_code_access(project_id, CodeAccessSource.SECRET_SCAN, "/repo", 1, detail="first")
    log_code_access(project_id, CodeAccessSource.SECRET_SCAN, "/repo", 2, detail="second")

    entries = list_code_access_log(project_id)
    assert [e.detail for e in entries] == ["second", "first"]
