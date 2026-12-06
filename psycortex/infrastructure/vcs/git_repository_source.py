"""Módulo 14 (Integrações): resolves a Project's configured repository — local path, GitHub, or
Azure DevOps — to a real local Path. This is the only seam that changes; ContextEngine/
file_sampler/structural_graph_extractor keep consuming a plain Path exactly as before, unaware
of where it came from. See docs/decisions/0024-azure-devops-repository-source.md.
"""

from __future__ import annotations

import base64
import logging
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from psycortex.domain.entities import Project

logger = logging.getLogger(__name__)

_CLONE_TIMEOUT_SECONDS = 120
_FETCH_TIMEOUT_SECONDS = 60
_RESET_TIMEOUT_SECONDS = 30
_MAX_ERROR_CHARS = 500


def _non_interactive_git_env() -> dict[str, str]:
    """Real incident (2026-10-05): a checkout whose `credential.helper` is Git Credential
    Manager (the Windows default) made the "bare fetch" below hang indefinitely — this process
    runs as a Windows Service with no interactive session, so GCM's own interactive/device-code
    flow never completes, and it never falls through to this class's own PAT-based retry either.
    Worse, once that grandchild process is spawned, Python's own `subprocess.run(timeout=...)`
    does not reliably bound it: killing the direct `git` child leaves `git-credential-manager`
    (and whatever it spawns) alive and still holding the inherited stdout/stderr pipe handles,
    so `communicate()` can hang past the timeout waiting for a pipe that only closes when every
    process holding it exits — confirmed on this exact machine: multiple orphaned
    `git`/`git-credential-manager`/`git-remote-https` processes, still running minutes after the
    request that spawned them had long since timed out from the caller's side.

    Fix: never let git decide it needs an interactive credential in the first place.
    `GIT_TERMINAL_PROMPT=0` disables git's own plain prompt; `GCM_INTERACTIVE=never` is GCM's own
    documented switch to fail fast instead of prompting, while still using an already-cached/
    valid credential if one exists — preserving the "bare fetch works for a checkout with its
    own already-configured credential" case this function's caller relies on, just without the
    hang when that credential isn't actually usable non-interactively.
    """
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


def _clean_git_error(stderr: str) -> str:
    """git's own stderr, trimmed to its last few non-empty lines (the specific "fatal: ..."/
    "remote: ..." diagnostic is almost always there, not in the boilerplate above it) — never
    includes the auth header's value (passed via `-c http.extraheader=...`, which git does not
    echo back on failure), only ever the URL the caller already knows and git's own diagnostic
    text."""
    lines = [line.strip() for line in stderr.strip().splitlines() if line.strip()]
    if not lines:
        return "git retornou um erro sem detalhes."
    return " | ".join(lines[-3:])[:_MAX_ERROR_CHARS]


