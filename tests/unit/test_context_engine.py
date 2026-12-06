"""Módulo 07 acceptance check: FilesystemContextEngine detects languages/dependencies/README/
recent commits from a real (fake, but real on disk) repository, ignores noisy/excluded
directories, never raises on an invalid path, and respects the summary character budget."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from psycortex.infrastructure.context.filesystem_context_engine import FilesystemContextEngine

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")


def _make_fake_repo(root: Path) -> Path:
    repo = root / "fake_repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("fastapi==0.115\n# a comment\nsqlalchemy>=2.0\n", encoding="utf-8")
    (repo / "README.md").write_text("# Fake Repo\n\nThis is a fake repository used for testing.\n", encoding="utf-8")
    (repo / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "main.py").write_text("def main(): pass\n", encoding="utf-8")

    noisy = repo / "node_modules" / "some_package"
    noisy.mkdir(parents=True)
    (noisy / "index.js").write_text("// should never be scanned\n", encoding="utf-8")

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial commit"], cwd=repo, check=True)
    return repo


def test_detects_language_dependency_readme_and_commits(tmp_path: Path):
    repo = _make_fake_repo(tmp_path)
    engine = FilesystemContextEngine()

    context = engine.build_context(repo)

    assert "Python (pip)" in context.detected_languages
    assert "fastapi" in context.key_dependencies
    assert "sqlalchemy" in context.key_dependencies
    assert context.readme_excerpt is not None
    assert "Fake Repo" in context.readme_excerpt
    assert len(context.recent_commits) == 1
    assert "initial commit" in context.recent_commits[0]
    assert not context.truncated

    # The excluded directory must never surface in the summary text at all.
    assert "node_modules" not in context.summary
    assert "some_package" not in context.summary


def test_nonexistent_path_never_raises(tmp_path: Path):
    engine = FilesystemContextEngine()
    context = engine.build_context(tmp_path / "does-not-exist")

    assert context.file_count_scanned == 0
    assert context.detected_languages == []
    assert "No repository context available" in context.summary


def test_summary_is_truncated_and_flagged_when_over_budget(tmp_path: Path, monkeypatch):
    """Each individual field (README excerpt, dependency list, commit list...) already has its
    own cap, so naturally producing >6000 chars of *combined* summary needs an unrealistic amount
    of synthetic content. Testing the character-budget enforcement directly (via a tiny budget)
    is more reliable than fighting the per-field caps' arithmetic."""
    import psycortex.infrastructure.context.filesystem_context_engine as engine_module

    monkeypatch.setattr(engine_module, "_MAX_SUMMARY_CHARS", 50)

    repo = tmp_path / "readme_repo"
    repo.mkdir()
    (repo / "README.md").write_text("This README is comfortably longer than fifty characters of budget.", encoding="utf-8")

    context = FilesystemContextEngine().build_context(repo)

    assert context.truncated is True
    assert len(context.summary) <= 50 + len("\n\n[...truncated...]")
