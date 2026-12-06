"""Módulo 08 acceptance check: the structural extractor resolves internal Python imports to real
files in the repository, ignores external/stdlib imports, and never raises on an invalid path."""

from __future__ import annotations

from pathlib import Path

from psycortex.infrastructure.context.structural_graph_extractor import extract_structural_edges


def _make_fake_repo(root: Path) -> Path:
    repo = root / "fake_repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "utils.py").write_text("def helper(): pass\n", encoding="utf-8")
    (repo / "pkg" / "service.py").write_text(
        "import os\nfrom pkg.utils import helper\nfrom pkg import utils\n\ndef run():\n    helper()\n", encoding="utf-8"
    )
    (repo / "main.py").write_text("from pkg.service import run\n\nrun()\n", encoding="utf-8")

    noisy = repo / "node_modules" / "whatever"
    noisy.mkdir(parents=True)
    (noisy / "fake.py").write_text("import pkg.service\n", encoding="utf-8")

    return repo


def test_resolves_internal_imports_and_ignores_external_and_excluded(tmp_path: Path):
    repo = _make_fake_repo(tmp_path)

    facts = extract_structural_edges(repo)
    pairs = {(f.from_path, f.to_path) for f in facts}

    assert (str(Path("pkg", "service.py")), str(Path("pkg", "utils.py"))) in pairs
    assert (str(Path("main.py")), str(Path("pkg", "service.py"))) in pairs

    # "import os" (stdlib) must never produce a fact — there's no local file to resolve it to.
    assert all(to != "os" for _from, to in pairs)

    # node_modules is excluded from traversal entirely — its content must never appear.
    assert not any("node_modules" in from_path or "node_modules" in to_path for from_path, to_path in pairs)


def test_nonexistent_path_never_raises(tmp_path: Path):
    facts = extract_structural_edges(tmp_path / "does-not-exist")
    assert facts == []


def test_no_self_loop_edges(tmp_path: Path):
    repo = tmp_path / "self_import_repo"
    repo.mkdir()
    (repo / "a.py").write_text("import a\n", encoding="utf-8")

    facts = extract_structural_edges(repo)
    assert facts == []
