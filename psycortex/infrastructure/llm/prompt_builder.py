"""Assembles the plain-text system_prompt/user_message pairs sent to AIProvider.complete().

Pure string work — zero network calls. This is where a specialist's persona (loaded from
project data, not hardcoded) is combined with playbook guidance, the demand text, and (for the
committee/mentor stages) prior context, into the request each stage needs.
"""

from __future__ import annotations

from psycortex.domain.entities import Demand, SpecialistDefinition

# Applied to every prompt that produces free-text prose read directly by a human (specialist
# analysis, committee findings/justification, audit findings, mentor study/explanation) — kept
# out of any JSON schema block above/below it so it never gets mistaken for a literal field to
# echo back. Plain, deliberate style guidance, not a correctness constraint.
#
# The language line exists because nothing else in these prompts pins a language: every
# specialist persona (projects/<slug>/specialists/*.md) is plain English prose with no language
# instruction of its own, so without this the model is free to infer a language from context
# (usually Portuguese, since demand text is, but not reliably — this app is demoed in pt-BR and a
# stray English verdict/finding reads as broken, not as a reasonable fallback).
_STYLE_GUIDANCE = (
    "Writing style: respond in natural, fluent Brazilian Portuguese (pt-BR) for every free-text "
    "field below, regardless of what language this prompt itself is written in or what language "
    "any input text uses — never English, never any other language. Plain prose, never the em "
    "dash character (—); use a period, comma, or parentheses instead."
)

# Applied whenever a review has no real repository access (a pasted/manual diff, or a demand
# with consult_repository=False) — the specialist/committee member sees only the diff or text in
# front of it, nothing else: no surrounding file, no sibling code, no tests, no call sites. User-
# reported problem this fixes: a demand was reproved over a genuinely trivial cosmetic issue (a
# stray blank line) that a reviewer with real repository access would never block on alone, and
# the model kept escalating severity round over round based on things it could not actually
# verify (whether a sibling block needed the same fix, whether a positional consumer existed)
# instead of naming them as open questions. This does not relax judgment on what the diff itself
# concretely shows (a real bug, a real security issue) — only on severity inflated by the absence
# of context the reviewer was never given a chance to check.
_NO_REPOSITORY_CONTEXT_GUIDANCE = (
    "No repository was consulted for this review. You are working only from the diff/text "
    "provided below, with no visibility into the rest of the codebase, its tests, or how this "
    "code is actually used elsewhere. Calibrate severity accordingly: reserve a blocking verdict "
    "(necessita_ajustes/reprovado, or your equivalent) for problems you can concretely verify "
    "are wrong from what is actually in front of you, such as a real logic bug, a real security "
    "issue, or code that plainly will not work as shown. Do not block on a purely cosmetic or "
    "stylistic issue alone (formatting, a stray blank line, comment style, variable naming): note "
    "it as optional polish instead. Do not block on something whose answer depends on "
    "information you were not given (whether a sibling block also needs this fix, whether a "
    "downstream consumer is affected, whether a test already covers this): phrase that as a "
    "question or recommendation for the author to verify, never as a blocking requirement."
)

# Applied everywhere a specialist, the committee, or the auditor may report a problem, risk, or
# blocking finding. User-reported principle: a problem raised with no way forward for the author
# to act on is worse than not raising it at all — it either blocks unnecessarily or forces a
# guess at what "good enough" looks like. This does not relax the bar on real problems: a genuine
# bug, security issue, or broken behavior always has an obvious minimal fix (stop doing the
# broken thing) and must still be reported. It only rules out vague, unresolvable, or "go
# investigate this" findings with nothing concrete attached.
_ACTIONABLE_FINDINGS_GUIDANCE = (
    "Every problem, risk, or blocking finding you report must come paired with a concrete "
    "recommended corrective action. If something concerns you but you cannot name a specific fix "
    "for it that is genuinely simple (not a redesign, not \"investigate further\", not \"add more "
    "tests\" in the abstract), do not report it as a problem: leave it out rather than raise a "
    "concern the author has no clear way to act on."
)

