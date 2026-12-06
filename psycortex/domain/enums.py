"""Enumerations shared across the domain. Plain str enums so they serialize cleanly to JSON
and to SQLAlchemy columns without a translation layer.
"""

from __future__ import annotations

from enum import StrEnum


class DemandStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    NEEDS_HUMAN_REVIEW = "needs_human_review"
    # Distinct from NEEDS_HUMAN_REVIEW: reached when every implementer specialist in round 1
    # self-reported `blocked=true` (SpecialistExecution.blocked) — no real analysis/implementation
    # work happened at all, so there is nothing for the Committee to review. The pipeline skips
    # convening it entirely (application/pipeline_orchestrator.py:run_demand_pipeline) rather than
    # let a unanimous, content-free "sem_impacto" verdict auto-complete a demand nothing was ever
    # done on. A human must supply what's missing (functional detail, repository access, etc.) —
    # there is no automatic resume from here, the same way there's none from FAILED; the
    # established path is a fresh or correction demand once the gap is closed.
    NEEDS_MORE_INFO = "needs_more_info"
    # A human explicitly stepped away from a NEEDS_HUMAN_REVIEW demand to go apply the
    # committee's recommended action outside the pipeline (in the actual codebase) before
    # deciding aprovar/reprovar — see application/demand_service.py:pause_demand/resume_demand.
    # Purely a visibility state: no pipeline stage runs while paused or on resume.
    PAUSED = "paused"
    FAILED = "failed"
    # Terminal, human-issued rejection of a committee round's recommendations (the "reprovar"
    # counterpart to the existing human-approval override) — see
    # application/pipeline_orchestrator.py:reject_after_human_review. Only the committee opinion
    # document is generated; knowledge_registration and mentor are skipped, since there is no
    # accepted delivery to extract knowledge from or teach from.
    REJECTED = "rejected"


class StageType(StrEnum):
    INTAKE = "intake"
    ROUTING = "routing"
    SPECIALIST_EXECUTION = "specialist_execution"
    COMMITTEE = "committee"
    DOCUMENTATION = "documentation"
    KNOWLEDGE_REGISTRATION = "knowledge_registration"
    MENTOR = "mentor"
    COMPLETION = "completion"


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class CommitteeVerdict(StrEnum):
    SEM_IMPACTO = "sem_impacto"
    APROVADO = "aprovado"
    APROVADO_COM_RECOMENDACOES = "aprovado_com_recomendacoes"
    NECESSITA_AJUSTES = "necessita_ajustes"
    REPROVADO = "reprovado"
    # Not judgments — the absence of one. Real incident (demanda #7, 2026-10-13): four of five
    # committee calls failed on the provider's session limit and each was recorded as
    # necessita_ajustes, so a round nobody judged read exactly like a round that found problems.
    # NAO_AVALIADO is only ever an individual member's status (its call failed or returned no
    # usable verdict); RODADA_INCOMPLETA only ever a round's consolidated one (at least one member
    # is NAO_AVALIADO). A specialist can never answer with either: see
    # application/committee_service.py:_verdict_from_execution.
    NAO_AVALIADO = "nao_avaliado"
    RODADA_INCOMPLETA = "rodada_incompleta"

    @property
    def is_judgment(self) -> bool:
        return self not in (CommitteeVerdict.NAO_AVALIADO, CommitteeVerdict.RODADA_INCOMPLETA)

    @property
    def blocks_approval(self) -> bool:
        return self in (CommitteeVerdict.NECESSITA_AJUSTES, CommitteeVerdict.REPROVADO)

    @property
    def has_recommendations(self) -> bool:
        """Superset of blocks_approval: also true for aprovado_com_recomendacoes, which doesn't
        block completion but does carry a recommendation a human may want to act on before the
        demand closes. Drives the pause/aprovar/reprovar decision point in
        pipeline_orchestrator.run_demand_pipeline — every verdict with recommendations stops
        there instead of completing automatically."""
        return self in (
            CommitteeVerdict.APROVADO_COM_RECOMENDACOES,
            CommitteeVerdict.NECESSITA_AJUSTES,
            CommitteeVerdict.REPROVADO,
        )


