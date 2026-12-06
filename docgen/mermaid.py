"""Subprocess wrapper around mermaid-cli (mmdc) — 100% local rendering, no network calls.

Diagrams generated from a customer's own delivery may describe that customer's internal
architecture, so they are never sent to a third-party service (e.g. mermaid.ink) — only
processed locally via Node/mmdc, same rule the source engine's ADR-0007 established.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import MermaidConfig


class MermaidUnavailable(RuntimeError):
    """`mmdc` (mermaid-cli) not found on PATH."""


def mermaid_cli_available(config: MermaidConfig) -> bool:
    return shutil.which(config.binario) is not None


def _resolve_binary(config: MermaidConfig) -> str:
    if config.motor == "desativado":
        raise MermaidUnavailable("Mermaid rendering disabled in docgen config.")
    binario = shutil.which(config.binario)
    if binario is None:
        raise MermaidUnavailable(
            f"'{config.binario}' not found on PATH. Install with "
            "'npm install -g @mermaid-js/mermaid-cli' or set mermaid.motor: desativado in docgen.yaml."
        )
    return binario


def _run_mmdc(diagram_source: str, config: MermaidConfig, suffix: str) -> bytes:
    binario = _resolve_binary(config)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        input_path = tmp_path / "diagram.mmd"
        output_path = tmp_path / f"diagram{suffix}"
        input_path.write_text(diagram_source, encoding="utf-8")
        subprocess.run(
            # `binario` is already the path resolved by shutil.which (with extension, e.g. .CMD
            # on Windows) — passing bare "mmdc" fails there, since Windows CreateProcess doesn't
            # do the same PATHEXT resolution shutil.which does.
            [binario, "-i", str(input_path), "-o", str(output_path), "--quiet"],
            check=True,
            capture_output=True,
        )
        return output_path.read_bytes()


def render_to_svg(diagram_source: str, config: MermaidConfig) -> str:
    """Renders a ```mermaid block to SVG — used by html/pdf exporters (embedded inline)."""
    return _run_mmdc(diagram_source, config, ".svg").decode("utf-8")


def render_to_png(diagram_source: str, config: MermaidConfig) -> bytes:
    """Renders a ```mermaid block to PNG — used by docx_exporter (Word can't embed SVG)."""
    return _run_mmdc(diagram_source, config, ".png")
