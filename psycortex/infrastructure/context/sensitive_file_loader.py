"""Loads the configurable sensitive-filename exclusion list (sensitive_file_patterns.yaml) used
by file_sampler.py before any file's content is ever read for sampling. Plain data, not Python —
same "edit the file, no redeploy needed" rationale as infrastructure/llm/model_tiers.yaml.
"""

from __future__ import annotations

import fnmatch
from pathlib import Path

import yaml

_DEFAULT_PATH = Path(__file__).parent / "sensitive_file_patterns.yaml"


def load_sensitive_file_patterns(path: Path | None = None) -> list[str]:
    """A missing file degrades to an empty pattern list (never an error) — same "missing config
    means no override" contract infrastructure/llm/model_tier_loader.py already uses, though in
    practice the shipped default file always exists."""
    target = path or _DEFAULT_PATH
    if not target.exists():
        return []
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    return list(data.get("patterns", []) or [])


def is_sensitive_filename(filename: str, patterns: list[str]) -> bool:
    """Case-insensitive fnmatch against the bare filename — never the full path (directory-level
    exclusion is scan_limits.EXCLUDED_DIRS's job, not this function's)."""
    lowered = filename.lower()
    return any(fnmatch.fnmatch(lowered, pattern.lower()) for pattern in patterns)
