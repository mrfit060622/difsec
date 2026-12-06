"""Use-cases for submitting a demand and reading back its full trace. This is what
interface/api/routes_demands.py and scripts/submit_example_demand.py call — neither of them
talks to the DB or the orchestrator directly.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from psycortex.application import (
    azure_devops_integration_service,
    mentor_review_service,
    review_baseline_service,
    review_context_service,
    review_material_service,
    review_publication_service,
    rule_catalog_service,
)
from psycortex.application.demand_artifact_service import materialize_demand_artifacts
from psycortex.application.system_warning_service import record_system_warning
from psycortex.application.pipeline_orchestrator import (
    PipelineDependencies,
    reject_after_human_review,
    resume_after_human_approval,
    run_demand_pipeline,
)
from psycortex.config import get_settings
from psycortex.container import (
    get_ai_provider,
    get_context_engine,
    get_docgen_engine,
    get_graph_memory,
    get_repository_provider,
    get_repository_source,
)
from psycortex.domain.entities import Demand, Project
from psycortex.domain.enums import CommitteeVerdict, DemandStatus, DocType
from psycortex.infrastructure.config_loader import build_runtime_config

logger = logging.getLogger(__name__)


def ensure_project(project_slug: str, project_name: str | None = None) -> Project:
    with get_repository_provider() as repos:
        existing = repos.projects.get_by_slug(project_slug)
        if existing:
            return existing
        return repos.projects.create(Project(id=None, slug=project_slug, name=project_name or project_slug))


def create_demand(
    project_slug: str, title: str, description: str, submitted_by: str | None = None, consult_repository: bool = True,
    submitted_by_level: str | None = None, origin_demand_id: int | None = None, analyzed_commit: str | None = None,
    origin_context: str | None = None, base_commit: str | None = None,
) -> Demand:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        return repos.demands.create(
            Demand(
                id=None, project_id=project.id, title=title, description=description,
                submitted_by=submitted_by, consult_repository=consult_repository, submitted_by_level=submitted_by_level,
                origin_demand_id=origin_demand_id, analyzed_commit=analyzed_commit, origin_context=origin_context,
                base_commit=base_commit,
            )
        )


def _build_pipeline_deps(repos, project: Project, demand: Demand, with_review_material: bool = False) -> PipelineDependencies:
    """Shared by run_pipeline_for_demand and approve_and_resume_demand — both need the exact same
    dependency bundle, just at different points in a demand's lifecycle.

    `with_review_material`: only run_pipeline_for_demand asks for it. The material is fetched
    here exactly once per pipeline run (git reads plus a repository-wide search per new value,
    several seconds on a large repository) and that one string is what every specialist and
    committee call of the round receives. Approving or rejecting calls no reviewer, so building
    it there would be pure waste."""
    settings = get_settings()
    repository_source = get_repository_source()
    local_repository_path = repository_source.fetch_local_path(project) if demand.consult_repository else None
    return PipelineDependencies(
        ai_provider=get_ai_provider(),
        pipeline_repo=repos.pipelines,
        document_repo=repos.documents,
        knowledge_repo=repos.knowledge,
        mentor_repo=repos.mentor,
        playbook_snapshot_repo=repos.playbook_snapshots,
        graph_memory=get_graph_memory(),
        docgen_engine=get_docgen_engine(),
        context_engine=get_context_engine(),
        commit=repos.commit,
        projects_root=settings.projects_root,
        project_slug=project.slug,
        project_id=project.id,
        docs_output_dir=settings.docs_output_dir,
        repository_path=str(local_repository_path) if local_repository_path else None,
        review_material=_build_review_material(repos, project, demand) if with_review_material else "",
        specialist_concurrency=project.specialist_concurrency,
    )


def _build_review_material(repos, project: Project, demand: Demand) -> str:
    """Enrichment only, same non-fatal contract as the Context Engine's own summary: a review
    that can't get its verification material still runs, on the diff alone."""
    try:
        changed_files = [a.file_path for a in repos.demand_file_artifacts.list_for_demand(demand.id) if a.source == "git_diff"]
        return review_material_service.build_review_material(project, demand, changed_files)
    except Exception:  # noqa: BLE001 — see docstring
        logger.exception("demand=%s: falha ao montar o material de verificação — seguindo só com o diff", demand.id)
        return ""


