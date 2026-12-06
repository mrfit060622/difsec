"""Submits one concrete example demand through the real pipeline (real Anthropic API — costs
money, needs ANTHROPIC_API_KEY set in .env) and prints the full trace, to prove the MVP flow
end to end: intake -> routing -> specialist_execution -> committee -> documentation ->
knowledge_registration -> mentor -> completion.

Usage:
    .venv/Scripts/python.exe scripts/submit_example_demand.py
"""

from __future__ import annotations

from psycortex.application.demand_service import create_demand, get_demand_trace, run_pipeline_for_demand
from psycortex.config import get_settings
from psycortex.logging_config import configure_logging

EXAMPLE_TITLE = "Add input validation to the user registration endpoint"
EXAMPLE_DESCRIPTION = (
    "The user registration endpoint currently accepts request bodies without validating field "
    "types or required fields, which lets malformed data reach the database layer. Add proper "
    "input validation to the endpoint, review the change, and document what changed."
)


def _print_trace(trace: dict) -> None:
    demand = trace["demand"]
    print(f"\nDemand #{demand.id}: {demand.title}")
    print(f"Status: {demand.status}\n")

    print("Pipeline stages:")
    for stage in trace["stages"]:
        marker = "round " + str(stage.round_number) if stage.round_number > 1 else ""
        print(f"  - {stage.stage_type:22s} {stage.status:10s} {marker} {('ERROR: ' + stage.error) if stage.error else ''}")

    print("\nSpecialists used:")
    for execution in trace["specialist_executions"]:
        print(f"  - {execution.specialist_key_snapshot} ({execution.specialist_role_snapshot}) -> {execution.status}")

    print("\nCommittee decisions:")
    for decision in trace["committee_decisions"]:
        print(f"  - round {decision.round_number}: {decision.consolidated_verdict}")
        for verdict in decision.individual_verdicts:
            print(f"      {verdict.specialist_key}: {verdict.status}")

    print("\nDocuments produced:")
    for document in trace["documents"]:
        print(f"  - {document.doc_type}: {document.title} -> {list(document.rendered_formats.values())}")

    print("\nResearched components:")
    for component in trace["researched_components"]:
        print(f"  - {component.name} ({component.kind}): {component.adopted_solution}")

    print("\nTechnical decisions:")
    for decision in trace["technical_decisions"]:
        print(f"  - {decision.title} (ADR: {decision.is_adr})")

    print("\nLearning generated:")
    for entry in trace["learning_history"]:
        if entry.source_demand_id == demand.id:
            print(f"  - {entry.theme} (level {entry.level}, {entry.selection_criterion})")


def main() -> None:
    configure_logging()
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise SystemExit(
            "ANTHROPIC_API_KEY is not set in .env — this script calls the real Anthropic API "
            "and needs a real key. Set it in .env, then re-run this script."
        )

    demand = create_demand("default", EXAMPLE_TITLE, EXAMPLE_DESCRIPTION, submitted_by="submit_example_demand.py")
    print(f"Created demand #{demand.id}, running pipeline...")

    run_pipeline_for_demand(demand.id)

    trace = get_demand_trace(demand.id, demand.project_id)
    _print_trace(trace)


if __name__ == "__main__":
    main()
