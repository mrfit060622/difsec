"""Secret-hardening pass (2026-08-26, before the first external-client audit run): file_sampler.py
must never let a plausibly secret-bearing file's raw content reach a specialist prompt, regardless
of extension. See infrastructure/context/sensitive_file_patterns.yaml for the pattern list this
covers and infrastructure/context/sensitive_file_loader.py for the matching logic under test here.
"""

from __future__ import annotations

from pathlib import Path

from psycortex.infrastructure.context.file_sampler import sample_file_contents
from psycortex.infrastructure.context.sensitive_file_loader import is_sensitive_filename, load_sensitive_file_patterns

_PATTERNS = load_sensitive_file_patterns()


def test_shipped_patterns_file_is_not_empty():
    """A missing/empty file would silently disable this whole safety net — guard against that."""
    assert _PATTERNS


def test_is_sensitive_filename_matches_every_pattern_from_the_task_spec():
    for filename in [
        "appsettings.json",
        "appsettings.Production.json",
        ".env",
        ".env.local",
        ".env.example",
        "server.pfx",
        "private.key",
        "cert.pem",
        "web.config",
        "my-secret-config.yaml",
        "db_password.txt",
        "aws_credential.json",
    ]:
        assert is_sensitive_filename(filename, _PATTERNS), f"expected {filename!r} to be flagged sensitive"


def test_is_sensitive_filename_is_case_insensitive():
    assert is_sensitive_filename("APPSETTINGS.JSON", _PATTERNS)
    assert is_sensitive_filename("Web.Config", _PATTERNS)


def test_is_sensitive_filename_does_not_flag_ordinary_source_files():
    for filename in ["main.py", "settings.py", "README.md", "package.json", "requirements.txt"]:
        assert not is_sensitive_filename(filename, _PATTERNS), f"expected {filename!r} to stay sampleable"


def test_sample_file_contents_never_includes_appsettings_json_secret(tmp_path: Path):
    secret_value = "Server=prod-db;User Id=sa;Password=PlausibleRealSecret123!;"
    (tmp_path / "appsettings.json").write_text(f'{{"ConnectionStrings": {{"Default": "{secret_value}"}}}}', encoding="utf-8")
    (tmp_path / "main.py").write_text("print('hello')\n", encoding="utf-8")

    sample = sample_file_contents(tmp_path).text

    assert secret_value not in sample
    assert "appsettings.json" not in sample
    assert "main.py" in sample  # ordinary files are still sampled — this isn't a blanket disable


def test_sample_file_contents_never_includes_dotenv_secret(tmp_path: Path):
    secret_value = "sk-plausiblerealsecret1234567890"
    (tmp_path / ".env").write_text(f"API_KEY={secret_value}\n", encoding="utf-8")

    sample = sample_file_contents(tmp_path).text

    assert secret_value not in sample
    assert ".env" not in sample


def test_sample_file_contents_skips_secrets_directory_entirely(tmp_path: Path):
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    secret_value = "PlausibleRealSecretInsideSecretsDir999"
    (secrets_dir / "notes.txt").write_text(secret_value, encoding="utf-8")

    sample = sample_file_contents(tmp_path).text

    assert secret_value not in sample


def test_sample_file_contents_redacts_a_secret_hardcoded_inside_an_ordinary_file(tmp_path: Path):
    """Content-level scanner (secret_scanner.py) — the filename-based check above only catches
    secrets *files*; this covers a secret hardcoded inside a normal-looking source file, which
    is_sensitive_filename would never flag."""
    (tmp_path / "config.py").write_text("AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n", encoding="utf-8")

    sample = sample_file_contents(tmp_path).text

    assert "AKIAABCDEFGHIJKLMNOP" not in sample
    assert "config.py" in sample  # the file itself is still sampled, just with the secret redacted


def test_sample_file_contents_reports_the_actual_number_of_files_sampled(tmp_path: Path):
    """files_sampled feeds application/code_access_log_service.py's audit trail — must count
    only files that actually got read (skipping the sensitive one), never the raw directory
    listing size."""
    (tmp_path / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "utils.py").write_text("def f(): pass\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=x\n", encoding="utf-8")  # sensitive — never counted

    result = sample_file_contents(tmp_path)

    assert result.files_sampled == 2


def test_sample_file_contents_zero_files_sampled_for_an_unreadable_path(tmp_path: Path):
    result = sample_file_contents(tmp_path / "does-not-exist")
    assert result.files_sampled == 0
    assert result.text == ""
