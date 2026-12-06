"""AI cost-orchestration Etapa B (ADR-0018): prompt_builder must keep `cacheable_system_prefix`
a literal prefix of `system_prompt`, and must keep call-specific content (playbook guidance,
change_types) out of it — otherwise the cache would either never hit (mismatched prefix) or hit
on stale/wrong content."""

from __future__ import annotations

from psycortex.domain.entities import Demand, SpecialistDefinition
from psycortex.infrastructure.llm.prompt_builder import build_committee_prompt, build_mentor_review_prompt, build_specialist_prompt, build_triage_prompt

_SPECIALIST = SpecialistDefinition(
    id=1, project_id=1, key="software-engineer", role="Software Engineer", system_prompt_body="You write clean code.",
)
_DEMAND = Demand(id=1, project_id=1, title="Add validation", description="Validate the registration endpoint.")
_MENTOR = SpecialistDefinition(
    id=2, project_id=1, key="technical-mentor", role="Technical Mentor", system_prompt_body="You never implement.",
)


def test_specialist_prompt_cacheable_prefix_is_a_literal_prefix_of_system_prompt():
    system_prompt, _, cacheable_system_prefix = build_specialist_prompt(
        _SPECIALIST, _DEMAND, playbook_guidance="Follow the smallest-diff playbook.", project_context="Python/FastAPI repo."
    )
    assert system_prompt.startswith(cacheable_system_prefix)


def test_specialist_prompt_playbook_guidance_excluded_from_cacheable_prefix():
    system_prompt, _, cacheable_system_prefix = build_specialist_prompt(
        _SPECIALIST, _DEMAND, playbook_guidance="Follow the smallest-diff playbook.", project_context="Python/FastAPI repo."
    )
    assert "smallest-diff playbook" not in cacheable_system_prefix
    assert "smallest-diff playbook" in system_prompt


def test_specialist_prompt_project_context_included_in_cacheable_prefix():
    _, _, cacheable_system_prefix = build_specialist_prompt(
        _SPECIALIST, _DEMAND, project_context="Python/FastAPI repo, key dependency: sqlalchemy."
    )
    assert "Python/FastAPI repo, key dependency: sqlalchemy." in cacheable_system_prefix


def test_specialist_prompt_demand_text_never_in_cacheable_prefix():
    _, user_message, cacheable_system_prefix = build_specialist_prompt(_SPECIALIST, _DEMAND)
    assert _DEMAND.description not in cacheable_system_prefix
    assert _DEMAND.description in user_message


def test_specialist_prompt_without_playbook_or_context_system_prompt_equals_prefix():
    system_prompt, _, cacheable_system_prefix = build_specialist_prompt(_SPECIALIST, _DEMAND)
    assert system_prompt == cacheable_system_prefix


def test_specialist_prompt_origin_context_reaches_user_message_not_prefix():
    """ADR-0029: a correction demand's prior committee findings (Demand.origin_context) must
    still reach the AI — just through user_message, never through the cacheable prefix or
    (checked elsewhere, in correction_service.py) through description, which drives routing."""
    demand_with_context = Demand(
        id=1, project_id=1, title="Correção #1", description="Diff only.", origin_context="Parecer anterior: necessita_ajustes.",
    )
    _, user_message, cacheable_system_prefix = build_specialist_prompt(_SPECIALIST, demand_with_context)
    assert "Parecer anterior: necessita_ajustes." in user_message
    assert "Parecer anterior: necessita_ajustes." not in cacheable_system_prefix


def test_specialist_prompt_without_origin_context_omits_it():
    _, user_message, _ = build_specialist_prompt(_SPECIALIST, _DEMAND)
    assert _DEMAND.origin_context is None
    assert user_message == f"Demand: {_DEMAND.title}\n\n{_DEMAND.description}"


def test_specialist_prompt_business_notes_reaches_user_message_not_prefix():
    """ADR-0031: human-authored business context must reach the AI, same channel as
    origin_context — never the cacheable prefix, never routing."""
    demand_with_notes = Demand(
        id=1, project_id=1, title="Faixas de Renda", description="Diff only.",
        business_notes="Por regra de negócio, o apontamento cobre pessoa principal e relacionado.",
    )
    _, user_message, cacheable_system_prefix = build_specialist_prompt(_SPECIALIST, demand_with_notes)
    assert "Por regra de negócio, o apontamento cobre pessoa principal e relacionado." in user_message
    assert "Por regra de negócio" not in cacheable_system_prefix


def test_specialist_prompt_without_project_context_adds_no_repository_guidance():
    """User-reported problem (prompt_builder.py:_NO_REPOSITORY_CONTEXT_GUIDANCE_IMPLEMENTER): a
    pasted-diff review (or any demand with no real repository access) must not reason/block as if
    it had one, and must say so explicitly rather than leave the specialist to improvise why."""
    _, _, cacheable_system_prefix = build_specialist_prompt(_SPECIALIST, _DEMAND)
    assert "Repository consulted for this demand: no." in cacheable_system_prefix
    assert "You have no live tool to browse, open, or search files on demand" in cacheable_system_prefix


def test_specialist_prompt_with_project_context_states_repository_was_consulted():
    _, _, cacheable_system_prefix = build_specialist_prompt(_SPECIALIST, _DEMAND, project_context="Python/FastAPI repo.")
    assert "Repository/context information for this demand" in cacheable_system_prefix
    assert "Python/FastAPI repo." in cacheable_system_prefix
    assert "Repository consulted for this demand: no." not in cacheable_system_prefix


def test_committee_prompt_entire_system_prompt_is_cacheable():
    system_prompt, _, cacheable_system_prefix = build_committee_prompt(_SPECIALIST, _DEMAND, ["code_change"], [])
    assert system_prompt == cacheable_system_prefix


