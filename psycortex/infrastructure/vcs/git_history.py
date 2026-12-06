"""Read-only git plumbing over a local checkout's history, for the golden set (PLANO-DIFSEC E1):
diffs between two exact commits and file contents at a commit. Separate from git_diff_reader.py,
which reads branch-vs-branch diffs for a live review and caps/redacts them for an LLM — here the
consumer is deterministic analysis, which needs every added line with its real line number.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class GitHistoryError(RuntimeError):
    pass


def run_git(repo: Path, args: list[str], timeout: int = 120) -> str:
    git_binary = shutil.which("git")
    if git_binary is None:
        raise GitHistoryError("git não encontrado no PATH")
    result = subprocess.run(
        [git_binary, "-c", f"safe.directory={repo.as_posix()}", "-c", "core.quotepath=off", *args],
        cwd=repo, capture_output=True, timeout=timeout, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise GitHistoryError(f"git {' '.join(args[:3])} falhou: {result.stderr.strip()[:500]}")
    return result.stdout


@dataclass
class FileDiff:
    path: str
    # True when the file doesn't exist on the base side (`new file mode` / `--- /dev/null`).
    added_file: bool = False
    deleted_file: bool = False
    # New-side line number -> text, for every `+` line.
    added_lines: dict[int, str] = field(default_factory=dict)


def parse_unified_diff(diff_text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    current: FileDiff | None = None
    new_line = 0
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            # "diff --git a/<path> b/<path>" — the b/ side is the path after the change.
            match = re.match(r"^diff --git a/(.*) b/(.*)$", raw)
            current = FileDiff(path=match.group(2) if match else raw[len("diff --git "):])
            files.append(current)
            continue
        if current is None:
            continue
        if raw.startswith("new file mode") or raw == "--- /dev/null":
            current.added_file = True
        elif raw.startswith("deleted file mode") or raw == "+++ /dev/null":
            current.deleted_file = True
        elif raw.startswith("+++ b/"):
            current.path = raw[len("+++ b/"):]
        elif raw.startswith("@@"):
            match = _HUNK_HEADER.match(raw)
            new_line = int(match.group(1)) if match else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            current.added_lines[new_line] = raw[1:]
            new_line += 1
        elif raw.startswith(" "):
            new_line += 1
        # "-" lines and "\ No newline at end of file" don't advance the new side.
    return files


def diff_between(repo: Path, base: str, head: str) -> list[FileDiff]:
    """Two-dot diff between two exact commits (a golden case pins both), no context lines."""
    return parse_unified_diff(run_git(repo, ["diff", "--no-color", "--no-ext-diff", "-U0", "--no-renames", base, head]))


def show_file(repo: Path, commit: str, path: str) -> str | None:
    try:
        return run_git(repo, ["show", f"{commit}:{path}"])
    except GitHistoryError:
        return None


def resolve_commit(repo: Path, ref: str) -> str:
    return run_git(repo, ["rev-parse", "--verify", f"{ref}^{{commit}}"]).strip()


@dataclass
class CommitInfo:
    sha: str
    parent: str | None
    subject: str
    date: str


def list_commits(repo: Path, pathspecs: list[str], extra_args: list[str] | None = None, limit: int | None = None) -> list[CommitInfo]:
    """Non-merge commits on any ref touching `pathspecs`, newest first."""
    args = ["log", "--all", "--no-merges", "--format=%H%x1f%P%x1f%ad%x1f%s", "--date=short"]
    if limit:
        args.append(f"-n{limit}")
    args += (extra_args or []) + ["--", *pathspecs]
    commits = []
    for line in run_git(repo, args, timeout=600).splitlines():
        parts = line.split("\x1f")
        if len(parts) != 4:
            continue
        sha, parents, date, subject = parts
        commits.append(CommitInfo(sha=sha, parent=(parents.split() or [None])[0], subject=subject, date=date))
    return commits
