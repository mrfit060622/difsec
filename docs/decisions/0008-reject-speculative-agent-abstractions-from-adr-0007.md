---
titulo: "Critical self-review of ADR-0007: rejecting AgentExecutorPort, ToolPort, and the per-agent provider registry as premature"
status: Accepted
date: 2026-08-04
---

# ADR-0008 — Critical Self-Review of ADR-0007: Rejecting Speculative Agent Abstractions

**Scope:** PsyCortex (engineering — cross-cutting, `domain`/`application`/`infrastructure`)
**Status:** Accepted (this ADR itself reverses ADR-0007's proposal before any of it was implemented)
**Date:** 2026-08-04

## Context

ADR-0007 was written the same day as this one, proposing four additions in service of "support
multiple agents" and "grow for years": `AgentExecutorPort` (+ `CompletionAgentExecutor`),
`ToolPort`/`ToolRegistryPort` (declared, unimplemented), `AIProviderRegistry` with a per-specialist
`provider_override`, and an additive `agent_key` parameter on `GraphMemoryPort`. None of it had
been implemented yet — only ADR-0006's Fase 1 (the `config_loader` inversion fix) had actually
landed in code.

The user then asked for a critical self-review of everything produced this session, explicitly
naming the failure modes to hunt for: unnecessary abstractions, useless interfaces, excessive
complexity, overengineering, duplication, SOLID violations, Clean Architecture violations — and to
act on anything found, not just report it.

Applying that scrutiny to ADR-0007 itself (not just to already-shipped code) surfaced four
problems, each a violation of a standard this session had already applied to *other* decisions
without noticing the inconsistency:

**1. `AgentExecutorPort` has exactly one committed implementation and no concrete second one.**
`CompletionAgentExecutor` would have been a near-verbatim relocation of what
`specialist_runner.py` already does. The stated justification — "prepares for a future
`ToolUsingAgentExecutor`" — has no committed spec. Worse: the decoupling ADR-0007 claimed to add
already exists. `application/` code today depends only on `domain.ports.AIProvider` (via
`specialist_runner.execute_and_persist`), not on the `anthropic` SDK directly — that seam is
already in place and already enforced (`AnthropicProvider` is the only file allowed to import
`anthropic`). `AgentExecutorPort` would have added a layer of indirection around an already-correct
dependency direction, not fixed a new one. An interface with one implementation and no evidenced
second one is a textbook premature abstraction — the same standard ADR-0002 and ADR-0003 already
applied when rejecting AST parsing and incremental caching "without evidence of need."

**2. `ToolPort`/`ToolRegistryPort` had zero implementations and zero callers, justified only by
"Módulo 09/15 might need this."** No concrete tool specification exists anywhere in the project.
Designing an interface before its first real consumer is a known trap, not just a style
preference: the right shape for "a callable an agent can invoke" depends on details (sync vs.
async, streaming output, error contract, argument validation) that are only knowable once a real
tool is built — declaring the contract now risks getting it wrong and having to redesign it when
the real need lands anyway, at which point the early declaration only added cost, never
compounding benefit the way `ContextEngine` (ADR-0002) did (that Protocol was declared *and
implemented*, `FilesystemContextEngine`, in the same module — the one-module head start argument
does not transfer to a Protocol with no body at all).

**3. `AIProviderRegistry` with per-specialist `provider_override` overrides a decision the project
had already made, without new evidence.** `docs/ROADMAP.md`'s own Módulo 12 design note — written
before this session, unrelated to the audit — already considered exactly this question
("plataforma inteira" vs. "por-especialista") and recommended starting platform-wide specifically
citing YAGNI, evolving to per-specialist "só se houver caso de uso real." ADR-0007 silently
overrode that recommendation with a more elaborate design, with no new evidence a per-specialist
need exists — the same move this session criticized when auditing the codebase for undocumented
architectural drift.

**4. `GraphMemoryPort.agent_key` has no consumer and no concrete scenario.** Nothing in the current
system distinguishes agent-scoped from project-scoped memory — the Mentor and the code-knowledge
extraction deliberately write into the *same* project-level Graphiti graph, by design (ADR-0005).
Isolating memory per agent is a hypothetical, not a requirement anyone has stated.

## Decision

**Reject `AgentExecutorPort`, `CompletionAgentExecutor`, `ToolPort`, `ToolRegistryPort`,
`AIProviderRegistry`, `provider_override`, `execution_strategy`, and `GraphMemoryPort.agent_key`
as proposed in ADR-0007.** None of it was implemented, so this is a documentation-only reversal —
no code is touched by this ADR.

**"Support multiple agents" is already satisfied by the existing architecture and needs no new
abstraction today.** Twelve specialists are already independent, data-driven agent definitions
(`projects/default/specialists/*.md`); the Technical Committee is already a working multi-agent
collaboration pattern (several specialists critiquing one implementer's output, self-review
exclusion enforced); Graphiti already gives every agent's output a shared, queryable memory. The
literal requirement is met. What ADR-0007 actually proposed was infrastructure for *hypothetical
future* agent behaviors (tool use, per-agent provider choice, per-agent memory isolation) — a
different, unrequested, unevidenced ambition.

**When Módulo 12 (Multi Providers) is actually picked up, follow the ROADMAP's original, simpler
design**, not ADR-0007's: add `infrastructure/llm/openai_provider.py:OpenAIProvider(AIProvider)`
(same shape as `AnthropicProvider`, no new `Protocol`), a `settings.ai_provider: str = "anthropic"`
field in `config.py`, and a branch in `container.get_ai_provider()`. No `AIProviderRegistry`, no
per-specialist override, unless a real use case for either shows up first.

**`GraphMemoryPort.search_facts` — already implemented (part of the Graphiti work, ADR-0005) and
currently uncalled by anything — is explicitly *not* reverted.** It is one method on a port that is
already fully wired, already tested, already has two working sibling methods in production use.
Its first consumer (Módulo 09 — Auditor) is not a hypothetical: the ROADMAP's own Módulo 09 design
note, written before this session even started, explicitly names "Knowledge Graph" consultation as
part of that module's mechanism. This is the same one-module head start that legitimately worked
for `ContextEngine` (declared *and implemented* one module ahead of its first consumer) — the
distinction from `ToolPort` above is exact: `search_facts` already has a body, already has a real
adjacent implementation to validate its shape against, and its named consumer is an accepted
roadmap module, not a "maybe."

**ADR-0006 is entirely unaffected.** `RepositoryProvider`/Unit-of-Work and the `config_loader`
inversion fix address a *present*, *already-existing* problem (duplicated repository construction
at 4 call sites; a real backwards import) found by the 2026-08-04 audit — not a hypothetical future
one. Fase 1 (already implemented) stands; Fases 2-8 remain the plan.

## Alternatives Considered

- **Keep ADR-0007's abstractions but mark them "not started, low priority"** instead of rejecting
  them outright. Rejected — leaving unimplemented, unreviewed `Protocol`s sitting in an accepted
  ADR as "eventually" invites exactly the failure mode being corrected here: a future session (or
  a future version of this one) implementing them later without re-running this scrutiny, because
  the ADR already said "Accepted." Rejecting cleanly, with the reasoning preserved in this ADR,
  means the *next* time multi-provider or tool-use is genuinely needed, whoever picks it up designs
  it against the real requirement that exists then, not this session's guess.
- **Also revert `GraphMemoryPort.search_facts`**, for consistency with rejecting the rest. Rejected
  — see Decision above; the risk/cost profile is materially different (already implemented, already
  tested, concretely named upcoming consumer already on the roadmap) from a bare, bodiless
  `Protocol` declaration.
- **Delete ADR-0007 outright instead of keeping it with an updated status.** Rejected — ADR-0003's
  precedent (superseded by ADR-0005, not deleted) is the project's own convention: keep the record
  of what was considered and why it changed, don't erase it.

## Consequences

- `docs/decisions/0007-agent-execution-abstraction-and-multi-provider-ai.md`'s frontmatter status
  changes from `Proposed` to `Rejected` (superseded by this ADR); its content is left otherwise
  unmodified as the historical record of what was considered and why it was initially proposed.
- The migration plan's Grupo B and Grupo C (Fases 9-16) are cancelled. `docs/ROADMAP.md`'s
  "Arquitetura definitiva — migração em andamento" section is updated to reflect only Fases 1-8
  (ADR-0006) as the active plan.
- Módulo 12 keeps its original ROADMAP design note (platform-wide `AI_PROVIDER`, simplest form) as
  the live recommendation — ADR-0007 never actually superseded it in the ROADMAP text itself, so no
  further correction is needed there beyond this ADR existing.
- No code changes result from this ADR — it exists entirely to stop speculative code from being
  written, which is its full value.

## Related Documents

- `docs/decisions/0007-agent-execution-abstraction-and-multi-provider-ai.md` — rejected by this ADR;
  kept as historical record, status updated.
- `docs/decisions/0006-unit-of-work-and-composition-root-completion.md` — unaffected, still the
  active plan (Fase 1 done).
- `docs/decisions/0002-context-engine-filesystem-scanner.md` — the precedent this ADR distinguishes
  `search_facts` from `ToolPort` against (Protocol declared *with* a body one module ahead of need,
  vs. a bodiless Protocol with no committed consumer).
- `docs/ROADMAP.md` — Módulo 12 design note, reaffirmed as originally written, not ADR-0007's
  replacement for it.
