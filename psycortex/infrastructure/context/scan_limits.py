"""Shared filesystem-scan safety guards, used by every scanner under infrastructure/context/
(FilesystemContextEngine — Módulo 07 — and the structural graph extractor — Módulo 08).

Kept in one place so every scanner enforces the same exclusions/limits identically, rather than
each maintaining its own (slightly drifting) copy of "what's noise/sensitive to skip."
"""

from __future__ import annotations

from pathlib import Path

# Directories that are either noise (build output, caches, dependency trees) or a security
# concern (never worth scanning) — pruned from traversal entirely, not just filtered afterward.
EXCLUDED_DIRS = {
    ".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build",
    ".idea", ".vscode", "target", "bin", "obj", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    # Secret-hardening pass (2026-08-26, before the first external-client audit run): pruned from
    # traversal entirely for every scanner that shares this set (FilesystemContextEngine's own
    # walk AND file_sampler.py's, via is_excluded_dir below) — ".vs" is Visual Studio's per-user
    # solution cache (can contain cached credentials/connection strings), "secrets" is the .NET
    # `dotnet user-secrets`/Secret Manager convention (its whole purpose is holding local secrets
    # outside source control, e.g. %APPDATA%/Microsoft/UserSecrets — never worth sampling).
    ".vs", "secrets",
}
MAX_FILES_SCANNED = 2000
MAX_FILE_READ_BYTES = 200_000


def is_excluded_dir(dir_name: str) -> bool:
    return dir_name in EXCLUDED_DIRS or dir_name.endswith("egg-info")


def safe_read_text(path: Path, max_bytes: int = MAX_FILE_READ_BYTES) -> str | None:
    try:
        if path.stat().st_size > max_bytes:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
