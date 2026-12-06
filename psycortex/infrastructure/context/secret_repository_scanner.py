"""Módulo Scanner de Segredos: a full, non-LLM sweep of a repository for content-level secrets
(secret_scanner.py's regex patterns) — distinct from file_sampler.py's bounded, prompt-oriented
sampling (25 files / 20k chars, enough for a specialist's context window, not enough to honestly
claim "the whole repo was checked"). No AI call, no cost, runs in seconds — the free,
always-available counterpart to the LLM-driven Auditor (Módulo 09).

Reuses scan_limits.py's directory exclusion and file-size cap (same guards every other scanner
under this package shares) and sensitive_file_loader.py's filename check (a file plausibly named
like a secrets file is still never read here either — this module scans everything file_sampler.py
would skip for being outside its curated extension allow-list, not the files the filename check
already excludes for a documented, incident-driven reason).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from psycortex.infrastructure.context.scan_limits import MAX_FILES_SCANNED, is_excluded_dir, safe_read_text
from psycortex.infrastructure.context.secret_scanner import SecretMatch, find_secrets_in_text, load_secret_patterns
from psycortex.infrastructure.context.sensitive_file_loader import is_sensitive_filename, load_sensitive_file_patterns


@dataclass
class FileSecretFindings:
    file_path: str
    matches: list[SecretMatch] = field(default_factory=list)


@dataclass
class RepositorySecretScanResult:
    files_scanned: int
    findings: list[FileSecretFindings] = field(default_factory=list)


def scan_repository_for_secrets(repository_path: Path, max_files: int = MAX_FILES_SCANNED) -> RepositorySecretScanResult:
    """Never raises — an inaccessible/misconfigured repository degrades to an empty result, same
    contract as file_sampler.sample_file_contents. Unlike file_sampler.py, every text-decodable
    file is scanned regardless of extension (a secret can land in any text file, not just the
    curated set that's worth sampling into an LLM prompt) — the only files skipped entirely are
    ones sensitive_file_patterns.yaml flags by name and ones scan_limits.safe_read_text can't
    decode as text within its size cap (binaries, oversized files).
    """
    repository_path = Path(repository_path)
    if not repository_path.is_dir():
        return RepositorySecretScanResult(files_scanned=0)

    sensitive_patterns = load_sensitive_file_patterns()
    secret_patterns = load_secret_patterns()
    findings: list[FileSecretFindings] = []
    files_scanned = 0

    for root, dirnames, filenames in os.walk(repository_path):
        dirnames[:] = sorted(d for d in dirnames if not is_excluded_dir(d))
        if files_scanned >= max_files:
            break
        for filename in sorted(filenames):
            if files_scanned >= max_files:
                break
            if is_sensitive_filename(filename, sensitive_patterns):
                continue
            path = Path(root) / filename
            files_scanned += 1
            text = safe_read_text(path)
            if not text:
                continue
            matches = find_secrets_in_text(text, secret_patterns)
            if not matches:
                continue
            try:
                relative = path.relative_to(repository_path)
            except ValueError:
                relative = path
            findings.append(FileSecretFindings(file_path=relative.as_posix(), matches=matches))

    return RepositorySecretScanResult(files_scanned=files_scanned, findings=findings)