# Implementer-only counterpart to _NO_REPOSITORY_CONTEXT_GUIDANCE (that one is written for a
# reviewer calibrating blocking severity — necessita_ajustes/reprovado language that doesn't fit
# an implementer at all). User-reported problem this fixes: a real demand where no repository was
# actually consulted (a saved-but-unresolved Project.repository_path — a separate bug) led the
# implementer to invent an explanation involving "Claude's document tools" instead of plainly
# stating no repository context was provided — this makes the actual mechanism explicit so there
# is nothing left to improvise about.
_NO_REPOSITORY_CONTEXT_GUIDANCE_IMPLEMENTER = (
    "No repository was consulted for this demand: either this project has none configured, the "
    "configured one could not be resolved (see Settings for a connection error), or this demand "
    "opted out of it. You have no live tool to browse, open, or search files on demand here or "
    "at any point in this call — nothing exists beyond what is written in this prompt, and "
    "nothing else will be fetched for you mid-analysis. If implementing this demand correctly "
    "requires seeing the current code (to avoid guessing at an existing pattern, contract, or "
    "call site), say so plainly and use `blocked`/`blocked_reason` below instead of guessing what "
    "the code probably looks like."
)

# Pairs with the blocked/blocked_reason fields in _COMPONENT_SCHEMA below. User-reported problem
# this fixes: a demand where the implementer correctly declined to guess still ended up marked
# DemandStatus.COMPLETED, because a unanimous but content-free Committee "sem_impacto" verdict
# (nothing to review, since nothing was implemented) auto-completes the same way a genuinely
# no-impact reviewed change does. This structured signal lets the orchestrator tell the two apart
# — see application/pipeline_orchestrator.py:run_demand_pipeline.
_BLOCKED_FIELD_GUIDANCE = (
    "Use `blocked: true` only when you could not do any real analysis or implementation work at "
    "all because something concrete and necessary is missing — a functional description of what "
    "should actually change, or access to code you would need to see to propose a correct, "
    "non-guessed change. Do not use it for a task that is merely difficult, ambiguous in a minor "
    "way, or genuinely uncertain: attempt those and report a low `confidence` instead, blocked is "
    "reserved for \"there is nothing I can responsibly do here yet\". When true, `blocked_reason` "
    "must name exactly what is missing, specific enough for a human to act on (never a vague "
    "\"need more info\")."
)