class ComponentKind(StrEnum):
    LIBRARY = "library"
    FRAMEWORK = "framework"
    API = "api"
    PATTERN = "pattern"
    SERVICE = "service"
    TECH = "tech"
    CONCEPT = "concept"


class KnowledgeStatus(StrEnum):
    INVESTIGATING = "investigating"
    ROOT_CAUSE_CONFIRMED = "root_cause_confirmed"
    FIX_APPLIED = "fix_applied"
    FIX_VALIDATED = "fix_validated"

    @property
    def is_promotable(self) -> bool:
        return self == KnowledgeStatus.FIX_VALIDATED


class SelectionCriterion(StrEnum):
    """Ashborn's fixed priority order — never chosen for novelty."""

    CRITICAL_CONCEPT = "critical_concept"
    MISUNDERSTOOD = "misunderstood"
    RECURRING = "recurring"
    ARCHITECTURALLY_STRATEGIC = "architecturally_strategic"
    MODERN_TREND = "modern_trend"
    FUTURE_CAPABILITY = "future_capability"


class DocType(StrEnum):
    ADR = "adr"
    KNOWLEDGE_ENTRY = "knowledge_entry"
    DOMAIN_DOC = "domain_doc"
    COMMITTEE_OPINION = "committee_opinion"
    DAILY_STUDY = "daily_study"
    SPEC_EVALUATION = "spec_evaluation"
    EXTERNAL_DOC = "external_doc"
    # Módulo 09 (Auditor, ADR-0011): the proactive-scan counterpart to COMMITTEE_OPINION — one per
    # completed AuditRun, never tied to a Demand (DocumentArtifact.demand_id is None for these).
    AUDIT_REPORT = "audit_report"


class SpecialistRole(StrEnum):
    """Snapshot of the role a specialist played in a given execution — distinguishes the
    implementer from a reviewer so the committee can enforce the self-review exclusion rule.
    """

    IMPLEMENTER = "implementer"
    ADVISOR = "advisor"


class AuditSeverity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class AuditCategory(StrEnum):
    ARCHITECTURE = "architecture"
    SECURITY = "security"
    QUALITY = "quality"
    PERFORMANCE = "performance"
    CONSISTENCY = "consistency"


class AnalystLevel(StrEnum):
    """Self-declared proficiency level of whoever is operating the app right now — captured from
    a lightweight, no-login browser profile (frontend/src/lib/analyst/AnalystProfileContext.tsx),
    never a real user account (see docs/decisions/0015-shared-credential-http-basic-auth.md,
    which deliberately keeps this instance to one shared credential). Used only to tailor Modo
    Mentor's explanation/quiz difficulty (infrastructure/llm/prompt_builder.py:
    build_mentor_review_prompt) — never affects routing, the Committee, or any access control."""

    INICIANTE = "iniciante"
    INTERMEDIARIO = "intermediario"
    AVANCADO = "avancado"


class CodeAccessSource(StrEnum):
    """Which mechanism actually read the repository — see domain/entities.py:CodeAccessLogEntry
    and application/code_access_log_service.py. The manual-diff-paste path
    (application/code_review_service.py:submit_pasted_diff_review) deliberately has no member
    here: no repository is ever read in that flow, only text pasted by the analyst."""

    CONTEXT_ENGINE = "context_engine"
    GIT_DIFF_REVIEW = "git_diff_review"
    AUDIT = "audit"
    SECRET_SCAN = "secret_scan"


class DeploymentAction(StrEnum):
    """A DeploymentRun is either applying a committee-approved change (DEPLOY) or undoing an
    earlier one (REVERT) — same table, same step-log shape, opposite step order. See
    application/deployment_service.py."""

    DEPLOY = "deploy"
    REVERT = "revert"
