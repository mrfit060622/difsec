"""Loads per-project seed content (specialists/routing/committee-convocation/playbooks) from
`projects/<slug>/` into either DB rows (specialists) or plain runtime config objects (the rest).

This is the only place that reads project data files — it's what makes adding/tuning a
specialist, playbook, or routing rule a content change under `projects/`, never a Python change.
"""

from __future__ import annotations

from pathlib import Path

import frontmatter
import yaml

from psycortex.domain.config import ProjectRuntimeConfig
from psycortex.domain.entities import SpecialistDefinition
from psycortex.domain.ports import ProjectRepository


def _project_dir(projects_root: Path, project_slug: str) -> Path:
    return Path(projects_root) / project_slug


def parse_specialist_files(projects_root: Path, project_slug: str) -> list[dict]:
    """Parses every projects/<slug>/specialists/*.md into a plain dict ready to become a
    SpecialistDefinition (once a project_id is known)."""
    specialists_dir = _project_dir(projects_root, project_slug) / "specialists"
    parsed = []
    for path in sorted(specialists_dir.glob("*.md")):
        post = frontmatter.load(path)
        parsed.append(
            {
                "key": post.get("key", path.stem),
                "role": post.get("role", path.stem),
                "trigger_keywords": post.get("trigger_keywords", []) or [],
                "trigger_demand_types": post.get("trigger_demand_types", []) or [],
                "reference_docs": post.get("reference_docs", []) or [],
                "is_committee_eligible": post.get("is_committee_eligible", True),
                "always_include_in_committee_for": post.get("always_include_in_committee_for", []) or [],
                "model_override": post.get("model_override"),
                "model_tier": post.get("model_tier", "standard"),
                "system_prompt_body": post.content.strip(),
            }
        )
    return parsed


def seed_specialists(project_repo: ProjectRepository, projects_root: Path, project_slug: str, project_id: int) -> list[SpecialistDefinition]:
    parsed = parse_specialist_files(projects_root, project_slug)
    seeded: list[SpecialistDefinition] = []
    for data in parsed:
        specialist = SpecialistDefinition(id=None, project_id=project_id, **data)
        seeded.append(project_repo.upsert_specialist(specialist))
    return seeded


def load_project_settings(projects_root: Path, project_slug: str) -> dict:
    """Reads projects/<slug>/project.yaml (name, repository_path — the Módulo 07 Context Engine's
    target repository; github_repo — Módulo 14's "owner/repo" alternative, resolved by
    RepositorySource, takes precedence over repository_path when both are set). Absent
    file/fields degrade to no repository configured, never an error — a project need not ship
    its own project.yaml to use the platform."""
    path = _project_dir(projects_root, project_slug) / "project.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def seed_project_settings(project_repo: ProjectRepository, projects_root: Path, project_slug: str, project_id: int) -> None:
    settings = load_project_settings(projects_root, project_slug)
    project_repo.update_repository_path(project_id, settings.get("repository_path"))
    project_repo.update_github_repo(project_id, settings.get("github_repo"))
    # Modo Mentor: off unless the project.yaml explicitly opts in — same rollout mechanism as
    # repository_path/github_repo (edit the file, re-run this script), no UI toggle exists for
    # any project-level setting today. See application/mentor_review_service.py.
    project_repo.update_mentor_review_mode(project_id, bool(settings.get("mentor_review_mode_enabled", False)))


def load_routing_config(projects_root: Path, project_slug: str) -> dict:
    path = _project_dir(projects_root, project_slug) / "routing.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_committee_convocation(projects_root: Path, project_slug: str) -> dict[str, dict]:
    path = _project_dir(projects_root, project_slug) / "committee_convocation.yaml"
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("change_types", {})


def load_audit_roster(projects_root: Path, project_slug: str) -> list[str]:
    """Módulo 09 (Auditor, ADR-0011): specialist keys convened for a proactive, repository-wide
    audit run — read from the same file as the Committee's own convocation table, but as a plain
    list rather than another change_type, since an audit has no demand text to keyword-match
    against. Missing file/key degrades to [], never an error.
    """
    path = _project_dir(projects_root, project_slug) / "committee_convocation.yaml"
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data.get("audit_roster", []) or []


def load_skill_texts(projects_root: Path, project_slug: str) -> dict[str, str]:
    """skill id (e.g. "development/smallest-diff") -> formatted guidance text. The id is the
    skill file's path relative to skills/, without extension — matching how playbooks reference
    skills in their own `skills: [...]` list — so no separate id field needs to stay in sync.
    """
    skills_dir = _project_dir(projects_root, project_slug) / "skills"
    texts: dict[str, str] = {}
    for path in sorted(skills_dir.glob("*/*.yaml")):
        skill_id = f"{path.parent.name}/{path.stem}"
        skill = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        technique = skill.get("technique", [])
        text = f"Skill — {skill.get('objective', skill_id)}\n" + "\n".join(f"{i + 1}. {step}" for i, step in enumerate(technique))
        if skill.get("completion_criterion"):
            text += f"\nDone when: {skill['completion_criterion']}"
        texts[skill_id] = text
    return texts


def load_playbook_guidance(projects_root: Path, project_slug: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Returns (specialist_key -> concatenated step guidance, specialist_key -> playbook ids that
    contributed to it) in one pass over projects/<slug>/playbooks/*.yaml — guidance text includes
    every skill referenced by an owning playbook. The id list exists only for human-readable
    provenance (ADR-0009's PlaybookSnapshot.playbook_ids) — the guidance text's own content hash,
    not this list, is what identifies a snapshot.
    """
    playbooks_dir = _project_dir(projects_root, project_slug) / "playbooks"
    skill_texts = load_skill_texts(projects_root, project_slug)
    guidance: dict[str, list[str]] = {}
    ids: dict[str, list[str]] = {}
    for path in sorted(playbooks_dir.glob("*.yaml")):
        playbook = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        steps = playbook.get("steps", [])
        mistakes = playbook.get("common_mistakes", [])
        text = "Steps:\n" + "\n".join(f"- {s}" for s in steps)
        if mistakes:
            text += "\nCommon mistakes to avoid:\n" + "\n".join(f"- {m}" for m in mistakes)
        for skill_id in playbook.get("skills", []):
            if skill_id in skill_texts:
                text += f"\n\n{skill_texts[skill_id]}"
        playbook_id = playbook.get("id", path.stem)
        for specialist_key in playbook.get("owning_specialists", []):
            guidance.setdefault(specialist_key, []).append(text)
            ids.setdefault(specialist_key, []).append(playbook_id)
    return {key: "\n\n".join(texts) for key, texts in guidance.items()}, ids


def build_runtime_config(projects_root: Path, project_slug: str, committee_round_cap: int) -> ProjectRuntimeConfig:
    routing = load_routing_config(projects_root, project_slug)
    guidance_by_key, playbook_ids_by_key = load_playbook_guidance(projects_root, project_slug)
    return ProjectRuntimeConfig(
        change_type_config=load_committee_convocation(projects_root, project_slug),
        fallback_specialist_key=routing.get("fallback_specialist_key"),
        committee_round_cap=committee_round_cap,
        playbook_guidance_by_key=guidance_by_key,
        playbook_ids_by_key=playbook_ids_by_key,
    )
