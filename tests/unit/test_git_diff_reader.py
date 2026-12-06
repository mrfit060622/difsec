"""infrastructure/vcs/git_diff_reader.py — reads a real branch-vs-branch diff, and must never let
a sensitive file's content reach the diff text (same contract file_sampler.py already enforces
for the Auditor/Context Engine, applied here since a diff can just as easily touch a secrets
file as any other sampled content).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from psycortex.infrastructure.vcs.git_diff_reader import read_branch_diff, read_file_at_ref, search_branches

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0, reason="git not available")


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)


def _commit_file(repo: Path, name: str, content: str, message: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)


def _checkout_new_branch(repo: Path, branch: str) -> None:
    subprocess.run(["git", "checkout", "-q", "-b", branch], cwd=repo, check=True)


def _commit_bytes(repo: Path, name: str, content: bytes, message: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_bytes(content)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True)


def test_reads_a_real_branch_vs_branch_diff(tmp_path: Path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "def add(a, b):\n    return a + b\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    _checkout_new_branch(repo, "feature-x")
    _commit_file(repo, "app.py", "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n", "add sub")

    result = read_branch_diff(repo, base_ref="main", head_ref="feature-x")

    assert result.error is None
    assert result.changed_files == ["app.py"]
    assert "+def sub(a, b):" in result.diff_text
    assert not result.truncated


def test_sensitive_files_are_never_included_in_the_diff_text(tmp_path: Path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "print('hi')\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    _checkout_new_branch(repo, "feature-x")
    _commit_file(repo, ".env", "API_KEY=super-secret-value-12345\n", "add env")
    _commit_file(repo, "app.py", "print('hi there')\n", "tweak app")

    result = read_branch_diff(repo, base_ref="main", head_ref="feature-x")

    assert result.error is None
    assert ".env" in result.omitted_sensitive_files
    assert "super-secret-value-12345" not in result.diff_text
    assert "app.py" in result.changed_files
    assert "hi there" in result.diff_text


def test_content_level_secret_in_an_ordinary_file_is_redacted_from_the_diff(tmp_path: Path):
    """Content-level scanner (secret_scanner.py) — the filename check above only excludes secrets
    *files* by name; this covers a secret hardcoded inside an otherwise ordinary file, which
    would never be excluded by filename alone."""
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "config.py", "DEBUG = True\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    _checkout_new_branch(repo, "feature-x")
    _commit_file(repo, "config.py", "DEBUG = True\nAWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n", "add aws key")

    result = read_branch_diff(repo, base_ref="main", head_ref="feature-x")

    assert result.error is None
    assert "AKIAABCDEFGHIJKLMNOP" not in result.diff_text
    assert "aws_access_key_id" in result.redacted_secret_patterns
    assert "config.py" in result.changed_files


def test_refuses_a_comparison_with_an_absurd_number_of_changed_files(tmp_path: Path):
    """Real incident (2026-10-06): comparing against the wrong base_ref (branches with no
    meaningful shared history) produced 6845 "changed" files and a ~817,000 character demand
    description, and most specialists then failed outright with 500s (prompt too large). This
    must be refused right after the cheap `--name-only` call, before the expensive full-content
    `git diff` ever runs — changed_files is still populated on the returned result (the caller
    needs the real count to build its error message), but diff_text stays empty."""
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "print('hi')\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    _checkout_new_branch(repo, "many-files-branch")
    for i in range(501):
        (repo / f"generated_{i}.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "many files"], cwd=repo, check=True)

    result = read_branch_diff(repo, base_ref="main", head_ref="many-files-branch")

    assert result.error is not None
    assert "501 arquivos" in result.error
    assert "base_ref" in result.error
    assert result.diff_text == ""
    assert len(result.changed_files) == 501


def test_unknown_ref_reports_an_error_instead_of_raising(tmp_path: Path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "print('hi')\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)

    result = read_branch_diff(repo, base_ref="main", head_ref="does-not-exist")

    assert result.error is not None
    assert result.diff_text == ""


def test_non_git_directory_reports_an_error(tmp_path: Path):
    plain_dir = tmp_path / "not_a_repo"
    plain_dir.mkdir()

    result = read_branch_diff(plain_dir, base_ref="main", head_ref="feature-x")

    assert result.error is not None


def test_prefers_fresh_origin_ref_over_a_stale_same_named_local_branch(tmp_path: Path):
    """Real incident (2026-10-07): a `repository_path`-configured project is a human's own real
    working checkout (never an app-managed mirror this code force-resets) — its local `develop`
    branch can sit arbitrarily stale while `origin/develop` is fresh (refresh_remote_refs's
    `git fetch` only ever updates `origin/*`, never a human's own checked-out local branches).
    Comparing against the bare ref picked up the stale local one and pulled in ~290 files that
    were never part of the real change. `origin/<ref>` must be tried first."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)

    local = tmp_path / "local"
    _init_repo(local)
    _commit_file(local, "app.py", "print('v1')\n", "initial")
    subprocess.run(["git", "branch", "-M", "develop"], cwd=local, check=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=local, check=True)
    subprocess.run(["git", "push", "-q", "origin", "develop"], cwd=local, check=True)

    # A second clone pushes a *new* commit to origin/develop — origin advances, but `local`'s own
    # checked-out "develop" branch is never told to move (exactly what a real stale working copy
    # looks like; nothing here is a mock).
    pusher = tmp_path / "pusher"
    subprocess.run(["git", "clone", "-q", str(bare), str(pusher)], check=True)
    # The bare repo's HEAD points at a default branch name ("master"/"main") that was never
    # pushed (only "develop" was) — clone leaves nothing checked out, so a local tracking branch
    # for "develop" has to be created explicitly.
    subprocess.run(["git", "checkout", "-q", "-b", "develop", "origin/develop"], cwd=pusher, check=True)
    _commit_file(pusher, "unrelated.py", "print('unrelated change already on develop')\n", "advance develop")
    subprocess.run(["git", "push", "-q", "origin", "develop"], cwd=pusher, check=True)

    # The real feature branch is cut from the *advanced* develop and pushed too.
    subprocess.run(["git", "checkout", "-q", "-b", "feature-x"], cwd=pusher, check=True)
    _commit_file(pusher, "app.py", "print('v2')\n", "the actual change under review")
    subprocess.run(["git", "push", "-q", "origin", "feature-x"], cwd=pusher, check=True)

    subprocess.run(["git", "fetch", "-q", "--prune", "origin"], cwd=local, check=True)

    result = read_branch_diff(local, base_ref="develop", head_ref="feature-x")

    assert result.error is None
    assert result.changed_files == ["app.py"]  # not ["app.py", "unrelated.py"] from the stale local develop


def test_read_file_at_ref_returns_the_full_file_content_not_just_a_diff_hunk(tmp_path: Path):
    """ADR-0038: the deploy artifact needs the complete file, never a hunk — git_diff_reader's
    own read_branch_diff only ever returns hunks (see test_reads_a_real_branch_vs_branch_diff
    above); this is the separate function that fetches the whole thing."""
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "line 1\n" * 50 + "def add(a, b):\n    return a + b\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    _checkout_new_branch(repo, "feature-x")
    _commit_file(repo, "app.py", "line 1\n" * 50 + "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n", "add sub")
    head_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    content = read_file_at_ref(repo, head_sha, "app.py")

    assert content is not None
    assert content.count("line 1\n") == 50  # the untouched context lines a hunk would omit
    assert "def sub(a, b):" in content


def test_read_file_at_ref_returns_none_for_a_file_that_does_not_exist_at_that_ref(tmp_path: Path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "print('hi')\n", "initial")
    head_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    content = read_file_at_ref(repo, head_sha, "does-not-exist.py")

    assert content is None


def _make_repo_with_ticket_branches(tmp_path: Path) -> Path:
    """Mirrors the real client repository's naming convention
    (<Feature|Fix|Hotfix>/<author>/<version>/<ticket>) closely enough to exercise search_branches
    against something realistic, not just a toy branch name."""
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "app.py", "print('hi')\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    for branch in ("Feature/ana/APP_V1.0/R38465-on-develop", "Feature/ana/APP_V1.0/R12345-on-develop", "develop"):
        _checkout_new_branch(repo, branch)
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    return repo


def test_search_branches_matches_a_partial_ticket_number_case_insensitively(tmp_path: Path):
    repo = _make_repo_with_ticket_branches(tmp_path)

    matches = search_branches(repo, "38465")

    assert matches == ["Feature/ana/APP_V1.0/R38465-on-develop"]


def test_search_branches_returns_empty_list_for_no_match_or_blank_query(tmp_path: Path):
    repo = _make_repo_with_ticket_branches(tmp_path)

    assert search_branches(repo, "99999-does-not-exist") == []
    assert search_branches(repo, "   ") == []


def test_search_branches_never_raises_for_a_non_git_directory(tmp_path: Path):
    plain_dir = tmp_path / "not_a_repo"
    plain_dir.mkdir()

    assert search_branches(plain_dir, "38465") == []


def test_reads_a_diff_containing_bytes_invalid_in_the_windows_default_codepage(tmp_path: Path):
    """Real incident (2026-10-05): a real diff against a genuinely diverse repository crashed
    with `len(None)` deep inside read_branch_diff. Root cause: _run_git used plain `text=True`,
    which on Windows decodes subprocess output with locale.getpreferredencoding() (cp1252 here,
    never UTF-8) — byte 0x81 (undefined in cp1252) made that decode fail inside subprocess's own
    internal reader thread, which Python logs and swallows rather than raising normally, leaving
    `.stdout` silently None instead of a string. This diff deliberately contains that exact byte
    (not valid standalone UTF-8 either) to prove the fix (encoding="utf-8", errors="replace")
    degrades gracefully instead of reproducing that crash."""
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_bytes(repo, "legacy.txt", b"linha 1\n", "initial")
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    _checkout_new_branch(repo, "feature-x")
    _commit_bytes(repo, "legacy.txt", b"linha 1\nnome\x81sobrenome\n", "add byte invalid in cp1252")

    result = read_branch_diff(repo, base_ref="main", head_ref="feature-x")

    assert result.error is None
    assert result.diff_text != ""
    assert "legacy.txt" in result.changed_files


def test_read_file_at_ref_redacts_a_content_level_secret(tmp_path: Path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _commit_file(repo, "config.py", "DEBUG = True\nAWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n", "add aws key")
    head_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()

    content = read_file_at_ref(repo, head_sha, "config.py")

    assert content is not None
    assert "AKIAABCDEFGHIJKLMNOP" not in content
