"""legacy-app content vertical, documentation follow-up (2026-08-22): a test diagnosis demand run
through the REAL seeded 'legacy-app' project (real specialists/playbooks/committee_convocation.yaml/
templates — nothing manually constructed here), using a scripted AIProvider (no real API cost),
mirroring tests/e2e/test_example_demand_flow.py's pattern for the 'default' project. Proves the
project's own content — not just psycortex application code — actually produces a client-presentable
diagnosis document end to end, closing the "documentation stage fails/skips" gap this follow-up
was asked to fix.

Demand text is a clearly-fictional, obviously-a-test scenario ("Sistema XPTO") combining both
playbooks' documented failure patterns — never a real client's data.
"""

from __future__ import annotations

from pathlib import Path

from psycortex.application.demand_service import create_demand, ensure_project, get_demand_trace
from psycortex.application.pipeline_orchestrator import PipelineDependencies, resume_after_human_approval, run_demand_pipeline
from psycortex.config import get_settings
from psycortex.domain.enums import DemandStatus, StageStatus, StageType
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.config_loader import build_runtime_config, seed_specialists
from psycortex.infrastructure.db.base import session_scope
from psycortex.infrastructure.db.repositories import (
    SqlDemandRepository,
    SqlDocumentRepository,
    SqlKnowledgeRepository,
    SqlMentorRepository,
    SqlPipelineRepository,
    SqlPlaybookSnapshotRepository,
    SqlProjectRepository,
)
from psycortex.infrastructure.context.filesystem_context_engine import FilesystemContextEngine
from psycortex.infrastructure.docgen.engine import DocgenEngine
from psycortex.infrastructure.db import models as m
from tests.fakes import FakeGraphMemory

DEMAND_TITLE = "Sistema XPTO — diagnostico de teste"
DEMAND_DESCRIPTION = (
    "Diagnostico de teste do Sistema XPTO, um ambiente legado .NET Framework / SQL Server. Dois "
    "problemas reportados em producao: (1) duplicate key violation ao persistir o CPF retornado "
    "pelo bureau externo, com suspeita de valor placeholder (00000000000); (2) falhas "
    "intermitentes de TLS handshake logo apos o deploy, com sintoma de race condition em um "
    "static constructor responsavel por configurar o protocolo de seguranca."
)

IMPLEMENTER_JSON = """```json
{"analysis": "Confirmed both patterns: a bureau CPF placeholder reaching persistence unvalidated, and a TLS static-constructor initialization race.",
 "components_researched": [{"name": "ServicePointManager", "kind": "api", "reason": "TLS protocol negotiation timing", "adopted_solution": "Set SecurityProtocol explicitly at startup"}],
 "decision_candidate": null,
 "confidence": 0.8,
 "confidence_rationale": "Both symptoms match previously-documented playbooks for this system."}
```"""

COMMITTEE_VERDICT_JSON = """```json
{"status": "aprovado_com_recomendacoes",
 "findings": "Both the bureau placeholder and the TLS static-initializer race carry real onboarding decision exposure.",
 "risks": "Some historical onboarding records may already carry the placeholder CPF value.",
 "recommendations": "Apply the two-layer bureau validation fix and the eager TLS protocol initialization fix; audit historical records.",
 "justification": "Fail-open external data handling plus an initialization-ordering race are both confirmed, non-blocking with a clear remediation path.",
 "confidence": 0.7}
```"""

MENTOR_JSON = """```json
{"theme": "Static-initialization races in legacy .NET services", "level": 1, "selection_criterion": "recurring",
 "study_markdown": "A static constructor's atomicity guarantee does not extend to side effects it triggers.",
 "new_graph_edges": []}
```"""


class LegacyAppScriptedAIProvider:
    """Distinguishes stage by prompt shape, same technique as
    tests/e2e/test_example_demand_flow.py's GenericScriptedAIProvider — works regardless of which
    of legacy-app's 3 real specialists routing/convocation actually selects."""

    def __init__(self):
        self.calls: list[str] = []

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls.append(request.metadata.get("specialist_key", ""))
        if "Technical Mentor" in request.system_prompt:
            text = MENTOR_JSON
        elif "Technical Committee" in request.system_prompt:
            text = COMMITTEE_VERDICT_JSON
        else:
            text = IMPLEMENTER_JSON
        return CompletionResult(text=text, model="scripted-model", stop_reason="end_turn", usage={"input_tokens": 1, "output_tokens": 1}, raw_response={}, provider="scripted")