def run_pipeline_for_demand(demand_id: int) -> None:
    """Runs the full pipeline for an already-created demand. Called from a FastAPI background
    task (or directly, e.g. from scripts/submit_example_demand.py) so the HTTP request that
    created the demand doesn't block on however many LLM calls the pipeline makes.

    Each pipeline stage commits independently (via the `commit` callable passed into
    PipelineDependencies) as soon as it finishes, so progress becomes visible to other DB
    connections — the dashboard, a concurrent demand's own run — one stage at a time, instead of
    only after the entire run (which can span many LLM round trips) finally completes. It also
    means an unhandled failure mid-pipeline never rolls back the stages that already succeeded —
    only work-in-progress from the interrupted stage is lost, which is the correct behavior.
    """
    settings = get_settings()

    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            return

        project = repos.projects.get_by_id(demand.project_id)
        specialists = repos.projects.list_specialists(demand.project_id)
        config = build_runtime_config(settings.projects_root, project.slug, settings.committee_round_cap)

        repos.demands.update_status(demand_id, str(DemandStatus.RUNNING))
        repos.commit()
        # PLANO-DIFSEC E6: `pending` on the PR while the analysis runs (only with PublicarNoAzure on).
        review_publication_service.publish_started_safely(demand_id, project.id)

        # PLANO-DIFSEC E7 (only with ContextoReduzidoE7 on): only the new hunks and what they need.
        reduced = _maybe_reduce_review_context(repos, project, demand)
        deps = _build_pipeline_deps(repos, project, demand, with_review_material=reduced is None)
        if reduced is not None:
            deps.review_material = reduced.material

        try:
            run = run_demand_pipeline(deps, demand, specialists, config)
        except Exception as exc:
            logger.exception("Pipeline run failed for demand %s", demand_id)
            # Discard whatever partial, uncommitted work the interrupted stage left behind —
            # everything before it is already durable thanks to the per-stage commits above.
            repos.rollback()
            repos.demands.update_status(demand_id, str(DemandStatus.FAILED), completed_at=datetime.now(timezone.utc))
            repos.commit()
            review_publication_service.publish_failed_safely(demand_id, type(exc).__name__, project.id)
            return

        # `run` (the PipelineRun dataclass returned above) is a snapshot from when it was
        # created — finish_run() only updates the DB row, never this in-memory object — so the
        # final status must be re-read from the repository, not assumed from `run.status`.
        final_run = repos.pipelines.get_run_by_demand(demand_id)
        if final_run and final_run.status == str(DemandStatus.NEEDS_HUMAN_REVIEW):
            repos.demands.update_status(demand_id, str(DemandStatus.NEEDS_HUMAN_REVIEW), completed_at=datetime.now(timezone.utc))
            repos.commit()
        elif final_run and final_run.status == str(DemandStatus.NEEDS_MORE_INFO):
            # See pipeline_orchestrator.run_demand_pipeline: every implementer reported blocked,
            # so no Committee ran and there is no accepted delivery — same non-terminal shape as
            # NEEDS_HUMAN_REVIEW above (completed_at set for dashboard filtering, but neither Modo
            # Mentor nor artifact materialization apply — there is nothing to teach from or deploy).
            repos.demands.update_status(demand_id, str(DemandStatus.NEEDS_MORE_INFO), completed_at=datetime.now(timezone.utc))
            repos.commit()
        else:
            repos.demands.update_status(demand_id, str(DemandStatus.COMPLETED), completed_at=datetime.now(timezone.utc))
            repos.commit()
            _maybe_generate_mentor_review(project, demand_id)
            _maybe_materialize_demand_artifacts(project, demand_id)
        if reduced is not None:
            _record_reviewed_hunks(repos, demand_id, reduced)
        # PLANO-DIFSEC E1: every decided code review lands in difsec.ExecucaoReview — a no-op for
        # any other demand, and never able to affect this one's outcome.
        review_baseline_service.record_review_execution_safely(demand_id, project.id)
        # PLANO-DIFSEC E2: the catalog's checkers over the same review, findings in difsec.Achado.
        rule_catalog_service.check_review_safely(demand_id, project.id)
        # PLANO-DIFSEC E6: the analysis on the PR (status, summary, comments) — never a decision:
        # a PR-sourced demand always stops above for a human (pipeline_orchestrator).
        review_publication_service.publish_analysis_safely(demand_id, project.id)


