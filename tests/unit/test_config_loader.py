"""AI cost-orchestration Etapa C (ADR-0019): parse_specialist_files must default model_tier to
"standard" for specialists whose frontmatter predates this field, and read an explicit value when
present — never break parsing of any existing projects/<slug>/specialists/*.md file."""

from __future__ import annotations

from pathlib import Path

from psycortex.infrastructure.config_loader import load_project_settings, parse_specialist_files

_SPECIALIST_WITHOUT_TIER = """---
key: legacy-specialist
role: Legacy Specialist
---
Persona body.
"""

_SPECIALIST_WITH_TIER = """---
key: economy-specialist
role: Economy Specialist
model_tier: economy
---
Persona body.
"""


def _write_project(tmp_path: Path, files: dict[str, str]) -> Path:
    specialists_dir = tmp_path / "myproj" / "specialists"
    specialists_dir.mkdir(parents=True)
    for filename, content in files.items():
        (specialists_dir / filename).write_text(content, encoding="utf-8")
    return tmp_path


def test_parse_specialist_files_defaults_model_tier_to_standard(tmp_path: Path):
    projects_root = _write_project(tmp_path, {"legacy.md": _SPECIALIST_WITHOUT_TIER})
    parsed = parse_specialist_files(projects_root, "myproj")
    assert parsed[0]["model_tier"] == "standard"


def test_parse_specialist_files_reads_explicit_model_tier(tmp_path: Path):
    projects_root = _write_project(tmp_path, {"economy.md": _SPECIALIST_WITH_TIER})
    parsed = parse_specialist_files(projects_root, "myproj")
    assert parsed[0]["model_tier"] == "economy"


def test_parse_specialist_files_default_project_specialists_all_parse_with_a_valid_tier():
    """Every real file in projects/default/specialists/ must parse cleanly and land on one of the
    three recognized tiers (ADR-0019's classification, applied 2026-08-22) — never a typo value
    that would silently degrade to "no override" (see specialist_runner._resolve_model_override)."""
    real_projects_root = Path(__file__).resolve().parents[2] / "projects"
    parsed = parse_specialist_files(real_projects_root, "default")
    assert parsed
    assert all(entry["model_tier"] in {"economy", "standard", "premium"} for entry in parsed)


def test_load_project_settings_defaults_mentor_review_mode_to_missing_when_project_yaml_absent(tmp_path: Path):
    """Modo Mentor: a project with no project.yaml at all (or one predating this field) must
    resolve to "not enabled" — application/config_loader.seed_project_settings coerces the
    missing key to False, never a KeyError."""
    (tmp_path / "myproj").mkdir()
    assert load_project_settings(tmp_path, "myproj").get("mentor_review_mode_enabled", False) is False


def test_load_project_settings_reads_explicit_mentor_review_mode_enabled(tmp_path: Path):
    project_dir = tmp_path / "myproj"
    project_dir.mkdir()
    (project_dir / "project.yaml").write_text("mentor_review_mode_enabled: true\n", encoding="utf-8")
    assert load_project_settings(tmp_path, "myproj")["mentor_review_mode_enabled"] is True


def test_default_project_yaml_declares_a_boolean_mentor_review_mode_enabled():
    """The setting must always parse to an actual bool, never be silently absent or malformed —
    what value it's set to is a live per-deployment/rollout decision (see the field's own comment
    in projects/default/project.yaml), not something this test should pin. It was deliberately
    switched on for "default" on 2026-08-26 to validate Modo Mentor against a real live demand."""
    real_projects_root = Path(__file__).resolve().parents[2] / "projects"
    settings = load_project_settings(real_projects_root, "default")
    assert isinstance(settings.get("mentor_review_mode_enabled"), bool)