def test_legacy_app_test_diagnosis_produces_a_client_presentable_document(tmp_path: Path, monkeypatch):
    settings = get_settings()
    graph_memory = FakeGraphMemory()
    # get_demand_trace() (called at the very end) reads via the container singleton, not `deps`
    # below — keep both pointed at the same fake so the trace reflects what the pipeline wrote
    # (same reason tests/e2e/test_example_demand_flow.py does this for the 'default' project).
    monkeypatch.setattr("psycortex.application.demand_service.get_graph_memory", lambda: graph_memory)

    with session_scope() as session:
        project = ensure_project("legacy-app")
        projects = SqlProjectRepository(session)
        specialists = seed_specialists(projects, settings.projects_root, "legacy-app", project.id)
        assert {s.key for s in specialists} == {"especialista-dotnet-legado", "especialista-risco-sistema", "compliance-engineer"}

    demand = create_demand("legacy-app", DEMAND_TITLE, DEMAND_DESCRIPTION, submitted_by="test_legacy_app_diagnosis_flow")

    with session_scope() as session:
        projects = SqlProjectRepository(session)
        config = build_runtime_config(settings.projects_root, "legacy-app", settings.committee_round_cap)
        provider = LegacyAppScriptedAIProvider()
        deps = PipelineDependencies(
            ai_provider=provider,
            pipeline_repo=SqlPipelineRepository(session),
            document_repo=SqlDocumentRepository(session),
            knowledge_repo=SqlKnowledgeRepository(session),
            mentor_repo=SqlMentorRepository(session),
            playbook_snapshot_repo=SqlPlaybookSnapshotRepository(session),
            commit=session.commit,
            docgen_engine=DocgenEngine(projects_root=settings.projects_root),
            context_engine=FilesystemContextEngine(),
            graph_memory=graph_memory,
            projects_root=settings.projects_root,
            project_slug="legacy-app",
            project_id=project.id,
            docs_output_dir=tmp_path,
        )
        demand_row = SqlDemandRepository(session).get(demand.id)
        all_specialists = projects.list_specialists(project.id)

        run = run_demand_pipeline(deps, demand_row, all_specialists, config)

        pipelines = deps.pipeline_repo
        stages = {s.stage_type: s for s in pipelines.list_stages(run.id)}

        # --- routing + change_type: real keyword content actually matches ---
        routing_output = stages[StageType.ROUTING].output_json
        expected_implementers = {"especialista-dotnet-legado", "compliance-engineer"}
        assert set(routing_output["selected_specialist_keys"]) == expected_implementers

        decisions = pipelines.list_committee_decisions(run.id)
        assert len(decisions) == 1
        decision = decisions[0]
        assert decision.change_types == ["legacy_app_diagnosis"]
        # self-review exclusion: both implementers excluded, leaving only the risk specialist —
        # who joins the roster purely via always_include_in_committee_for.
        committee_keys = {v.specialist_key for v in decision.individual_verdicts}
        assert committee_keys == {"especialista-risco-sistema"}
        assert not decision.consolidated_verdict.blocks_approval
        assert decision.consolidated_verdict.has_recommendations

        # aprovado_com_recomendacoes still carries a recommendation, so the pipeline stops for a
        # human decision instead of auto-completing (ADR-0026) — simulate the "aprovar" action
        # (recommendation already accounted for) to reach the same documentation/knowledge/mentor
        # stages this test's own point is actually about.
        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.NEEDS_HUMAN_REVIEW)
        assert stages.get(StageType.DOCUMENTATION) is None

        run = resume_after_human_approval(
            deps, demand_row, all_specialists, "test_legacy_app_diagnosis_flow", "Recomendacoes aceitas, nada bloqueante."
        )
        stages = {s.stage_type: s for s in pipelines.list_stages(run.id)}

        # --- documentation: THE point of this test — must complete, not fail/skip ---
        assert stages[StageType.DOCUMENTATION].status == StageStatus.COMPLETED, stages[StageType.DOCUMENTATION].error
        documents = deps.document_repo.list_documents_for_demand(demand.id)
        assert {d.doc_type for d in documents} == {"committee_opinion", "daily_study"}

        report = next(d for d in documents if d.doc_type == "committee_opinion")
        assert "html" in report.rendered_formats and Path(report.rendered_formats["html"]).exists()
        assert "markdown" in report.rendered_formats and Path(report.rendered_formats["markdown"]).exists()

        markdown_text = Path(report.rendered_formats["markdown"]).read_text(encoding="utf-8")
        # Client-presentable structure, not a raw dump — pt-BR since ADR-0025 (all generated
        # document/prompt text is Portuguese, this platform is demoed in pt-BR):
        assert "Resumo Executivo" in markdown_text
        assert "Problemas Identificados, por Severidade" in markdown_text
        assert "### Médio" in markdown_text  # aprovado_com_recomendacoes -> Médio
        assert "Playbooks Referenciados" in markdown_text
        # Both playbooks were actually applied to the implementers' guidance (owning_specialists
        # includes especialista-dotnet-legado/compliance-engineer) — must show up by id.
        assert "bureau-placeholder-document-number" in markdown_text
        assert "static-initializer-tls-race-condition" in markdown_text
        assert "Sistema XPTO" in markdown_text

        # --- knowledge_registration / mentor: unaffected, same as any other project ---
        assert stages[StageType.KNOWLEDGE_REGISTRATION].status == StageStatus.COMPLETED
        assert stages[StageType.MENTOR].status == StageStatus.COMPLETED

        run_row = session.get(m.PipelineRunModel, run.id)
        assert run_row.status == str(DemandStatus.COMPLETED)

    trace = get_demand_trace(demand.id, project.id)
    assert trace["demand"].id == demand.id