def _maybe_reduce_review_context(repos, project: Project, demand: Demand):
    """PLANO-DIFSEC E7: the reduced diff and material (application/review_context_service.py),
    only for a git-diff review and only with ConfiguracaoReview.ContextoReduzidoE7 on. The demand's
    description becomes the diff the reviewers actually get. None — today's behavior — when it's
    off, doesn't apply, or fails: a review never stops for its context to be smaller."""
    if not demand.base_commit or not demand.analyzed_commit or not review_context_service.enabled(repos):
        return None
    try:
        reduced = review_context_service.prepare(repos, project, demand, review_baseline_service.pr_id_for(demand))
    except Exception as exc:  # noqa: BLE001 — see docstring
        logger.exception("demand=%s: falha ao montar o contexto reduzido (E7) — seguindo com o contexto completo", demand.id)
        record_system_warning("demand_service._maybe_reduce_review_context", str(exc), project_id=project.id, demand_id=demand.id)
        return None
    if reduced is None:
        return None
    repos.demands.update_description(demand.id, reduced.description)
    repos.commit()
    demand.description = reduced.description
    for aviso in reduced.avisos:
        record_system_warning("review_context_service", f"{aviso}: contexto resumido para caber no orçamento de tokens",
                              project_id=project.id, demand_id=demand.id)
    return reduced


def _record_reviewed_hunks(repos, demand_id: int, reduced) -> None:
    """Only a review that reached a verdict saw its hunks; a failed round reviews them again."""
    try:
        run = repos.pipelines.get_run_by_demand(demand_id)
        decisions = repos.pipelines.list_committee_decisions(run.id) if run else []
        if decisions and decisions[-1].consolidated_verdict.is_judgment:
            review_context_service.record_reviewed(repos, reduced)
            repos.commit()
    except Exception:  # noqa: BLE001 — the cache only saves tokens later; never fails a review
        logger.exception("demand=%s: falha ao gravar os trechos revisados (E7)", demand_id)


def _maybe_generate_mentor_review(project: Project, demand_id: int) -> None:
    """Modo Mentor: additive, best-effort hook — runs only when this project opted in, and only
    after COMPLETED is already durable. Never allowed to affect demand status; see
    application/mentor_review_service.py's own non-fatal/timeout-bounded contract."""
    if not project.mentor_review_mode_enabled:
        return
    try:
        mentor_review_service.generate_review_for_demand(project.id, demand_id)
    except Exception:  # noqa: BLE001 — Modo Mentor must never affect a demand's outcome. In
        # practice generate_review_for_demand never lets an exception reach here (its own body is
        # one big try/except) — this stays as a safety net for whatever that contract doesn't
        # anticipate; the real failures are recorded inside that function's own except block.
        logger.exception("demand=%s mentor review generation failed (non-fatal)", demand_id)


