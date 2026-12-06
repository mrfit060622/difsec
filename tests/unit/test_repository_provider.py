"""SqlRepositoryProvider (ADR-0006, Fases 3-8): must replicate session_scope()'s exact semantics
(commit on clean exit, rollback on exception, always close) while exposing one property per
repository instead of a raw Session.
"""

from __future__ import annotations

import uuid

import pytest

from psycortex.domain.entities import Project
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repository_provider import SqlRepositoryProvider


def test_commits_on_clean_exit():
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with SqlRepositoryProvider() as repos:
        repos.projects.create(Project(id=None, slug=slug, name="Test Project"))

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlProjectRepository

        assert SqlProjectRepository(session).get_by_slug(slug) is not None


def test_rolls_back_on_exception():
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with pytest.raises(RuntimeError):
        with SqlRepositoryProvider() as repos:
            repos.projects.create(Project(id=None, slug=slug, name="Test Project"))
            raise RuntimeError("boom")

    with session_scope() as session:
        from psycortex.infrastructure.db.repositories import SqlProjectRepository

        assert SqlProjectRepository(session).get_by_slug(slug) is None


def test_mid_block_commit_is_visible_before_exit():
    """Mirrors the per-stage-commit pattern (ADR-0001): repos.commit() mid-block must make the
    write durable immediately, not only once the `with` block exits."""
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with SqlRepositoryProvider() as repos:
        repos.projects.create(Project(id=None, slug=slug, name="Test Project"))
        repos.commit()

        with session_scope() as other_session:
            from psycortex.infrastructure.db.repositories import SqlProjectRepository

            assert SqlProjectRepository(other_session).get_by_slug(slug) is not None


def test_every_property_returns_a_working_repository():
    with SqlRepositoryProvider() as repos:
        assert repos.projects.get_by_slug("does-not-exist") is None
        assert repos.demands.get(0) is None
        assert repos.pipelines.get_run_by_demand(0) is None
        assert repos.knowledge.list_components_for_demand(0) == []
        assert repos.mentor.list_learning_history(0) == []
        assert repos.documents.get_document(0) is None
        assert repos.playbook_snapshots.get_by_hash(0, "no-hash") is None
        assert repos.audits.get_run(0) is None
        assert repos.evolution.get_by_id(0) is None
        assert repos.decision_ledger.get_decision_trail(0) == []
