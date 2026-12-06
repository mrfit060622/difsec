"""Módulo 15 (Inteligência Evolutiva): the first, deliberately narrow slice — detects one
pattern in CommitteeDecision history (a specialist that has approved without reservations in
every round for a given change type) and persists a human-reviewable EvolutionSuggestion. Never
touches committee_convocation.yaml/routing.yaml — accepting/dismissing a suggestion only ever
updates its own status; applying the actual config change stays a manual step for a human.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from psycortex.container import get_repository_provider
from psycortex.domain.entities import EvolutionSuggestion
from psycortex.domain.enums import CommitteeVerdict

logger = logging.getLogger(__name__)

MIN_ROUNDS_FOR_SUGGESTION = 5
_CLEAN_APPROVAL_STATUSES = {CommitteeVerdict.APROVADO, CommitteeVerdict.APROVADO_COM_RECOMENDACOES}


def analyze_committee_patterns(project_id: int) -> list[EvolutionSuggestion]:
    """Pure SQL aggregation over already-persisted Committee verdicts — no LLM call, safe to run
    inline after every Committee round. Groups verdicts by (specialist_key, change_type); a
    decision's change_types is a list, so each verdict is attributed to every change type present
    in that round. Any group with at least MIN_ROUNDS_FOR_SUGGESTION rounds, all clean approvals
    (never NECESSITA_AJUSTES/REPROVADO), gets a suggestion persisted once — a group that already
    has one (see EvolutionRepository.get_by_pattern_key) is left untouched even if new matching
    rounds keep happening, so a human's prior accept/dismiss decision is never re-litigated.
    """
    with get_repository_provider() as repos:
        pipelines = repos.pipelines
        evolution = repos.evolution

        groups: dict[tuple[str, str], list[tuple[int, CommitteeVerdict]]] = {}
        for run in pipelines.list_runs_for_project(project_id):
            for decision in pipelines.list_committee_decisions(run.id):
                for verdict in decision.individual_verdicts:
                    if not verdict.status.is_judgment:
                        continue  # a failed call says nothing about how this specialist judges
                    for change_type in decision.change_types:
                        key = (verdict.specialist_key, change_type)
                        groups.setdefault(key, []).append((decision.id, verdict.status))

        created: list[EvolutionSuggestion] = []
        for (specialist_key, change_type), entries in groups.items():
            if len(entries) < MIN_ROUNDS_FOR_SUGGESTION:
                continue
            if not all(status in _CLEAN_APPROVAL_STATUSES for _decision_id, status in entries):
                continue
            if evolution.get_by_pattern_key(project_id, specialist_key, change_type) is not None:
                continue

            count = len(entries)
            observed_on = datetime.now(timezone.utc).date().isoformat()
            suggestion = EvolutionSuggestion(
                id=None,
                project_id=project_id,
                specialist_key=specialist_key,
                change_type=change_type,
                pattern_description=(
                    f"'{specialist_key}' approved without reservations in at least {count} "
                    f"Committee round(s) for change_type='{change_type}', as observed on "
                    f"{observed_on} — never a NECESSITA_AJUSTES/REPROVADO verdict in that history."
                ),
                supporting_round_count=count,
                evidence_committee_decision_ids=[decision_id for decision_id, _status in entries],
                suggested_action=(
                    f"Review whether '{specialist_key}' still needs to be convened for "
                    f"'{change_type}' demands in committee_convocation.yaml — a human decision, "
                    "nothing here applies it automatically."
                ),
            )
            created.append(evolution.create_suggestion(suggestion))

        if created:
            logger.info("project=%s evolution analysis produced %s new suggestion(s)", project_id, len(created))
        return created


def list_suggestions(project_slug: str, status: str | None = None) -> list[EvolutionSuggestion]:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            return []
        return repos.evolution.list_for_project(project.id, status=status)


def review_suggestion(suggestion_id: int, project_id: int, status: str) -> EvolutionSuggestion | None:
    """`project_id` required (ADR-0010 convention): a suggestion that exists but belongs to a
    different project must read as not-found, never let one project's reviewer touch another
    project's row by guessing an id."""
    if status not in ("accepted", "dismissed"):
        raise ValueError(f"Status de revisão inválido: {status!r}")
    with get_repository_provider() as repos:
        evolution = repos.evolution
        suggestion = evolution.get_by_id(suggestion_id)
        if suggestion is None or suggestion.project_id != project_id:
            return None
        evolution.update_status(suggestion_id, status)
        return evolution.get_by_id(suggestion_id)
