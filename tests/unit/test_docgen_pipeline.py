"""Phase 4 acceptance check: the vendored docgen engine validates, parses, and exports a
Markdown document to both markdown and html without touching a LegacyApp-specific template."""

from __future__ import annotations

from pathlib import Path

import pytest

from docgen import pipeline

SAMPLE_MARKDOWN = """---
titulo: Add input validation to the registration endpoint
tipo: committee_opinion
autor: PsyCortex
versao: "1.0"
---

# Committee Opinion

## Summary

The committee approved the change with no blocking findings.

```python
def validate(payload):
    return True
```
"""


def test_export_markdown_and_html(tmp_path: Path):
    source = tmp_path / "committee-opinion.md"
    source.write_text(SAMPLE_MARKDOWN, encoding="utf-8")

    result = pipeline.validate(source)
    assert result.ok, result.errors

    md_output = pipeline.export(source, "markdown", tmp_path / "out" / "committee-opinion.md")
    assert md_output.exists()
    assert md_output.read_text(encoding="utf-8") == SAMPLE_MARKDOWN

    html_output = pipeline.export(source, "html", tmp_path / "out" / "committee-opinion.html")
    assert html_output.exists()
    html_text = html_output.read_text(encoding="utf-8")
    assert "Add input validation to the registration endpoint" in html_text
    assert "Committee Opinion" in html_text
    assert "<pre>" in html_text  # code fence was highlighted, not dropped


def test_export_rejects_unknown_tipo(tmp_path: Path):
    source = tmp_path / "bad.md"
    source.write_text("---\ntitulo: X\ntipo: nonexistent_type\n---\nBody\n", encoding="utf-8")

    with pytest.raises(pipeline.ValidationError):
        pipeline.export(source, "html", tmp_path / "out.html")


def test_raw_html_in_body_is_escaped_not_passed_through(tmp_path: Path):
    """Regression test: document bodies can carry LLM-generated text that ultimately traces back
    to user-submitted demand text. Raw HTML must never survive into the exported HTML unescaped —
    otherwise a crafted demand could get a specialist to emit a live <script> tag (prompt-injection
    -> stored XSS in the generated document)."""
    source = tmp_path / "injected.md"
    source.write_text(
        '---\ntitulo: Injection check\ntipo: committee_opinion\n---\n\nFindings: <script>alert(1)</script> more text\n',
        encoding="utf-8",
    )

    html_output = pipeline.export(source, "html", tmp_path / "out" / "injected.html")
    html_text = html_output.read_text(encoding="utf-8")

    assert "<script>" not in html_text
    assert "&lt;script&gt;" in html_text
