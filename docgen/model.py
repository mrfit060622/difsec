"""Document Model — the single representation of a document used by every exporter.

No exporter reads the .md file directly: all receive an already-validated, already-parsed
`Document`. This guarantees no exporter can alter content, only decide layout/format.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from markdown_it.tree import SyntaxTreeNode
from pydantic import BaseModel


class DocumentMetadata(BaseModel):
    """Required/optional front-matter of a .md document.

    `titulo` and `tipo` are required (validator.py blocks the pipeline if either is missing).
    `tipo` must match a folder under docgen/templates/ (e.g. internal, external).
    Other fields, when absent, inherit from the project's docgen.yaml.
    """

    titulo: str
    tipo: str
    autor: str | None = None
    versao: str | None = None
    idioma: str | None = None
    capa: bool | None = None


@dataclass
class Document:
    """The single source every exporter uses: metadata + AST + raw markdown."""

    source_path: Path
    metadata: DocumentMetadata
    raw_markdown: str
    ast: SyntaxTreeNode