def _maybe_materialize_demand_artifacts(project: Project, demand_id: int) -> None:
    """Writes this demand's full-file artifacts (application/demand_artifact_service.py) to disk
    once COMPLETED is already durable — additive, best-effort, same non-fatal contract as
    _maybe_generate_mentor_review right above. A demand with no artifacts (an ordinary free-text
    demand, never a diff review) is a normal, instant no-op."""
    try:
        materialize_demand_artifacts(project.slug, demand_id)
    except Exception as exc:  # noqa: BLE001 — must never affect a demand's outcome
        logger.exception("demand=%s artifact materialization failed (non-fatal)", demand_id)
        record_system_warning(
            "demand_service._maybe_materialize_demand_artifacts", str(exc), project_id=project.id, demand_id=demand_id,
        )


def _maybe_post_evidence_to_azure_devops(project: Project, demand_id: int) -> None:
    """PR-sourced demands only (Demand.external_reference set — see
    application/azure_devops_webhook_service.py) — same non-fatal contract as
    _maybe_generate_mentor_review above. Reads the committee-opinion document
    pipeline_orchestrator._run_documentation_stage already persisted moments earlier in this same
    call (resume_after_human_approval runs documentation before approve_and_resume_demand reaches
    this hook), so there is nothing to regenerate here — just read, attach, comment, complete.

    Plano de Saneamento M5 (2026-10-10): the outcome (None on full success, a human-readable
    summary otherwise) is always persisted on Demand.evidence_post_error — real incident
    (demandas #25/#26, 2026-10-08/09): an invalid PAT made every attempt fail with 401, and the
    only record of it was a server log line nobody happened to read before the next restart wiped
    it. Still never affects the demand's own already-decided status — this hook's own contract
    (see this module's docstring on _maybe_generate_mentor_review) stays non-fatal; it only makes
    the non-fatal failure visible instead of silent.
    """
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None or not demand.external_reference:
            return
        documents = repos.documents.list_documents_for_demand(demand_id)
    # list_documents_for_demand doesn't guarantee insertion order — max(key=id) picks the most
    # recently created committee-opinion document regardless of what order the query returned.
    committee_opinions = [d for d in documents if d.doc_type == DocType.COMMITTEE_OPINION]
    committee_doc = max(committee_opinions, key=lambda d: d.id) if committee_opinions else None
    if committee_doc is None:
        error = "Nenhum documento de parecer disponível para postar como evidência."
        logger.warning("demand=%s: %s", demand_id, error)
    else:
        try:
            error = azure_devops_integration_service.post_approval_evidence(project, demand, committee_doc)
        except Exception:  # noqa: BLE001 — must never affect a demand's outcome
            logger.exception("demand=%s postagem de evidência no Azure DevOps falhou (não-fatal)", demand_id)
            error = "Falha inesperada ao postar evidência — ver log do servidor para detalhes."
    with get_repository_provider() as repos:
        repos.demands.set_evidence_post_error(demand_id, error)
        repos.commit()


def _maybe_post_rejection_to_azure_devops(project: Project, demand_id: int, rejected_by: str, justification: str) -> None:
    """Lighter parallel hook to _maybe_post_evidence_to_azure_devops above — never completes the
    PR, only records the rejection on it. PLANO-DIFSEC E6: what was not done is persisted on
    Demand.evidence_post_error too, like the approval's, so the two platforms never disagree
    silently."""
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
    if demand is None or not demand.external_reference:
        return
    try:
        error = azure_devops_integration_service.post_rejection_notice(project, demand, rejected_by, justification)
    except Exception as exc:  # noqa: BLE001 — must never affect a demand's outcome
        logger.exception("demand=%s postagem de reprovação no Azure DevOps falhou (não-fatal)", demand_id)
        record_system_warning(
            "demand_service._maybe_post_rejection_to_azure_devops", str(exc), project_id=project.id, demand_id=demand_id,
        )
        error = "Falha inesperada ao postar a reprovação — ver log do servidor para detalhes."
    with get_repository_provider() as repos:
        repos.demands.set_evidence_post_error(demand_id, error)
        repos.commit()


