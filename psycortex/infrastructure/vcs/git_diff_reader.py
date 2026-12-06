"""Reads a real branch-vs-branch diff from a local git checkout — the input for a git-diff code
review (application/code_review_service.py). Deliberately separate from
infrastructure/vcs/git_repository_source.py (which resolves *which* local path a project's
repository lives at, cloning if needed) — this module only ever runs `git diff` against a path
that's already resolved, and never raises: a diff that can't be read degrades to an empty,
clearly-marked result rather than failing the whole review.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from psycortex.domain.diff_context import is_ignored
from psycortex.infrastructure.context.secret_scanner import redact_secret_content
from psycortex.infrastructure.context.sensitive_file_loader import is_sensitive_filename, load_sensitive_file_patterns

logger = logging.getLogger(__name__)

# A diff is the whole point of this feature (unlike the README-excerpt-sized snippets Context
# Engine samples elsewhere), so the cap is generous — large enough for a substantial PR, still
# far short of a real model's context window. Truncating (rather than refusing) a diff that's
# bigger than this is a deliberate "degrade, don't block" choice: the Committee still gets to
# review whatever fits, clearly marked as partial, instead of the review failing outright.
_MAX_DIFF_CHARS = 60_000

# Real incident (2026-10-06): two real reviews compared a feature branch against the wrong
# base_ref (`main`, when the branch's own name said `-on-develop` — this repository's own
# convention for which base a branch was cut from). `main`/`develop` had drifted apart enough
# that the three-dot diff's merge-base landed years back, so the "diff" wasn't the feature's own
# change at all — it was almost the entire accumulated difference between two long-diverged
# lines (6845 files on one of the two, confirmed directly against the real repository; the actual
# diff against the correct base was 0 files). Checked right after the cheap `--name-only` call,
# *before* ever running the expensive full-content `git diff` below — refusing here means this
# module genuinely never computes "the whole repository's diff", only ever a real, reviewable
# change. See application/code_review_service.py's own _MAX_CHANGED_FILES_ALLOWED docstring for
# the user-facing error text this produces.
_MAX_CHANGED_FILES_ALLOWED = 500


@dataclass
class GitDiffResult:
    diff_text: str
    changed_files: list[str] = field(default_factory=list)
    omitted_sensitive_files: list[str] = field(default_factory=list)
    redacted_secret_patterns: list[str] = field(default_factory=list)
    truncated: bool = False
    error: str | None = None
    # Full SHA `head_ref` resolved to — what a later correction review uses as its default base.
    head_sha: str | None = None
    # PLANO-DIFSEC E3: the merge-base the three-dot diff compares against (the "versão de
    # destino"), and the changed files left out of the diff by ConfiguracaoReview.ArquivosIgnorados.
    merge_base_sha: str | None = None
    ignored_files: list[str] = field(default_factory=list)


def _git_env() -> dict[str, str]:
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


def _run_git_bytes(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[bytes] | None:
    """Like _run_git below, undecoded — for file content whose encoding (UTF-16, cp1252, UTF-8)
    only infrastructure/parsing/source_decoding.py decides."""
    git_binary = shutil.which("git")
    if git_binary is None:
        return None
    try:
        return subprocess.run(
            [git_binary, *args], cwd=cwd, capture_output=True, timeout=timeout, check=False, env=_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _run_git(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str] | None:
    git_binary = shutil.which("git")
    if git_binary is None:
        return None
    try:
        # GIT_TERMINAL_PROMPT=0 / GCM_INTERACTIVE=never: every call here is local (diff/show/
        # branch against an already-fetched checkout), but see infrastructure/vcs/
        # git_repository_source.py:_non_interactive_git_env for the real incident this guards
        # against — a credential-helper-triggered interactive prompt can hang a subprocess call
        # well past its own `timeout`, so this is cheap insurance even where network access isn't
        # expected today.
        env = _git_env()
        # Real incident (2026-10-05): a real diff against this client's actual repository crashed
        # with `diff_text=None` deep inside read_branch_diff, traced to a UnicodeDecodeError in a
        # *background* thread subprocess spawns internally to drain stdout/stderr (`text=True`
        # alone decodes using locale.getpreferredencoding() — cp1252 on this Windows machine, not
        # UTF-8). That thread's exception never reaches this function as a normal Python
        # exception — Python just logs it and leaves `.stdout`/`.stderr` as None, so the crash
        # only surfaces later, confusingly, as `len(None)`. A real git diff over genuinely diverse
        # file content (mixed encodings, binary-ish bytes) can always contain something cp1252
        # can't decode. `errors="replace"` degrades gracefully (loses fidelity on the undecodable
        # byte, never crashes the whole diff read) instead of failing silently in a thread no one
        # is watching.
        return subprocess.run(
            [git_binary, *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def read_branch_diff(
    repository_path: Path, base_ref: str, head_ref: str, ignored_patterns: list[str] | None = None,
) -> GitDiffResult:
    """Three-dot diff (`base...head`) — the same "what would actually be merged" comparison
    GitHub/GitLab show on a pull request, based on the merge-base of the two branches rather than
    their raw tips. Any file matching sensitive_file_patterns.yaml is excluded from the diff
    itself (not just flagged) before it's ever built into a prompt — same contract
    file_sampler.py already enforces for the Auditor/Context Engine, applied here too since a
    diff can just as easily touch a secrets file as any other sampled content. That's a filename-
    level check only, so whatever diff text remains is also scanned/redacted at the content level
    (secret_scanner.redact_secret_content) — an inline secret added to an otherwise ordinary file
    would sail straight past the filename check but not this.

    `ignored_patterns` (ConfiguracaoReview.ArquivosIgnorados, PLANO-DIFSEC E3): files matching
    them stay in `changed_files` — they are still part of the change and still deployed — but
    never reach the diff text, so no reviewer reads them.
    """
    repository_path = Path(repository_path)
    if not repository_path.is_dir() or not (repository_path / ".git").exists():
        return GitDiffResult(diff_text="", error=f"'{repository_path}' não é um repositório git que este servidor consegue ler.")

    if shutil.which("git") is None:
        return GitDiffResult(diff_text="", error="git não está instalado/disponível neste servidor.")

    resolved: dict[str, str] = {}
    shas: dict[str, str] = {}
    for ref in (base_ref, head_ref):
        found = None
        # Real incident (2026-10-07): for a `repository_path`-configured project (a human's own
        # real working checkout, e.g. `C:\GIT` — never an app-managed mirror this code resets),
        # trying the bare ref *first* picked up a local branch of the same name that was weeks
        # stale relative to `origin/<ref>` (confirmed directly: local `develop` and `origin/
        # develop` pointed at different commits) — refresh_remote_refs's `git fetch` only ever
        # updates `origin/*`, never a human's own checked-out local branches, so a same-named
        # local branch can silently be arbitrarily out of date. A review demand compared against
        # the stale local branch picked up ~290 files that were never part of the real change.
        # `origin/<ref>` is tried *first* now — it's always what a fetch just made fresh — with
        # the bare name only as a fallback (a local-only branch never pushed, or a checkout with
        # no "origin" remote at all).
        for candidate in (f"origin/{ref}", ref):
            verify = _run_git(["rev-parse", "--verify", f"{candidate}^{{commit}}"], cwd=repository_path)
            if verify is not None and verify.returncode == 0:
                found = candidate
                shas[ref] = verify.stdout.strip()
                break
        if found is None:
            return GitDiffResult(
                diff_text="",
                error=f"A referência '{ref}' não existe neste repositório (tentei '{ref}' e 'origin/{ref}').",
            )
        resolved[ref] = found

    base_resolved, head_resolved = resolved[base_ref], resolved[head_ref]
    diff_range = f"{base_resolved}...{head_resolved}"

    names_result = _run_git(["diff", "--name-only", diff_range], cwd=repository_path)
    # names_result.stdout is None is the same failure class as the UnicodeDecodeError incident
    # _run_git's own docstring describes (a decode crash inside subprocess's internal reader
    # thread never reaches here as a raised exception, just leaves .stdout as None) — checked
    # defensively even though the encoding= fix there should prevent it now, since this module
    # promises "never raises" and already broke that promise once on real repository content.
    if names_result is None or names_result.returncode != 0 or names_result.stdout is None:
        return GitDiffResult(diff_text="", error=f"Não foi possível comparar '{diff_range}'.")
    changed_files = [line for line in names_result.stdout.splitlines() if line.strip()]

    if len(changed_files) > _MAX_CHANGED_FILES_ALLOWED:
        # Deliberately returns before the expensive full-content `git diff` below ever runs —
        # the whole point of this check existing here rather than one layer up.
        return GitDiffResult(
            diff_text="", changed_files=changed_files,
            error=(
                f"A comparação entre '{head_ref}' e '{base_ref}' toca {len(changed_files)} arquivos — "
                "muito provavelmente as duas branches não compartilham histórico recente e 'base_ref' está "
                "errado (ex.: comparar contra 'main' quando o próprio nome da branch, com o sufixo "
                "'-on-develop'/'-on-hotfix', já diz contra o que ela deveria ser comparada). Verifique o "
                "caminho correto antes de tentar novamente; nenhum especialista foi chamado para esta "
                "comparação."
            ),
        )

    patterns = load_sensitive_file_patterns()
    omitted = [f for f in changed_files if is_sensitive_filename(Path(f).name, patterns)]
    ignored = [f for f in changed_files if f not in omitted and is_ignored(f, ignored_patterns or [])]
    merge_base_sha = merge_base(repository_path, base_resolved, head_resolved)

    diff_args = ["diff", diff_range, "--"]
    if omitted or ignored:
        # git pathspec semantics: an exclude-only pathspec set matches nothing — a positive "."
        # (everything) must come first, then each exclude narrows it back down.
        diff_args += ["."] + [f":(exclude,literal){f}" for f in omitted + ignored]
    diff_result = _run_git(diff_args, cwd=repository_path, timeout=60)
    if diff_result is None or diff_result.returncode != 0 or diff_result.stdout is None:
        return GitDiffResult(diff_text="", changed_files=changed_files, omitted_sensitive_files=omitted, error="Não foi possível ler o conteúdo do diff.")

    diff_text, redacted_patterns = redact_secret_content(diff_result.stdout)

    truncated = len(diff_text) > _MAX_DIFF_CHARS
    if truncated:
        diff_text = diff_text[:_MAX_DIFF_CHARS] + "\n\n... [diff truncado: excedeu o limite de tamanho] ..."

    if omitted:
        logger.info("git diff base=%s head=%s omitted sensitive files=%s", base_ref, head_ref, omitted)
    if redacted_patterns:
        logger.warning("git diff base=%s head=%s redacted content-level secret(s): %s", base_ref, head_ref, redacted_patterns)

    return GitDiffResult(
        diff_text=diff_text, changed_files=changed_files, omitted_sensitive_files=omitted,
        redacted_secret_patterns=redacted_patterns, truncated=truncated, head_sha=shas[head_ref],
        merge_base_sha=merge_base_sha, ignored_files=ignored,
    )


# --- PLANO-DIFSEC E3: the diff file by file, for application/diff_analysis_service.py ---------

@dataclass
class ChangedFile:
    status: str  # A, M, D, R (renamed; C copies are read as A)
    caminho: str  # the PR path (the old one for D)
    caminho_anterior: str | None = None  # R only


def merge_base(repository_path: Path, base: str, head: str) -> str | None:
    result = _run_git(["merge-base", base, head], cwd=Path(repository_path))
    if result is None or result.returncode != 0 or not result.stdout:
        return None
    return result.stdout.strip() or None


def read_name_status(repository_path: Path, base_sha: str, head_sha: str) -> list[ChangedFile] | None:
    """`git diff --name-status -M` between two commits. None when git can't answer."""
    result = _run_git(
        ["-c", "core.quotepath=false", "diff", "--name-status", "-M", "-z", base_sha, head_sha],
        cwd=Path(repository_path), timeout=60,
    )
    if result is None or result.returncode != 0 or result.stdout is None:
        return None
    fields = result.stdout.split("\0")
    changed: list[ChangedFile] = []
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i][:1]
        if status in ("R", "C"):
            old, new = fields[i + 1], fields[i + 2]
            changed.append(ChangedFile("R", new, old) if status == "R" else ChangedFile("A", new))
            i += 3
        else:
            changed.append(ChangedFile("M" if status not in ("A", "D") else status, fields[i + 1]))
            i += 2
    return changed


