"""Markdown -> responsive HTML, via Jinja2 + the Document Model (parser.py)."""

from __future__ import annotations

import shutil
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..model import Document
from ..parser import extract_toc, render_html_body
from .exporter_base import Exporter

DOCGEN_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = DOCGEN_ROOT / "templates"
ASSETS_DIR = DOCGEN_ROOT / "assets"


def _jinja_env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "j2"]),
    )


class HtmlExporter(Exporter):
    format_name = "html"

    def __init__(self, config=None):
        super().__init__(config)
        self.env = _jinja_env()

    def render(self, document: Document) -> str:
        template = self.env.get_template(f"{document.metadata.tipo}/base.html.j2")
        body_html = render_html_body(document)
        toc = extract_toc(document)
        return template.render(
            document=document,
            metadata=document.metadata,
            config=self.config,
            body_html=body_html,
            toc=toc,
            logo_href=self._logo_href(),
        )

    def export(self, document: Document, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(self.render(document), encoding="utf-8")
        self._copy_assets(output_path.parent)
        return output_path

    def _logo_path(self) -> Path | None:
        """Absolute path of the configured logo, only if the file actually exists. A relative
        `empresa.logo` path is resolved against the directory the docgen.yaml itself came from
        (config.base_dir) — not the process's current working directory, which would otherwise
        depend on wherever the pipeline happens to be invoked from. A relative path is not
        allowed to `../`-escape base_dir — otherwise a crafted docgen.yaml could read an
        arbitrary file into the exported doc's assets/logo/ folder. An explicitly absolute path
        is left untouched, since that's a deliberate admin choice (e.g. a shared logo file),
        not a traversal."""
        if not self.config.empresa.logo:
            return None
        logo_path = Path(self.config.empresa.logo)
        if not logo_path.is_absolute():
            base_dir = self.config.base_dir.resolve()
            logo_path = (base_dir / logo_path).resolve()
            if not logo_path.is_relative_to(base_dir):
                return None
        return logo_path if logo_path.exists() else None

    def _logo_href(self) -> str | None:
        """Path relative to the output HTML (the logo is copied into assets/logo/ by
        _copy_assets) — never the docgen.yaml path itself, which is relative to wherever that
        config file lives and would break depending on where the HTML is generated."""
        logo_path = self._logo_path()
        return f"assets/logo/{logo_path.name}" if logo_path else None

    def _copy_assets(self, destination: Path) -> None:
        css_src = ASSETS_DIR / "css"
        if css_src.exists():
            css_dest = destination / "assets" / "css"
            css_dest.mkdir(parents=True, exist_ok=True)
            for css_file in css_src.glob("*.css"):
                shutil.copyfile(css_file, css_dest / css_file.name)

        logo_path = self._logo_path()
        if logo_path:
            logo_dest = destination / "assets" / "logo"
            logo_dest.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(logo_path, logo_dest / logo_path.name)
