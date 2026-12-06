"""Módulo 09 (Auditor, ADR-0011): a small, bounded file-content sampler — the one thing the
Context Engine's own summary (Módulo 07) deliberately doesn't provide. No AST, no semantic
filtering: reads a capped number of small text/source files verbatim, in traversal order, so a
specialist's audit prompt has literal source text to actually find issues in (e.g. a hardcoded
secret), not just a repository-level summary. Reuses scan_limits.py's guards so the same
exclusions/safety behavior as Módulo 07/08 applies here too.

Before sampling, every filename is also checked against sensitive_file_patterns.yaml
(is_sensitive_filename) — a file plausibly holding a real secret (appsettings*.json, .env*,
web.config, *.pfx/*.key/*.pem, anything named *secret*/*password*/*credential*) is skipped
entirely, never read, regardless of whether its extension would otherwise make it sampleable.

That filename check can't catch a secret hardcoded inside an otherwise ordinary file (a `.py`
with an inline API key), so every file that does get read is also passed through
secret_scanner.redact_secret_content before its text is added to the sample — content-level
detection, not just filename-level exclusion.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from psycortex.infrastructure.context.scan_limits import is_excluded_dir, safe_read_text
from psycortex.infrastructure.context.secret_scanner import load_secret_patterns, redact_secret_content
from psycortex.infrastructure.context.sensitive_file_loader import is_sensitive_filename, load_sensitive_file_patterns

logger = logging.getLogger(__name__)


@dataclass
class FileSampleResult:
    text: str
    # How many files actually got sampled — application/audit_service.py logs this to the new
    # code-access audit trail (application/code_access_log_service.py). Kept as a small
    # dataclass rather than changing `text`'s own return type to a tuple, so every existing
    # caller/test that only cares about the text stays simple (`.text`).
    files_sampled: int

_SAMPLEABLE_EXTENSIONS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rb", ".php", ".cs", ".cpp", ".c",
    ".h", ".rs", ".kt", ".swift", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".md", ".txt", ".sql", ".sh",
}
_SAMPLEABLE_FILENAMES = {".env", ".env.local", ".env.example", ".npmrc", "Dockerfile"}


def _is_sampleable(filename: str) -> bool:
    return filename in _SAMPLEABLE_FILENAMES or Path(filename).suffix in _SAMPLEABLE_EXTENSIONS


def sample_file_contents(repository_path: Path, max_files: int = 25, max_total_chars: int = 20000) -> FileSampleResult:
    """Never raises — an inaccessible/misconfigured repository degrades to an empty sample, same
    contract as ContextEngine.build_context. Deliberately dumb ordering (os.walk's own, sorted per
    directory for reproducibility) rather than any relevance ranking — this is a sample, not an
    index.
    """
    repository_path = Path(repository_path)
    if not repository_path.is_dir():
        return FileSampleResult(text="", files_sampled=0)

    blocks: list[str] = []
    total_chars = 0
    files_sampled = 0
    # Loaded once per call (not per file) — sensitive_file_patterns.yaml/secret_patterns.yaml are
    # tiny, but there's no reason to re-parse either on every one of up to max_files checks.
    sensitive_patterns = load_sensitive_file_patterns()
    secret_patterns = load_secret_patterns()

    for root, dirnames, filenames in os.walk(repository_path):
        dirnames[:] = sorted(d for d in dirnames if not is_excluded_dir(d))
        if files_sampled >= max_files or total_chars >= max_total_chars:
            break
        for filename in sorted(filenames):
            if files_sampled >= max_files or total_chars >= max_total_chars:
                break
            if not _is_sampleable(filename):
                continue
            # Checked before ANY read, and regardless of how the file matched _is_sampleable
            # above — a plausible secret must never reach a specialist prompt (2026-08-26 secret-
            # hardening pass, see sensitive_file_patterns.yaml).
            if is_sensitive_filename(filename, sensitive_patterns):
                continue
            path = Path(root) / filename
            text = safe_read_text(path)
            if not text:
                continue
            try:
                relative = path.relative_to(repository_path)
            except ValueError:
                relative = path
            text, matched_secrets = redact_secret_content(text, secret_patterns)
            if matched_secrets:
                logger.warning("file_sampler redacted content-level secret(s) in %s: %s", relative.as_posix(), matched_secrets)
            block = f"--- {relative.as_posix()} ---\n{text}"
            remaining = max_total_chars - total_chars
            if len(block) > remaining:
                block = block[:remaining]
            blocks.append(block)
            total_chars += len(block)
            files_sampled += 1

    return FileSampleResult(text="\n\n".join(blocks), files_sampled=files_sampled)
