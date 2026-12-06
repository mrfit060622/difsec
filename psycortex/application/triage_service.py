"""AI cost-orchestration Etapa D (ADR-0020): a cheap pre-filter over the Committee's roster.

`committee_service.convene_roster` (deterministic, no LLM call) still decides who's *eligible* —
this module only ever narrows that further, and only the *discretionary* portion of it (specialists
who joined via `committee_convocation.yaml`'s change_type list, not via their own
`always_include_in_committee_for`). The mandatory floor is never touched: this module can't drop a
specialist the platform has already decided must always review a given change type, regardless of
cost.

Disabled by default (`Settings.committee_selective_triage_enabled`) — the caller
(`pipeline_orchestrator._run_committee_stage`) decides whether to invoke this at all.
`select_triaged_roster` itself never raises and never returns fewer specialists than the mandatory
floor: any call failure, malformed response, or hallucinated specialist key degrades to returning
the full roster unchanged — i.e. exactly today's (no-triage) behavior.
"""

from __future__ import annotations

import logging

from psycortex.application.specialist_runner import execute_and_persist
from psycortex.domain.entities import Demand, SpecialistDefinition
from psycortex.domain.enums import SpecialistRole
from psycortex.domain.ports import AIProvider, PipelineRepository
from psycortex.infrastructure.llm.json_extract import extract_json
from psycortex.infrastructure.llm.prompt_builder import build_triage_prompt

logger = logging.getLogger(__name__)

# Secret-hardening / cost-safety pass (2026-08-26, before the first external-client run): the
# response is just {"keep_specialist_keys": [...]}, bounded by the discretionary roster size
# (a handful of short keys at most) — deliberately small, not audit's 16000 or the other three
# call sites' 8192, since there is no realistic way this response needs more room and this is the
# platform's one explicitly "economy tier, keep it cheap" call.
_TRIAGE_MAX_TOKENS = 1024

# Mirrors pipeline_orchestrator.py's _DEFAULT_MENTOR pattern: a synthetic identity, not a real
# specialist loaded from projects/<slug>/specialists/ — its job is a mechanical judgment call, not
# domain expertise, so it doesn't need per-project persona customization (YAGNI; add one later only
# if a real need for a project-specific triage policy shows up). model_tier="economy" is what makes
# this call route to the cheap model per (active provider, tier) in model_tiers.yaml (ADR-0019) —
# no new routing mechanism needed.
_DEFAULT_TRIAGE = SpecialistDefinition(
    id=None,
    project_id=0,
    key="committee-triage",
    role="Committee Triage",
    system_prompt_body="",
    model_tier="economy",
)


def split_mandatory_and_discretionary(
    roster: list[SpecialistDefinition], change_types: list[str]
) -> tuple[list[SpecialistDefinition], list[SpecialistDefinition]]:
    """Mandatory = `always_include_in_committee_for` intersects this demand's change_types — the
    hard floor this module must never touch (same rule `convene_roster` already applies to decide
    eligibility, re-checked here per specialist since `convene_roster` doesn't expose which route
    each member joined through). Discretionary = everyone else in the eligible roster.
    """
    mandatory: list[SpecialistDefinition] = []
    discretionary: list[SpecialistDefinition] = []
    change_type_set = set(change_types)
    for specialist in roster:
        if set(specialist.always_include_in_committee_for) & change_type_set:
            mandatory.append(specialist)
        else:
            discretionary.append(specialist)
    return mandatory, discretionary


def select_triaged_roster(
    ai_provider: AIProvider,
    pipeline_repo: PipelineRepository,
    pipeline_stage_id: int,
    demand: Demand,
    change_types: list[str],
    roster: list[SpecialistDefinition],
) -> list[SpecialistDefinition]:
    mandatory, discretionary = split_mandatory_and_discretionary(roster, change_types)
    if not discretionary:
        return roster  # nothing to triage away from a floor-only roster — skip the call entirely

    try:
        system_prompt, user_message, cacheable_system_prefix = build_triage_prompt(demand, change_types, discretionary)
        execution = execute_and_persist(
            ai_provider,
            pipeline_repo,
            _DEFAULT_TRIAGE,
            SpecialistRole.ADVISOR,
            system_prompt,
            user_message,
            pipeline_stage_id=pipeline_stage_id,
            demand_id=demand.id,
            cacheable_system_prefix=cacheable_system_prefix,
            max_tokens=_TRIAGE_MAX_TOKENS,
        )

        parsed = extract_json(execution.raw_output)
        keep_keys = parsed.get("keep_specialist_keys")
        if not isinstance(keep_keys, list) or not all(isinstance(k, str) for k in keep_keys):
            logger.warning("demand=%s committee triage response malformed (keep_specialist_keys not a list of strings) — keeping full roster", demand.id)
            return roster

        candidate_keys = {s.key for s in discretionary}
        keep_keys_set = set(keep_keys)
        if not keep_keys_set <= candidate_keys:
            logger.warning(
                "demand=%s committee triage returned unknown specialist key(s) %s — keeping full roster",
                demand.id, keep_keys_set - candidate_keys,
            )
            return roster
    except Exception as exc:  # noqa: BLE001 — triage must never break committee convocation
        # Real incident found writing this (Plano de Saneamento M6, 2026-10-10): calling
        # system_warning_service.record_system_warning (its own get_repository_provider session)
        # from here deadlocked under SQLite in tests ("database is locked") — this runs deep
        # inside _run_committee_stage, on the SAME long-lived session run_demand_pipeline holds
        # open for the whole run, with no commit point of its own nearby to call it safely after
        # (unlike the demand_service.py hooks, which only ever run after approve/reject's own
        # session has already exited). Left as a log line only — see this module's own module-
        # level docstring for which of the ~30 non-fatal-failure sites actually got wired.
        logger.warning("demand=%s committee triage failed (%s) — keeping full roster", demand.id, exc)
        return roster

    kept_discretionary = [s for s in discretionary if s.key in keep_keys_set]
    logger.info(
        "demand=%s committee triage kept %d/%d discretionary specialist(s): %s",
        demand.id, len(kept_discretionary), len(discretionary), sorted(s.key for s in kept_discretionary),
    )
    return sorted(mandatory + kept_discretionary, key=lambda s: s.key)
