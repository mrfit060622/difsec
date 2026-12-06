"""Content-level secret detection — the counterpart to sensitive_file_loader.py's filename-based
exclusion. That module only ever asks "is this filename plausibly a secrets file", so a real
secret hardcoded inside an ordinary source file (a `.py` with `API_KEY = "sk-..."`, a `.yaml`
with an inline connection string) sails straight through it. This module scans the *text* itself,
against a small set of named regexes (secret_patterns.yaml — plain data, so a new pattern can be
added without a code change), and redacts any match before the text is ever built into a prompt.

Redaction, never a hard block, and never raises: the same "degrade, don't fail the caller"
contract file_sampler.py/git_diff_reader.py already follow. Callers get back which pattern
*names* matched (for logging/audit-trail purposes) — never the matched value itself, so the
secret is never persisted anywhere just to prove it was caught.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

_DEFAULT_PATH = Path(__file__).parent / "secret_patterns.yaml"
_REDACTION_MARKER = "«SEGREDO_REDIGIDO:{name}»"


def load_secret_patterns(path: Path | None = None) -> list[tuple[str, re.Pattern[str]]]:
    """A missing file degrades to an empty pattern list (never an error) — same "missing config
    means no override" contract sensitive_file_loader.py/model_tier_loader.py already use. A
    single entry whose regex fails to compile is skipped rather than aborting the whole file, so
    one bad edit to the YAML can't silently disable every other pattern."""
    target = path or _DEFAULT_PATH
    if not target.exists():
        return []
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for entry in data.get("patterns", []) or []:
        name, pattern = entry.get("name"), entry.get("pattern")
        if not name or not pattern:
            continue
        try:
            compiled.append((name, re.compile(pattern)))
        except re.error:
            continue
    return compiled


def redact_secret_content(text: str, patterns: list[tuple[str, re.Pattern[str]]] | None = None) -> tuple[str, list[str]]:
    """Returns (redacted_text, matched_pattern_names). `patterns` is loaded fresh each call when
    omitted — pass an already-loaded list (load_secret_patterns() called once) when scanning many
    files/diffs in a loop, to avoid re-parsing the tiny YAML file per item."""
    if not text:
        return text, []
    active_patterns = patterns if patterns is not None else load_secret_patterns()
    matched: list[str] = []
    for name, compiled in active_patterns:
        text, count = compiled.subn(_REDACTION_MARKER.format(name=name), text)
        if count:
            matched.append(name)
    return text, matched


@dataclass
class SecretMatch:
    """Where a secret pattern matched — never the matched value itself, same contract as
    redact_secret_content's returned pattern names. Used by the standalone, whole-repository
    scan (infrastructure/context/secret_repository_scanner.py), which needs a location to show
    the user, not a prompt-safe text to hand to an LLM."""

    pattern_name: str
    line_number: int


def find_secrets_in_text(text: str, patterns: list[tuple[str, re.Pattern[str]]] | None = None) -> list[SecretMatch]:
    """Same patterns/semantics as redact_secret_content, reporting location instead of redacting.
    Line numbers are 1-indexed and computed once per match (`\\n` count up to the match's start) —
    cheap enough for the bounded file sizes this always runs against (scan_limits.MAX_FILE_READ_BYTES)."""
    if not text:
        return []
    active_patterns = patterns if patterns is not None else load_secret_patterns()
    matches: list[SecretMatch] = []
    for name, compiled in active_patterns:
        for m in compiled.finditer(text):
            matches.append(SecretMatch(pattern_name=name, line_number=text.count("\n", 0, m.start()) + 1))
    return sorted(matches, key=lambda sm: sm.line_number)