def resend_decision_to_azure_devops(demand_id: int) -> str | None:
    """PLANO-DIFSEC E6: retries carrying the human decision already recorded in PsyCortex out on
    Azure DevOps — after a failure, or once ExecutarDecisaoNoAzure is turned on. Safe to repeat:
    every step already done is skipped (difsec.AcaoAzure). Returns what is still not done (None
    when everything is). Raises ValueError for a demand nobody decided."""
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        project = repos.projects.get_by_id(demand.project_id)
        run = repos.pipelines.get_run_by_demand(demand_id)
        decisions = repos.pipelines.list_committee_decisions(run.id) if run else []
    decision = decisions[-1] if decisions else None
    if demand.status == str(DemandStatus.COMPLETED) and decision and decision.approved_by:
        _maybe_post_evidence_to_azure_devops(project, demand_id)
    elif demand.status == str(DemandStatus.REJECTED) and decision and decision.rejected_by:
        _maybe_post_rejection_to_azure_devops(project, demand_id, decision.rejected_by, decision.rejection_justification or "")
    else:
        raise ValueError(f"Demanda {demand_id} não tem decisão humana para enviar ao Azure DevOps (status atual: {demand.status}).")
    with get_repository_provider() as repos:
        return repos.demands.get(demand_id).evidence_post_error


def approve_and_resume_demand(demand_id: int, approved_by: str, justification: str) -> None:
    """The "aprovar" action for a demand in DemandStatus.NEEDS_HUMAN_REVIEW (a committee verdict
    with recommendations — see pipeline_orchestrator.run_demand_pipeline). Records the approval on
    the committee round that caused the stop and resumes the pipeline from exactly where it
    stopped: documentation -> knowledge_registration -> mentor, then marks the demand COMPLETED.
    See docs/decisions/0023-human-approval-override-for-needs-human-review.md and
    docs/decisions/0026-pause-approve-reject-committee-recommendations.md.

    Raises ValueError for anything that isn't actually awaiting human review — the caller
    (interface/api/routes_demands.py) turns that into a 409, never a silent no-op.
    """
    if not approved_by.strip():
        raise ValueError("O nome de quem está aprovando é obrigatório.")
    if not justification.strip():
        raise ValueError("Justificativa é obrigatória para aprovar apesar do veredito do comitê.")

    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        if demand.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
            raise ValueError(f"Demanda {demand_id} não está aguardando revisão humana (status atual: {demand.status}).")
        incomplete_round_error = incomplete_round_approval_error(repos, demand_id)
        if incomplete_round_error:
            raise ValueError(incomplete_round_error)

        project = repos.projects.get_by_id(demand.project_id)
        specialists = repos.projects.list_specialists(demand.project_id)
        deps = _build_pipeline_deps(repos, project, demand)

        # PLANO-DIFSEC E6: a conditional transition, not a plain update — of two approvals sent at
        # once (a double click, two reviewers) only one goes on to complete the PR.
        if not repos.demands.transition_status(demand_id, str(DemandStatus.NEEDS_HUMAN_REVIEW), str(DemandStatus.RUNNING)):
            repos.rollback()
            raise ValueError(f"Demanda {demand_id} já está sendo decidida por outra requisição.")
        repos.commit()

        try:
            resume_after_human_approval(deps, demand, specialists, approved_by.strip(), justification.strip())
        except Exception:
            logger.exception("Human-approval resume failed for demand %s", demand_id)
            repos.rollback()
            repos.demands.update_status(demand_id, str(DemandStatus.FAILED), completed_at=datetime.now(timezone.utc))
            repos.commit()
            raise

        repos.demands.update_status(demand_id, str(DemandStatus.COMPLETED), completed_at=datetime.now(timezone.utc))
        repos.commit()
        _maybe_generate_mentor_review(project, demand_id)
        _maybe_materialize_demand_artifacts(project, demand_id)
        _maybe_post_evidence_to_azure_devops(project, demand_id)
        # Re-recorded: the calls made after the decision (documentation, mentor) belong to this
        # PR's cost too — see review_baseline_service.record_review_execution.
        review_baseline_service.record_review_execution_safely(demand_id, project.id)


