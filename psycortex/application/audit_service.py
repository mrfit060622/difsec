"""Módulo 09 (Auditor, ADR-0011): proactive, repository-wide audit runs — independent of any
Demand. Mirrors demand_service.py's shape: a synchronous `start_audit_run` (so an HTTP caller
gets an id back immediately) plus a `run_audit` background-task entry point that does the actual
LLM work, one committed step at a time.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from psycortex.application import documentation_service
from psycortex.application.code_access_log_service import log_code_access
from psycortex.application.specialist_runner import BatchItem, execute_and_persist, execute_batch_and_persist
from psycortex.config import get_settings
from psycortex.container import get_ai_provider, get_context_engine, get_docgen_engine, get_model_pricing, get_repository_provider, get_repository_source
from psycortex.domain.cost import estimate_cost_usd
from psycortex.domain.entities import AuditFinding, AuditRun, SpecialistExecution
from psycortex.domain.enums import AuditCategory, AuditSeverity, CodeAccessSource, SpecialistRole, StageStatus
from psycortex.domain.ports import BatchAIProvider
from psycortex.infrastructure.config_loader import load_audit_roster
from psycortex.infrastructure.context.file_sampler import sample_file_contents
from psycortex.infrastructure.db.repositories import SqlAuditRepository
from psycortex.infrastructure.llm.json_extract import JsonExtractionError, extract_json
from psycortex.infrastructure.llm.prompt_builder import build_audit_prompt

logger = logging.getLogger(__name__)

# A proactive audit response enumerates every finding it identified (not one verdict, one
# analysis), each with a detailed exposure statement — meaningfully longer than the 4096-token
# default other SpecialistExecution callers use. A truncated response is invalid JSON, which
# json_extract.py can't parse, which silently drops every finding the specialist wrote (found the
# hard way — 2026-08-22, a real audit run lost real findings from 2 of 3 specialists this way
# before this constant existed; see docs/decisions for the follow-up).
_AUDIT_MAX_TOKENS = 16000

# Worst-first — the same ordering-list pattern committee_service._SEVERITY_ORDER uses to pick a
# single consolidated verdict, applied here only to sort an independent findings list (an audit
# has no single verdict to consolidate into, so the function itself doesn't transfer, only the
# "list severities worst-first" idea does).
_SEVERITY_SORT_ORDER = [AuditSeverity.CRITICAL, AuditSeverity.HIGH, AuditSeverity.MEDIUM, AuditSeverity.LOW]


def start_audit_run(project_slug: str) -> AuditRun:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        return repos.audits.create_run(AuditRun(id=None, project_id=project.id))


def run_audit(audit_run_id: int) -> None:
    """Runs one full audit: builds repository context once, then convenes the fixed audit
    roster (projects/<slug>/committee_convocation.yaml: audit_roster) one specialist at a time,
    committing after each so a mid-run failure never loses already-persisted findings. Never
    modifies any file in the target repository — it only reads (via ContextEngine/file_sampler)
    and writes AuditFinding rows.
    """
    settings = get_settings()
    ai_provider = get_ai_provider()
    context_engine = get_context_engine()
    repository_source = get_repository_source()

    with get_repository_provider() as repos:
        audits = repos.audits
        projects = repos.projects
        pipelines = repos.pipelines

        run = audits.get_run(audit_run_id)
        if run is None:
            return
        project = projects.get_by_id(run.project_id)

        # AuditRepository.finish_run always stamps finished_at, so there is no clean way to mark
        # an interim RUNNING state without that timestamp lying while work is still in progress —
        # the run stays PENDING (set at create_run) until this function reaches a real terminal
        # outcome below, same append-only-until-terminal contract as the repository's own docstring.
        # Módulo 14: covers both "nothing configured" and "GitHub clone/sync failed" — either way
        # RepositorySource degrades to None, never an exception.
        repository_path = repository_source.fetch_local_path(project)
        if repository_path is None:
            audits.finish_run(run.id, str(StageStatus.FAILED), error="Nenhum repositório configurado ou repositório inacessível. Não há nada para auditar.")
            repos.commit()
            return

        try:
            project_context = context_engine.build_context(repository_path).summary
            sample_result = sample_file_contents(repository_path)
            file_samples = sample_result.text
            # Commits here before logging (even though nothing's been written yet — only reads
            # so far) so the outer session isn't sitting on an open transaction when
            # log_code_access opens its own independent one right below: two sessions each
            # trying to hold a write lock on the same SQLite file otherwise deadlocks
            # ("database is locked") — same timing fix as pipeline_orchestrator._run_specialist_
            # execution_stage's own CONTEXT_ENGINE log call.
            repos.commit()
            log_code_access(
                project.id, CodeAccessSource.AUDIT, str(repository_path), sample_result.files_sampled,
                detail=f"Auditoria #{audit_run_id}",
            )

            roster_keys = load_audit_roster(settings.projects_root, project.slug)
            all_specialists = {s.key: s for s in projects.list_specialists(project.id)}
            roster = [all_specialists[key] for key in roster_keys if key in all_specialists]

            if not roster:
                audits.finish_run(run.id, str(StageStatus.FAILED), error="A lista de auditoria resultou em zero especialistas. Verifique audit_roster em committee_convocation.yaml.")
                repos.commit()
                return

            items = []
            for specialist in roster:
                system_prompt, user_message = build_audit_prompt(specialist, project_context, file_samples)
                items.append(
                    BatchItem(
                        specialist=specialist, role=SpecialistRole.ADVISOR, system_prompt=system_prompt, user_message=user_message,
                        audit_run_id=run.id, max_tokens=_AUDIT_MAX_TOKENS,
                    )
                )

            # AI cost-orchestration Etapa E (ADR-0021): proactive audit scans have no urgency —
            # unlike the reactive decision-ledger path (specialist_execution/committee, which stays
            # fully synchronous), this is where a provider's Batch API (cheaper, but asynchronous)
            # actually fits. Only submitted when the active provider implements BatchAIProvider
            # (Anthropic today; OpenAI deliberately doesn't — see ADR-0021).
            executions_by_key: dict[str, SpecialistExecution] = {}
            if isinstance(ai_provider, BatchAIProvider):
                batch_executions = execute_batch_and_persist(
                    ai_provider, pipelines, items,
                    poll_interval_seconds=settings.audit_batch_poll_interval_seconds,
                    timeout_seconds=settings.audit_batch_poll_timeout_seconds,
                )
                if batch_executions is not None:
                    for execution in batch_executions:
                        executions_by_key[execution.specialist_key_snapshot] = execution
                    repos.commit()

            # Synchronous fallback for whatever the batch path didn't cover — the provider doesn't
            # support batch at all, or the batch didn't finish within the configured timeout.
            for item in items:
                if item.specialist.key in executions_by_key:
                    continue
                execution = execute_and_persist(
                    ai_provider, pipelines, item.specialist, SpecialistRole.ADVISOR, item.system_prompt, item.user_message,
                    audit_run_id=run.id, max_tokens=_AUDIT_MAX_TOKENS,
                )
                executions_by_key[item.specialist.key] = execution
                repos.commit()

            for specialist_key, execution in executions_by_key.items():
                if execution.status == StageStatus.COMPLETED:
                    _register_findings(audits, run.id, specialist_key, execution.raw_output)
            repos.commit()

            audits.finish_run(run.id, str(StageStatus.COMPLETED))
            repos.commit()

            # Consolidated report document, same non-fatal "must not undo a successful outcome"
            # contract as pipeline_orchestrator._run_documentation_stage: a template/rendering
            # failure here must never flip an already-COMPLETED audit run to FAILED — the findings
            # themselves are already durable above regardless of whether this document renders.
            try:
                findings = audits.list_findings_for_run(run.id)
                findings.sort(key=lambda f: _SEVERITY_SORT_ORDER.index(f.severity))
                documentation_service.generate_audit_report_document(
                    get_docgen_engine(), repos.documents, project.slug, project.id, audits.get_run(run.id), findings, settings.docs_output_dir,
                )
                repos.commit()
            except Exception as exc:  # noqa: BLE001 — report rendering failures must not affect the audit outcome
                logger.warning("audit_run=%s report document rendering failed: %s", run.id, exc)
        except Exception as exc:  # noqa: BLE001 — persisted as a failed run, not raised further
            logger.exception("Audit run %s failed for project %s", audit_run_id, project.slug)
            repos.rollback()
            audits.finish_run(run.id, str(StageStatus.FAILED), error=str(exc))
            repos.commit()


def _register_findings(audits: SqlAuditRepository, audit_run_id: int, specialist_key: str, raw_output: str) -> None:
    try:
        parsed = extract_json(raw_output)
    except JsonExtractionError:
        return

    for item in parsed.get("findings", []) or []:
        try:
            severity = AuditSeverity(item.get("severity"))
            category = AuditCategory(item.get("category"))
        except ValueError:
            continue  # malformed enum value — skip this finding, don't fail the whole run

        confidence = item.get("confidence")
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not (0.0 <= confidence <= 1.0):
            confidence = None

        audits.create_finding(
            AuditFinding(
                id=None,
                audit_run_id=audit_run_id,
                specialist_key=specialist_key,
                severity=severity,
                category=category,
                location=item.get("location", ""),
                description=item.get("description", ""),
                recommendation=item.get("recommendation", ""),
                confidence=confidence,
            )
        )


def list_audit_runs(project_slug: str) -> list[AuditRun]:
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            return []
        return repos.audits.list_runs_for_project(project.id)


def get_audit_run_detail(run_id: int, project_id: int) -> dict | None:
    """`project_id` required, not optional — same ADR-0010 convention as get_demand_trace: a run
    that exists but belongs to a different project must read as not-found to a caller scoped to
    `project_id`."""
    with get_repository_provider() as repos:
        run = repos.audits.get_run(run_id)
        if run is None or run.project_id != project_id:
            return None
        findings = repos.audits.list_findings_for_run(run_id)
        findings.sort(key=lambda f: _SEVERITY_SORT_ORDER.index(f.severity))
        return {"run": run, "findings": findings}


@dataclass
class AuditCostSummary:
    """AI cost-orchestration Etapa E (ADR-0021): estimated, same "derived on demand, never
    persisted" contract as ProjectMetrics' cost fields (ADR-0017) — correcting a stale price in
    model_pricing.yaml also corrects this retroactively."""

    actual_cost_usd: float = 0.0
    # What this run would have cost had every priced call gone through the Batch API — equal to
    # actual_cost_usd for calls that already did use batch, lower than actual for ones that didn't.
    potential_batch_cost_usd: float = 0.0
    missed_batch_savings_usd: float = 0.0
    priced_call_count: int = 0
    unpriced_call_count: int = 0
    batch_call_count: int = 0
    sync_call_count: int = 0


def compute_audit_cost_summary(run_id: int) -> AuditCostSummary:
    """Surfaced on the audit run detail page — not `/projects/{slug}/metrics`, which is scoped to
    demand-driven (`pipeline_stage_id`-linked) executions only (ADR-0017 Decision 4); this reads
    `audit_run_id`-linked ones via the same `PipelineRepository.list_executions_for_audit_run`
    the Auditor's own decision ledger already uses. `missed_batch_savings_usd` answers the user's
    own framing for this Etapa: "how much is being lost by not having batch available" — nonzero
    only for calls that ran synchronously (provider doesn't support Batch API, or a batch timed
    out) where a batch price is actually configured for that model.
    """
    pricing_table = get_model_pricing()
    with get_repository_provider() as repos:
        executions = repos.pipelines.list_executions_for_audit_run(run_id)

    summary = AuditCostSummary()
    for execution in executions:
        pricing = pricing_table.get((execution.provider_used, execution.model_used))
        actual = estimate_cost_usd(execution.usage_json, pricing, via_batch=execution.via_batch)
        if actual is None:
            summary.unpriced_call_count += 1
            continue

        summary.priced_call_count += 1
        summary.actual_cost_usd += actual
        if execution.via_batch:
            summary.batch_call_count += 1
            summary.potential_batch_cost_usd += actual
            continue

        summary.sync_call_count += 1
        potential = estimate_cost_usd(execution.usage_json, pricing, via_batch=True)
        if potential is None:
            # No batch price configured for this model — nothing to compare against, so this
            # call contributes its actual cost to "potential" too (i.e. no claimed savings).
            summary.potential_batch_cost_usd += actual
            continue
        summary.potential_batch_cost_usd += potential
        summary.missed_batch_savings_usd += actual - potential

    return summary