def read_file_diff(
    repository_path: Path, base_sha: str, head_sha: str, changed: ChangedFile, context_lines: int,
) -> str | None:
    """`git diff -U<context_lines>` of one file (rename-aware). Bytes decoded as UTF-8 with
    replacement: only the line numbers and the +/- markers matter here — the text the parsers
    read comes from read_blob. None when git can't answer."""
    paths = [changed.caminho_anterior, changed.caminho] if changed.caminho_anterior else [changed.caminho]
    result = _run_git_bytes(
        ["-c", "core.quotepath=false", "diff", f"-U{context_lines}", "-M", base_sha, head_sha, "--", *paths],
        cwd=Path(repository_path), timeout=60,
    )
    if result is None or result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace")


def read_blob(repository_path: Path, ref: str, file_path: str) -> bytes | None:
    """The file's raw bytes at `ref`; None when it doesn't exist there."""
    result = _run_git_bytes(["show", f"{ref}:{file_path}"], cwd=Path(repository_path), timeout=30)
    if result is None or result.returncode != 0:
        return None
    return result.stdout


def grep_files_at_ref(repository_path: Path, ref: str, extended_regex: str, pathspec: str) -> list[str] | None:
    """Paths at `ref` with a line matching `extended_regex` (case-insensitive). Binary-looking
    files — UTF-16 among them — are skipped by git; the caller covers them some other way."""
    result = _run_git(
        ["-c", "core.quotepath=false", "grep", "-l", "-i", "-I", "-E", "-e", extended_regex, ref, "--", pathspec],
        cwd=Path(repository_path), timeout=90,
    )
    if result is None or result.returncode not in (0, 1) or result.stdout is None:
        return None
    prefix = f"{ref}:"
    return [line[len(prefix):] if line.startswith(prefix) else line for line in result.stdout.splitlines() if line.strip()]


