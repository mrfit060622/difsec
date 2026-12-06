"""Deterministic, rule-based specialist routing — generalizes the source system's "Guia
prático por tipo de tarefa" table. No ML/embeddings: a project's routing table is small and
human-curated, so keyword/phrase matching against the demand text is sufficient for the MVP.
"""

from __future__ import annotations

import re

from psycortex.domain.entities import Demand, SpecialistDefinition


def matches_keyword(haystack: str, keyword: str) -> bool:
    """Whole-word/phrase match, not a bare substring check (ADR-0033). A plain `keyword in
    haystack` false-triggers on any keyword that happens to be a substring of unrelated text —
    observed in practice: "manual" (documentation-architect) matching inside "manualmente" (the
    fixed phrase every pasted-diff demand's description always contains), and "cd"/"ci"
    (devops-engineer) matching inside "cd_nif"/"cd_tp_pessoa"-style SQL column names common in
    this codebase's domain. `\\b` treats `_` as a word character, so "cd" still correctly does
    NOT match inside "cd_nif" either way — this only changes matches against genuine standalone
    words/phrases, never against text that happens to contain the keyword mid-word. `haystack`
    must already be lowercased by the caller; `keyword` is lowercased here.
    """
    return re.search(r"\b" + re.escape(keyword.lower()) + r"\b", haystack) is not None


def select_specialists(
    demand: Demand, specialists: list[SpecialistDefinition], fallback_key: str | None = None
) -> list[SpecialistDefinition]:
    """Returns the specialists whose trigger_keywords or trigger_demand_types match the demand's
    title+description (case-insensitive whole-word/phrase match — see matches_keyword). Falls
    back to a single named specialist (e.g. a triage role) if nothing matches, so a demand is
    never left unrouted.
    """
    haystack = f"{demand.title}\n{demand.description}".lower()

    selected = [
        specialist
        for specialist in specialists
        if any(matches_keyword(haystack, kw) for kw in specialist.trigger_keywords)
        or any(matches_keyword(haystack, dt) for dt in specialist.trigger_demand_types)
    ]

    if not selected and fallback_key:
        selected = [s for s in specialists if s.key == fallback_key]

    # Stable, deterministic order for reproducible traces/tests.
    return sorted(selected, key=lambda s: s.key)
