"""Validates a Markdown source before any template/export step.

Blocks the pipeline (errors) when required front-matter is missing, or when an internal
relative link points at a nonexistent file. Only warns (doesn't block) when a code fence
doesn't declare a language — publication still proceeds, syntax highlighting just won't apply.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import frontmatter

_LINK_PATTERN = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
# Matches a whole fenced code block (opening -> closing) to capture only the opening line's
# language — not to be confused with the closing fence, which never declares a language.
_FENCE_BLOCK_PATTERN = re.compile(r"^```(\S*)[ \t]*\n.*?\n^```[ \t]*$", re.MULTILINE | re.DOTALL)


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _is_external_or_anchor(link: str) -> bool:
    return link.startswith(("http://", "https://", "mailto:", "#"))


def validate_file(path: Path, templates_dir: Path) -> ValidationResult:
    """Validates a .md file. `templates_dir` is used to confirm `tipo` has a matching template."""
    result = ValidationResult()
    if not path.exists():
        result.errors.append(f"File not found: {path}")
        return result

    post = frontmatter.load(path, encoding="utf-8")

    titulo = post.metadata.get("titulo")
    if not titulo:
        result.errors.append(f"{path}: front-matter is missing the required field 'titulo'.")

    tipo = post.metadata.get("tipo")
    if not tipo:
        result.errors.append(f"{path}: front-matter is missing the required field 'tipo'.")
    elif not (templates_dir / tipo).is_dir():
        result.errors.append(f"{path}: tipo '{tipo}' does not match any folder under {templates_dir}.")

    for match in _LINK_PATTERN.finditer(post.content):
        link = match.group(1)
        if _is_external_or_anchor(link):
            continue
        target = (path.parent / link.split("#", 1)[0]).resolve()
        if not target.exists():
            result.errors.append(f"{path}: broken internal link -> '{link}'.")

    for match in _FENCE_BLOCK_PATTERN.finditer(post.content):
        if not match.group(1).strip():
            result.warnings.append(f"{path}: a code fence has no declared language (syntax highlight won't apply).")
            break

    return result
