"""Orchestrates the mandatory flow: Markdown -> Validation -> Document Model -> Template -> Exporter.

Single entry point — nothing should call an exporter directly, so validation can never be skipped.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .config import DocumentationConfig, load_config
from .model import Document
from .parser import parse_document
from .publisher.exporter_base import Exporter
from .publisher.html_exporter import TEMPLATES_DIR
from .validator import ValidationResult, validate_file


def _import_markdown_exporter() -> type[Exporter]:
    from .publisher.markdown_exporter import MarkdownExporter

    return MarkdownExporter


def _import_html_exporter() -> type[Exporter]:
    from .publisher.html_exporter import HtmlExporter

    return HtmlExporter


# Late import (per format): a missing environment dependency for one exporter (e.g. a future
# PDF exporter's native library requirement) can't block the other formats from working.
_EXPORTER_LOADERS: dict[str, Callable[[], type[Exporter]]] = {
    "markdown": _import_markdown_exporter,
    "html": _import_html_exporter,
}


class ValidationError(RuntimeError):
    """Raised when validate_file finds blocking errors."""

    def __init__(self, result: ValidationResult):
        self.result = result
        super().__init__("\n".join(result.errors))


def validate(path: Path) -> ValidationResult:
    return validate_file(path, TEMPLATES_DIR)


def export(path: Path, formato: str, output_path: Path, config: DocumentationConfig | None = None) -> Path:
    """Runs the full pipeline for one .md file and returns the path of the generated file."""
    result = validate(path)
    if not result.ok:
        raise ValidationError(result)

    if formato not in _EXPORTER_LOADERS:
        available = ", ".join(sorted(_EXPORTER_LOADERS))
        raise ValueError(f"Format '{formato}' is not supported yet. Available: {available}.")

    document: Document = parse_document(path)
    exporter_class = _EXPORTER_LOADERS[formato]()
    exporter = exporter_class(config or load_config())
    return exporter.export(document, output_path)