# Applied to every specialist and Committee prompt. User-reported problem (PR 11031,
# ExecutaSerasa.cs, 2026-10-13): a review came back necessita_ajustes over doubts nobody had
# checked — a parameter type "precisando de confirmação" that the procedure's own signature
# already declared identically, and a value "sem documentação" that the same file already used
# outside the changed hunk, raised by two specialists from two different competencies and read as
# if one confirmed the other. The one finding that survived a real check (an uncapped buffer plus
# a silent fallback to unencrypted transport) is exactly what this must keep blocking. Written
# against the "material de verificação" application/review_material_service.py puts in the
# message; where there is none, the last sentence of the first rule is what applies.
_EVIDENCE_GUIDANCE = (
    "How to reason before you report anything:\n"
    "1. Check before you declare a doubt. \"Needs confirmation\", \"not documented\" and \"could "
    "not verify\" are not findings, they are the start of a check. Before writing any of them, "
    "look for the answer in everything you were given: the whole diff, and the \"Material de "
    "verificação\" in the message when there is one (the changed files beyond the changed hunk, "
    "and the definition of objects the diff only mentions by name, such as the real signature of "
    "a procedure it calls). A question like \"does this value or pattern already exist somewhere "
    "else?\" or \"does this type match the real signature?\" is answered outside the hunk, never "
    "by the hunk alone. Only a doubt that survives that check is a valid finding, and it must "
    "say what you looked at and did not find. A doubt you never checked is a gap in your review, "
    "not a defect in the code. If you were given nothing at all to check against, say so and "
    "phrase it as a question for the author.\n"
    "   Checking cuts both ways. When the check finds the precedent, the doubt is closed. When "
    "the check comes back empty, that emptiness is itself a verified fact, not a reason to let "
    "the point go: a value, code or type this change starts using that has no precedent (the "
    "\"Busca de precedente no repositório\" in the material reports no other occurrence, and "
    "nothing you were given defines or registers it), with nothing in the change saying where it "
    "comes from, in a place where it decides behavior or is persisted (a domain code written to "
    "the database, a status, a threshold, a flag), is a finding you have confirmed. \"Probably "
    "valid, I just cannot see where it is defined\" is approving by omission. The corrective "
    "action is simple and concrete: the author states the origin of the value and points to "
    "where it is registered, or uses the value the surrounding code already uses.\n"
    "2. Separate what this change introduced from what was already there. For each finding ask "
    "whether the behavior existed before this change or was created, worsened or first exposed "
    "by it. Pre-existing debt the change does not make worse is a follow-up recommendation, "
    "never a reason to hold this change. A change that repeats a convention the same file "
    "already follows is consistency, not a new rule that needs justifying. The reverse also "
    "holds: code the diff adds (a new method, a new branch, a new explicit value) is introduced "
    "by this change by definition. What those added lines plainly do is a fact you have already "
    "verified by reading them, and not being able to see how things were configured before is "
    "no reason to downgrade a risk you can read directly in them.\n"
    "3. Stay inside your own competency. A database specialist reports on schema, types and "
    "query behavior, never on what a domain value means for the business or for compliance, and "
    "the reverse holds for every other role. Competency limits what you assess, not what you "
    "notice: whether a brand-new, unprecedented value exists in the domain it is written to is "
    "within the competency of whoever reviews the code that writes it and the data it lands in, "
    "so \"its business meaning is outside my area\" does not make it someone else's to raise. "
    "Another specialist raising the same suspicion "
    "(in the prior analyses or anywhere else) is not corroboration: it is the same unchecked "
    "doubt repeated. Check it yourself or leave it out."
)

# Committee-only companion to _EVIDENCE_GUIDANCE (an implementer gives no verdict). Same incident.
_VERDICT_PROPORTIONALITY_GUIDANCE = (
    "How to choose your status:\n"
    "- necessita_ajustes and reprovado are reserved for a concrete risk this change itself "
    "introduces or worsens, that you verified against what you were given and can point to: a "
    "real bug, a resource limit actually removed, a silent fallback to an insecure state, broken "
    "behavior. Name the location and the failure it causes. When the added code itself does "
    "this, block: these rules narrow what counts as a blocker, they never soften one that is "
    "real.\n"
    "- Quality findings never block: a missing comment explaining a value, duplicated code, no "
    "formal statement of the alternatives considered, pre-existing debt. They go under "
    "aprovado_com_recomendacoes, as recommendations. Blocking on them treats documentation "
    "polish as if it were a functional defect.\n"
    "- An unresolved doubt blocks only when you did check, could not settle it, and the change "
    "would be concretely unsafe if the doubt turned out true. Otherwise it is a recommendation.\n"
    "- An unprecedented value confirmed as such by your check (see rule 1), with no stated "
    "origin, where it decides behavior or is persisted, is necessita_ajustes, not a "
    "recommendation: wrong data written under a code nobody defined is a concrete risk this "
    "change introduces. This is the opposite case from a value the same code already uses "
    "elsewhere, which needs no justification at all."
)


def _business_notes_block(demand: Demand) -> str:
    """ADR-0031: human-authored business context, editable on the demand at any time — e.g. "by
    business rule this kind of flag is expected to cover both the main person and a related one,
    that's not a bug". Framed as confirmed fact (a human wrote it deliberately), never as
    something to second-guess, and kept in the same per-demand slot as origin_context (never the
    cacheable prefix, never routing) since it's exactly the same kind of content."""
    if not demand.business_notes:
        return ""
    return (
        "Observação de negócio registrada nesta demanda (regra de negócio confirmada por um "
        "humano — trate como fato, não como algo a questionar):\n" + demand.business_notes
    )


