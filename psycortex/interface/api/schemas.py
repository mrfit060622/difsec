from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class CreateDemandRequest(BaseModel):
    project_slug: str = "default"
    title: str
    description: str
    submitted_by: str | None = None
    # Per-demand toggle for consulting the project's configured repository — see
    # domain/entities.py:Demand.consult_repository. Default True preserves today's behavior for
    # every caller that doesn't send this field.
    consult_repository: bool = True
    # When consult_repository is False and both of these are non-empty, the route builds a diff
    # from them locally (no git checkout involved) and routes through
    # code_review_service.submit_pasted_diff_review instead of create_demand directly — see
    # routes_demands.py.
    before_code: str | None = None
    after_code: str | None = None
    # Required alongside before_code/after_code (ADR-0038) — the full "depois" text has nowhere
    # to be deployed to without a name. Validated in code_review_service.submit_pasted_diff_review.
    file_path: str | None = None
    # Self-declared level of whoever submitted this demand (no-login profile, see
    # domain/enums.py:AnalystLevel) — used only to tailor Modo Mentor's explanation/quiz
    # difficulty later, never validated against the enum here.
    submitted_by_level: str | None = None


class DemandCreatedResponse(BaseModel):
    demand_id: int
    status: str


class AuditRunCreatedResponse(BaseModel):
    audit_run_id: int
    status: str


class SecretScanRunCreatedResponse(BaseModel):
    scan_run_id: int
    status: str


class ReviewEvolutionSuggestionRequest(BaseModel):
    status: str  # "accepted" | "dismissed"


class ApproveDemandRequest(BaseModel):
    """POST .../demands/{id}/approve — human override for a demand stuck in
    DemandStatus.NEEDS_HUMAN_REVIEW. Both fields are required (see
    application/demand_service.py:approve_and_resume_demand) — no default that would let an
    override happen without a named approver and a recorded reason."""

    approved_by: str
    justification: str


class RejectDemandRequest(BaseModel):
    """POST .../demands/{id}/reject — the "reprovar" counterpart to ApproveDemandRequest above.
    Both fields required for the same reason: no rejection without a named person and a recorded
    reason (see application/demand_service.py:reject_demand)."""

    rejected_by: str
    justification: str


class PauseDemandRequest(BaseModel):
    """POST .../demands/{id}/pause — a human stepping away to go apply the committee's
    recommended action outside the pipeline. No justification (it isn't a decision override, just
    a marker of who's on it), but a name is required (see
    application/demand_service.py:pause_demand)."""

    paused_by: str


class UpdateBusinessNotesRequest(BaseModel):
    """PATCH .../demands/{id}/business-notes — human-authored business context, editable at any
    time regardless of demand status (see application/demand_service.py:set_business_notes). An
    empty string clears the note."""

    business_notes: str


class SubmitMentorQuizRequest(BaseModel):
    answers: list[int]
    # Self-declared identity/level of whoever is actually answering right now — may differ from
    # the demand's own submitter. See domain/entities.py:MentorReview.answered_by/answered_by_level.
    answered_by: str | None = None
    answered_by_level: str | None = None


class UpdateProjectSettingsRequest(BaseModel):
    """PATCH semantics: a field left out of the request body is left untouched — only fields
    actually present are applied (see routes_projects.py's use of `model_fields_set`). Passing
    `repository_path`/`github_repo` explicitly as `null` clears it (matches the existing
    scripts/seed_project.py + project.yaml convention: null means "unset")."""

    mentor_review_mode_enabled: bool | None = None
    repository_path: str | None = None
    github_repo: str | None = None
    # "webhook" is accepted and persisted (the settings panel shows the intent) but nothing in
    # this codebase reacts to it yet — only "manual" (POST .../code-reviews) actually runs a
    # review. See domain/entities.py:Project.git_diff_trigger_mode.
    git_diff_trigger_mode: Literal["manual", "webhook"] | None = None
    # Módulo de Implantação — see domain/entities.py:Project.deployment_profile for the shape.
    # May contain a real DB connection string (deployment_profile.database.connection_string);
    # this is the one field in this whole request that is a write-only secret in practice — it
    # is never echoed back by any GET/PATCH response (see
    # infrastructure/deploy/profile_redaction.py), only accepted here.
    deployment_profile: dict | None = None
    # Plano de Saneamento M10 — see domain/entities.py:Project.specialist_concurrency. Bounded at
    # the API layer (1-8) so a typo can't accidentally set 0 (which would silently serialize
    # everything, masking the setting) or an unreasonably high number for a single machine.
    specialist_concurrency: int | None = Field(default=None, ge=1, le=8)


class SubmitGitDiffReviewRequest(BaseModel):
    base_ref: str
    head_ref: str
    # Optional Azure DevOps work item id(s) to link this review to — for a demand submitted
    # through this manual flow rather than the inbound PR webhook (application/
    # azure_devops_webhook_service.py), but where the human still wants the same "always needs
    # human review + evidence posted to the work item on approval" behavior. See
    # interface/api/routes_code_reviews.py.
    work_item_ids: list[int] | None = None


class CreateCorrectionRequest(BaseModel):
    """POST .../demands/{id}/corrections — exactly one of `head_ref` (git; `base_ref` optional,
    defaults to the commit the origin demand analyzed) or `before_code` + `after_code` + `file_path`
    (pasted). Validated in application/correction_service.py:submit_correction_demand."""

    head_ref: str | None = None
    base_ref: str | None = None
    before_code: str | None = None
    after_code: str | None = None
    file_path: str | None = None
    note: str = ""
    submitted_by: str | None = None
    submitted_by_level: str | None = None
