"""Runs one specialist against one demand: builds the prompt, calls the AIProvider, persists
the full prompt+output as a SpecialistExecution row. `run_specialist` is the unit the orchestrator
calls once per selected specialist; `execute_and_persist` is the shared "call provider, catch
errors, persist" mechanics also reused by committee_service for committee-member calls, which
need the same execution bookkeeping but a different prompt shape and a different response schema.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from psycortex.config import get_settings
from psycortex.container import get_model_tier_table
from psycortex.domain.entities import Demand, SpecialistDefinition, SpecialistExecution
from psycortex.domain.enums import SpecialistRole, StageStatus
from psycortex.domain.ports import AIProvider, BatchAIProvider, BatchCompletionRequest, CompletionRequest, CompletionResult, PipelineRepository
from psycortex.infrastructure.llm.json_extract import JsonExtractionError, extract_json
from psycortex.infrastructure.llm.prompt_builder import build_specialist_prompt
from psycortex.infrastructure.retry import call_with_retry

logger = logging.getLogger(__name__)

# Secret-hardening / cost-safety pass (2026-08-26, before the first external-client run): the
# same truncated-JSON-loses-real-data risk audit_service._AUDIT_MAX_TOKENS was raised for also
# applies here — a specialist's analysis response has a free-text `analysis` field plus a
# `components_researched` array that can genuinely grow for a non-trivial demand, and a truncated
# response is invalid JSON (json_extract.py can't parse it), silently dropping the whole analysis.
# 8192, not audit's 16000: this call is scoped to one demand, not a whole-repository proactive
# scan, so the realistic upper bound on response size is smaller.
_SPECIALIST_MAX_TOKENS = 8192

# Real incident (2026-10-06, demand #20): a git-diff review submitted against the wrong base_ref
# produced an 816,887-character demand description (since fixed upstream — see
# git_diff_reader._MAX_CHANGED_FILES_ALLOWED and code_review_service._MAX_CHANGED_FILES_LISTED).
# Every specialist call for that demand got a prompt that size and the local Claude Bridge
# (claude_bridge_provider.py, http://127.0.0.1:8765/chat) answered every single one with an opaque
# "500 Internal Server Error" — no specialist-specific bug, just a context too big for the
# underlying call to handle, discovered only after minutes of real wall-clock time per failed call.
# Upstream callers (code_review_service, correction_service, ...) already bound the pieces they
# control, but this is the one chokepoint every LLM call in the system passes through (specialists,
# committee members, audit, mentor) — guarding here catches any oversized prompt regardless of
# which caller produced it (including a `redo_analysis` on an old demand created before an upstream
# cap existed, which resends the same already-oversized stored text verbatim). Chosen value: safely
# above every legitimate bounded prompt in this codebase (diff capped at 60_000 chars, file list at
# ~200 entries, repo context summary at 6_000 chars) and safely below the point where real analyses
# get cut off, while still well under what caused the 2026-10-06 failures.
_MAX_PROMPT_CHARS = 300_000


def _resolve_model_override(specialist: SpecialistDefinition) -> str | None:
    """AI cost-orchestration Etapa C (ADR-0019): an explicit `model_override` always wins — this
    only resolves `model_tier` when no pin was set. `model_tier="standard"` (every specialist that
    predates this field) always resolves to None here, deliberately: it means "no override", i.e.
    the provider's own configured default_model, exactly as before Etapa C. Only "economy"/
    "premium" (or any future tier with a model_tiers.yaml entry) ever produces a concrete override.
    """
    if specialist.model_override:
        return specialist.model_override
    if specialist.model_tier == "standard":
        return None
    settings = get_settings()
    return get_model_tier_table().get((settings.ai_provider, specialist.model_tier))


def _extract_confidence(raw_output: str) -> tuple[float | None, str | None]:
    """ADR-0009 (Auditor): confidence is self-reported inside the same JSON response every stage
    already returns — never required, never defaulted. Any parse failure or out-of-range value
    degrades to (None, None), same "never raise for enrichment data" contract as ContextEngine
    and the committee's own malformed-verdict handling; it must never be read as "confidence 0".
    """
    try:
        parsed = extract_json(raw_output)
    except JsonExtractionError:
        return None, None
    confidence = parsed.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not (0.0 <= confidence <= 1.0):
        return None, None
    rationale = parsed.get("confidence_rationale")
    return float(confidence), rationale if isinstance(rationale, str) else None


def _extract_blocked(raw_output: str) -> tuple[bool, str | None]:
    """Same self-reported, same-JSON-response mechanism as _extract_confidence above, for the
    `blocked`/`blocked_reason` pair (see domain/entities.py:SpecialistExecution.blocked). Any
    parse failure or malformed shape degrades to (False, None) — never block a demand's progress
    because a specialist's response happened to omit or malform this optional field; only an
    explicit `"blocked": true` counts."""
    try:
        parsed = extract_json(raw_output)
    except JsonExtractionError:
        return False, None
    blocked = parsed.get("blocked")
    if blocked is not True:
        return False, None
    reason = parsed.get("blocked_reason")
    return True, reason if isinstance(reason, str) and reason.strip() else None


def _complete_with_retry(ai_provider: AIProvider, request: CompletionRequest) -> CompletionResult:
    """Thin wrapper over infrastructure/retry.py:call_with_retry (Plano de Saneamento M9,
    2026-10-10 — consolidates what used to be this module's own independent retry loop, which
    drifted from infrastructure/vcs/azure_devops_client.py's near-identical copy). See that
    module's own docstring for the policy (one retry, skipped when the failed attempt already
    took too long to read as a transient blip)."""
    return call_with_retry(
        lambda: ai_provider.complete(request),
        description=f"AIProvider call for specialist={request.metadata.get('specialist_key')}",
    )


def _apply_completion_result(execution: SpecialistExecution, result: CompletionResult) -> None:
    execution.raw_output = result.text
    execution.model_used = result.model
    execution.provider_used = result.provider
    execution.usage_json = result.usage or {}
    execution.status = StageStatus.COMPLETED
    execution.confidence, execution.confidence_rationale = _extract_confidence(result.text)
    execution.blocked, execution.blocked_reason = _extract_blocked(result.text)


def _apply_completion_failure(execution: SpecialistExecution, exc: Exception) -> None:
    execution.status = StageStatus.FAILED
    execution.error = str(exc)


def execute_and_persist(
    ai_provider: AIProvider,
    pipeline_repo: PipelineRepository,
    specialist: SpecialistDefinition,
    role: SpecialistRole,
    system_prompt: str,
    user_message: str,
    *,
    pipeline_stage_id: int | None = None,
    audit_run_id: int | None = None,
    demand_id: int | None = None,
    playbook_snapshot_hash: str | None = None,
    cacheable_system_prefix: str | None = None,
    max_tokens: int = 4096,
    commit: Callable[[], None] | None = None,
) -> SpecialistExecution:
    """Calls the AIProvider with an already-assembled prompt and persists the outcome as a
    SpecialistExecution — success or failure, always persisted for full traceability.

    Exactly one of `pipeline_stage_id` (a demand's specialist_execution/committee stage) or
    `audit_run_id` (a proactive Módulo 09 audit, ADR-0011) is expected to be set by the caller —
    this is the one function every "call an LLM and persist a SpecialistExecution" path in the
    system shares, so a new caller widens it rather than duplicating its bookkeeping.

    `max_tokens` defaults to CompletionRequest's own default (4096) — enough for a single
    specialist analysis or one committee verdict, but a multi-finding proactive audit response
    (application/audit_service.py) needs more room: a truncated response is invalid JSON, which
    json_extract.py can't parse, which silently drops every finding the specialist actually wrote
    (found the hard way — 2026-08-22, a real audit run against a real client repo lost real
    findings this way before this parameter existed).

    `commit` (ADR-0030: real-time esteira progress) — when given, this creates the row as RUNNING
    and commits it *before* calling the provider, then updates and commits it again once the call
    resolves, so a caller polling the trace mid-round can see exactly which agent is in flight
    right now, not just a batch of results that all appear at once when the whole round finishes.
    None (the default) preserves the original single-insert-at-the-end behavior for callers that
    don't need this (audit runs, mentor calls, triage) — those still show up atomically, same as
    before this parameter existed.
    """
    metadata = {"specialist_key": specialist.key}
    if demand_id is not None:
        metadata["demand_id"] = str(demand_id)
    if audit_run_id is not None:
        metadata["audit_run_id"] = str(audit_run_id)
    resolved_model_override = _resolve_model_override(specialist)
    if resolved_model_override:
        metadata["model_override"] = resolved_model_override

    execution = SpecialistExecution(
        id=None,
        pipeline_stage_id=pipeline_stage_id,
        audit_run_id=audit_run_id,
        specialist_id=specialist.id,
        specialist_key_snapshot=specialist.key,
        specialist_role_snapshot=str(role),
        prompt_sent=f"[SYSTEM]\n{system_prompt}\n\n[USER]\n{user_message}",
        raw_output="",
        model_used="",
        status=StageStatus.RUNNING,
        playbook_snapshot_hash=playbook_snapshot_hash,
    )
    if commit is not None:
        execution = pipeline_repo.create_execution(execution)
        commit()

    prompt_chars = len(system_prompt) + len(user_message)
    if prompt_chars > _MAX_PROMPT_CHARS:
        execution.status = StageStatus.FAILED
        execution.error = (
            f"Prompt final tem {prompt_chars} caracteres, acima do limite seguro de "
            f"{_MAX_PROMPT_CHARS} — a chamada ao provedor de IA nem foi tentada, para não repetir "
            "o erro genérico '500 Internal Server Error' que um contexto grande demais causa no "
            "provedor. Verifique a origem do texto desta demanda (diff e lista de arquivos "
            "deveriam estar truncados antes de chegar aqui)."
        )
        logger.warning(
            "Prompt too large for specialist=%s demand=%s audit_run=%s: %s chars (limit %s)",
            specialist.key, demand_id, audit_run_id, prompt_chars, _MAX_PROMPT_CHARS,
        )
    else:
        try:
            result = _complete_with_retry(
                ai_provider,
                CompletionRequest(
                    system_prompt=system_prompt,
                    user_message=user_message,
                    metadata=metadata,
                    cacheable_system_prefix=cacheable_system_prefix,
                    max_tokens=max_tokens,
                ),
            )
            _apply_completion_result(execution, result)
        except Exception as exc:  # noqa: BLE001 — persisted as a failed execution, not raised further here
            _apply_completion_failure(execution, exc)
            logger.warning("AIProvider call failed for specialist=%s demand=%s audit_run=%s: %s", specialist.key, demand_id, audit_run_id, exc)

    if commit is not None:
        execution = pipeline_repo.finish_execution(execution)
        commit()
        return execution
    return pipeline_repo.create_execution(execution)


def run_specialist(
    ai_provider: AIProvider,
    pipeline_repo: PipelineRepository,
    pipeline_stage_id: int,
    specialist: SpecialistDefinition,
    demand: Demand,
    role: SpecialistRole = SpecialistRole.IMPLEMENTER,
    playbook_guidance: str = "",
    project_context: str = "",
    playbook_snapshot_hash: str | None = None,
    commit: Callable[[], None] | None = None,
) -> SpecialistExecution:
    system_prompt, user_message, cacheable_system_prefix = build_specialist_prompt(specialist, demand, playbook_guidance, project_context)
    return execute_and_persist(
        ai_provider,
        pipeline_repo,
        specialist,
        role,
        system_prompt,
        user_message,
        pipeline_stage_id=pipeline_stage_id,
        demand_id=demand.id,
        playbook_snapshot_hash=playbook_snapshot_hash,
        cacheable_system_prefix=cacheable_system_prefix,
        max_tokens=_SPECIALIST_MAX_TOKENS,
        commit=commit,
    )


@dataclass
class ExecutionJob:
    """One specialist's already-built prompt, waiting to run as part of a batch whose AIProvider
    calls run concurrently (Plano de Saneamento M10, 2026-10-10) — see
    execute_jobs_concurrently below. Used for a demand's implementer round
    (pipeline_orchestrator._run_specialist_execution_stage) and a committee round
    (committee_service.convene), both independent-per-member fan-outs."""

    specialist: SpecialistDefinition
    role: SpecialistRole
    system_prompt: str
    user_message: str
    playbook_snapshot_hash: str | None = None
    cacheable_system_prefix: str | None = None
    max_tokens: int = 4096


def execute_jobs_concurrently(
    ai_provider: AIProvider,
    pipeline_repo: PipelineRepository,
    jobs: list[ExecutionJob],
    *,
    pipeline_stage_id: int,
    demand_id: int,
    max_workers: int,
    commit: Callable[[], None],
) -> list[SpecialistExecution]:
    """Runs every job's AIProvider call concurrently (bounded by `max_workers`), but keeps every
    DB write on the calling thread — a SQLAlchemy session is not safe to share across threads,
    so the *only* thing that ever runs off the main thread is the slow, I/O-bound
    AIProvider.complete call itself.

    Real incident this session (2026-10-08, demanda #26): a single call took 604s to fail, and a
    round of 5+ fully sequential specialists could take 20-40+ minutes of wall clock even with no
    individual failure. This caps that at roughly ceil(N / max_workers) calls instead of N.
    `max_workers` is Project.specialist_concurrency, deliberately configurable rather than
    "however many jobs there are" — the server this runs on has been observed with as little as
    ~2GB free RAM, and the claude_bridge provider spawns a real `claude.exe` subprocess per call,
    so unbounded concurrency risks making latency *worse*, not better.

    Every execution is created as RUNNING up front, sequentially, before any AIProvider call
    starts — ADR-0030 (real-time esteira progress) still works, it now just correctly shows every
    concurrent call as running at once instead of implying they happen one at a time. Each
    execution is finished and committed individually, as soon as its own call returns — never
    batched into one commit at the end of the round, same real-time-visibility guarantee the
    original per-call commit had.

    `max_workers <= 1` skips the thread pool entirely and runs strictly sequentially, one job
    fully finished (including its own commit) before the next one's AIProvider call starts —
    not merely "one at a time through a width-1 pool": a pool's worker thread moves on to the
    next queued job as soon as the current one's function *returns*, with no guarantee the main
    thread has processed and committed that result first, so a width-1 pool does not actually
    reproduce the old strictly-sequential cadence. Order of the returned list matches `jobs`,
    regardless of completion order, in both modes.
    """
    executions: list[SpecialistExecution] = []
    for job in jobs:
        execution = SpecialistExecution(
            id=None,
            pipeline_stage_id=pipeline_stage_id,
            specialist_id=job.specialist.id,
            specialist_key_snapshot=job.specialist.key,
            specialist_role_snapshot=str(job.role),
            prompt_sent=f"[SYSTEM]\n{job.system_prompt}\n\n[USER]\n{job.user_message}",
            raw_output="",
            model_used="",
            status=StageStatus.RUNNING,
            playbook_snapshot_hash=job.playbook_snapshot_hash,
        )
        executions.append(pipeline_repo.create_execution(execution))
    commit()

    def _call(job: ExecutionJob) -> CompletionResult:
        metadata = {"specialist_key": job.specialist.key, "demand_id": str(demand_id)}
        resolved_model_override = _resolve_model_override(job.specialist)
        if resolved_model_override:
            metadata["model_override"] = resolved_model_override
        return _complete_with_retry(
            ai_provider,
            CompletionRequest(
                system_prompt=job.system_prompt,
                user_message=job.user_message,
                metadata=metadata,
                cacheable_system_prefix=job.cacheable_system_prefix,
                max_tokens=job.max_tokens,
            ),
        )

    def _finish(i: int, outcome: Callable[[], CompletionResult]) -> None:
        execution = executions[i]
        try:
            _apply_completion_result(execution, outcome())
        except Exception as exc:  # noqa: BLE001 — persisted as a failed execution, not raised further here
            _apply_completion_failure(execution, exc)
            logger.warning("AIProvider call failed for specialist=%s demand=%s: %s", jobs[i].specialist.key, demand_id, exc)
        executions[i] = pipeline_repo.finish_execution(execution)
        commit()

    if max_workers <= 1:
        for i, job in enumerate(jobs):
            _finish(i, lambda job=job: _call(job))
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_to_index = {pool.submit(_call, job): i for i, job in enumerate(jobs)}
            for future in as_completed(future_to_index):
                _finish(future_to_index[future], future.result)
    return executions


@dataclass
class BatchItem:
    """One audit specialist's already-assembled prompt, waiting to be submitted as part of a
    batch (AI cost-orchestration Etapa E, ADR-0021)."""

    specialist: SpecialistDefinition
    role: SpecialistRole
    system_prompt: str
    user_message: str
    audit_run_id: int
    playbook_snapshot_hash: str | None = None
    max_tokens: int = 4096


def execute_batch_and_persist(
    ai_provider: BatchAIProvider,
    pipeline_repo: PipelineRepository,
    items: list[BatchItem],
    *,
    poll_interval_seconds: float,
    timeout_seconds: float,
) -> list[SpecialistExecution] | None:
    """AI cost-orchestration Etapa E (ADR-0021): submits every item as ONE batch, polls until
    `ai_provider` reports the batch ended or `timeout_seconds` elapses (whichever comes first),
    then persists one SpecialistExecution per item (`via_batch=True`). Returns None — persisting
    nothing — if the timeout is hit first, so the caller (application/audit_service.py) can fall
    back to `execute_and_persist` per item without double-persisting anything from a batch that
    might still complete later on the provider's side (this codebase never checks back on it).

    A per-item failure (errored/canceled/expired) never fails the whole batch: that item is
    persisted as a FAILED SpecialistExecution, same as a synchronous call error — siblings that
    did succeed are still worth keeping.
    """
    if not items:
        return []

    requests = []
    for index, item in enumerate(items):
        metadata = {"specialist_key": item.specialist.key, "audit_run_id": str(item.audit_run_id)}
        resolved_model_override = _resolve_model_override(item.specialist)
        if resolved_model_override:
            metadata["model_override"] = resolved_model_override
        requests.append(
            BatchCompletionRequest(
                custom_id=str(index),
                request=CompletionRequest(system_prompt=item.system_prompt, user_message=item.user_message, metadata=metadata, max_tokens=item.max_tokens),
            )
        )

    job = ai_provider.submit_batch(requests)
    deadline = time.monotonic() + timeout_seconds
    while job.status != "ended":
        if time.monotonic() >= deadline:
            logger.warning(
                "Batch %s did not finish within %.0fs (last status=%s) — falling back to synchronous execution",
                job.batch_id, timeout_seconds, job.status,
            )
            return None
        time.sleep(poll_interval_seconds)
        job = ai_provider.poll_batch(job.batch_id)

    results = ai_provider.fetch_batch_results(job.batch_id)

    executions = []
    for index, item in enumerate(items):
        result = results.get(str(index))
        execution = SpecialistExecution(
            id=None,
            audit_run_id=item.audit_run_id,
            specialist_id=item.specialist.id,
            specialist_key_snapshot=item.specialist.key,
            specialist_role_snapshot=str(item.role),
            prompt_sent=f"[SYSTEM]\n{item.system_prompt}\n\n[USER]\n{item.user_message}",
            raw_output=result.text if result else "",
            model_used=result.model if result else "",
            provider_used=result.provider if result else None,
            status=StageStatus.COMPLETED if result else StageStatus.FAILED,
            usage_json=(result.usage or {}) if result else {},
            error=None if result else "Item do lote não teve sucesso (erro, cancelado ou expirado).",
            playbook_snapshot_hash=item.playbook_snapshot_hash,
            via_batch=True,
        )
        if result:
            execution.confidence, execution.confidence_rationale = _extract_confidence(result.text)
        executions.append(pipeline_repo.create_execution(execution))

    return executions