def search_branches(repository_path: Path, query: str, limit: int = 25) -> list[str]:
    """Branch names (local and remote-tracking) whose name contains `query` (case-insensitive
    substring) — the "find my ticket's branch" search behind the git-diff review screen, for a
    repository whose branches are named <Feature|Fix|Hotfix>/<author>/<version>/<ticket>, too
    numerous and inconsistent to expect a human to type exactly. Returns the bare name
    (`origin/` prefix stripped, `remotes/` already gone via --format) — read_branch_diff above
    already tries "<ref>" then "origin/<ref>" when resolving, so the bare name alone is always
    enough to use directly as base_ref/head_ref. A branch that exists both locally and on
    origin is returned once. Never raises: an empty/blank query, a missing git binary, or an
    invalid repository path all degrade to an empty list, same contract as the rest of this
    module.
    """
    repository_path = Path(repository_path)
    query = query.strip().lower()
    if not query or not repository_path.is_dir() or not (repository_path / ".git").exists() or shutil.which("git") is None:
        return []

    result = _run_git(["branch", "-a", "--format=%(refname:short)"], cwd=repository_path)
    if result is None or result.returncode != 0 or result.stdout is None:
        return []

    seen: set[str] = set()
    matches: list[str] = []
    for line in result.stdout.splitlines():
        name = line.strip()
        if not name or name in ("origin/HEAD",) or name.endswith("/HEAD"):
            continue
        bare = name[len("origin/"):] if name.startswith("origin/") else name
        if query not in bare.lower() or bare in seen:
            continue
        seen.add(bare)
        matches.append(bare)
        if len(matches) >= limit:
            break
    return matches


