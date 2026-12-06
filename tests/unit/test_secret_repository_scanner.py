"""infrastructure/context/secret_repository_scanner.py — a full, non-LLM sweep of a repository
for content-level secrets. Distinct from file_sampler.py's bounded, prompt-oriented sampling: no
extension allow-list, no character cap, and reports *where* rather than redacting.
"""

from __future__ import annotations

from pathlib import Path

from psycortex.infrastructure.context.secret_repository_scanner import scan_repository_for_secrets


def test_finds_a_secret_hardcoded_inside_an_ordinary_source_file(tmp_path: Path):
    (tmp_path / "config.py").write_text("DEBUG = True\nAWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n", encoding="utf-8")

    result = scan_repository_for_secrets(tmp_path)

    assert result.files_scanned >= 1
    [finding] = result.findings
    assert finding.file_path == "config.py"
    assert finding.matches[0].pattern_name == "aws_access_key_id"
    assert finding.matches[0].line_number == 2


def test_scans_extensions_file_sampler_would_never_sample(tmp_path: Path):
    """file_sampler.py only samples a curated extension allow-list (no .tf/.properties/.gradle) —
    this scanner has no such allow-list, since it never builds a prompt, just a report."""
    (tmp_path / "main.tf").write_text('provider "aws" {\n  secret_key = "PlausibleRealSecret1234567"\n}\n', encoding="utf-8")

    result = scan_repository_for_secrets(tmp_path)

    assert any(f.file_path == "main.tf" for f in result.findings)


def test_sensitive_filenames_are_never_read(tmp_path: Path):
    (tmp_path / ".env").write_text("API_KEY=super-secret-value-12345\n", encoding="utf-8")

    result = scan_repository_for_secrets(tmp_path)

    assert result.findings == []


def test_excluded_directories_are_never_walked(tmp_path: Path):
    node_modules = tmp_path / "node_modules"
    node_modules.mkdir()
    (node_modules / "lib.js").write_text("AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n", encoding="utf-8")

    result = scan_repository_for_secrets(tmp_path)

    assert result.findings == []


def test_a_file_with_no_secret_produces_no_finding(tmp_path: Path):
    (tmp_path / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    result = scan_repository_for_secrets(tmp_path)

    assert result.findings == []
    assert result.files_scanned == 1


def test_nonexistent_repository_path_degrades_to_empty_result(tmp_path: Path):
    result = scan_repository_for_secrets(tmp_path / "does-not-exist")

    assert result.files_scanned == 0
    assert result.findings == []


def test_multiple_secrets_in_the_same_file_are_all_reported(tmp_path: Path):
    (tmp_path / "settings.py").write_text(
        "AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\npassword = 'PlausibleRealSecret123!'\n", encoding="utf-8"
    )

    result = scan_repository_for_secrets(tmp_path)

    [finding] = result.findings
    pattern_names = {m.pattern_name for m in finding.matches}
    assert pattern_names == {"aws_access_key_id", "generic_secret_assignment"}
