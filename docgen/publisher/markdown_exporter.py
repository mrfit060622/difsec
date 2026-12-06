"""Exports the official Markdown — a byte-for-byte copy of the validated file, untouched.

A copy (not a re-serialization of front-matter+content) so the original encoding/line endings
are preserved exactly.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from ..model import Document
from .exporter_base import Exporter


class MarkdownExporter(Exporter):
    format_name = "markdown"

    def export(self, document: Document, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(document.source_path, output_path)
        return output_path
