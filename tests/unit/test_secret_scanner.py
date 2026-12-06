"""infrastructure/context/secret_scanner.py — content-level secret detection, the counterpart to
sensitive_file_loader.py's filename-based exclusion. Every pattern in secret_patterns.yaml must
actually redact a plausible real-world example of that secret shape, and the redacted text must
never contain the original secret value.
"""

from __future__ import annotations

from psycortex.infrastructure.context.secret_scanner import find_secrets_in_text, load_secret_patterns, redact_secret_content

_PATTERNS = load_secret_patterns()


def test_shipped_patterns_file_is_not_empty():
    """A missing/empty file would silently disable this whole safety net — guard against that."""
    assert _PATTERNS


def test_ordinary_text_passes_through_untouched():
    text = "def add(a, b):\n    return a + b\n"

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert redacted == text
    assert matched == []


def test_aws_access_key_id_is_redacted():
    text = "AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'"

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "AKIAABCDEFGHIJKLMNOP" not in redacted
    assert "aws_access_key_id" in matched


def test_github_token_is_redacted():
    text = "token: ghp_abcdefghijklmnopqrstuvwxyz0123456789"

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in redacted
    assert "github_token" in matched


def test_anthropic_api_key_is_redacted():
    text = 'ANTHROPIC_API_KEY = "sk-ant-api03-plausiblerealsecretvalue1234567890"'

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "sk-ant-api03-plausiblerealsecretvalue1234567890" not in redacted
    assert "anthropic_api_key" in matched


def test_jwt_is_redacted():
    text = "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dQw4w9WgXcQrealsigvalue"

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "dQw4w9WgXcQrealsigvalue" not in redacted
    assert "jwt" in matched


def test_private_key_block_is_redacted_entirely():
    text = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEAplausiblekeymaterial\nmoreKeyMaterialHere==\n-----END RSA PRIVATE KEY-----"

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "MIIEpAIBAAKCAQEAplausiblekeymaterial" not in redacted
    assert "moreKeyMaterialHere==" not in redacted
    assert "private_key_block" in matched


def test_url_embedded_credentials_are_redacted():
    text = "DATABASE_URL=postgres://admin:PlausibleRealSecret123@db.internal:5432/appdb"

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "PlausibleRealSecret123" not in redacted
    assert "url_credentials" in matched


def test_generic_password_assignment_is_redacted():
    text = 'password: "PlausibleRealSecret123!"'

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "PlausibleRealSecret123!" not in redacted
    assert "generic_secret_assignment" in matched


def test_multiple_secrets_in_one_text_are_all_redacted():
    text = (
        "AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\n"
        "password = 'PlausibleRealSecret123!'\n"
    )

    redacted, matched = redact_secret_content(text, _PATTERNS)

    assert "AKIAABCDEFGHIJKLMNOP" not in redacted
    assert "PlausibleRealSecret123!" not in redacted
    assert set(matched) == {"aws_access_key_id", "generic_secret_assignment"}


def test_empty_text_is_a_no_op():
    redacted, matched = redact_secret_content("", _PATTERNS)

    assert redacted == ""
    assert matched == []


def test_find_secrets_in_text_reports_the_correct_line_number():
    text = "line 1\nline 2\nAWS_KEY = 'AKIAABCDEFGHIJKLMNOP'\nline 4\n"

    matches = find_secrets_in_text(text, _PATTERNS)

    assert len(matches) == 1
    assert matches[0].pattern_name == "aws_access_key_id"
    assert matches[0].line_number == 3


def test_find_secrets_in_text_never_returns_the_matched_value():
    text = "AWS_KEY = 'AKIAABCDEFGHIJKLMNOP'"

    matches = find_secrets_in_text(text, _PATTERNS)

    for match in matches:
        assert "AKIA" not in match.pattern_name


def test_find_secrets_in_text_on_clean_text_returns_no_matches():
    matches = find_secrets_in_text("def add(a, b):\n    return a + b\n", _PATTERNS)

    assert matches == []