def list_files_at_ref(repository_path: Path, ref: str) -> list[str]:
    """Every file path in the tree at `ref` (`git ls-tree -r`) — how application/
    review_material_service.py finds the definition of an object a diff only mentions by name.
    Never raises: any failure is an empty list."""
    repository_path = Path(repository_path)
    if not repository_path.is_dir() or shutil.which("git") is None:
        return []
    result = _run_git(["-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", ref], cwd=repository_path, timeout=60)
    if result is None or result.returncode != 0 or result.stdout is None:
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


def grep_at_ref(repository_path: Path, ref: str, extended_regex: str) -> list[tuple[str, int, str]] | None:
    """(path, line number, line text) for every line in the tree at `ref` matching
    `extended_regex` (`git grep -E`, binary files skipped). None when the search itself could not
    run — which the caller must never read as "no matches". Never raises."""
    repository_path = Path(repository_path)
    if not repository_path.is_dir() or shutil.which("git") is None:
        return None
    result = _run_git(
        ["-c", "core.quotepath=false", "grep", "-n", "-I", "-E", "-e", extended_regex, ref], cwd=repository_path, timeout=90,
    )
    # git grep exits 1 for "no matches" — a real answer, unlike any other non-zero code.
    if result is None or result.returncode not in (0, 1) or result.stdout is None:
        return None
    matches: list[tuple[str, int, str]] = []
    for line in result.stdout.splitlines():
        parts = line.split(":", 3)  # <ref>:<path>:<line number>:<text>
        if len(parts) == 4 and parts[2].isdigit():
            matches.append((parts[1], int(parts[2]), parts[3]))
    return matches


def read_file_at_ref(repository_path: Path, ref: str, file_path: str) -> str | None:
    """The full content of `file_path` as it exists at `ref` (in practice always a pinned commit
    SHA — GitDiffResult.head_sha — never a branch name that could move) via `git show <ref>:
    <path>`. Returns None if the file doesn't exist at that ref (deleted between base and head —
    nothing to materialize for it) or the read otherwise fails; never raises — same "degrade,
    don't block" contract as read_branch_diff. Secret-redacted the same way a diff already is,
    since this is the content that actually gets written to disk and later deployed."""
    repository_path = Path(repository_path)
    if not repository_path.is_dir() or shutil.which("git") is None:
        return None
    result = _run_git(["show", f"{ref}:{file_path}"], cwd=repository_path, timeout=30)
    if result is None or result.returncode != 0 or result.stdout is None:
        return None
    content, redacted_patterns = redact_secret_content(result.stdout)
    if redacted_patterns:
        logger.warning("git show ref=%s path=%s redacted content-level secret(s): %s", ref, file_path, redacted_patterns)
    return content
