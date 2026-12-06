"""convene_roster's `ignore_self_review` exemption (git-diff code review, 2026-09-12) — a
git-diff review has no real "implementer" the way a normal demand does, so routing matching a
Committee-mandated specialist's own trigger_keywords against the diff's raw content must never
cost that specialist their guaranteed seat. Regression coverage for
committee_convocation.yaml's git_diff_review entry.
"""

from __future__ import annotations

from psycortex.application.committee_service import convene_roster
from psycortex.domain.entities import SpecialistDefinition


def _specialist(key: str, always_include: list[str] | None = None) -> SpecialistDefinition:
    return SpecialistDefinition(
        id=hash(key) % 1000,
        project_id=1,
        key=key,
        role=key,
        system_prompt_body="x",
        is_committee_eligible=True,
        always_include_in_committee_for=always_include or [],
    )


_CONFIG = {
    "code_change": {"keywords": ["fix"], "specialists": ["code-reviewer", "security-engineer", "chief-architect"]},
    "git_diff_review": {"keywords": ["revisão"], "specialists": ["code-reviewer", "security-engineer", "chief-architect"], "ignore_self_review": True},
    "database_change": {"keywords": ["sql"], "specialists": ["database-engineer"]},
}


def test_normal_code_change_still_excludes_the_implementer():
    specialists = [_specialist("code-reviewer"), _specialist("security-engineer"), _specialist("chief-architect")]
    code_reviewer_id = specialists[0].id

    roster = convene_roster(["code_change"], _CONFIG, specialists, implementer_specialist_ids={code_reviewer_id})

    assert [s.key for s in roster] == ["chief-architect", "security-engineer"]


def test_git_diff_review_keeps_the_mandated_specialist_even_if_it_was_routed_as_implementer():
    specialists = [_specialist("code-reviewer"), _specialist("security-engineer"), _specialist("chief-architect")]
    code_reviewer_id = specialists[0].id

    roster = convene_roster(["git_diff_review"], _CONFIG, specialists, implementer_specialist_ids={code_reviewer_id})

    assert {s.key for s in roster} == {"code-reviewer", "security-engineer", "chief-architect"}


def test_exemption_applies_even_when_a_non_exempt_change_type_also_matched():
    """Both code_change and git_diff_review can match the same demand (the diff's real content
    plausibly contains code_change's keywords too) — exemption from one matched change_type must
    still protect the specialist, not get overridden by the other match."""
    specialists = [_specialist("code-reviewer"), _specialist("security-engineer"), _specialist("chief-architect")]
    code_reviewer_id = specialists[0].id

    roster = convene_roster(
        ["git_diff_review", "code_change"], _CONFIG, specialists, implementer_specialist_ids={code_reviewer_id}
    )

    assert {s.key for s in roster} == {"code-reviewer", "security-engineer", "chief-architect"}


def test_always_include_route_is_also_exempted_when_its_change_type_ignores_self_review():
    mentor_like = _specialist("chief-architect", always_include=["git_diff_review"])
    code_reviewer = _specialist("code-reviewer")
    specialists = [mentor_like, code_reviewer]

    roster = convene_roster(["git_diff_review"], {"git_diff_review": {"ignore_self_review": True, "specialists": []}}, specialists, implementer_specialist_ids={mentor_like.id})

    assert [s.key for s in roster] == ["chief-architect"]


def test_a_specialist_pulled_in_by_an_unflagged_type_is_still_exempted_when_a_flagged_type_also_matched():
    """Real incident (demanda #25, 2026-10-07): database-engineer joined the roster via
    database_change (content match on "sql" in the diff's file list, no ignore_self_review of its
    own) on a demand that also matched git_diff_review (which does carry the flag). It also ran
    as round-1 implementer, same as code-reviewer/security-engineer/chief-architect always do for
    a diff review — the self-review exemption must cover it too, not just git_diff_review's own
    three names, or a content-aware committee can never actually seat the specialist it was
    widened to include."""
    database_engineer = _specialist("database-engineer")
    code_reviewer = _specialist("code-reviewer")
    specialists = [database_engineer, code_reviewer]

    roster = convene_roster(
        ["git_diff_review", "database_change"], _CONFIG, specialists,
        implementer_specialist_ids={database_engineer.id, code_reviewer.id},
    )

    assert {s.key for s in roster} == {"database-engineer", "code-reviewer"}