def incomplete_round_approval_error(repos, demand_id: int) -> str | None:
    """Why this demand can't be approved, when its latest committee round is RODADA_INCOMPLETA
    (domain/enums.py) — None otherwise. A human may override what the Committee concluded; here
    it concluded nothing, and approving would record (and post to Azure DevOps, and possibly
    complete a PR) as reviewed a change some reviewers never saw. Reprovar stays available."""
    run = repos.pipelines.get_run_by_demand(demand_id)
    decisions = repos.pipelines.list_committee_decisions(run.id) if run else []
    if decisions and decisions[-1].consolidated_verdict == CommitteeVerdict.RODADA_INCOMPLETA:
        return (
            "A última rodada do Comitê ficou incompleta (a chamada de um ou mais especialistas falhou), então "
            "não há veredito para aprovar. Use 'Refazer análise' na demanda para rodar a revisão de novo."
        )
    return None


def reject_demand(demand_id: int, rejected_by: str, justification: str) -> None:
    """The "reprovar" action for a demand in DemandStatus.NEEDS_HUMAN_REVIEW — the counterpart to
    approve_and_resume_demand above. Runs synchronously (unlike approve): rejection only renders
    the committee opinion document (a template render, no LLM call), never knowledge_registration
    or mentor, so there's no long-running work to push onto a background task.

    Raises ValueError for anything that isn't actually awaiting human review — the caller turns
    that into a 409, never a silent no-op.
    """
    if not rejected_by.strip():
        raise ValueError("O nome de quem está reprovando é obrigatório.")
    if not justification.strip():
        raise ValueError("Justificativa é obrigatória para reprovar.")

    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        if demand.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
            raise ValueError(f"Demanda {demand_id} não está aguardando revisão humana (status atual: {demand.status}).")

        project = repos.projects.get_by_id(demand.project_id)
        deps = _build_pipeline_deps(repos, project, demand)

        # PLANO-DIFSEC E6: same guard as approve_and_resume_demand — one decision at a time.
        if not repos.demands.transition_status(demand_id, str(DemandStatus.NEEDS_HUMAN_REVIEW), str(DemandStatus.RUNNING)):
            repos.rollback()
            raise ValueError(f"Demanda {demand_id} já está sendo decidida por outra requisição.")
        repos.commit()

        try:
            reject_after_human_review(deps, demand, rejected_by.strip(), justification.strip())
        except Exception:
            logger.exception("Human-rejection failed for demand %s", demand_id)
            repos.rollback()
            repos.demands.update_status(demand_id, str(DemandStatus.FAILED), completed_at=datetime.now(timezone.utc))
            repos.commit()
            raise

        repos.demands.update_status(demand_id, str(DemandStatus.REJECTED), completed_at=datetime.now(timezone.utc))
        repos.commit()
        _maybe_post_rejection_to_azure_devops(project, demand_id, rejected_by.strip(), justification.strip())
        # E6: the human decision, recorded next to the technical recommendation.
        review_baseline_service.record_review_execution_safely(demand_id, project.id)


