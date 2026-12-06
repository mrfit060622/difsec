"""ADR-0009 (Auditor): PlaybookSnapshot is content-addressed and immutable — the one deliberate
exception to Graphiti's episode model, since "which exact guidance a specialist followed" has a
single correct, non-fuzzy answer."""

from __future__ import annotations

import hashlib
import uuid

from psycortex.domain.entities import PlaybookSnapshot, Project
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlPlaybookSnapshotRepository, SqlProjectRepository


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_get_or_create_is_idempotent_for_identical_content():
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug=slug, name="Test Project"))
        snapshots = SqlPlaybookSnapshotRepository(session)
        text = "Steps:\n- Do the thing."

        first = snapshots.get_or_create(
            PlaybookSnapshot(
                id=None, project_id=project.id, content_hash=_hash(text), specialist_key="code-reviewer",
                playbook_ids=["code-review"], guidance_text=text,
            )
        )
        second = snapshots.get_or_create(
            PlaybookSnapshot(
                id=None, project_id=project.id, content_hash=_hash(text), specialist_key="code-reviewer",
                playbook_ids=["code-review"], guidance_text=text,
            )
        )
        assert first.id == second.id


def test_different_content_produces_different_snapshots():
    slug = f"test-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        project = SqlProjectRepository(session).create(Project(id=None, slug=slug, name="Test Project"))
        snapshots = SqlPlaybookSnapshotRepository(session)

        v1 = snapshots.get_or_create(
            PlaybookSnapshot(id=None, project_id=project.id, content_hash=_hash("v1"), specialist_key="code-reviewer", guidance_text="v1")
        )
        v2 = snapshots.get_or_create(
            PlaybookSnapshot(id=None, project_id=project.id, content_hash=_hash("v2"), specialist_key="code-reviewer", guidance_text="v2")
        )
        assert v1.id != v2.id
        assert snapshots.get_by_hash(project.id, _hash("v1")).guidance_text == "v1"


def test_snapshots_are_scoped_per_project():
    with session_scope() as session:
        project_a = SqlProjectRepository(session).create(Project(id=None, slug=f"test-{uuid.uuid4().hex[:8]}", name="A"))
        project_b = SqlProjectRepository(session).create(Project(id=None, slug=f"test-{uuid.uuid4().hex[:8]}", name="B"))
        snapshots = SqlPlaybookSnapshotRepository(session)
        text = "Steps:\n- Same content, different project."

        snapshots.get_or_create(
            PlaybookSnapshot(id=None, project_id=project_a.id, content_hash=_hash(text), specialist_key="code-reviewer", guidance_text=text)
        )
        assert snapshots.get_by_hash(project_b.id, _hash(text)) is None