def test_committee_prompt_change_types_excluded_from_cacheable_prefix_moved_to_user_message():
    _, user_message, cacheable_system_prefix = build_committee_prompt(_SPECIALIST, _DEMAND, ["compliance_impact"], [])
    assert "compliance_impact" not in cacheable_system_prefix
    assert "compliance_impact" in user_message


def test_committee_prompt_origin_context_reaches_user_message_not_prefix():
    demand_with_context = Demand(
        id=1, project_id=1, title="Correção #1", description="Diff only.", origin_context="Parecer anterior: necessita_ajustes.",
    )
    _, user_message, cacheable_system_prefix = build_committee_prompt(_SPECIALIST, demand_with_context, ["code_change"], [])
    assert "Parecer anterior: necessita_ajustes." in user_message
    assert "Parecer anterior: necessita_ajustes." not in cacheable_system_prefix


def test_committee_prompt_cacheable_prefix_identical_across_different_demands_for_same_specialist():
    """The whole point of moving change_types out: the same specialist's committee system prompt
    must be byte-identical across unrelated demands, so a real provider's cache actually hits."""
    other_demand = Demand(id=2, project_id=1, title="Unrelated demand", description="Something else entirely.")

    _, _, prefix_a = build_committee_prompt(_SPECIALIST, _DEMAND, ["code_change"], [])
    _, _, prefix_b = build_committee_prompt(_SPECIALIST, other_demand, ["compliance_impact"], [("x", "y")])

    assert prefix_a == prefix_b


def test_committee_prompt_has_repository_context_true_by_default_omits_no_repository_guidance():
    _, user_message, cacheable_system_prefix = build_committee_prompt(_SPECIALIST, _DEMAND, ["code_change"], [])
    assert "No repository was consulted for this review" not in user_message
    assert "No repository was consulted for this review" not in cacheable_system_prefix


def test_committee_prompt_has_repository_context_false_adds_guidance_to_user_message_not_prefix():
    """The guidance is per-demand (consult_repository can differ demand to demand for the same
    specialist), so it must live in user_message, never in the cacheable prefix — see
    build_committee_prompt's own docstring on why change_types moved there for the same reason."""
    _, user_message, cacheable_system_prefix = build_committee_prompt(
        _SPECIALIST, _DEMAND, ["code_change"], [], has_repository_context=False
    )
    assert "No repository was consulted for this review" in user_message
    assert "No repository was consulted for this review" not in cacheable_system_prefix


_CANDIDATE_A = SpecialistDefinition(id=2, project_id=1, key="code-reviewer", role="Code Reviewer", system_prompt_body="x")
_CANDIDATE_B = SpecialistDefinition(id=3, project_id=1, key="chief-architect", role="Chief Architect", system_prompt_body="x")


def test_triage_prompt_entire_system_prompt_is_cacheable():
    """AI cost-orchestration Etapa D (ADR-0020): same shape as build_committee_prompt — the
    instructions don't depend on the demand or candidate list."""
    system_prompt, _, cacheable_system_prefix = build_triage_prompt(_DEMAND, ["code_change"], [_CANDIDATE_A, _CANDIDATE_B])
    assert system_prompt == cacheable_system_prefix


def test_triage_prompt_candidates_listed_in_user_message_not_system_prompt():
    _, user_message, cacheable_system_prefix = build_triage_prompt(_DEMAND, ["code_change"], [_CANDIDATE_A, _CANDIDATE_B])
    assert "code-reviewer" in user_message
    assert "chief-architect" in user_message
    assert "code-reviewer" not in cacheable_system_prefix
    assert "chief-architect" not in cacheable_system_prefix


def test_triage_prompt_demand_text_never_in_cacheable_prefix():
    _, user_message, cacheable_system_prefix = build_triage_prompt(_DEMAND, ["code_change"], [_CANDIDATE_A])
    assert _DEMAND.description not in cacheable_system_prefix
    assert _DEMAND.description in user_message


def test_triage_prompt_cacheable_prefix_identical_across_different_demands_and_candidates():
    other_demand = Demand(id=2, project_id=1, title="Unrelated", description="Something else.")
    _, _, prefix_a = build_triage_prompt(_DEMAND, ["code_change"], [_CANDIDATE_A])
    _, _, prefix_b = build_triage_prompt(other_demand, ["compliance_impact"], [_CANDIDATE_A, _CANDIDATE_B])
    assert prefix_a == prefix_b


def test_mentor_review_prompt_default_unchanged_when_no_analyst_level_given():
    with_none, _ = build_mentor_review_prompt(_MENTOR, _DEMAND, "The Committee approved.")
    with_empty_string, _ = build_mentor_review_prompt(_MENTOR, _DEMAND, "The Committee approved.", None)
    assert with_none == with_empty_string
    assert "beginner" not in with_none
    assert "advanced" not in with_none


def test_mentor_review_prompt_iniciante_asks_for_more_didactic_content():
    system_prompt, _ = build_mentor_review_prompt(_MENTOR, _DEMAND, "The Committee approved.", "iniciante")
    assert "beginner" in system_prompt
    assert "advanced" not in system_prompt


def test_mentor_review_prompt_avancado_asks_for_trade_off_focus():
    system_prompt, _ = build_mentor_review_prompt(_MENTOR, _DEMAND, "The Committee approved.", "avancado")
    assert "advanced" in system_prompt
    assert "beginner" not in system_prompt


def test_mentor_review_prompt_intermediario_is_the_same_as_no_level():
    with_intermediario, _ = build_mentor_review_prompt(_MENTOR, _DEMAND, "The Committee approved.", "intermediario")
    with_none, _ = build_mentor_review_prompt(_MENTOR, _DEMAND, "The Committee approved.", None)
    assert with_intermediario == with_none