def pause_demand(demand_id: int, paused_by: str) -> None:
    """The "pausar" action for a demand in DemandStatus.NEEDS_HUMAN_REVIEW: a human is stepping
    away to go apply the committee's recommended action outside the pipeline (in the actual
    codebase) before coming back to decide aprovar/reprovar. Pure bookkeeping — no pipeline stage
    runs, nothing is re-analyzed; resume_demand below brings it straight back to the same decision
    point using the same analysis. See docs/decisions/0026-pause-approve-reject-committee-
    recommendations.md.
    """
    if not paused_by.strip():
        raise ValueError("O nome de quem está pausando é obrigatório.")

    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        if demand.status != str(DemandStatus.NEEDS_HUMAN_REVIEW):
            raise ValueError(f"Demanda {demand_id} não está aguardando revisão humana (status atual: {demand.status}).")

        run = repos.pipelines.get_run_by_demand(demand_id)
        if run is None:
            raise ValueError(f"Demanda {demand_id} não tem execução de pipeline para pausar.")
        decisions = repos.pipelines.list_committee_decisions(run.id)
        if not decisions:
            raise ValueError(f"Demanda {demand_id} não tem parecer do comitê para pausar.")

        repos.pipelines.pause_committee_decision(decisions[-1].id, paused_by.strip())
        repos.demands.update_status(demand_id, str(DemandStatus.PAUSED))
        repos.pipelines.set_run_status(run.id, str(DemandStatus.PAUSED))
        repos.commit()


def resume_demand(demand_id: int) -> None:
    """Brings a DemandStatus.PAUSED demand back to NEEDS_HUMAN_REVIEW, reusing the same committee
    analysis already on record — no re-analysis, no new AI call. From there the human decides
    aprovar or reprovar (or pausar again)."""
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        if demand.status != str(DemandStatus.PAUSED):
            raise ValueError(f"Demanda {demand_id} não está pausada (status atual: {demand.status}).")

        run = repos.pipelines.get_run_by_demand(demand_id)
        if run is None:
            raise ValueError(f"Demanda {demand_id} não tem execução de pipeline para retomar.")

        repos.demands.update_status(demand_id, str(DemandStatus.NEEDS_HUMAN_REVIEW))
        repos.pipelines.set_run_status(run.id, str(DemandStatus.NEEDS_HUMAN_REVIEW))
        repos.commit()


def reopen_demand(demand_id: int) -> None:
    """Brings an already-closed demand (COMPLETED or REJECTED) back to NEEDS_HUMAN_REVIEW, reusing
    the last committee analysis already on record — no re-analysis, no new AI call. Clears
    completed_at/finished_at (it's no longer "done") so execution-time displays stay accurate once
    it closes again."""
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        if demand.status not in (str(DemandStatus.COMPLETED), str(DemandStatus.REJECTED)):
            raise ValueError(f"Demanda {demand_id} não está concluída nem reprovada (status atual: {demand.status}).")

        run = repos.pipelines.get_run_by_demand(demand_id)
        if run is None:
            raise ValueError(f"Demanda {demand_id} não tem execução de pipeline para reabrir.")
        decisions = repos.pipelines.list_committee_decisions(run.id)
        if not decisions:
            raise ValueError(f"Demanda {demand_id} não tem parecer do comitê para reabrir a análise.")

        repos.demands.update_status(demand_id, str(DemandStatus.NEEDS_HUMAN_REVIEW), clear_completed_at=True)
        repos.pipelines.set_run_status(run.id, str(DemandStatus.NEEDS_HUMAN_REVIEW), clear_finished_at=True)
        repos.commit()


