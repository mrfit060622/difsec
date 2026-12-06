"""The Technical Mentor stage — generalizes the source system's "Ashborn." Runs unconditionally
after every demand (never blocking completion), consults the project's permanent learning
history and the unified Graphiti knowledge graph first (to avoid repeating a theme at the same
depth), and produces exactly one prioritized study topic plus a new episode connecting it to
what's already known.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone

from psycortex.application.specialist_runner import execute_and_persist
from psycortex.domain.entities import (
    Demand,
    LearningHistoryEntry,
    SpecialistDefinition,
    SpecialistExecution,
)
from psycortex.domain.enums import SelectionCriterion, SpecialistRole, StageStatus
from psycortex.domain.ports import AIProvider, EpisodeResult, GraphFact, GraphMemoryPort, MentorRepository, PipelineRepository
from psycortex.infrastructure.llm.json_extract import extract_json
from psycortex.infrastructure.llm.prompt_builder import build_mentor_prompt

logger = logging.getLogger(__name__)

# Secret-hardening / cost-safety pass (2026-08-26, before the first external-client run): the
# mentor's response includes `study_markdown`, a "~30 minute study" write-up that is prose by
# design, not a short structured field — same truncated-JSON-loses-the-response risk
# audit_service._AUDIT_MAX_TOKENS was raised for. 8192, not audit's 16000: one study document,
# not a growing multi-finding list.
_MENTOR_MAX_TOKENS = 8192


def _render_learning_history_md(entries: list[LearningHistoryEntry]) -> str:
    if not entries:
        return ""
    rows = "\n".join(f"| {e.date:%Y-%m-%d} | {e.theme} | {e.level} | {e.source_demand_id} | {e.selection_criterion} |" for e in entries)
    return "| Date | Theme | Level | Source Demand | Selection Criterion |\n|---|---|---|---|---|\n" + rows


def run_mentor_stage(
    ai_provider: AIProvider,
    pipeline_repo: PipelineRepository,
    pipeline_stage_id: int,
    mentor_repo: MentorRepository,
    graph_memory: GraphMemoryPort,
    render_graph_mermaid: Callable[[list[GraphFact]], str],
    mentor_specialist: SpecialistDefinition,
    project_id: int,
    demand: Demand,
    executions: list[SpecialistExecution],
    committee_summary: str,
) -> tuple[LearningHistoryEntry, EpisodeResult | None, str]:
    """Returns (learning_entry, episode_result, study_markdown). Never raises for a malformed
    model response — falls back to a minimal, honest entry rather than skipping the mandatory
    study. episode_result is None only if there were no edges to record (nothing new learned)."""
    existing_history = mentor_repo.list_learning_history(project_id)
    existing_facts = graph_memory.get_recent_facts(project_id)

    delivery_context = "\n\n".join(f"### {e.specialist_key_snapshot}\n{e.raw_output}" for e in executions)
    delivery_context += f"\n\n### Committee\n{committee_summary}"

    system_prompt, user_message = build_mentor_prompt(
        mentor_specialist, demand, delivery_context, _render_learning_history_md(existing_history), render_graph_mermaid(existing_facts)
    )

    theme, level, criterion, study_markdown, new_edge_specs = None, 1, SelectionCriterion.CRITICAL_CONCEPT, "", []
    try:
        execution = execute_and_persist(
            ai_provider,
            pipeline_repo,
            mentor_specialist,
            SpecialistRole.ADVISOR,
            system_prompt,
            user_message,
            pipeline_stage_id=pipeline_stage_id,
            demand_id=demand.id,
            max_tokens=_MENTOR_MAX_TOKENS,
        )
        if execution.status != StageStatus.COMPLETED:
            raise RuntimeError(execution.error or "mentor AIProvider call failed")
        parsed = extract_json(execution.raw_output)
        theme = parsed.get("theme") or f"Reflexão sobre: {demand.title}"
        level = int(parsed.get("level", 1))
        criterion = SelectionCriterion(parsed.get("selection_criterion", "critical_concept"))
        study_markdown = parsed.get("study_markdown", "")
        new_edge_specs = parsed.get("new_graph_edges", []) or []
    except Exception as exc:  # noqa: BLE001 — the study must always be produced, even if the model reply was malformed
        logger.warning("demand=%s mentor response could not be parsed, falling back to a generic study entry: %s", demand.id, exc)
        theme = f"Reflexão sobre: {demand.title}"
        study_markdown = f"A etapa do mentor não conseguiu interpretar uma resposta estruturada para esta entrega ({demand.title})."

    learning_entry = mentor_repo.add_learning_entry(
        LearningHistoryEntry(
            id=None,
            project_id=project_id,
            date=datetime.now(timezone.utc),
            theme=theme,
            level=level,
            source_demand_id=demand.id,
            selection_criterion=criterion,
        )
    )

    edge_lines = [f"{spec.get('from', theme)} -> {spec.get('to')} ({spec.get('label', '')})" for spec in new_edge_specs if spec.get("to")]
    if not edge_lines:
        edge_lines = [f"{demand.title} -> {theme} (explored while delivering this demand)"]

    episode_result = graph_memory.add_episode(
        project_id=project_id,
        name=f"mentor-{demand.id}",
        body="\n".join(edge_lines),
        source_description="mentor stage",
        reference_time=datetime.now(timezone.utc),
    )
    return learning_entry, episode_result, study_markdown
