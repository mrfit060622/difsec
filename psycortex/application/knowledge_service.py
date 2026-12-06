"""Extracts and persists the knowledge every specialist call already produced (per the JSON
schema in infrastructure/llm/prompt_builder.py): researched components (libraries, frameworks,
APIs, patterns, services, tech, concepts) and technical-decision candidates promoted to an
"ADR" only when the specialist's own answer confirms all 4 of the source system's conditions.
"""

from __future__ import annotations

from psycortex.domain.entities import Demand, ResearchedComponent, SpecialistExecution, TechnicalDecision
from psycortex.domain.enums import ComponentKind
from psycortex.domain.ports import KnowledgeRepository
from psycortex.infrastructure.llm.json_extract import JsonExtractionError, extract_json


def register_knowledge_from_executions(
    knowledge_repo: KnowledgeRepository, project_id: int, demand: Demand, executions: list[SpecialistExecution]
) -> tuple[list[ResearchedComponent], list[TechnicalDecision]]:
    components: list[ResearchedComponent] = []
    decisions: list[TechnicalDecision] = []

    for execution in executions:
        try:
            parsed = extract_json(execution.raw_output)
        except JsonExtractionError:
            continue

        for item in parsed.get("components_researched", []) or []:
            try:
                kind = ComponentKind(item.get("kind", "concept"))
            except ValueError:
                kind = ComponentKind.CONCEPT
            component = ResearchedComponent(
                id=None,
                demand_id=demand.id,
                name=item.get("name", "unknown"),
                kind=kind,
                reason=item.get("reason", ""),
                responsible_specialist_id=execution.specialist_id,
                adopted_solution=item.get("adopted_solution", ""),
            )
            components.append(knowledge_repo.add_component(component))

        candidate = parsed.get("decision_candidate")
        if candidate:
            decision = TechnicalDecision(
                id=None,
                project_id=project_id,
                demand_id=demand.id,
                scope=execution.specialist_key_snapshot,
                title=candidate.get("title", "Untitled decision"),
                context=candidate.get("context", ""),
                decision=candidate.get("decision", ""),
                alternatives_considered=candidate.get("alternatives_considered", []) or [],
                consequences=candidate.get("consequences", ""),
                is_adr=bool(candidate.get("meets_adr_criteria", False)),
                status="accepted",
            )
            decisions.append(knowledge_repo.add_technical_decision(decision))

    return components, decisions