def redo_analysis(demand_id: int) -> None:
    """ADR-0032: discards a run left inconsistent by an infrastructure failure (a provider
    outage, a rate limit — e.g. the AI provider returning 500s mid-round, so a verdict got
    consolidated from failed-call fallbacks instead of a real analysis) and resets the demand to
    reprocess from scratch: same title, description, origin_context, business_notes. Everything
    derived from the discarded run — stages, executions, committee decisions, documents,
    knowledge entries, the Mentor's learning-history entry and Modo Mentor review — is wiped
    first, so nothing stale from the broken attempt sits next to what the fresh run produces.

    Deliberately not gated on proving a failure actually happened: a human judging the conclusion
    unreliable is reason enough (the UI is expected to surface this action prominently when a
    demand's trace shows a failed SpecialistExecution, but the backend doesn't require that
    signal). Only blocked while a pipeline run may currently be active (pending/running) — redoing
    then would race the in-flight background task and both would write to the same demand.

    Raises ValueError for an unknown demand or one currently pending/running — the caller
    (interface/api/routes_demands.py) turns that into a 404/409, never a silent no-op. The actual
    reprocessing (a real background task, same as original submission) is the caller's job, not
    this function's — it only prepares the demand to be resubmitted.
    """
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        if demand.status in (str(DemandStatus.PENDING), str(DemandStatus.RUNNING)):
            raise ValueError(f"Demanda {demand_id} já está em processamento (status atual: {demand.status}).")

        run = repos.pipelines.get_run_by_demand(demand_id)
        if run is not None:
            repos.pipelines.delete_run(run.id)
        repos.documents.delete_documents_for_demand(demand_id)
        repos.knowledge.delete_for_demand(demand_id)
        repos.mentor.delete_for_source_demand(demand_id)
        repos.mentor_reviews.delete_for_demand(demand_id)
        repos.demands.update_status(demand_id, str(DemandStatus.PENDING), clear_completed_at=True)
        repos.commit()


def set_business_notes(demand_id: int, business_notes: str) -> Demand:
    """Human-authored business context (ADR-0031) — editable at any time, regardless of demand
    status, unlike origin_context (system-generated once at creation). An empty/whitespace-only
    value clears the note (stored as None) rather than persisting an empty string.

    Raises ValueError for an unknown demand — same convention as every other write in this module.
    """
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None:
            raise ValueError(f"Demanda desconhecida: {demand_id}")
        updated = repos.demands.update_business_notes(demand_id, business_notes.strip() or None)
        repos.commit()
        return updated


def list_demands(project_slug: str) -> list[Demand]:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            return []
        return repos.demands.list_for_project(project.id)


def _demand_ref(demand: Demand | None) -> dict | None:
    """Just enough to link to a related demand — the full row carries the whole diff in `description`."""
    return {"id": demand.id, "title": demand.title, "status": str(demand.status)} if demand else None


def get_demand_trace(demand_id: int, project_id: int) -> dict | None:
    """ADR-0010: `project_id` is required, not optional — a demand that exists but belongs to a
    different project must read as "not found" to a caller scoped to `project_id`, the same way
    an unknown demand_id does. Do not add a default here; that would silently reopen the
    cross-tenant read this signature exists to close."""
    with get_repository_provider() as repos:
        demand = repos.demands.get(demand_id)
        if demand is None or demand.project_id != project_id:
            return None

        run = repos.pipelines.get_run_by_demand(demand_id)
        stages = repos.pipelines.list_stages(run.id) if run else []
        executions = repos.pipelines.list_executions_for_run(run.id) if run else []
        committee_decisions = repos.pipelines.list_committee_decisions(run.id) if run else []

        try:
            graph_facts = get_graph_memory().get_recent_facts(demand.project_id)
        except Exception:  # noqa: BLE001 — Neo4j being unreachable must not break the whole trace read
            logger.warning("demand=%s could not read graph facts (Neo4j unreachable?), showing trace without them", demand_id, exc_info=True)
            graph_facts = []

        origin = repos.demands.get(demand.origin_demand_id) if demand.origin_demand_id else None

        return {
            "demand": demand,
            "origin_demand": _demand_ref(origin),
            "correction_demands": [_demand_ref(d) for d in repos.demands.list_corrections(demand_id)],
            "pipeline_run": run,
            "stages": stages,
            "specialist_executions": executions,
            "committee_decisions": committee_decisions,
            "researched_components": repos.knowledge.list_components_for_demand(demand_id),
            "technical_decisions": repos.knowledge.list_technical_decisions_for_demand(demand_id),
            "knowledge_entries": repos.knowledge.list_knowledge_entries_for_demand(demand_id),
            "documents": repos.documents.list_documents_for_demand(demand_id),
            "learning_history": repos.mentor.list_learning_history(demand.project_id),
            "graph_facts": graph_facts,
        }
