"""application/demand_artifact_service.py — materializes a demand's full-file artifacts to disk
once the demand is approved (ADR-0038). Real filesystem, real git subprocess (for the git-diff
case) — this is exactly the "did the file actually land where deploy will look for it" behavior
the 2026-09-25/26 incidents showed matters more than any mock could prove.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from psycortex.application.demand_artifact_service import materialize_demand_artifacts
from psycortex.application.demand_service import create_demand, ensure_project
from psycortex.config import get_settings
from psycortex.domain.entities import DemandFileArtifact
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import SqlDemandFileArtifactRepository, SqlProjectRepository

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)


def _commit_file(repo: Path, name: str, content: str, message: str) -> str:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def test_materializes_a_pasted_diff_artifact_whose_content_was_already_known(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path / "artifacts")
    ensure_project("artifact-tenant-pasted")
    demand = create_demand("artifact-tenant-pasted", "Ajuste", "descrição")
    with session_scope() as session:
        SqlDemandFileArtifactRepository(session).create(
            DemandFileArtifact(id=None, demand_id=demand.id, file_path="scripts/proc.sql", source="pasted_diff", content="ALTER PROCEDURE x\n")
        )

    materialize_demand_artifacts("artifact-tenant-pasted", demand.id)

    written = tmp_path / "artifacts" / "artifact-tenant-pasted" / str(demand.id) / "scripts" / "proc.sql"
    assert written.is_file()
    assert written.read_text(encoding="utf-8") == "ALTER PROCEDURE x\n"

    with session_scope() as session:
        [artifact] = SqlDemandFileArtifactRepository(session).list_for_demand(demand.id)
    assert artifact.written_at is not None


def test_materializes_a_git_diff_artifact_by_fetching_the_full_file_at_the_analyzed_commit(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path / "artifacts")
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "print('before')\n", "initial")
    head_sha = _commit_file(repo, "app.py", "print('after')\nprint('more')\n", "the change")

    project = ensure_project("artifact-tenant-git")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(repo))
    demand = create_demand("artifact-tenant-git", "Ajuste via git", "descrição", analyzed_commit=head_sha)
    with session_scope() as session:
        SqlDemandFileArtifactRepository(session).create(
            DemandFileArtifact(id=None, demand_id=demand.id, file_path="app.py", source="git_diff")
        )

    materialize_demand_artifacts("artifact-tenant-git", demand.id)

    written = tmp_path / "artifacts" / "artifact-tenant-git" / str(demand.id) / "app.py"
    assert written.is_file()
    assert written.read_text(encoding="utf-8") == "print('after')\nprint('more')\n"

    with session_scope() as session:
        [artifact] = SqlDemandFileArtifactRepository(session).list_for_demand(demand.id)
    assert artifact.content == "print('after')\nprint('more')\n"
    assert artifact.written_at is not None


def test_a_git_diff_artifact_deleted_at_head_is_skipped_not_crashed(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path / "artifacts")
    repo = tmp_path / "repo"
    _init_repo(repo)
    head_sha = _commit_file(repo, "app.py", "print('hi')\n", "initial")

    project = ensure_project("artifact-tenant-deleted")
    with session_scope() as session:
        SqlProjectRepository(session).update_repository_path(project.id, str(repo))
    demand = create_demand("artifact-tenant-deleted", "Ajuste", "descrição", analyzed_commit=head_sha)
    with session_scope() as session:
        SqlDemandFileArtifactRepository(session).create(
            DemandFileArtifact(id=None, demand_id=demand.id, file_path="does-not-exist.py", source="git_diff")
        )

    materialize_demand_artifacts("artifact-tenant-deleted", demand.id)  # must not raise

    assert not (tmp_path / "artifacts" / "artifact-tenant-deleted").exists()


def test_a_demand_with_no_artifacts_is_a_no_op(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "demand_artifacts_root", tmp_path / "artifacts")
    ensure_project("artifact-tenant-none")
    demand = create_demand("artifact-tenant-none", "Demanda normal", "descrição")

    materialize_demand_artifacts("artifact-tenant-none", demand.id)  # must not raise

    assert not (tmp_path / "artifacts").exists()
