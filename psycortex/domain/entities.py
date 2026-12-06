"""Domain entities as plain dataclasses — no SQLAlchemy, no Pydantic, no FastAPI imports here.

infrastructure/db/models.py mirrors each of these as an ORM model. Keeping the two separate is
what lets the persistence technology change (SQLite -> Postgres, or away from SQL entirely)
without touching a single use-case in application/.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from psycortex.domain.enums import (
    AuditCategory,
    AuditSeverity,
    CodeAccessSource,
    CommitteeVerdict,
    ComponentKind,
    DemandStatus,
    DeploymentAction,
    DocType,
    KnowledgeStatus,
    SelectionCriterion,
    StageStatus,
    StageType,
)


@dataclass
class Project:
    id: int | None
    slug: str
    name: str
    docgen_config: dict[str, Any] = field(default_factory=dict)
    # Absolute local path to the target repository the Context Engine scans for this project.
    # None means no repository is configured yet — specialists run without project context.
    repository_path: str | None = None
    # Módulo 14 (Integrações): "owner/repo" on GitHub — resolved to a local shallow-clone path by
    # RepositorySource before reaching the Context Engine. Takes precedence over repository_path
    # when both are set (see RepositorySource.fetch_local_path).
    github_repo: str | None = None
    # Modo Mentor (post-delivery explanation + comprehension quiz): off by default, set via
    # projects/<slug>/project.yaml + scripts/seed_project.py, same file-based/no-UI convention as
    # repository_path/github_repo above. See application/mentor_review_service.py.
    mentor_review_mode_enabled: bool = False
    # Git-diff code review (application/code_review_service.py): "manual" is the only mode
    # anything in this codebase actually reacts to today — a POST to
    # /api/projects/{slug}/code-reviews. "webhook" is accepted and persisted (the settings panel
    # lets a user record the intent ahead of time) but nothing receives a webhook event yet; see
    # docs/decisions/ for when that changes. Never any other value — validated at the API layer,
    # not here (this is a plain persistence-shape dataclass, no validation logic).
    git_diff_trigger_mode: str = "manual"
    # Deployment (application/deployment_service.py, Módulo de Implantação): declarative,
    # human-configured description of *how* a committee-approved change reaches this project's
    # real environment — never free-form. Shape (all keys optional, everything defaults to "not
    # configured" — see deployment_service.DeploymentProfile for the typed view):
    #   build_command: str, publish_dir: str,
    #   iis: {enabled, app_pool_name, physical_path},
    #   windows_service: {enabled, service_name, install_path},
    #   database: {enabled, backup_dir, migration_command},
    #   file_backup_dir: str
    # The pipeline/Committee never write to this — only a human, via the settings API.
    deployment_profile: dict[str, Any] = field(default_factory=dict)
    # Plano de Saneamento M10 (2026-10-10): how many specialists' AIProvider calls a single round
    # (implementer or committee) is allowed to run concurrently — see
    # application/specialist_runner.py:execute_jobs_concurrently. Deliberately a per-project,
    # UI-editable setting rather than a fixed constant: the right number depends on how much spare
    # memory/CPU the machine actually has (the claude_bridge provider spawns a real subprocess per
    # call) and that's a judgment call for whoever runs this, not something safe to hardcode once.
    # Default 2, not "however many specialists are selected" — observed as little as ~2GB free RAM
    # on this project's own server; unbounded concurrency risks making latency worse, not better.
    specialist_concurrency: int = 2
    created_at: datetime | None = None


@dataclass
class SpecialistDefinition:
    id: int | None
    project_id: int
    key: str
    role: str
    system_prompt_body: str
    trigger_keywords: list[str] = field(default_factory=list)
    trigger_demand_types: list[str] = field(default_factory=list)
    reference_docs: list[str] = field(default_factory=list)
    is_committee_eligible: bool = True
    always_include_in_committee_for: list[str] = field(default_factory=list)
    model_override: str | None = None
    # AI cost-orchestration Etapa C (ADR-0019): "economy" | "standard" | "premium" — resolved to a
    # concrete model per active provider via infrastructure/llm/model_tiers.yaml, but only when
    # model_override is unset (an explicit pin always wins). "standard" (the default, matching
    # every specialist that predates this field) resolves to no override at all — the provider's
    # own configured default_model — never a second place model_tiers.yaml would have to keep in
    # sync with ANTHROPIC_MODEL/OPENAI_MODEL.
    model_tier: str = "standard"
    version: int = 1
    active: bool = True


@dataclass
class Demand:
    id: int | None
    project_id: int
    title: str
    description: str
    submitted_by: str | None = None
    # Per-demand override of whether the pipeline consults the project's configured repository
    # at all — independent of whether Project.repository_path/github_repo is actually set.
    # Default True preserves every existing caller's behavior (nothing had to opt in before this
    # field existed). False means demand_service.run_pipeline_for_demand never resolves a local
    # repository path for this demand, degrading the Context Engine/structural knowledge episode
    # exactly the same way an unset repository_path already does — no new gating logic needed in
    # pipeline_orchestrator.py, since PipelineDependencies.repository_path is already the single
    # switch it checks.
    consult_repository: bool = True
    # Self-declared level of whoever submitted this demand (see domain/enums.py:AnalystLevel),
    # captured from the frontend's no-login profile selector — free text, never validated here
    # (this is a plain persistence-shape dataclass). Read once, at Modo Mentor generation time
    # (application/mentor_review_service.py:generate_review_for_demand), to tailor the
    # explanation/quiz difficulty to this specific submitter. None means "not set" — Modo Mentor
    # then generates at its original, level-agnostic difficulty (zero behavior change for a
    # demand created before this field existed, or by a caller that never sets it).
    submitted_by_level: str | None = None
    status: DemandStatus = DemandStatus.PENDING
    created_at: datetime | None = None
    completed_at: datetime | None = None
    # Correction demands (application/correction_service.py): the demand whose committee findings
    # this one re-checks against a fixed version of the code. None for an ordinary demand.
    origin_demand_id: int | None = None
    # Commit SHA of the `head` a git-diff review analyzed — the default `base` of a later
    # correction review of the same work. None when the demand didn't come from a git diff.
    analyzed_commit: str | None = None
    # Merge-base SHA of the git-diff review (`base...head`): the target version PLANO-DIFSEC E3
    # classifies each procedure against. None for older demands and non-git reviews.
    base_commit: str | None = None
    # Correction demands only: the origin demand's prior committee findings (risks, rejected/
    # pending items, recommendations, human decision — see
    # application/correction_service.py:build_origin_context), kept OUT of `description` on
    # purpose. `description` drives keyword-based routing (specialist_selector.select_specialists,
    # committee_service.determine_change_types) — folding a whole prior committee opinion's worth
    # of cross-domain vocabulary (architecture, security, database, compliance...) into it made
    # routing select a much larger implementer roster than the new diff alone ever would, turning
    # a small correction into an 8-specialist run. This field reaches the AI through
    # infrastructure/llm/prompt_builder.py's user_message instead, never through routing. None for
    # an ordinary (non-correction) demand.
    origin_context: str | None = None
    # Human-authored business context (ADR-0031) — e.g. "by business rule, this kind of flag is
    # expected to cover both the main person and a related one, that's not a bug". Editable at any
    # time regardless of demand status (application/demand_service.py:set_business_notes), unlike
    # origin_context (system-generated, only set once at creation). Reaches the AI the same way
    # origin_context does (prompt_builder.py's user_message, never routing) and, when this demand
    # is later used as a correction's origin, is folded into that correction's own origin_context
    # (correction_service.py:build_origin_context) so the business rule survives the handoff.
    business_notes: str | None = None
    # Set only for a demand created from an inbound webhook (today: Azure DevOps PR — see
    # application/azure_devops_webhook_service.py), never for a manually-submitted demand.
    # pipeline_orchestrator.run_demand_pipeline reads this to force every such demand into
    # NEEDS_HUMAN_REVIEW regardless of verdict — a PR must never auto-complete (and therefore
    # auto-post evidence + auto-complete itself in Azure DevOps) without a human explicitly
    # approving, even when the Committee's own verdict is perfectly clean. Shape today (Azure
    # DevOps): {"system": "azure_devops", "repository_id": str, "pull_request_id": int,
    # "work_item_ids": list[int], "source_ref": str, "target_ref": str}.
    external_reference: dict[str, Any] | None = None
    # Dedup key only — e.g. "azure_devops:pr:{repository_id}:{pull_request_id}". Azure DevOps may
    # redeliver the same webhook event; azure_devops_webhook_service looks this up before ever
    # creating a new Demand. Kept separate from external_reference itself so that dict stays a
    # clean display/API shape with nothing redundant in it.
    external_reference_key: str | None = None
    # Plano de Saneamento M5 (2026-10-10): the real reason application/azure_devops_integration_
    # service.py's post_approval_evidence most recently failed (or None after a successful post,
    # or when this demand has no external_reference at all) — real incident (demandas #25/#26,
    # 2026-10-08/09): that failure was logged server-side only, so a demand reads as "completed"
    # with no way to tell, from the UI, that the evidence never actually reached the work item.
    # Deliberately NOT cleared by anything except a later attempt of the same hook succeeding or
    # failing again — a stale error describing a now-fixed credential is still useful context
    # ("this failed last time, nobody has retried since") until the next real attempt updates it.
    evidence_post_error: str | None = None


@dataclass
class PipelineRun:
    id: int | None
    demand_id: int
    started_at: datetime | None = None
    finished_at: datetime | None = None
    status: DemandStatus = DemandStatus.PENDING


@dataclass
class PipelineStage:
    id: int | None
    pipeline_run_id: int
    stage_type: StageType
    round_number: int = 1
    status: StageStatus = StageStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None
    input_json: dict[str, Any] = field(default_factory=dict)
    output_json: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass
class SpecialistExecution:
    id: int | None
    specialist_id: int | None
    specialist_key_snapshot: str
    specialist_role_snapshot: str  # SpecialistRole: implementer | advisor, for this demand
    prompt_sent: str
    raw_output: str
    model_used: str
    # Exactly one of the two is set per row, never both/neither: pipeline_stage_id for a
    # demand-pipeline call (specialist_execution/committee stage), audit_run_id for a proactive
    # Módulo 09 audit call (ADR-0011) — audits have no demand/pipeline to attach to.
    pipeline_stage_id: int | None = None
    audit_run_id: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    status: StageStatus = StageStatus.PENDING
    usage_json: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    # ADR-0009 (Auditor): self-reported at decision time, parsed from a trailing structured block
    # in the specialist's own response. None means "not reported", never coerced to a default —
    # a missing confidence value must never be misread as a low-confidence decision.
    confidence: float | None = None
    confidence_rationale: str | None = None
    # content_hash of the exact playbook/skill guidance text this execution received, if any
    # (PlaybookSnapshot.content_hash) — None when no playbook guidance applied to this specialist.
    playbook_snapshot_hash: str | None = None
    # AI cost-orchestration (ADR-0017): which AIProvider implementation answered this call
    # (CompletionResult.provider) — None only for rows persisted before this field existed.
    # Estimated cost itself is never stored here: it's derived on demand from usage_json +
    # provider_used + model_used against the current price table (domain/cost.py), so correcting
    # a stale price later also corrects historical reporting instead of leaving it wrong forever.
    provider_used: str | None = None
    # AI cost-orchestration Etapa E (ADR-0021): True only for a call that actually completed via a
    # provider's Batch API (application/specialist_runner.py:execute_batch_and_persist) — never set
    # by execute_and_persist. Read by domain.cost.estimate_cost_usd's via_batch flag to price this
    # row at batch rates instead of synchronous ones.
    via_batch: bool = False
    # Self-reported by an IMPLEMENTER, same trailing-JSON-block mechanism as confidence above:
    # true only when the specialist could not do any real analysis/implementation work without
    # something concrete it doesn't have (a functional description, or access to code it needs to
    # see) — never a substitute for a low-confidence result, which still means real work happened.
    # application/pipeline_orchestrator.py:run_demand_pipeline checks this across a round's
    # implementer executions before convening the Committee: if every one of them is blocked,
    # there is nothing for the Committee to review, and convening it anyway produces the
    # misleading "sem_impacto" -> auto-complete outcome this field exists to prevent (a demand
    # that never got real work done must never read as DemandStatus.COMPLETED).
    blocked: bool = False
    blocked_reason: str | None = None


@dataclass
class IndividualVerdict:
    specialist_id: int
    specialist_key: str
    status: CommitteeVerdict
    findings: str
    risks: str
    recommendations: str
    justification: str
    # ADR-0009 (Auditor): same self-reported, never-defaulted confidence as SpecialistExecution —
    # see that entity's own field for the rationale.
    confidence: float | None = None


@dataclass
class CommitteeDecision:
    id: int | None
    pipeline_run_id: int
    round_number: int
    change_types: list[str]
    participating_specialist_ids: list[int]
    individual_verdicts: list[IndividualVerdict]
    consolidated_verdict: CommitteeVerdict
    summary: str
    approved_items: list[str] = field(default_factory=list)
    rejected_items: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    pending_items: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    created_at: datetime | None = None
    # Human-approval override (see application/pipeline_orchestrator.py:resume_after_human_approval):
    # set only on the round that caused a demand to land in DemandStatus.NEEDS_HUMAN_REVIEW, and
    # only once a human explicitly overrides that blocking verdict to let the pipeline continue.
    # None/None/None means "never overridden" — the ordinary, overwhelmingly common case.
    approved_by: str | None = None
    approval_justification: str | None = None
    approved_at: datetime | None = None
    # Pause (see application/demand_service.py:pause_demand): a human stepping away to go apply
    # the recommendation outside the pipeline, with intent to come back and decide. No
    # justification required, unlike approve/reject below — it isn't a decision override, just a
    # marker of who's on it and since when.
    paused_by: str | None = None
    paused_at: datetime | None = None
    # Human-issued rejection (the "reprovar" counterpart to approved_by/approval_justification/
    # approved_at above) — set only once, on the round a human explicitly rejected.
    rejected_by: str | None = None
    rejection_justification: str | None = None
    rejected_at: datetime | None = None


@dataclass
class ResearchedComponent:
    id: int | None
    demand_id: int
    name: str
    kind: ComponentKind
    reason: str
    responsible_specialist_id: int | None
    adopted_solution: str
    created_at: datetime | None = None


@dataclass
class TechnicalDecision:
    id: int | None
    project_id: int
    demand_id: int
    scope: str
    title: str
    context: str
    decision: str
    alternatives_considered: list[str] = field(default_factory=list)
    consequences: str = ""
    is_adr: bool = False
    status: str = "proposed"  # proposed | accepted | superseded
    related_docs: list[str] = field(default_factory=list)
    created_at: datetime | None = None


@dataclass
class KnowledgeEntry:
    id: int | None
    project_id: int
    demand_id: int
    title: str
    status: KnowledgeStatus
    context: str
    symptoms: str | None = None
    root_cause: str | None = None
    fix_or_alternatives: str | None = None
    committee_ref_id: int | None = None
    lessons_learned: str | None = None
    docs_to_update: list[str] = field(default_factory=list)
    promoted_doc_id: int | None = None
    archived: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class LearningHistoryEntry:
    id: int | None
    project_id: int
    date: datetime
    theme: str
    level: int  # 1 = first contact, 2 = deepened once, 3+ = repeatedly deepened
    source_demand_id: int
    selection_criterion: SelectionCriterion
    created_at: datetime | None = None


@dataclass
class PlaybookSnapshot:
    """ADR-0009 (Auditor): a content-addressed, immutable record of the exact playbook/skill
    guidance text a specialist received for one execution. Playbook `.yaml` files themselves have
    no version history (re-seeding overwrites in place) — this is what makes "which version of
    the playbook did this decision follow" independently reproducible later, without depending on
    the playbook file's current content or a manually-bumped version counter.
    """

    id: int | None
    project_id: int
    content_hash: str  # sha256 of guidance_text — the deterministic identity of this snapshot
    specialist_key: str
    playbook_ids: list[str] = field(default_factory=list)
    guidance_text: str = ""
    first_seen_at: datetime | None = None


@dataclass
class AuditRun:
    """Módulo 09 (Auditor, ADR-0011): a proactive scan of a project's whole repository,
    independent of any demand — the reactive counterpart is ADR-0009's decision ledger. `status`
    reuses StageStatus (pending/running/completed/failed): no "needs_human_review" here, since an
    audit only ever recommends, it never blocks anything the way a Committee round can.
    """

    id: int | None
    project_id: int
    status: StageStatus = StageStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None


@dataclass
class AuditFinding:
    id: int | None
    audit_run_id: int
    specialist_key: str
    severity: AuditSeverity
    category: AuditCategory
    location: str
    description: str
    recommendation: str
    confidence: float | None = None
    created_at: datetime | None = None


@dataclass
class SecretScanRun:
    """Módulo Scanner de Segredos: an on-demand, whole-repository, non-LLM sweep for
    content-level secrets (infrastructure/context/secret_scanner.py) — no AI call, no cost,
    runs in seconds. The free, instant counterpart to AuditRun above; `status` reuses the same
    StageStatus enum for the same reason (a scan only ever reports, it never blocks anything)."""

    id: int | None
    project_id: int
    status: StageStatus = StageStatus.PENDING
    files_scanned: int = 0
    findings_count: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None


@dataclass
class SecretScanFinding:
    """One matched secret-pattern occurrence — never the matched value itself (secret_scanner.py
    never returns it, only the pattern name and, here, its location), so a finding is safe to
    persist and display without ever holding the real secret."""

    id: int | None
    scan_run_id: int
    file_path: str
    line_number: int
    pattern_name: str
    created_at: datetime | None = None


@dataclass
class EvolutionSuggestion:
    """Módulo 15 (Inteligência Evolutiva): a read-only, human-reviewable recommendation derived
    from repeated patterns in CommitteeDecision history — e.g. a specialist that has approved
    without reservations in every round for a given change type. Never applied automatically:
    `status` only tracks whether a human has reviewed it, and nothing in this codebase ever
    writes to committee_convocation.yaml/routing.yaml on its behalf. At most one row exists per
    (project_id, specialist_key, change_type) — created once, the first time the pattern crosses
    threshold, never recreated or overwritten afterward.
    """

    id: int | None
    project_id: int
    specialist_key: str
    change_type: str
    pattern_description: str
    supporting_round_count: int
    evidence_committee_decision_ids: list[int] = field(default_factory=list)
    suggested_action: str = ""
    status: str = "proposed"  # proposed | accepted | dismissed
    created_at: datetime | None = None
    reviewed_at: datetime | None = None


@dataclass
class MentorReview:
    """Modo Mentor (post-delivery explanation + quiz): one row per demand, created only when the
    project has `Project.mentor_review_mode_enabled` set AND quiz generation actually succeeded
    within its timeout — a missing row means either the mode is off, generation failed/timed out,
    or confidence was too low, and in every one of those cases the review screen simply never
    appears (see application/mentor_review_service.py). This table is entirely additive: reading
    it never touches Demand/PipelineRun state, and Demand.status is never affected by its content.

    `quiz` is 2-4 multiple-choice questions, each `{"question": str, "options": [str, ...],
    "correct_index": int}`, generated from this specific delivery's real committee reasoning —
    never a generic template. `answers` is None until the user submits the quiz once; a demand's
    quiz can only be answered once (no retake), matching "this never blocks the operational flow"
    — a wrong answer only ever sets `needs_observation`, it never reopens or reruns anything.
    """

    id: int | None
    project_id: int
    demand_id: int
    explanation_markdown: str
    quiz: list[dict[str, Any]]
    answers: list[int] | None = None
    needs_observation: bool = False
    # Self-declared identity/level of whoever actually answered the quiz — captured at answer
    # time (submit_quiz_answers), not generation time, since a different person from the
    # demand's own submitter may be the one who eventually answers it (this never blocks the
    # demand, so there's no guarantee it's answered promptly by the same person). Both None for
    # any review answered before this field existed, or by a caller that doesn't set them —
    # skills_service/list_skill_summary simply excludes those from its per-analyst aggregation.
    answered_by: str | None = None
    answered_by_level: str | None = None
    created_at: datetime | None = None
    answered_at: datetime | None = None


@dataclass
class DocumentArtifact:
    id: int | None
    project_id: int
    demand_id: int | None
    doc_type: DocType
    title: str
    source_markdown: str
    rendered_formats: dict[str, str] = field(default_factory=dict)  # {"markdown": path, "html": path}
    created_at: datetime | None = None


@dataclass
class DeploymentStepResult:
    """One entry in DeploymentRun.steps — the ordered, auditable log of exactly what ran. Never
    free-form: `name` is always one of infrastructure/deploy/*.py's fixed step identifiers
    (e.g. "backup_database", "run_build", "stop_iis_app_pool", "copy_files",
    "run_db_migration", "start_windows_service") — the same fixed vocabulary for both a deploy
    and its revert, just in reverse order and with the inverse operations."""

    name: str
    status: StageStatus
    started_at: datetime | None = None
    finished_at: datetime | None = None
    detail: str = ""
    error: str | None = None


@dataclass
class DeploymentRun:
    """Módulo de Implantação: applies (or reverts) one committee-approved demand's change to
    this project's real environment, following its `Project.deployment_profile` exactly — the
    pipeline/Committee never choose *what* runs, only *whether* this is allowed to start at all
    (application.deployment_service.can_deploy: never for a reprovada demand; a latest
    CommitteeDecision that is not an approval needs a named human's confirmation and reason,
    recorded as the run's first step, "override_committee_verdict").

    `backup_refs` records exactly where this run's backups landed (populated as those steps
    complete) — `revert_deployment` reads them back; a run with no backup_refs entries for a
    step that was configured to run means that step never actually completed, so revert must
    never be attempted past that point.
    """

    id: int | None
    project_id: int
    demand_id: int
    action: DeploymentAction
    status: StageStatus = StageStatus.PENDING
    steps: list[DeploymentStepResult] = field(default_factory=list)
    backup_refs: dict[str, str] = field(default_factory=dict)  # {"database": path, "files": path}
    # ADR-0034: which of the profile's *enabled* targets a human explicitly chose to touch in
    # this specific run — e.g. ["database"] for a SQL-only demand even though the project's
    # profile also has iis.enabled=true. None means "not yet declared" (only valid pre-execution,
    # for a REVERT run, or for a legacy row from before this field existed); run_deployment
    # always persists the resolved list before executing, so it replays exactly what the human
    # confirmed rather than re-reading the live (possibly since-edited) profile flags.
    targets: list[str] | None = None
    # Set when this run is itself a revert of an earlier deploy, or once a deploy has been
    # reverted by a later run — lets the UI show "reverted" instead of just "completed" and
    # refuse a second revert of the same run.
    reverted_by_run_id: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    created_at: datetime | None = None


@dataclass
class CodeAccessLogEntry:
    """One row per real repository read event, for traceability ("what got searched in source
    code, when, by what mechanism") — see application/code_access_log_service.py. Distinct from
    AuditFinding/SecretScanFinding (which record *conclusions* about code); this only records
    that code was *read* at all, regardless of what came out of it. The pasted-diff review flow
    (application/code_review_service.py:submit_pasted_diff_review) never produces a row here —
    it never touches a repository, only text the analyst pasted directly.
    """

    id: int | None
    project_id: int
    source: CodeAccessSource
    repository_path: str | None
    files_touched_count: int = 0
    # Set only for CONTEXT_ENGINE/GIT_DIFF_REVIEW (both demand-scoped) — None for AUDIT/
    # SECRET_SCAN, which have no demand to attach to (see `detail` below for their own run id).
    demand_id: int | None = None
    detail: str | None = None
    created_at: datetime | None = None


@dataclass
class SystemWarningEntry:
    """Plano de Saneamento M6 (2026-10-10): the aggregated counterpart to the ~30
    `except Exception: logger.exception(...)` non-fatal-by-design sites spread across this
    codebase ("a non-essential dependency must never block the real operation it's describing").
    Each of those is individually correct, but until now a failure there was only ever visible by
    reading the server log — which real incidents this session (demandas #25/#26, 2026-10-08/09)
    showed is not something anyone actually does until something else prompts them to look.

    Deliberately NOT wired into every one of the ~30 sites — several already have an equivalent,
    more specific record a human would actually check first (a FAILED SpecialistExecution/
    AuditRun/SecretScanRun, a pipeline stage's own `error` field, Demand.evidence_post_error from
    M5): adding a second, less specific record there would be redundant, not more visible. This
    covers the sites that had *no* other record at all. Global, not project-scoped — several
    sources (e.g. Neo4j/Graphiti reachability) aren't tied to any one project. Append-only, same
    as CodeAccessLogEntry — nothing here is ever mutated or deleted by the app itself.
    """

    id: int | None
    source: str  # e.g. "demand_service._maybe_generate_mentor_review"
    message: str
    project_id: int | None = None
    demand_id: int | None = None
    created_at: datetime | None = None


@dataclass
class DemandFileArtifact:
    """One file a demand changed, captured in *full* — never just a diff hunk — so it can be
    written to disk once the demand is approved and actually deployed. See
    application/demand_artifact_service.py.

    For a pasted-diff demand (source="pasted_diff"), `content` is set at submission: the human
    already supplied the complete "depois" text then, there's nothing to fetch later. For a
    git-diff demand (source="git_diff"), `content` starts as None — the demand only records
    *which* files changed at submission; materialize_demand_artifacts fetches each one's full
    content via `git show <analyzed_commit>:<file_path>` at approval time, per the explicit
    "sempre baixa do arquivo inteiro depois de aprovado" requirement (fetching only once
    approval is real avoids wasted repo I/O — and storage of file content — for demands that end
    up rejected).

    `written_at` is set the first time this artifact is actually materialized to disk, under
    `{demand_artifacts_root}/{project_slug}/{demand_id}/{file_path}` — a demand-scoped folder is
    what makes "only this demand's files" true at deploy time without any extra filtering logic.
    """

    id: int | None
    demand_id: int
    file_path: str
    source: str  # "git_diff" | "pasted_diff"
    content: str | None = None
    written_at: datetime | None = None
    created_at: datetime | None = None