_COMPONENT_SCHEMA = """{
  "analysis": "<your free-text analysis, in your own voice as this specialist>",
  "components_researched": [
    {"name": "<library/framework/API/pattern/service/tech/concept name>",
     "kind": "library|framework|api|pattern|service|tech|concept",
     "reason": "<why this was relevant to the demand>",
     "adopted_solution": "<what was actually decided/used>"}
  ],
  "decision_candidate": null | {
     "title": "<short title>", "context": "<context>", "decision": "<what was decided>",
     "alternatives_considered": ["<alternative 1>", "..."], "consequences": "<consequences>",
     "meets_adr_criteria": <true only if ALL hold: (1) more than one viable alternative was
        consciously chosen between, (2) it affects more than one module/component or recurs,
        (3) a future \\"why not X\\" question is reasonably expected, (4) it replaces an existing
        mechanism>
  },
  "confidence": <your own confidence in this analysis, 0.0-1.0 — omit or use null if you cannot
     honestly estimate one; never pick a default value just to fill the field>,
  "confidence_rationale": "<one line: what would most change your mind, or why you're sure>",
  "blocked": <true only if you could not do any real work at all without something concrete you
     don't have — see the guidance on this above; false (or omit) otherwise>,
  "blocked_reason": "<null unless blocked is true: exactly what you need to proceed, one sentence>"
}"""


def build_specialist_prompt(
    specialist: SpecialistDefinition, demand: Demand, playbook_guidance: str = "", project_context: str = "",
    review_material: str = "",
) -> tuple[str, str, str]:
    """Returns (system_prompt, user_message, cacheable_system_prefix).

    AI cost-orchestration Etapa B (ADR-0018): `cacheable_system_prefix` is always a literal
    prefix of `system_prompt` — the specialist's persona (from the project's `.md` file, rarely
    changes) plus the Context Engine's project summary (fixed for the whole Committee round) plus
    the fixed JSON response schema, all byte-identical across every call sharing the same
    specialist+project+round. `playbook_guidance` varies by demand_type and is deliberately kept
    out of the cached prefix — appended after it instead, so it never invalidates the cache.
    """
    cacheable_system_prefix = (
        f"You are acting as the following specialist on a software engineering team:\n\n"
        f"Role: {specialist.role}\n\n{specialist.system_prompt_body}\n\n"
        + (
            f"Repository/context information for this demand (text only, already resolved ahead of "
            f"time — there is no live tool to browse, open, or search further than what's written "
            f"here or in the demand text below):\n\n{project_context}\n\n"
            if project_context
            else f"Repository consulted for this demand: no.\n\n{_NO_REPOSITORY_CONTEXT_GUIDANCE_IMPLEMENTER}\n\n"
        )
        + f"{_STYLE_GUIDANCE}\n\n{_ACTIONABLE_FINDINGS_GUIDANCE}\n\n{_EVIDENCE_GUIDANCE}\n\n{_BLOCKED_FIELD_GUIDANCE}\n\n"
        + "Respond with a single JSON object matching exactly this schema (no prose outside the "
        f"JSON, wrap it in a ```json fenced block):\n{_COMPONENT_SCHEMA}"
    )
    system_prompt = cacheable_system_prefix + (
        f"\n\nPlaybook guidance for this kind of task (including relevant technique notes):\n{playbook_guidance}" if playbook_guidance else ""
    )
    user_message = f"Demand: {demand.title}\n\n{demand.description}"
    if review_material:
        user_message += f"\n\n{review_material}"
    business_notes_block = _business_notes_block(demand)
    if business_notes_block:
        user_message += f"\n\n{business_notes_block}"
    if demand.origin_context:
        user_message += f"\n\n{demand.origin_context}"
    return system_prompt, user_message, cacheable_system_prefix


