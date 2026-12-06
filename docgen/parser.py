"""Markdown -> Document Model. The only stage that reads the .md file from disk.

Also centralizes HTML rendering of the body (used by html_exporter and, later, pdf_exporter),
including syntax highlight (Pygments) and Mermaid diagrams (via mermaid.py) — so every exporter
that produces HTML stays visually consistent.
"""

from __future__ import annotations

import html
import re
from functools import lru_cache
from pathlib import Path

import frontmatter
from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from mdit_py_plugins.anchors import anchors_plugin
from pygments import highlight as pygments_highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

from . import mermaid as mermaid_module
from .config import MermaidConfig, load_config
from .model import Document, DocumentMetadata

_PYGMENTS_FORMATTER = HtmlFormatter(nowrap=False, cssclass="highlight")


@lru_cache(maxsize=1)
def _mermaid_config() -> MermaidConfig:
    return load_config().mermaid


def _slugify(text: str) -> str:
    slug = text.strip().lower()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_]+", "-", slug)
    return slug


def _render_mermaid_block(code: str) -> str:
    try:
        svg = mermaid_module.render_to_svg(code, _mermaid_config())
        return f'<div class="mermaid-diagram">{svg}</div>'
    except mermaid_module.MermaidUnavailable as exc:
        escaped = html.escape(code)
        return (
            '<div class="mermaid-unavailable">'
            f"<p><em>Mermaid diagram not rendered: {html.escape(str(exc))}</em></p>"
            f"<pre><code>{escaped}</code></pre></div>"
        )


def _highlight_code(code: str, lang: str, _attrs: str) -> str:
    if lang == "mermaid":
        return _render_mermaid_block(code)
    if not lang:
        return f"<pre><code>{html.escape(code)}</code></pre>"
    try:
        lexer = get_lexer_by_name(lang)
    except ClassNotFound:
        return f"<pre><code>{html.escape(code)}</code></pre>"
    return pygments_highlight(code, lexer, _PYGMENTS_FORMATTER)


def _build_markdown_it() -> MarkdownIt:
    # html=False is deliberate: document bodies can carry LLM-generated text (specialist/committee
    # analysis) that ultimately traces back to user-submitted demand text. The "gfm-like" preset
    # otherwise passes raw HTML through unescaped, which would let a crafted demand (via prompt
    # injection) get a specialist to emit a live <script> that survives into the exported HTML doc.
    md = MarkdownIt("gfm-like", {"highlight": _highlight_code, "html": False})
    md.use(anchors_plugin, min_level=1, max_level=4, slug_func=_slugify)
    return md


_MD = _build_markdown_it()


def parse_document(path: Path) -> Document:
    """Splits front-matter from the body and builds the Document Model (AST via markdown-it-py).

    Assumes validator.validate_file already confirmed the front-matter has titulo/tipo — this
    only materializes the model, with no validation logic of its own.
    """
    post = frontmatter.load(path, encoding="utf-8")
    metadata = DocumentMetadata.model_validate(post.metadata)
    tokens = _MD.parse(post.content)
    ast = SyntaxTreeNode(tokens)
    return Document(source_path=path, metadata=metadata, raw_markdown=post.content, ast=ast)


def render_html_body(document: Document) -> str:
    """Renders the document's body (without front-matter) to HTML — used by html/pdf exporters."""
    return _MD.render(document.raw_markdown)


def leaf_text(node) -> str:
    """Concatenates only leaf-node text — container nodes duplicate their children's text in
    `.content`, so walking through them too would double-count everything."""
    if not node.children:
        return node.content
    return "".join(leaf_text(child) for child in node.children)


def extract_toc(document: Document) -> list[tuple[int, str, str]]:
    """Lists (level, text, anchor) for every heading — used to build the table of contents."""
    entries: list[tuple[int, str, str]] = []
    for node in document.ast.walk():
        if node.type == "heading":
            level = int(node.tag[1])
            text = leaf_text(node.children[0])
            anchor = node.attrs.get("id", _slugify(text))
            entries.append((level, text, anchor))
    return entries
