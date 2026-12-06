"""Ports: Protocols that application/ depends on and infrastructure/ implements.

This is the seam of the whole architecture. No file under application/ may import sqlalchemy,
anthropic, or fastapi — it may only depend on the Protocols declared here. Swapping SQLite for
Postgres, or Anthropic for another LLM provider, means writing a new infrastructure/ class that
satisfies one of these Protocols; it never means touching a use-case.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from psycortex.domain.difsec import GoldenCase, GoldenCaseResult, GoldenRunSummary, ReviewExecutionRecord
from psycortex.domain.rule_catalog import CatalogFinding, Rule, RuleHistoryEntry
from psycortex.domain.entities import (
    AuditFinding,
    AuditRun,
    CodeAccessLogEntry,
    SystemWarningEntry,
    CommitteeDecision,
    Demand,
    DemandFileArtifact,
    DeploymentRun,
    DocumentArtifact,
    EvolutionSuggestion,
    KnowledgeEntry,
    LearningHistoryEntry,
    MentorReview,
    PipelineRun,
    PipelineStage,
    PlaybookSnapshot,
    Project,
    ResearchedComponent,
    SecretScanFinding,
    SecretScanRun,
    SpecialistDefinition,
    SpecialistExecution,
    TechnicalDecision,
)

# --- AIProvider: the model-agnostic LLM completion port -----------------------------------


@dataclass
class CompletionRequest:
    system_prompt: str
    user_message: str
    max_tokens: int = 4096
    # Logging/routing metadata only (e.g. demand_id, specialist_key, model_override).
    # AIProvider implementations may read `model_override` to pick a model; they must never
    # branch business behavior on any other metadata key.
    metadata: dict[str, str] = field(default_factory=dict)
    # AI cost-orchestration Etapa B (ADR-0018): when set, MUST be a literal prefix of
    # `system_prompt` — the portion that stays byte-identical across calls sharing the same
    # specialist/project/round (persona, Context Engine summary) and is therefore worth a
    # provider's prompt-caching mechanism. None means "nothing here is worth caching" (e.g. the
    # Auditor/Mentor prompts, not covered by this Etapa). A provider with no caching mechanism, or
    # one that ignores this field, behaves exactly as if it were None — this is an optimization
    # hint, never a correctness requirement.
    cacheable_system_prefix: str | None = None


@dataclass
class CompletionResult:
    text: str
    model: str
    stop_reason: str | None
    usage: dict[str, int] | None
    raw_response: dict
    # AI cost-orchestration (ADR-0017): which concrete provider answered — self-reported by each
    # AIProvider implementation (never inferred from `model` string elsewhere), so cost lookups
    # never guess. Defaulted only for the many test doubles across tests/ that construct
    # CompletionResult directly and don't care about cost tracking; both real implementations
    # (AnthropicProvider/OpenAIProvider) always set it explicitly.
    provider: str = "unspecified"


class AIProvider(Protocol):
    def complete(self, request: CompletionRequest) -> CompletionResult: ...


# --- Batch completions (AI cost-orchestration Etapa E, ADR-0021) --------------------------------


@dataclass
class BatchCompletionRequest:
    """One request inside a batch — `custom_id` is the caller's own correlation key (never
    interpreted by the port itself), used to match a `BatchAIProvider.fetch_batch_results()` entry
    back to whichever specialist/prompt it came from.
    """

    custom_id: str
    request: CompletionRequest


@dataclass
class BatchJob:
    """A submitted batch's status, as last observed. `status == "ended"` is the only value the
    caller should treat as "processing is over, safe to call fetch_batch_results" — any other
    string means still in progress (Anthropic's own vocabulary: "in_progress"/"canceling"; kept as
    a free string rather than an enum since exactly one provider implements this today).
    """

    batch_id: str
    status: str


@runtime_checkable
class BatchAIProvider(Protocol):
    """Optional capability a concrete AIProvider MAY also implement — checked via
    `isinstance(ai_provider, BatchAIProvider)` at the one call site that cares
    (application/audit_service.py), never assumed. Exists because a provider's Batch API is a
    genuinely different lifecycle (submit many at once, poll, fetch later) from `AIProvider.complete`
    — folding it into that Protocol would force every implementation to fake support it doesn't
    have. Only AnthropicProvider implements this today; OpenAIProvider deliberately doesn't (its
    Batch API needs file upload/download, a different-enough mechanic that ADR-0021 scoped it out
    rather than build it unverified).
    """

    def submit_batch(self, requests: list[BatchCompletionRequest]) -> BatchJob: ...

    def poll_batch(self, batch_id: str) -> BatchJob: ...

    def fetch_batch_results(self, batch_id: str) -> dict[str, CompletionResult | None]:
        """Keyed by the `custom_id` each request was submitted with. A value of None means that
        specific item didn't succeed (errored/canceled/expired) — never raises for a partial
        batch failure, since siblings in the same batch may still have real results worth using.
        """
        ...


# --- Repositories --------------------------------------------------------------------------


class ProjectRepository(Protocol):
    def get_by_slug(self, slug: str) -> Project | None: ...
    def get_by_id(self, project_id: int) -> Project | None: ...
    def list_all(self) -> list[Project]: ...
    def create(self, project: Project) -> Project: ...
    def update_repository_path(self, project_id: int, repository_path: str | None) -> None: ...
    def update_github_repo(self, project_id: int, github_repo: str | None) -> None: ...
    def update_mentor_review_mode(self, project_id: int, enabled: bool) -> None: ...
    def update_git_diff_trigger_mode(self, project_id: int, mode: str) -> None: ...
    def update_deployment_profile(self, project_id: int, profile: dict) -> None: ...
    def update_specialist_concurrency(self, project_id: int, concurrency: int) -> None: ...
    def list_specialists(self, project_id: int, active_only: bool = True) -> list[SpecialistDefinition]: ...
    def upsert_specialist(self, specialist: SpecialistDefinition) -> SpecialistDefinition: ...


class DemandRepository(Protocol):
    def create(self, demand: Demand) -> Demand: ...
    def get(self, demand_id: int) -> Demand | None: ...
    def update_status(self, demand_id: int, status: str, completed_at=None, clear_completed_at: bool = False) -> None: ...
    def transition_status(self, demand_id: int, expected: str, status: str) -> bool: ...
    def update_description(self, demand_id: int, description: str) -> None: ...
    def update_business_notes(self, demand_id: int, business_notes: str | None) -> Demand | None: ...
    def list_for_project(self, project_id: int) -> list[Demand]: ...
    def list_corrections(self, demand_id: int) -> list[Demand]: ...
    def get_by_external_reference_key(self, key: str) -> Demand | None: ...
    def set_external_reference(self, demand_id: int, external_reference: dict, external_reference_key: str | None = None) -> None: ...
    def set_evidence_post_error(self, demand_id: int, error: str | None) -> None: ...


class PipelineRepository(Protocol):
    def create_run(self, run: PipelineRun) -> PipelineRun: ...
    def get_run_by_demand(self, demand_id: int) -> PipelineRun | None: ...
    def list_runs_for_project(self, project_id: int) -> list[PipelineRun]: ...
    def finish_run(self, run_id: int, status: str) -> None: ...
    def set_run_status(self, run_id: int, status: str, clear_finished_at: bool = False) -> None: ...
    def delete_run(self, run_id: int) -> None: ...

    def create_stage(self, stage: PipelineStage) -> PipelineStage: ...
    def finish_stage(self, stage_id: int, status: str, output_json: dict, error: str | None = None) -> None: ...
    def list_stages(self, pipeline_run_id: int) -> list[PipelineStage]: ...

    def create_execution(self, execution: SpecialistExecution) -> SpecialistExecution: ...
    def finish_execution(self, execution: SpecialistExecution) -> SpecialistExecution: ...
    def list_executions(self, pipeline_stage_id: int) -> list[SpecialistExecution]: ...
    def list_executions_for_run(self, pipeline_run_id: int) -> list[SpecialistExecution]: ...
    def list_executions_for_audit_run(self, audit_run_id: int) -> list[SpecialistExecution]: ...

    def create_committee_decision(self, decision: CommitteeDecision) -> CommitteeDecision: ...
    def list_committee_decisions(self, pipeline_run_id: int) -> list[CommitteeDecision]: ...
    def approve_committee_decision(self, decision_id: int, approved_by: str, justification: str) -> None: ...
    def pause_committee_decision(self, decision_id: int, paused_by: str) -> None: ...
    def reject_committee_decision(self, decision_id: int, rejected_by: str, justification: str) -> None: ...


class KnowledgeRepository(Protocol):
    def add_component(self, component: ResearchedComponent) -> ResearchedComponent: ...
    def list_components_for_demand(self, demand_id: int) -> list[ResearchedComponent]: ...

    def add_technical_decision(self, decision: TechnicalDecision) -> TechnicalDecision: ...
    def list_technical_decisions_for_demand(self, demand_id: int) -> list[TechnicalDecision]: ...

    def add_knowledge_entry(self, entry: KnowledgeEntry) -> KnowledgeEntry: ...
    def list_knowledge_entries_for_demand(self, demand_id: int) -> list[KnowledgeEntry]: ...
    def delete_for_demand(self, demand_id: int) -> None: ...


class MentorRepository(Protocol):
    """Learning history is a tabular audit log (what the team learned, when) — not graph data.
    The Mentor's former loose theme-graph now lives in Graphiti alongside the code knowledge
    graph; see GraphMemoryPort below.
    """

    def add_learning_entry(self, entry: LearningHistoryEntry) -> LearningHistoryEntry: ...
    def list_learning_history(self, project_id: int, theme_like: str | None = None) -> list[LearningHistoryEntry]: ...
    def delete_for_source_demand(self, demand_id: int) -> None: ...


class PlaybookSnapshotRepository(Protocol):
    """ADR-0009 (Auditor): the one deterministic get-or-create left in the system (everywhere
    else moved to Graphiti's episode-based model, ADR-0005) — deliberately so, since "which exact
    guidance did a specialist follow" has one correct, non-fuzzy answer, unlike a knowledge fact.
    """

    def get_or_create(self, snapshot: PlaybookSnapshot) -> PlaybookSnapshot: ...
    def get_by_hash(self, project_id: int, content_hash: str) -> PlaybookSnapshot | None: ...


class DocumentRepository(Protocol):
    def add_document(self, document: DocumentArtifact) -> DocumentArtifact: ...
    def list_documents_for_demand(self, demand_id: int) -> list[DocumentArtifact]: ...
    def get_document(self, document_id: int) -> DocumentArtifact | None: ...
    def delete_documents_for_demand(self, demand_id: int) -> None: ...


class AuditRepository(Protocol):
    """Módulo 09 (Auditor, ADR-0011): the proactive-scan counterpart to PipelineRepository —
    AuditRun/AuditFinding are append-only, same immutable-by-construction convention as
    SpecialistExecution/CommitteeDecision (create-only, no update_* for findings)."""

    def create_run(self, run: AuditRun) -> AuditRun: ...
    def finish_run(self, run_id: int, status: str, error: str | None = None) -> None: ...
    def get_run(self, run_id: int) -> AuditRun | None: ...
    def list_runs_for_project(self, project_id: int) -> list[AuditRun]: ...

    def create_finding(self, finding: AuditFinding) -> AuditFinding: ...
    def list_findings_for_run(self, run_id: int) -> list[AuditFinding]: ...


class SecretScanRepository(Protocol):
    """Módulo Scanner de Segredos: the free, non-LLM counterpart to AuditRepository above — same
    append-only convention (create-only findings, finish_run the only mutation on a run)."""

    def create_run(self, run: SecretScanRun) -> SecretScanRun: ...
    def finish_run(self, run_id: int, status: str, files_scanned: int = 0, findings_count: int = 0, error: str | None = None) -> None: ...
    def get_run(self, run_id: int) -> SecretScanRun | None: ...
    def list_runs_for_project(self, project_id: int) -> list[SecretScanRun]: ...

    def create_finding(self, finding: SecretScanFinding) -> SecretScanFinding: ...
    def list_findings_for_run(self, run_id: int) -> list[SecretScanFinding]: ...


class DeploymentRepository(Protocol):
    """Módulo de Implantação: DeploymentRun rows are mutated in place as steps complete (unlike
    AuditRun/CommitteeDecision's create-only convention) — a deploy is a single long-lived
    unit of work whose step log grows incrementally, committed after every step
    (deployment_service.run_deployment), so progress is visible mid-run the same way
    PipelineStage already is for a demand."""

    def create_run(self, run: DeploymentRun) -> DeploymentRun: ...
    def get_run(self, run_id: int) -> DeploymentRun | None: ...
    def list_runs_for_project(self, project_id: int) -> list[DeploymentRun]: ...
    def update_run(self, run: DeploymentRun) -> DeploymentRun: ...


class EvolutionRepository(Protocol):
    """Módulo 15 (Inteligência Evolutiva): stores human-reviewable pattern suggestions derived
    from Committee history. `get_by_pattern_key` is the dedup seam — at most one row per
    (project_id, specialist_key, change_type), enforced at the DB level too via a unique
    constraint, so a human's accept/dismiss decision is never silently re-litigated."""

    def create_suggestion(self, suggestion: EvolutionSuggestion) -> EvolutionSuggestion: ...
    def get_by_id(self, suggestion_id: int) -> EvolutionSuggestion | None: ...
    def get_by_pattern_key(self, project_id: int, specialist_key: str, change_type: str) -> EvolutionSuggestion | None: ...
    def list_for_project(self, project_id: int, status: str | None = None) -> list[EvolutionSuggestion]: ...
    def update_status(self, suggestion_id: int, status: str) -> None: ...


class MentorReviewRepository(Protocol):
    """Modo Mentor (post-delivery explanation + quiz): append-only except for `submit_answers`,
    which only ever touches answers/needs_observation/answered_at on an already-created row — same
    "create once, update only the review outcome" shape as EvolutionRepository.update_status."""

    def create(self, review: MentorReview) -> MentorReview: ...
    def get_by_demand(self, demand_id: int) -> MentorReview | None: ...
    def submit_answers(
        self, review_id: int, answers: list[int], needs_observation: bool,
        answered_by: str | None = None, answered_by_level: str | None = None,
    ) -> MentorReview | None: ...
    def list_needing_observation(self, project_id: int) -> list[MentorReview]: ...
    def list_answered_for_project(self, project_id: int) -> list[MentorReview]: ...
    def delete_for_demand(self, demand_id: int) -> None: ...


class CodeAccessLogRepository(Protocol):
    """Log de auditoria das pesquisas em código-fonte — append-only, one row per real
    repository-read event. See domain/entities.py:CodeAccessLogEntry and
    application/code_access_log_service.py."""

    def log(self, entry: CodeAccessLogEntry) -> CodeAccessLogEntry: ...
    def list_for_project(self, project_id: int) -> list[CodeAccessLogEntry]: ...


class SystemWarningRepository(Protocol):
    """Plano de Saneamento M6 (2026-10-10) — append-only, one row per non-fatal failure this
    codebase swallowed on purpose. See domain/entities.py:SystemWarningEntry and
    application/system_warning_service.py."""

    def record(self, entry: SystemWarningEntry) -> SystemWarningEntry: ...
    def list_recent(self, limit: int = 200) -> list[SystemWarningEntry]: ...


class DemandFileArtifactRepository(Protocol):
    """Full-file artifacts a demand changed (domain/entities.py:DemandFileArtifact) — never a
    diff hunk. See application/demand_artifact_service.py for how these get materialized to disk
    once a demand is approved."""

    def create(self, artifact: DemandFileArtifact) -> DemandFileArtifact: ...
    def list_for_demand(self, demand_id: int) -> list[DemandFileArtifact]: ...
    def update_content(self, artifact_id: int, content: str) -> None: ...
    def mark_written(self, artifact_id: int, written_at: datetime) -> None: ...


class DifSecRepository(Protocol):
    """The `difsec` schema — docs/PLANO-DIFSEC.md's own bookkeeping (E1: review baseline and
    golden set)."""

    def replace_review_execution(self, record: ReviewExecutionRecord) -> int: ...
    def list_review_executions(self) -> list[ReviewExecutionRecord]: ...
    def get_review_execution_id_for_demand(self, demand_id: int) -> int | None: ...
    def create_golden_case(self, case: GoldenCase) -> GoldenCase: ...
    def find_golden_case(self, commit_base: str, commit_head: str) -> GoldenCase | None: ...
    def list_golden_cases(self) -> list[GoldenCase]: ...
    def save_golden_run(self, summary: GoldenRunSummary) -> int: ...
    def list_golden_review_execution_ids(self) -> set[int]: ...
    def list_golden_results(self, golden_execucao_id: int) -> list[GoldenCaseResult]: ...


class RuleCatalogRepository(Protocol):
    """The rule catalog (PLANO-DIFSEC E2, Anexo B): rules, their history, findings and the
    review configuration."""

    def list_versions(self) -> list[tuple[str, int, str]]: ...
    def list_rules(self) -> list[Rule]: ...
    def get_rule(self, regra_id: str) -> Rule | None: ...
    def write_rule(self, rule: Rule) -> None: ...
    def add_history(self, rule: Rule, motivo: str, alterado_por: str) -> None: ...
    def list_history(self, regra_id: str) -> list[RuleHistoryEntry]: ...
    def get_config(self, chave: str) -> str | None: ...
    def set_config(self, chave: str, valor: str) -> None: ...
    def replace_rule_findings(self, execucao_id: int, pr_id: str, findings: list[CatalogFinding]) -> None: ...
    def list_findings(self, execucao_id: int) -> list[CatalogFinding]: ...
    def replace_legacy_findings(self, pr_id: str, regra_id: str, findings: list[CatalogFinding]) -> int: ...
    def list_legacy_findings(self, pr_id: str, regra_id: str) -> list[CatalogFinding]: ...

class RepositoryProvider(Protocol):
    """ADR-0006 (Fases 3-8): the Unit-of-Work seam `application/`/`interface/` use to reach
    persistence, replacing direct `with session_scope() as session: Sql*Repository(session)`
    construction at every call site. One property per repository Protocol declared above —
    `infrastructure/db/repository_provider.py:SqlRepositoryProvider` is the only implementation,
    wrapping the same session/commit/rollback semantics `session_scope` already had.
    """

    def __enter__(self) -> "RepositoryProvider": ...
    def __exit__(self, exc_type, exc_val, exc_tb) -> None: ...

    @property
    def projects(self) -> ProjectRepository: ...
    @property
    def demands(self) -> DemandRepository: ...
    @property
    def pipelines(self) -> PipelineRepository: ...
    @property
    def knowledge(self) -> KnowledgeRepository: ...
    @property
    def mentor(self) -> MentorRepository: ...
    @property
    def documents(self) -> DocumentRepository: ...
    @property
    def playbook_snapshots(self) -> PlaybookSnapshotRepository: ...
    @property
    def audits(self) -> AuditRepository: ...
    @property
    def secret_scans(self) -> SecretScanRepository: ...
    @property
    def evolution(self) -> EvolutionRepository: ...
    @property
    def mentor_reviews(self) -> MentorReviewRepository: ...
    @property
    def decision_ledger(self) -> DecisionLedgerQueryPort: ...
    @property
    def deployments(self) -> DeploymentRepository: ...
    @property
    def code_access_log(self) -> CodeAccessLogRepository: ...
    @property
    def system_warnings(self) -> SystemWarningRepository: ...
    @property
    def demand_file_artifacts(self) -> DemandFileArtifactRepository: ...
    @property
    def difsec(self) -> DifSecRepository: ...
    @property
    def catalog(self) -> RuleCatalogRepository: ...

    def commit(self) -> None: ...
    def rollback(self) -> None: ...


@dataclass
class GraphFact:
    """A single fact resolved from the unified Graphiti memory/knowledge graph — the successor to
    both the Módulo 08 code graph (CodeGraphNode/Edge) and the Mentor's loose learning-theme graph
    (KnowledgeGraphEdge), which are retired in favor of a single Graphiti-backed store per project.

    Unlike the retired models, entity identity/deduplication is resolved by Graphiti itself (LLM +
    embedding-based entity resolution over ingested episodes), not by an application-level
    get-or-create keyed on an exact name — `source_name`/`target_name` are Graphiti's resolved
    entity names, `relation` is its extracted fact text, not a fixed enum of relation types.
    """

    source_name: str
    target_name: str
    relation: str
    valid_at: datetime | None = None
    invalid_at: datetime | None = None


@dataclass
class EpisodeResult:
    """Summary of what an add_episode call produced — enough for a pipeline stage's output_json
    to stay informative (episode id + counts) without leaking graphiti-core's own result types
    past the adapter boundary.
    """

    episode_uuid: str
    entities_extracted: int
    edges_extracted: int


class GraphMemoryPort(Protocol):
    """Unified memory/knowledge graph. `project_id` is namespaced internally (e.g. Graphiti's
    group_id) so facts from different projects never mix. Writes are episode-based: callers hand
    over a body of text/JSON describing what happened, and the implementation is responsible for
    extracting entities/facts from it — this is a deliberate trade of the old deterministic
    get-or-create model for automatic extraction and semantic search.
    """

    def add_episode(
        self, project_id: int, name: str, body: str, source_description: str, reference_time: datetime
    ) -> EpisodeResult: ...

    def search_facts(self, project_id: int, query: str, limit: int = 10) -> list[GraphFact]: ...

    def get_recent_facts(self, project_id: int, limit: int = 50) -> list[GraphFact]: ...


# --- Docgen ----------------------------------------------------------------------------------


class DocgenPort(Protocol):
    """Renders a Markdown-with-frontmatter source string to one or more output formats,
    delegating to the vendored docgen engine (validate -> parse -> export).
    """

    def render(
        self, markdown_source: str, formats: list[str], output_dir: Path, slug: str, project_slug: str = "default"
    ) -> dict[str, str]: ...

    def render_template(self, project_slug: str, template_name: str, context: dict) -> str:
        """Renders a Markdown-with-frontmatter *source* string from a template under
        projects/<project_slug>/templates/ — the step upstream of `render()` above, kept on the
        same port so application/ never has to reach for a templating engine directly."""
        ...


# --- Decision Ledger consultation (ADR-0009, Módulo 09 — Auditor) --------------------------


@dataclass
class DecisionRecordView:
    """A denormalized, human-readable projection of one decision — never the raw prompt/JSON.
    Built for an external, non-technical auditor to read directly, so every field is already
    plain language by construction rather than something a page has to translate on render.
    """

    demand_title: str
    decided_at: datetime
    specialist_role: str  # human-readable role (e.g. "Security Engineer"), never the raw key
    decision_type: str  # "specialist_analysis" | "committee_verdict"
    summary: str
    confidence: float | None = None
    playbook_snapshot_hash: str | None = None
    outcome: str | None = None  # committee verdict as plain text, when decision_type is a verdict


class DecisionLedgerQueryPort(Protocol):
    """Read-only projection over SpecialistExecution/CommitteeDecision — never a new store. The
    SQL rows behind it are already the immutable source of truth (create-only ports); this is
    just how an external consultation surface reads them without ever seeing a raw prompt.
    """

    def get_decision_trail(
        self, project_id: int, since: datetime | None = None, specialist_role: str | None = None
    ) -> list[DecisionRecordView]: ...

    def search_decisions(self, project_id: int, query: str) -> list[DecisionRecordView]: ...


# --- Context Engine (Módulo 07) ---------------------------------------------------------------


@dataclass
class ProjectContext:
    """A snapshot of what the Context Engine could determine about a target repository, already
    formatted into `summary` for direct injection into a specialist prompt. Computed fresh per
    pipeline run — never persisted (that's the Knowledge Graph module's job, built on top of this).
    """

    summary: str
    detected_languages: list[str] = field(default_factory=list)
    key_dependencies: list[str] = field(default_factory=list)
    recent_commits: list[str] = field(default_factory=list)
    readme_excerpt: str | None = None
    file_count_scanned: int = 0
    truncated: bool = False


class ContextEngine(Protocol):
    """Scans a target repository and produces a ProjectContext. Must never raise — an
    inaccessible or misconfigured repository path degrades to an empty context, not a pipeline
    failure, since project context is enrichment for specialists, not a hard requirement.
    """

    def build_context(self, repository_path: Path) -> ProjectContext: ...


class RepositorySource(Protocol):
    """Módulo 14 (Integrações): resolves a Project's configured repository (local path,
    github_repo/GitHub, or github_repo/Azure DevOps — see infrastructure/vcs/
    git_repository_source.py) to a real local Path — the seam that lets ContextEngine/
    file_sampler/structural_graph_extractor stay entirely unaware of where the path came from.
    Must never raise, same contract as ContextEngine.build_context: degrades to None on any
    failure (git unavailable, clone failed, nothing configured at all).
    """

    def fetch_local_path(self, project: Project) -> Path | None: ...

    def check_connection(self, project: Project) -> tuple[Path | None, str | None]: ...

    def refresh_remote_refs(self, repository_path: Path) -> None: ...


class AzureDevOpsClient(Protocol):
    """Outbound REST calls to Azure DevOps — the counterpart to RepositorySource above, which is
    git-protocol only (clone/fetch). Used by application/azure_devops_integration_service.py once
    a human has approved or rejected a demand that came from the inbound PR webhook
    (application/azure_devops_webhook_service.py). Every method takes organization/project
    explicitly (parsed from Project.github_repo by infrastructure/vcs/azure_devops_url.py) rather
    than a Project, since none of this needs anything else off that entity.
    """

    def test_connection(self, organization: str, project: str) -> None: ...

    def complete_pull_request(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, last_merge_source_commit: str,
    ) -> None: ...

    def post_pull_request_comment(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, markdown_text: str,
    ) -> None: ...

    def upload_work_item_attachment(self, organization: str, project: str, file_name: str, content_bytes: bytes) -> str: ...

    def link_attachment_to_work_item(
        self, organization: str, project: str, work_item_id: int, attachment_url: str, comment: str,
    ) -> None: ...

    # PLANO-DIFSEC E6 polling and the human approval's vote.
    def list_active_pull_requests(self, organization: str, project: str, repository_id: str) -> list[dict]: ...

    def get_last_push_date(self, organization: str, project: str, repository_id: str, pull_request_id: int) -> str | None: ...

    def list_pull_request_work_item_ids(self, organization: str, project: str, repository_id: str, pull_request_id: int) -> list[int]: ...

    def get_authenticated_user_id(self, organization: str) -> str: ...

    def vote_pull_request(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, reviewer_id: str, vote: int,
    ) -> None: ...

    # PLANO-DIFSEC E6 — the analysis comments/status DifSec keeps on the PR (the PR itself, with
    # its state, last source commit and reviewers' votes, is get_repository_pull_request below).
    def list_pull_request_threads(self, organization: str, project: str, repository_id: str, pull_request_id: int) -> list[dict]: ...

    def create_pull_request_thread(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, markdown_text: str,
        file_path: str | None = None, line: int | None = None,
    ) -> int: ...

    def update_pull_request_comment(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, thread_id: int, comment_id: int,
        markdown_text: str,
    ) -> None: ...

    def set_pull_request_thread_status(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, thread_id: int, status: str,
    ) -> None: ...

    def create_pull_request_status(
        self, organization: str, project: str, repository_id: str, pull_request_id: int, state: str, description: str,
        genre: str, name: str, target_url: str | None = None,
    ) -> None: ...

    # Read-only lookups behind the git-diff review screen's branch/PR search
    # (application/code_review_service.py:search_review_candidates).
    def get_pull_request(self, organization: str, project: str, pull_request_id: int) -> dict | None: ...

    def list_pull_requests_by_source_branch(self, organization: str, project: str, repository: str, branch: str) -> list[dict]: ...

    # Golden set (PLANO-DIFSEC E1): the project's Bug work items, as {"id", "title"}.
    def list_bug_work_items(self, organization: str, project: str, top: int = 200) -> list[dict]: ...
    def get_work_items(self, organization: str, project: str, work_item_ids: list[int]) -> list[dict]: ...
    def list_work_item_pull_request_refs(self, organization: str, project: str, work_item_id: int) -> list[tuple[str, int]]: ...
    def get_repository(self, organization: str, project: str, repository: str) -> dict | None: ...
    def get_repository_pull_request(self, organization: str, project: str, repository: str, pull_request_id: int) -> dict | None: ...

    def list_work_item_pull_request_ids(self, organization: str, project: str, work_item_id: int) -> list[int]: ...