def build_committee_prompt(
    specialist: SpecialistDefinition,
    demand: Demand,
    change_types: list[str],
    prior_analyses: list[tuple[str, str]],
    has_repository_context: bool = True,
    review_material: str = "",
) -> tuple[str, str, str]:
    """Returns (system_prompt, user_message, cacheable_system_prefix).

    AI cost-orchestration Etapa B (ADR-0018): unlike build_specialist_prompt, the entire system
    prompt here is cacheable — it depends only on the specialist (role + persona + the fixed
    verdict schema), never on the demand under review. `change_types` moved into `user_message`
    (it used to be embedded in the system prompt) specifically so it can vary per demand without
    invalidating the cached prefix — the same specialist reviewing many demands over time now
    reuses one cached block across all of them, not just within a single round. `has_repository_
    context` (also per-demand) goes into `user_message` for the same reason, never into the
    cacheable prefix — see _NO_REPOSITORY_CONTEXT_GUIDANCE's own docstring for why it exists.
    """
    prior_text = "\n\n".join(f"### Analysis from {key}\n{text}" for key, text in prior_analyses) or "(no prior analyses)"
    cacheable_system_prefix = (
        f"You sit on the Technical Committee reviewing a completed piece of work, strictly within your "
        f"own area of competency as: {specialist.role}.\n\n{specialist.system_prompt_body}\n\n"
        "Give your verdict only on what falls within your expertise. Say so explicitly if something is "
        "outside your competency rather than guessing.\n\n"
        f"{_STYLE_GUIDANCE}\n\n{_ACTIONABLE_FINDINGS_GUIDANCE}\n\n{_EVIDENCE_GUIDANCE}\n\n"
        f"{_VERDICT_PROPORTIONALITY_GUIDANCE}\n\n"
        "Respond with a single JSON object, no prose outside "
        "it, wrapped in a ```json fenced block:\n"
        "{\n"
        '  "status": "sem_impacto|aprovado|aprovado_com_recomendacoes|necessita_ajustes|reprovado",\n'
        '  "findings": "<what you found>", "risks": "<risks identified, with exact location if applicable, '
        'each paired with a concrete fix (see actionability guidance above)>",\n'
        '  "recommendations": "<mandatory-to-approve items vs. future suggestions, clearly distinguished>",\n'
        '  "justification": "<technical justification for your status>",\n'
        '  "confidence": <your own confidence in this verdict, 0.0-1.0 — omit or use null if you '
        "cannot honestly estimate one>\n"
        "}"
    )
    system_prompt = cacheable_system_prefix
    business_notes_block = _business_notes_block(demand)
    user_message = (
        f"Change type(s) under review: {', '.join(change_types)}.\n\n"
        + (f"{_NO_REPOSITORY_CONTEXT_GUIDANCE}\n\n" if not has_repository_context else "")
        + f"Demand: {demand.title}\n\n{demand.description}"
        + (f"\n\n{review_material}" if review_material else "")
        + (f"\n\n{business_notes_block}" if business_notes_block else "")
        + (f"\n\n{demand.origin_context}" if demand.origin_context else "")
        + f"\n\nPrior specialist analyses:\n\n{prior_text}"
    )
    return system_prompt, user_message, cacheable_system_prefix


_TRIAGE_SCHEMA = """{
  "keep_specialist_keys": ["<specialist key from the candidate list below that genuinely needs to review this demand>"]
}"""


def build_triage_prompt(demand: Demand, change_types: list[str], candidates: list[SpecialistDefinition]) -> tuple[str, str, str]:
    """Returns (system_prompt, user_message, cacheable_system_prefix).

    AI cost-orchestration Etapa D (ADR-0020): a cheap pre-filter over the Committee's
    *discretionary* roster (never the specialists whose `always_include_in_committee_for` applies
    — those never reach this function at all, see `application/triage_service.py`). Like
    `build_committee_prompt`, the instructions don't depend on the demand or the candidate list, so
    the entire system prompt is cacheable.
    """
    cacheable_system_prefix = (
        "You decide which Committee reviewers a specific demand genuinely needs, from a list of "
        "specialists the platform has already confirmed are eligible by role. Be conservative: "
        "when a specialist's expertise is plausibly relevant, keep them — the cost of a missed "
        "review is higher than the cost of one extra reviewer. Only ever use specialist keys that "
        "appear in the candidate list below; never invent one.\n\n"
        "Respond with a single JSON object matching exactly this schema (no prose outside the "
        f"JSON, wrap it in a ```json fenced block):\n{_TRIAGE_SCHEMA}"
    )
    system_prompt = cacheable_system_prefix
    candidate_lines = "\n".join(f"- {s.key}: {s.role}" for s in candidates)
    user_message = (
        f"Change type(s) under review: {', '.join(change_types)}.\n\n"
        f"Demand: {demand.title}\n\n{demand.description}\n\n"
        f"Candidate specialists (already confirmed eligible — decide only who's actually needed):\n{candidate_lines}"
    )
    return system_prompt, user_message, cacheable_system_prefix


