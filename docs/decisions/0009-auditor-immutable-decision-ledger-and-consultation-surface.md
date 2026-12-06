---
titulo: "Auditor (Módulo 09): immutable decision ledger, external-auditor consultation surface, and Graphiti-vs-append-only storage"
status: Implemented
date: 2026-08-09
---

# ADR-0009 — Auditor: Immutable Decision Ledger, Consultation Surface, and Storage Integrity

**Scope:** PsyCortex (Módulo 09 — Auditor; touches `domain/`, `application/`, `infrastructure/db/`, `infrastructure/graph/`, `interface/`)
**Status:** Implemented (2026-08-09, same day as proposed) — one design deviation from Decision 3, see "Implementation Status"
**Date:** 2026-08-09

## Implementation Status

Implemented same-day, all 3 decisions, 37/39 tests pass (2 skip, same Neo4j-gated pair as always).
Migration `dfea6d1678dc`.

- **Decision 1 (data model) — implemented as designed.** `SpecialistExecution` gained
  `confidence`/`confidence_rationale`/`playbook_snapshot_hash`; `IndividualVerdict` gained
  `confidence`. New `PlaybookSnapshot` entity + `PlaybookSnapshotRepository` port, content-addressed
  via SHA-256 over `config_loader.load_playbook_guidance`'s per-specialist text (now also returns
  `playbook_ids` alongside the guidance text, for the snapshot's own readability field).
  **One simplification found while implementing**: confidence is captured by adding
  `confidence`/`confidence_rationale` fields directly into the *existing* JSON schemas
  (`prompt_builder._COMPONENT_SCHEMA` and the committee verdict schema) rather than a separate
  trailing "audit_meta" block + dedicated parser — both stages already return one structured JSON
  object today (checking `prompt_builder.py` more closely than the original proposal pass did), so
  a second parsing mechanism would have been redundant. `specialist_runner.execute_and_persist`
  extracts it leniently via the existing `extract_json`; malformed or out-of-range values degrade
  to `None`, never raise, never coerce to a default — verified by
  `tests/integration/test_specialist_runner.py`'s 3 new confidence tests.
- **Decision 2 (consultation surface) — implemented as designed.** `DecisionLedgerQueryPort` +
  `DecisionRecordView` in `domain/ports.py`; `SqlDecisionLedgerQueryRepository` reads both
  `SpecialistExecution` (role=implementer) and `CommitteeDecision.individual_verdicts` into one
  denormalized, plain-language projection. New page `/projects/{slug}/decisions`
  (`routes_dashboard.py` + `decisions.html.j2`), linked from the demand list page. Confirmed via
  the existing XSS regression-test convention (ADR-0004) that this template needs and gets the
  same `autoescape=True` coverage as the rest of the dashboard.
