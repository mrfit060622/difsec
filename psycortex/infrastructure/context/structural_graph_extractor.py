"""Módulo 08 — Knowledge Graph: best-effort structural extraction of file-to-file relationships.

Python only in this first slice (see docs/decisions/0003-knowledge-graph-scope-and-node-model.md
for why) — regex-based `import`/`from ... import` detection, resolved against the `.py` files
actually present in the repository. An import that doesn't resolve to a local file (an external
package, a relative import, or one of several comma-separated names on one `import a, b` line —
all explicit, documented limitations of this simple approach) is silently skipped, never an error.
Mirrors the resilience/scope discipline already established by FilesystemContextEngine (Módulo 07).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from psycortex.infrastructure.context.scan_limits import MAX_FILES_SCANNED, is_excluded_dir, safe_read_text

_IMPORT_PATTERN = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.MULTILINE)


@dataclass
class StructuralEdgeFact:
    from_path: str  # relative to the repository root
    to_path: str
    evidence: str


def _build_module_map(repository_path: Path) -> dict[str, Path]:
    """Dotted module name -> file path (relative to repository_path), for every .py file found."""
    module_map: dict[str, Path] = {}
    file_count = 0
    for root, dirnames, filenames in os.walk(repository_path):
        dirnames[:] = sorted(d for d in dirnames if not is_excluded_dir(d))
        if file_count >= MAX_FILES_SCANNED:
            break
        for filename in sorted(filenames):
            if file_count >= MAX_FILES_SCANNED:
                break
            if not filename.endswith(".py"):
                continue
            file_count += 1
            path = Path(root) / filename
            rel = path.relative_to(repository_path)
            parts = list(rel.with_suffix("").parts)
            if parts and parts[-1] == "__init__":
                parts = parts[:-1]
            if not parts:
                continue
            module_map[".".join(parts)] = rel
    return module_map


def _imported_module_names(text: str) -> list[str]:
    return [match.group(1) or match.group(2) for match in _IMPORT_PATTERN.finditer(text) if match.group(1) or match.group(2)]


def _resolve_import(imported: str, module_map: dict[str, Path]) -> Path | None:
    """Tries the dotted name as-is, then progressively shorter prefixes — `from a.b.c import d`
    usually means "the module a.b.c", not "a.b.c.d", so the prefix is what should resolve."""
    candidate = imported
    while candidate:
        if candidate in module_map:
            return module_map[candidate]
        if "." not in candidate:
            return None
        candidate = candidate.rsplit(".", 1)[0]
    return None


def extract_structural_edges(repository_path: Path) -> list[StructuralEdgeFact]:
    """Never raises: an inaccessible repository_path simply yields no facts."""
    repository_path = Path(repository_path)
    if not repository_path.is_dir():
        return []

    module_map = _build_module_map(repository_path)
    facts: list[StructuralEdgeFact] = []
    seen_pairs: set[tuple[str, str]] = set()

    for dotted, rel_path in sorted(module_map.items()):
        text = safe_read_text(repository_path / rel_path)
        if not text:
            continue
        for imported in _imported_module_names(text):
            if imported == dotted:
                continue
            resolved = _resolve_import(imported, module_map)
            if resolved is None or resolved == rel_path:
                continue
            pair = (str(rel_path), str(resolved))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            facts.append(StructuralEdgeFact(from_path=str(rel_path), to_path=str(resolved), evidence=f"import {imported}"))

    return facts