class GitBackedRepositorySource:
    """The only concrete RepositorySource. Handles every case the Protocol covers in one class,
    not swappable strategies selected globally: which case applies is decided per-project by
    which field is set (github_repo takes precedence over repository_path when both are set),
    never by a platform-wide switch — unlike AIProvider's ADR-0012 selection, a global choice
    wouldn't make sense here since a platform can have projects on different hosts at once.

    `github_repo` (the Project field name predates Azure DevOps support and wasn't renamed — a
    schema/API rename buys nothing a docstring doesn't) accepts two shapes, told apart by whether
    it parses as an absolute URL:
      - "owner/repo" (no scheme) -> GitHub, cloned via url_template, authenticated with
        github_token as an `x-access-token` bearer header.
      - a full "https://..." URL (any host — Azure DevOps's `https://dev.azure.com/{org}/{project}/_git/{repo}`
        is the motivating case) -> cloned as-is, authenticated with azure_devops_pat as an empty-
        username Basic header when the host is *.dev.azure.com or *.visualstudio.com, unauthenticated
        otherwise (a public repo on some other host still works; a private one just needs no token
        this class knows how to produce yet).
    """

    def __init__(
        self,
        cache_dir: Path,
        github_token: str = "",
        azure_devops_pat: str = "",
        url_template: str = "https://github.com/{repo}.git",
    ):
        self._cache_dir = Path(cache_dir)
        self._github_token = github_token
        self._azure_devops_pat = azure_devops_pat
        self._url_template = url_template

    def fetch_local_path(self, project: Project) -> Path | None:
        path, _error = self._resolve(project)
        return path

    def check_connection(self, project: Project) -> tuple[Path | None, str | None]:
        """Diagnostic counterpart to fetch_local_path, for Settings UI feedback only — never
        called from the pipeline itself, which must keep degrading to a bare None (a demand run
        can't surface this to anyone; a person looking at the Settings page can). Same resolution
        logic, but returns *why* on failure instead of discarding it."""
        return self._resolve(project)

    def _resolve(self, project: Project) -> tuple[Path | None, str | None]:
        if project.github_repo:
            return self._sync_remote_clone(project)
        if project.repository_path:
            path = Path(project.repository_path)
            if path.is_dir():
                return path, None
            return None, f"Caminho local não encontrado (ou não é uma pasta): {project.repository_path}"
        return None, "Nenhum repositório configurado. Preencha o caminho local ou a URL remota."

    def refresh_remote_refs(self, repository_path: Path) -> None:
        """Best-effort `git fetch --prune origin` against an *already-existing* local checkout —
        used by application/code_review_service.py before reading a branch-vs-branch diff, so a
        branch/tag pushed after the checkout's last sync (or, for a pre-existing checkout this
        class never cloned itself — e.g. a project.repository_path pointing at someone's own
        working copy — never synced at all) still resolves without a human fetching it by hand.

        Tries a bare fetch first (works for a checkout with its own already-configured
        credential — SSH key, Windows Credential Manager, a git credential helper — that this
        class knows nothing about and must not override), then falls back to this instance's own
        github_token/azure_devops_pat against the checkout's actual `origin` URL. Never raises,
        never reports its own failure — a stale-but-still-usable local state is strictly better
        than blocking the diff read on network/auth trouble here; the ref-resolution step right
        after this is what actually reports "not found" if it comes to that.
        """
        git_binary = shutil.which("git")
        if git_binary is None or not (repository_path / ".git").exists():
            return

        git_env = _non_interactive_git_env()
        # encoding="utf-8", errors="replace" (not plain text=True): see git_diff_reader.py:
        # _run_git's own comment for the real incident — text=True alone decodes subprocess
        # output with locale.getpreferredencoding() (cp1252 on this machine), and a decode
        # failure happens in a background thread subprocess.run never surfaces as a normal
        # exception, just silently leaves .stdout/.stderr as None.
        bare = subprocess.run(
            [git_binary, "-C", str(repository_path), "fetch", "--prune", "origin"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=_FETCH_TIMEOUT_SECONDS, check=False, env=git_env,
        )
        if bare.returncode == 0:
            return
        logger.info("repository_path=%s bare fetch failed, trying with a stored token: %s", repository_path, _clean_git_error(bare.stderr))

        if not (self._github_token or self._azure_devops_pat):
            return
        origin_url = subprocess.run(
            [git_binary, "-C", str(repository_path), "remote", "get-url", "origin"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10, check=False, env=git_env,
        )
        if origin_url.returncode != 0:
            return
        _url, extra_header_args = self._clone_url_and_auth_header(origin_url.stdout.strip())
        if not extra_header_args:
            return
        authed = subprocess.run(
            [git_binary, *extra_header_args, "-C", str(repository_path), "fetch", "--prune", "origin"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=_FETCH_TIMEOUT_SECONDS, check=False, env=git_env,
        )
        if authed.returncode != 0:
            logger.info("repository_path=%s authenticated fetch also failed: %s", repository_path, _clean_git_error(authed.stderr))

    def _is_azure_devops_host(self, host: str) -> bool:
        host = host.lower()
        return host == "dev.azure.com" or host.endswith(".visualstudio.com")

    def _clone_url_and_auth_header(self, repo_ref: str) -> tuple[str, list[str]]:
        parsed = urlparse(repo_ref)
        if parsed.scheme in ("http", "https"):
            # A full URL — Azure DevOps (or any other host) — used exactly as given.
            if self._is_azure_devops_host(parsed.hostname or "") and self._azure_devops_pat:
                # Azure DevOps convention: empty username, PAT as the password.
                token_b64 = base64.b64encode(f":{self._azure_devops_pat}".encode()).decode()
                return repo_ref, ["-c", f"http.extraheader=AUTHORIZATION: basic {token_b64}"]
            return repo_ref, []

        # No scheme -> GitHub "owner/repo" shorthand, today's only non-URL shape.
        url = self._url_template.format(repo=repo_ref)
        if self._github_token:
            token_b64 = base64.b64encode(f"x-access-token:{self._github_token}".encode()).decode()
            return url, ["-c", f"http.extraheader=AUTHORIZATION: basic {token_b64}"]
        return url, []

    def _sync_remote_clone(self, project: Project) -> tuple[Path | None, str | None]:
        git_binary = shutil.which("git")
        if git_binary is None:
            error = "git não está instalado ou não está no PATH desta máquina."
            logger.warning("project=%s repository sync skipped: %s", project.slug, error)
            return None, error

        dest = self._cache_dir / project.slug
        # Auth is passed as a one-off -c flag, never embedded in the URL — a URL-embedded token
        # would persist at rest in the clone's .git/config; this header never gets written there.
        url, extra_header_args = self._clone_url_and_auth_header(project.github_repo)
        git_env = _non_interactive_git_env()

        try:
            if (dest / ".git").is_dir():
                fetch = subprocess.run(
                    [git_binary, *extra_header_args, "-C", str(dest), "fetch", "--depth", "1", "origin"],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=_FETCH_TIMEOUT_SECONDS, check=False, env=git_env,
                )
                if fetch.returncode != 0:
                    error = _clean_git_error(fetch.stderr)
                    logger.warning("project=%s repository fetch failed: %s", project.slug, error)
                    return None, error
                reset = subprocess.run(
                    [git_binary, "-C", str(dest), "reset", "--hard", "FETCH_HEAD"],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=_RESET_TIMEOUT_SECONDS, check=False, env=git_env,
                )
                if reset.returncode != 0:
                    error = _clean_git_error(reset.stderr)
                    logger.warning("project=%s repository reset failed: %s", project.slug, error)
                    return None, error
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                clone = subprocess.run(
                    [git_binary, *extra_header_args, "clone", "--depth", "1", url, str(dest)],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=_CLONE_TIMEOUT_SECONDS, check=False, env=git_env,
                )
                if clone.returncode != 0:
                    # Don't leave a broken partial clone behind — it would permanently block
                    # every future call for this project (fetch against a broken repo also fails).
                    shutil.rmtree(dest, ignore_errors=True)
                    error = _clean_git_error(clone.stderr)
                    logger.warning("project=%s repository clone failed (url=%s): %s", project.slug, url, error)
                    return None, error
        except subprocess.TimeoutExpired:
            error = f"Tempo esgotado tentando conectar ao repositório (>{_CLONE_TIMEOUT_SECONDS}s)."
            logger.warning("project=%s repository sync timed out", project.slug)
            return None, error
        except OSError as exc:
            logger.warning("project=%s repository sync failed: %s", project.slug, exc)
            return None, str(exc)

        return dest, None