- **Decision 3 (storage integrity) — conclusion unchanged, `search_decisions` implementation
  deviates from what was proposed.** The proposal assumed Graphiti's existing episodes could be
  resolved back to the SpecialistExecution/CommitteeDecision row that produced them. Tracing the 3
  real `add_episode` call sites while implementing (`knowledge_graph_service.py` ×2,
  `mentor_service.py`) showed this premise was wrong: none of them ingest a specialist execution or
  committee verdict as an episode today — they ingest `TechnicalDecision`/`ResearchedComponent`
  content, structural import facts, and mentor learning themes. There is no fact-to-ledger-row
  linkage today for semantic search to resolve against, and `GraphFact` itself carries no episode
  provenance to build one from without unverified changes to `graphiti_adapter.py`'s handling of
  `graphiti_core`'s search results. Building that resolution speculatively — without a confirmed
  need beyond "the ADR proposed it" — would repeat exactly the mistake ADR-0008 already caught
  once (an interface built for a hypothetical, unconfirmed second capability). **What shipped
  instead**: `search_decisions` is a plain case-insensitive SQL substring search over the same
  `SpecialistExecution`/`CommitteeDecision` data `get_decision_trail` already reads — same
  guarantees, same immutable source, simpler, and it fully satisfies the actual requirement (an
  external auditor can search decision history) without inventing unverified linkage.
  `GraphMemoryPort.search_facts`/`get_recent_facts` remain uncalled by this feature; ADR-0008's
  original justification for keeping them (Módulo 09 names Knowledge Graph consultation as part of
  its own design) still stands as a separate, not-yet-built capability — a future proactive
  `AuditRun`/`AuditFinding` scan (`docs/ROADMAP.md`'s Módulo 09 section) is the more likely real
  consumer, not this decision-ledger search.

The rest of this document is the original proposal, kept verbatim as the design record — read the
Implementation Status above first for what actually shipped and where it differs.

## Context

The user is steering PsyCortex toward a regulated-industry compliance/audit niche (PLD/AML-style),
validated first via a PoC against a partner company's legacy system. That reframes what Módulo 09
needs to be: not just `docs/ROADMAP.md`'s originally-sketched proactive code scanner
(`AuditRun`/`AuditFinding` over a repository), but a **regulatory-grade, immutable, externally
consultable record of every decision a specialist or the Committee makes** — reactive and
proactive alike. Three concrete questions, answered in sequence below because each depends on the
one before it: (1) what data model captures a decision immutably, with reason, playbook version,
and confidence; (2) how a non-dev external auditor consults that record without touching PsyCortex
internals; (3) whether Graphiti/Neo4j (today's only memory/graph layer, ADR-0005) is fit for that
immutable record or whether it needs a separate append-only store.

**What the current code already gets right, confirmed by reading it (not assumed from memory):**
`SpecialistExecution` and `CommitteeDecision` are already immutable by construction —
`PipelineRepository` (`domain/ports.py`) only exposes `create_execution`/`create_committee_decision`,
no `update_*` counterpart. `prompt_sent`/`raw_output` are stored verbatim. This is a real foundation
to build on, not a gap.

**What's actually missing**, confirmed by reading the relevant files:
- **No confidence concept anywhere.** Neither `SpecialistExecution` nor `IndividualVerdict`
  (`domain/entities.py`) has a confidence field, and no prompt (`infrastructure/llm/prompt_builder.py`)
  asks a specialist to self-report one.
- **No playbook versioning.** `config_loader.py:load_playbook_guidance` reads
  `projects/<slug>/playbooks/*.yaml` fresh on every pipeline run and returns a plain concatenated
  string per specialist key — no id, hash, or version reaches `SpecialistExecution`. Worse:
  playbook *files* themselves have no version history at all — editing a `.yaml` file changes what
  every future run sees, with nothing recording what the *previous* content was.
- **The same is true of `SpecialistDefinition.version`**: it exists as a column, but
  `upsert_specialist` (`infrastructure/db/repositories.py:246`) overwrites the row in place on
  every reseed — there's a version *number*, but no retrievable version *history*. A `version: 3`
  claim today has no way to reproduce what version 2's `system_prompt_body` actually said.
- **Consultation is demand-centric and dev-facing.** The only two read surfaces today are
  `GET /api/demands/{id}/trace` (raw JSON: prompts, LLM output, verdicts) and the dashboard
  (`demand_list.html.j2`/`demand_detail.html.j2`), both requiring the viewer to already know which
  demand to open and to read implementation-level detail. Nothing is project-centric ("show me
  every decision about system X") or written for a non-technical reader.
- **`GraphMemoryPort.search_facts`/`get_recent_facts` have zero callers** (confirmed again here,
  same finding as ADR-0008) — declared, tested, unused. This ADR gives them their first real
  consumer.

## Decision 1 — Immutable decision-record data model

**Principle: extend, don't duplicate.** `SpecialistExecution` and `CommitteeDecision` are already
the immutable ledger rows for "a specialist did something, with this reasoning" — the gap is two
missing fields and one missing snapshot mechanism, not a parallel entity that would fork the
project's own single-source-of-truth discipline (the same duplication `execute_and_persist` was
introduced to prevent — see the 2026-07-29 continuous-improvement pass in `psycortex-product-scope`
memory).

### New fields on existing entities

```python
# domain/entities.py — SpecialistExecution gains two fields, IndividualVerdict gains one
@dataclass
class SpecialistExecution:
    ...  # unchanged existing fields
    playbook_snapshot_hash: str | None = None   # None when no playbook guidance applied
    confidence: float | None = None              # 0.0-1.0, self-reported, None if not returned
    confidence_rationale: str | None = None

@dataclass
class IndividualVerdict:
    ...  # unchanged existing fields (justification already captures "motivo" for committee verdicts)
    confidence: float | None = None
```

`reason`/`motivo` is **not** a new field — `IndividualVerdict.justification` and the free-text
`SpecialistExecution.raw_output` already carry it for committee and implementer decisions
respectively. Adding a redundant `reason` column would create exactly the kind of "two places that
can disagree" bug ADR-0004 found in the mentor traceability gap.

### Confidence: how it's actually captured

Confidence must be self-reported at decision time, not inferred later — "grau de confiança"
describes the specialist's own decision, not an external judgment. Both `build_specialist_prompt`
and `build_committee_prompt` (`infrastructure/llm/prompt_builder.py`) get a small addition: a
required trailing block asking for `confidence` (0.0-1.0) and one-line `confidence_rationale`. A
new `infrastructure/llm/audit_meta_extract.py:extract_audit_meta()`, structurally identical to the
existing `json_extract.py:extract_json()`/`JsonExtractionError` pattern already used for committee
verdicts, parses it leniently — **never fails the execution** if missing or malformed, degrading to
`confidence=None`, matching the project's existing "never raise for enrichment data" convention
(`ContextEngine.build_context`'s own contract, and the committee's own "malformed JSON never
silently reads as approval" rule in `committee_service._verdict_from_execution`). A `None`
confidence must render as "not reported" in any consultation surface — never coerced to 0 or a
default, since that would misrepresent an absence as a low-confidence decision.

### Playbook versioning: content-addressed snapshot, not a version counter

A manually-bumped integer (like `SpecialistDefinition.version` today) doesn't solve this — nothing
enforces that a human remembers to bump it, and it still can't answer "what did the playbook
actually say." Instead:

```python
# domain/entities.py — new entity
@dataclass
class PlaybookSnapshot:
    id: int | None
    project_id: int
    content_hash: str        # sha256 of the exact guidance text a specialist received
    specialist_key: str
    playbook_ids: list[str]  # which playbooks/skills contributed, for human readability
    guidance_text: str       # the exact text, verbatim — this is the audit-grade record
    first_seen_at: datetime | None = None
```

```python
# domain/ports.py — new port, same shape as every other repository Protocol
class PlaybookSnapshotRepository(Protocol):
    def get_or_create(self, snapshot: PlaybookSnapshot) -> PlaybookSnapshot: ...
    def get_by_hash(self, project_id: int, content_hash: str) -> PlaybookSnapshot | None: ...
```

`get_or_create` keyed on `content_hash` is deliberately the *one* deterministic get-or-create left
in the system (everywhere else moved to Graphiti's episode model, ADR-0005) — content-addressing is
exactly the case where deterministic equality is correct and desirable: identical playbook text
must always resolve to the same immutable snapshot row, never a semantic near-match. `config_loader
.load_playbook_guidance`'s existing per-specialist-key string becomes the hash input; `specialist_
runner.execute_and_persist` calls `get_or_create` once per execution and stores the resulting
`content_hash` on `SpecialistExecution.playbook_snapshot_hash`. This is the same pattern
`GraphitiMemoryAdapter` already uses for episode dedup, just SHA-256-deterministic instead of
LLM-semantic, because unlike a knowledge fact, "which exact instructions did the specialist follow"
has one correct, non-fuzzy answer.

**Cost check**: this is an additive migration (2 new columns + 1 new table), zero behavior change
to routing, committee consolidation, or the pipeline stage sequence. No existing test should need
more than a fixture update, mirroring how ADR-0006 Fase 1 stayed additive-before-migrate.

## Decision 2 — Consultation flow for a non-dev external auditor

The existing surfaces (`/api/demands/{id}/trace`, the demand-centric dashboard) are correct for
*developers debugging a specific run* and should not be repurposed — an external auditor needs a
**project-centric, plain-language, filterable** view, not a JSON trace of one pipeline execution.

### New read port

```python
# domain/ports.py
@dataclass
class DecisionRecordView:
    """A denormalized, human-readable projection — never the raw prompt/JSON. Joins
    SpecialistExecution/IndividualVerdict with PlaybookSnapshot and Demand context."""
    demand_title: str
    decided_at: datetime
    specialist_role: str          # "role", not "key" — plain language, not internal id
    decision_type: str            # "specialist_analysis" | "committee_verdict"
    summary: str                  # justification / raw_output, truncated to a readable excerpt
    confidence: float | None
    playbook_snapshot_hash: str | None
    outcome: str | None           # CommitteeVerdict as plain text, when applicable

class DecisionLedgerQueryPort(Protocol):
    def get_decision_trail(
        self, project_id: int, since: datetime | None = None, specialist_role: str | None = None
    ) -> list[DecisionRecordView]: ...

    def search_decisions(self, project_id: int, query: str) -> list[DecisionRecordView]: ...
```

`SqlDecisionLedgerQueryRepository` implements `get_decision_trail` as a straightforward SQL join —
no new storage, purely a read projection over the tables from Decision 1. `search_decisions` is
where Graphiti earns a real role (see Decision 3): it calls `GraphMemoryPort.search_facts` for
semantic matching, then resolves each returned fact back to its authoritative SQL row via the
episode's `source_description` (already stores enough to identify demand/execution — verify the
exact linking field when implementing; if it doesn't carry enough today, `add_episode`'s
`source_description` argument at each of the 3 existing call sites needs to start including the
originating `SpecialistExecution.id`/`CommitteeDecision.id`). This finally gives
`search_facts`/`get_recent_facts` their first real caller.

### New interface

A dedicated page, `/projects/{slug}/decisions` (server-rendered Jinja2, same philosophy as the
rest of the dashboard — no SPA): a chronological, filterable ("by specialist role", "by outcome",
"by date range") list of `DecisionRecordView`s in prose, plus a search box backed by
`search_decisions`. No raw prompt text, no internal ids, no JSON — every field is already
plain-language by construction (`DecisionRecordView` was designed to be the *only* thing this page
ever renders). This satisfies the "sem precisar entender a arquitetura interna" requirement
structurally, not by writing careful copy on top of a technical view.

### Explicitly out of scope here (flagged, not solved)

The user's own Priority 2 (multi-tenant isolation) is a **prerequisite**, not a detail of this
page: today nothing in `interface/` has authentication (ADR-0004 flagged this and deferred it), so
an external auditor visiting `/projects/{slug}/decisions` today would be one route away from every
other project's data too. This ADR does not propose an auth/scoping mechanism — that's the next
question in the user's own sequence, and solving it here would pre-empt that design before the
isolation audit happens.

## Decision 3 — Is Graphiti adequate for the immutable audit trail?

**No — Graphiti must not be the audit trail's source of truth. It's the search index on top of
one.** Three concrete reasons, grounded in `domain/ports.py:GraphMemoryPort` and
`infrastructure/graph/graphiti_adapter.py` as they exist today:

1. **`GraphFact.valid_at`/`invalid_at` is a mutable temporal model by design.** A fact written
   today can be marked `invalid_at` by a *later* episode that Graphiti's own entity resolution
   decides supersedes it (ADR-0005: "Graphiti's own LLM resolves/dedups entities"). That's the
   correct behavior for a working-memory graph — yesterday's understanding should be correctable —
   but it is precisely the wrong behavior for a regulatory record, where the requirement is
   normally "what was recorded at the time, immutably," not "the current best understanding
   after later revision."
2. **No tamper-evidence.** Nothing in the Neo4j/Graphiti stack prevents a later write (automated
   or manual, via Neo4j Browser) from altering a node/edge in place — Graphiti's own dedup/merge
   logic depends on being *able* to do exactly that. A compliance audit trail needs the opposite
   guarantee.
3. **LLM-driven entity resolution is non-deterministic across runs in a way SQL rows aren't.** The
   same input episode ingested twice is not guaranteed to produce byte-identical graph structure
   (this is explicitly why `tests/unit/test_code_graph_repository.py`'s exact-idempotency
   assertions were deleted rather than ported when Graphiti replaced the SQL code graph, per
   `psycortex-product-scope` memory). Useful for semantic recall; disqualifying for "prove this
   record hasn't changed."

**Conclusion**: the SQL tables from Decision 1 (`SpecialistExecution`, `CommitteeDecision`,
`PlaybookSnapshot`) are the audit trail's authoritative store — they're already immutable by
construction (create-only ports) in a way that requires no new mechanism, just the two new fields.
Graphiti keeps its existing job (semantic memory, now with its first real read consumer via
`search_decisions`) and gains nothing new to guarantee — it was never being asked to guarantee
immutability, so this isn't a regression, just an explicit boundary that wasn't written down until
now.

**Deliberately not proposed here, flagged as a possible Fase 2**: a tamper-evident hash chain
(each new ledger row commits to a hash of its own content plus the previous row's hash) goes
beyond DB-level immutability into cryptographic non-repudiation — genuinely relevant if the actual
regulatory target (e.g. COAF/PLD-AML requirements) demands it, but there's no confirmed requirement
for it yet, and adding it speculatively repeats the exact mistake ADR-0008 already caught once in
this project (interfaces built for a hypothetical future consumer instead of a confirmed one).
Revisit when/if a specific regulatory framework's requirements are known, not before.

## Consequences

- Additive-only: 2 new columns (`SpecialistExecution`), 1 new column (`IndividualVerdict`, which
  lives inside `CommitteeDecision`'s JSON, not a separate table — check the ORM mapping when
  implementing), 1 new table (`PlaybookSnapshot`), 1 new read-only port + repository
  (`DecisionLedgerQueryPort`), 1 new dashboard page. No existing behavior changes; no existing
  Protocol changes shape.
- `search_facts`/`get_recent_facts` (ADR-0005/ADR-0008) get their first real caller.
- Confidence and playbook-snapshot data will be `None`/absent for every historical row created
  before this ships — the consultation surface must render that as "not recorded" rather than
  padding old data, since backfilling a confidence score after the fact would misrepresent
  something that was never actually self-reported.
- Directly unblocks Módulo 09's originally-sketched `AuditRun`/`AuditFinding` (docs/ROADMAP.md):
  a proactive audit finding is just another row that can reuse `DecisionRecordView`'s shape and
  land on the same consultation page, rather than a second, parallel read surface.

## Explicitly rejected alternatives

- **A new parallel `AuditRecord`/`DecisionRecord` entity duplicating `SpecialistExecution`/
  `CommitteeDecision`.** Rejected: the project already paid down exactly this kind of duplication
  once (`execute_and_persist` consolidation, 2026-07-29) — reintroducing it for the Auditor would
  create two ledgers that can drift, the opposite of what an audit trail needs.
- **Manually-incremented playbook version integers** (mirroring `SpecialistDefinition.version`).
  Rejected: already proven insufficient by the fact that `SpecialistDefinition.version` exists
  today and still can't answer "what did version 2 say" — a counter without content-addressing or
  history is a version *label*, not a version *record*.
- **Making Graphiti the audit trail's primary store.** Rejected per Decision 3 — its own
  design (temporal fact invalidation, LLM-driven entity resolution) is optimized for exactly the
  property (revisable understanding) that an immutable regulatory record must not have.
- **Solving auth/multi-tenant scoping inside this ADR.** Rejected as premature — it's the user's
  own next priority, with its own isolation-audit step that should happen before, not folded into,
  the consultation page's design.
