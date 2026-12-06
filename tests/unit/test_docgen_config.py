"""Regression test: a relative `empresa.logo` path in docgen.yaml must resolve against the
config file's own directory, not the process's current working directory — otherwise a
project's logo silently never appears in generated documents."""

from __future__ import annotations

from pathlib import Path

from docgen import pipeline
from docgen.config import load_config


def test_relative_logo_path_resolves_against_config_directory(tmp_path: Path):
    project_dir = tmp_path / "some_project"
    project_dir.mkdir()
    (project_dir / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\nfake-but-nonempty")

    config_path = project_dir / "docgen.yaml"
    config_path.write_text("empresa:\n  nome: Acme\n  logo: logo.png\n", encoding="utf-8")

    config = load_config(config_path)
    assert config.base_dir == project_dir.resolve()

    doc_path = tmp_path / "doc.md"
    doc_path.write_text("---\ntitulo: With logo\ntipo: committee_opinion\n---\n\nBody\n", encoding="utf-8")

    output_path = tmp_path / "out" / "doc.html"
    pipeline.export(doc_path, "html", output_path, config)

    assert (output_path.parent / "assets" / "logo" / "logo.png").exists()
