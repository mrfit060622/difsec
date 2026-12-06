"""Interface shared by every exporter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..config import DocumentationConfig, load_config
from ..model import Document


class Exporter(ABC):
    """Single contract: receives an already-validated/parsed Document, produces a final file.

    No implementation may rewrite `document.raw_markdown` or `document.ast` — only read them to
    decide layout. Adding a new format only requires subclassing this.
    """

    format_name: str

    def __init__(self, config: DocumentationConfig | None = None):
        self.config = config or load_config()

    @abstractmethod
    def export(self, document: Document, output_path: Path) -> Path:
        """Generates the final file at `output_path` and returns the resulting Path."""