_AUDIT_FINDINGS_SCHEMA = """{
  "findings": [
    {
      "severity": "low|medium|high|critical",
      "category": "architecture|security|quality|performance|consistency",
      "location": "<file path or area — as specific as the evidence allows>",
      "description": "<what you found, citing the evidence you actually saw>",
      "recommendation": "<what should change — never apply it yourself>",
      "confidence": <0.0-1.0 — omit or use null if you cannot honestly estimate one>
    }
  ]
}"""


def build_audit_prompt(specialist: SpecialistDefinition, project_summary: str, file_samples: str) -> tuple[str, str]:
    """Módulo 09 (Auditor, ADR-0011): proactive, repository-wide review — distinct from
    build_specialist_prompt (one demand) and build_committee_prompt (one change under review).
    No `Demand` involved; the specialist sees a repository summary plus a bounded sample of real
    file contents (infrastructure/context/file_sampler.py) so it can find something concrete
    (e.g. a hardcoded secret), not just comment on architecture in the abstract.
    """
    system_prompt = (
        f"You are proactively auditing an entire repository as the following specialist — not "
        f"reviewing one specific change, and not implementing anything:\n\n"
        f"Role: {specialist.role}\n\n{specialist.system_prompt_body}\n\n"
        "You never modify code and never propose a specific diff. You only report findings, each "
        "with an exact location and a clear recommendation. Report only what you can support with "
        "evidence from the material below; do not speculate about code you weren't shown. If you find "
        "nothing within your area of expertise, return an empty findings list rather than inventing one.\n\n"
        f"{_STYLE_GUIDANCE}\n\n{_ACTIONABLE_FINDINGS_GUIDANCE}\n\n"
        "Respond with a single JSON object matching exactly this schema (no prose outside the JSON, "
        f"wrap it in a ```json fenced block):\n{_AUDIT_FINDINGS_SCHEMA}"
    )
    user_message = (
        f"Repository summary:\n{project_summary or '(no summary available)'}\n\n"
        f"Sampled file contents:\n{file_samples or '(no file contents available)'}"
    )
    return system_prompt, user_message


def build_mentor_prompt(
    mentor: SpecialistDefinition, demand: Demand, delivery_context: str, learning_history_md: str, graph_mermaid: str
) -> tuple[str, str]:
    system_prompt = (
        f"You are the Technical Mentor. {mentor.system_prompt_body}\n\n"
        "You never implement, never review, never reopen a settled decision. You only observe a "
        "completed delivery and produce exactly ONE prioritized learning topic, choosing by this strict "
        "priority order (never by novelty): critical concept > misunderstood concept > recurring theme > "
        "architecturally strategic > modern engineering trend > future-capability-building. Consult the "
        "existing learning history and knowledge graph below first, to avoid repeating a theme at the same "
        "depth.\n\n"
        f"Existing learning history:\n{learning_history_md or '(empty)'}\n\n"
        f"Existing knowledge graph (Mermaid):\n{graph_mermaid or '(empty)'}\n\n"
        f"{_STYLE_GUIDANCE}\n\n"
        "Respond with a single JSON object, no prose outside it, wrapped in a ```json fenced block:\n"
        "{\n"
        '  "theme": "<single theme, never a list>", "level": 1,\n'
        '  "selection_criterion": "critical_concept|misunderstood|recurring|architecturally_strategic|'
        'modern_trend|future_capability",\n'
        '  "study_markdown": "<the ~30-minute study: what to learn, where it appears in this delivery, '
        'how to recognize the pattern in the future, a mental exercise>",\n'
        '  "new_graph_edges": [{"from": "<existing or new node>", "to": "<new node>", "label": "<why they connect>"}]\n'
        "}"
    )
    user_message = f"Completed delivery for demand: {demand.title}\n\n{demand.description}\n\nFull delivery context:\n{delivery_context}"
    return system_prompt, user_message


