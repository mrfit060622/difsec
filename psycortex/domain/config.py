"""Runtime configuration shapes derived from a project's on-disk data (routing.yaml,
committee_convocation.yaml, playbooks/) — plain dataclasses, no framework imports, so both
`infrastructure/config_loader.py` (which builds them) and `application/pipeline_orchestrator.py`
(which consumes them) depend on `domain/` only, never on each other. See
docs/decisions/0006-unit-of-work-and-composition-root-completion.md for why this moved out of
`pipeline_orchestrator.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ProjectRuntimeConfig:
    change_type_config: dict[str, dict] = field(default_factory=dict)
    fallback_specialist_key: str | None = None
    committee_round_cap: int = 2
    playbook_guidance_by_key: dict[str, str] = field(default_factory=dict)  # specialist_key -> guidance text
    playbook_ids_by_key: dict[str, list[str]] = field(default_factory=dict)  # specialist_key -> contributing playbook ids
