"""Módulo 14 (Integrações, ADR-0014): GitBackedRepositorySource resolves either a project's
local repository_path (pure passthrough) or its github_repo (shallow clone + sync) to a real
local Path — same "never raise" contract as ContextEngine.build_context. The GitHub-clone tests
run against a real local git repository standing in for "origin" (via url_template), never a
mock of the git binary and never real network/GitHub access.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from psycortex.domain.entities import Project
from psycortex.infrastructure.vcs.git_repository_source import GitBackedRepositorySource

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)


def _commit_file(repo: Path, name: str, content: str, message: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)


def test_repository_path_configured_is_a_pure_passthrough(tmp_path: Path):
    local_repo = tmp_path / "local_repo"
    local_repo.mkdir()
    source = GitBackedRepositorySource(cache_dir=tmp_path / "cache")
    project = Project(id=1, slug="local-project", name="Local", repository_path=str(local_repo))

    assert source.fetch_local_path(project) == local_repo


def test_repository_path_pointing_nowhere_returns_none(tmp_path: Path):
    source = GitBackedRepositorySource(cache_dir=tmp_path / "cache")
    project = Project(id=1, slug="broken-local", name="Broken Local", repository_path=str(tmp_path / "does-not-exist"))

    assert source.fetch_local_path(project) is None


def test_nothing_configured_returns_none(tmp_path: Path):
    source = GitBackedRepositorySource(cache_dir=tmp_path / "cache")
    project = Project(id=1, slug="unconfigured", name="Unconfigured")

    assert source.fetch_local_path(project) is None


def test_github_repo_is_shallow_cloned_and_kept_in_sync(tmp_path: Path):
    origin = tmp_path / "origin"
    _init_repo(origin)
    _commit_file(origin, "README.md", "first version\n", "initial commit")

    source = GitBackedRepositorySource(cache_dir=tmp_path / "cache", url_template=str(tmp_path) + "/{repo}")
    project = Project(id=1, slug="gh-project", name="GH", github_repo="origin")

    cloned_path = source.fetch_local_path(project)
    assert cloned_path is not None
    assert (cloned_path / "README.md").read_text(encoding="utf-8") == "first version\n"
    assert (cloned_path / ".git").is_dir()

    _commit_file(origin, "README.md", "second version\n", "update readme")

    synced_path = source.fetch_local_path(project)
    assert synced_path == cloned_path  # same cache directory, refreshed in place
    assert (synced_path / "README.md").read_text(encoding="utf-8") == "second version\n"


def test_github_repo_takes_precedence_over_repository_path_when_both_are_set(tmp_path: Path):
    origin = tmp_path / "origin"
    _init_repo(origin)
    _commit_file(origin, "from_github.txt", "github content\n", "initial commit")

    local_repo = tmp_path / "local_repo"
    local_repo.mkdir()
    (local_repo / "from_local.txt").write_text("local content\n", encoding="utf-8")

    source = GitBackedRepositorySource(cache_dir=tmp_path / "cache", url_template=str(tmp_path) + "/{repo}")
    project = Project(id=1, slug="both-configured", name="Both", repository_path=str(local_repo), github_repo="origin")

    resolved = source.fetch_local_path(project)

    assert (resolved / "from_github.txt").exists()
    assert not (resolved / "from_local.txt").exists()


def test_unreachable_github_repo_returns_none_never_raises_and_cleans_up(tmp_path: Path):
    source = GitBackedRepositorySource(cache_dir=tmp_path / "cache", url_template=str(tmp_path) + "/{repo}")
    project = Project(id=1, slug="unreachable", name="Unreachable", github_repo="does-not-exist")

    assert source.fetch_local_path(project) is None
    assert not (tmp_path / "cache" / "unreachable").exists()  # no broken partial clone left behind