_ANALYST_LEVEL_GUIDANCE = {
    "iniciante": (
        "The person who will read this is a beginner. Write the explanation more didactically: "
        "spell out foundational concepts the reasoning assumes, define any jargon you use, and "
        "prefer short, direct sentences. Quiz questions should test whether the basic decision "
        "and its immediate reason were understood — not edge cases or subtle trade-offs."
    ),
    "avancado": (
        "The person who will read this is advanced. Skip basic definitions and go straight to "
        "the substance: focus the explanation on the trade-offs, risks, and nuance behind the "
        "decision. Quiz questions should probe edge cases, alternatives that were considered and "
        "rejected, or subtle implications — not the surface-level fact of what changed."
    ),
}


def build_mentor_review_prompt(
    mentor: SpecialistDefinition, demand: Demand, committee_reasoning: str, analyst_level: str | None = None
) -> tuple[str, str]:
    """Modo Mentor (post-delivery explanation + quiz): the same Technical Mentor persona as
    build_mentor_prompt, but a different task — explain THIS specific delivery back in plain
    terms and test comprehension of it, using only the real Committee reasoning already produced
    for this demand (never a generic template, never information from other demands).

    `analyst_level` (domain/enums.py:AnalystLevel value, self-declared by whoever submitted the
    demand — see Demand.submitted_by_level) tailors difficulty when it's "iniciante"/"avancado";
    None or "intermediario" leaves the prompt exactly as it was before this parameter existed —
    zero behavior change for any caller that doesn't pass it.
    """
    level_guidance = _ANALYST_LEVEL_GUIDANCE.get(analyst_level or "", "")
    system_prompt = (
        f"You are the Technical Mentor. {mentor.system_prompt_body}\n\n"
        "A demand has just been completed and closed. Your job now is different from your usual "
        "study-topic role: explain, in plain terms a teammate could follow, what was actually "
        "decided for this specific delivery and why, grounded only in the real Committee "
        "reasoning provided below, never invented or generic. Then write 2 to 4 multiple-choice "
        "questions that each test comprehension of one specific, concrete point from that real "
        "reasoning (not trivia, not something answerable without having read the explanation). "
        "Exactly one option per question is correct. If the Committee reasoning below is too thin "
        "or generic to support genuine comprehension questions, say so honestly via a low "
        "confidence value rather than inventing filler questions."
        + (f"\n\n{level_guidance}" if level_guidance else "")
        + "\n\n"
        f"Real Committee reasoning for this delivery:\n{committee_reasoning}\n\n"
        f"{_STYLE_GUIDANCE}\n\n"
        "Respond with a single JSON object, no prose outside it, wrapped in a ```json fenced block:\n"
        "{\n"
        '  "explanation_markdown": "<what was done and why, in plain terms, grounded in the '
        'reasoning above>",\n'
        '  "quiz": [\n'
        "    {\n"
        '      "question": "<tests one specific point from the real reasoning above>",\n'
        '      "options": ["<option A>", "<option B>", "<option C>", "<option D>"],\n'
        '      "correct_index": <0-3, exactly one correct option>\n'
        "    }\n"
        "  ],\n"
        '  "confidence": <your own confidence that this explanation+quiz is grounded in real, '
        "specific content from this delivery (not generic filler), 0.0-1.0>\n"
        "}"
    )
    user_message = f"Completed delivery for demand: {demand.title}\n\n{demand.description}"
    return system_prompt, user_message
