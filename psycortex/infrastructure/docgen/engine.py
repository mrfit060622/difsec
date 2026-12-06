"""Wraps the vendored docgen package (validate -> parse -> export) behind DocgenPort, and
regenerates the dashboard's Mermaid knowledge graph text from GraphFact rows on read (rather than
hand-patching a stored blob, which was the fragile part of the source system's manually-edited
grafo-conhecimento.md).
"""

from __future__ import annotations

from pathlib import Path

import jinja2
from docgen import pipeline as docgen_pipeline
from docgen.config import load_config as load_docgen_config
from psycortex.domain.ports import GraphFact

_FORMAT_EXTENSIONS = {"markdown": "md", "html": "html"}


class DocgenEngine:
    def __init__(self, projects_root: Path):
        self._projects_root = Path(projects_root)

    def _docgen_config_path(self, project_slug: str) -> Path:
        return self._projects_root / project_slug / "docgen.yaml"

    def render_template(self, project_slug: str, template_name: str, context: dict) -> str:
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(self._projects_root / project_slug / "templates")))
        return env.get_template(template_name).render(**context)

    def render(self, markdown_source: str, formats: list[str], output_dir: Path, slug: str, project_slug: str = "default") -> dict[str, str]:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        # Written under a distinct name from the "markdown" export target below — otherwise the
        # markdown exporter's byte-for-byte copy would have the same source and destination path.
        source_path = output_dir / f".{slug}.source.md"
        source_path.write_text(markdown_source, encoding="utf-8")

        config = load_docgen_config(self._docgen_config_path(project_slug))

        rendered: dict[str, str] = {}
        for fmt in formats:
            ext = _FORMAT_EXTENSIONS[fmt]
            output_path = output_dir / f"{slug}.{ext}"
            result_path = docgen_pipeline.export(source_path, fmt, output_path, config)
            rendered[fmt] = str(result_path)
        return rendered


def _sanitize_mermaid_text(text: str) -> str:
    """Mermaid's flowchart syntax is line-based and quote-delimited — node/edge text coming from
    LLM output (a theme, a demand title) is untrusted with respect to that syntax, not just HTML.
    A literal `"` or newline in the text would otherwise terminate a node label early or start a
    new (invalid) line, corrupting the whole diagram."""
    return text.replace('"', "'").replace("\n", " ").replace("\r", " ").strip()


def render_graph_mermaid(facts: list[GraphFact]) -> str:
    """Regenerates the full `flowchart TD` Mermaid text from GraphFact rows (source_name,
    target_name, relation) — always derived fresh, never stored as a blob that could drift from
    the underlying Graphiti data. Replaces the two separate renderers this project used to have
    (the Módulo 08 code graph and the Mentor's learning graph) now that both are backed by the
    same unified Graphiti memory graph — see docs/decisions/0005."""
    if not facts:
        return "flowchart TD\n"

    lines = ["flowchart TD"]
    node_ids: dict[str, str] = {}

    def node_id(name: str) -> str:
        if name not in node_ids:
            node_ids[name] = f"n{len(node_ids)}"
            lines.append(f'    {node_ids[name]}["{_sanitize_mermaid_text(name)}"]')
        return node_ids[name]

    edge_lines = []
    for fact in facts:
        from_id = node_id(fact.source_name)
        to_id = node_id(fact.target_name)
        label = _sanitize_mermaid_text(fact.relation)
        edge_lines.append(f'    {from_id} -.{label}.-> {to_id}')

    return "\n".join(lines + edge_lines) + "\n"
