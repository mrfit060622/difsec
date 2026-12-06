---
titulo: "Agent execution abstraction and multi-provider AI layer"
status: "Rejected — see ADR-0008"
date: 2026-08-04
---

# ADR-0007 — Agent Execution Abstraction and Multi-Provider AI Layer

**Scope:** PsyCortex (engineering — cross-cutting, `application`/`domain`/`infrastructure`)
**Status:** **Rejected the same day, after critical self-review — see
`docs/decisions/0008-reject-speculative-agent-abstractions-from-adr-0007.md`.** Nothing proposed
here was ever implemented. Kept verbatim below as the historical record of what was considered and
why; do not implement any of it without re-deriving justification, per ADR-0008.
**Date:** 2026-08-04

## Context

The user asked for a definitive target architecture under four constraints: Graphiti stays the
only memory/graph layer (already true per ADR-0005, not reopened here); the system must grow for
many years; it must support multiple agents; and every external dependency stays behind an
interface. ADR-0006 (same session) closes the persistence half of the fourth constraint. This ADR
addresses the other three, all of which converge on how "running a specialist" is modeled.

Today, "executing a specialist" is a fixed, single-shaped operation:
`application/specialist_runner.py:run_specialist` builds one prompt, calls
`AIProvider.complete()` exactly once, and persists the result. There is no tool use, no multi-step
reasoning, no loop — every one of the 12 seeded specialists (and the Mentor) runs through this
same one-shot mechanism, hardcoded into `application/`. The Módulo 12 roadmap entry (multi
providers) is also still unimplemented: `container.py`'s `get_ai_provider()` is a single fixed
`AnthropicProvider` singleton, with no seam for a specialist to opt into a different provider
per the `model_override` pattern that already exists for model selection.

"Support multiple agents" already partially exists as a *pattern* — the Technical Committee
(`committee_service.py`) is a form of multi-agent collaboration, several specialists critiquing one
implementer's output. What's missing for the system to keep growing along this axis for years is
the ability to vary *how* an individual agent executes (completion-only today; tool-using or
multi-turn tomorrow) without that decision being baked into `pipeline_orchestrator.py`'s control
flow, and the ability to route different agents to different LLM providers.

## Decision

**Introduce `AgentExecutorPort`, a `Protocol` in `domain/ports.py`, as the seam between
"what to execute" (owned by `application/`) and "how a turn actually runs" (owned by
`infrastructure/`):**

```python
@dataclass
class AgentExecutionRequest:
    agent: SpecialistDefinition
    demand: Demand
    role: SpecialistRole
    playbook_guidance: str
    project_context: str

@dataclass
class AgentExecutionResult:
    raw_output: str
    model_used: str
    usage: dict[str, int]
    tool_calls: list[dict] = field(default_factory=list)

class AgentExecutorPort(Protocol):
    def execute(self, request: AgentExecutionRequest) -> AgentExecutionResult: ...
```

`infrastructure/agents/completion_executor.py:CompletionAgentExecutor` is the only implementation
at launch — it is exactly today's `run_specialist`/`execute_and_persist` behavior, relocated
behind the `Protocol`, with zero observable change. A future
`infrastructure/agents/tool_using_executor.py:ToolUsingAgentExecutor` can satisfy the same
`Protocol` later without `pipeline_orchestrator.py` changing at all.

**`SpecialistDefinition` gains two new fields, both defaulted to preserve current behavior
exactly:**

```python
execution_strategy: str = "completion"   # "completion" | "tool_loop" (future)
provider_override: str | None = None      # same pattern as the existing model_override
```

**`SpecialistDefinition` is explicitly NOT renamed to `Agent`.** Considered and rejected: it would
touch all 12 seeded specialist `.md` files, `config_loader.py`, `specialist_selector.py`,
`committee_service.py`, and the DB schema, for a purely cosmetic gain — `SpecialistDefinition`
already *is* an agent definition in this domain (role, prompt, routing triggers). The actual gap
was pluggable execution strategy, not the entity's name.

**Introduce `AIProviderRegistry`, a `Protocol`, to formalize Módulo 12:**

```python
class AIProviderRegistry(Protocol):
    def get(self, provider_key: str | None = None) -> AIProvider: ...
```

`infrastructure/llm/ai_provider_registry.py` holds a small `dict[str, AIProvider]` built from
whatever concrete providers exist (`AnthropicProvider` today; `OpenAIProvider` when Módulo 12's
completions provider — distinct from the embeddings-only OpenAI usage already inside
`GraphitiMemoryAdapter`, see ADR-0005 — is actually implemented). `container.py` gains
`get_ai_provider_registry()`. `AgentExecutorPort` implementations resolve a provider via
`registry.get(agent.provider_override)` instead of a single fixed singleton.

**Declare, but do not implement, `ToolPort`/`ToolRegistryPort`:**

```python
class ToolPort(Protocol):
    name: str
    description: str
    def call(self, arguments: dict) -> str: ...

class ToolRegistryPort(Protocol):
    def list_tools(self, agent: SpecialistDefinition) -> list[ToolPort]: ...
    def get_tool(self, name: str) -> ToolPort | None: ...
```

No concrete tool, no `ToolUsingAgentExecutor`, and no `container.get_tool_registry()` are added by
this ADR. The `Protocol` is declared now so that Módulo 09 (Auditor) or Módulo 15 (Evolutionary
Intelligence) — the two roadmap modules most likely to need an agent that acts (queries the
Knowledge Graph, reads a repository file) rather than only narrates — implement a class behind an
existing contract instead of first having to design the contract under deadline pressure. This
mirrors how `ContextEngine` (ADR-0002, Módulo 07) was declared and built one module ahead of
Módulo 08 actually needing it.

**Extend `GraphMemoryPort` additively, not by redesign**, with an optional `agent_key` parameter
on all three methods:

```python
def add_episode(self, project_id: int, name: str, body: str, source_description: str,
                 reference_time: datetime, agent_key: str | None = None) -> EpisodeResult: ...
def search_facts(self, project_id: int, query: str, limit: int = 10, agent_key: str | None = None) -> list[GraphFact]: ...
def get_recent_facts(self, project_id: int, limit: int = 50, agent_key: str | None = None) -> list[GraphFact]: ...
```

`GraphitiMemoryAdapter` folds `agent_key` into the Graphiti `group_id` when present
(`f"project-{id}-agent-{key}"`), falling back to today's `f"project-{id}"` when absent — every
existing caller is unaffected. This is the only change proposed to `GraphMemoryPort`; Graphiti
remains the platform's single memory/graph layer, per ADR-0005, not reopened here.

## Alternatives Considered

- **Rename `SpecialistDefinition` to `Agent`.** Rejected — see Decision above; no functional gain
  for the migration cost.
- **Build a full agentic tool-use loop now** (real `ToolUsingAgentExecutor`, real tools, real
  `container.get_tool_registry()`), instead of only declaring the `Protocol`. Rejected — no roadmap
  module currently has a concrete tool requirement; building the mechanism ahead of a real
  consumer is exactly the kind of speculative abstraction ADR-0002/0003 already rejected for AST
  parsing and incremental caching. Declare the seam, implement the body when Módulo 09 or 15
  actually needs it.
- **A generic `EventBus`/domain-event mechanism** so future modules (Auditor, Integrações,
  Evolutionary Intelligence) could subscribe to pipeline events instead of `pipeline_orchestrator.py`
  calling each `application/` service directly in sequence. Considered as a way to keep the
  orchestrator from growing into a god-module as more stages are added. Rejected for now — the
  orchestrator's current stage list (8 stages) is still small and linear, there is no evidence yet
  that direct sequential calls are a real bottleneck, and an event bus is a meaningfully bigger
  abstraction to introduce speculatively. Revisit only if a concrete future module needs to react
  to pipeline events without the orchestrator knowing about it in advance.
- **Redesign `GraphMemoryPort`'s scoping model wholesale** (e.g. replace `project_id: int` with a
  general `scope_id: str`) instead of an additive `agent_key` parameter. Rejected — ADR-0005 is one
  session old at the time of this proposal; an additive, backwards-compatible parameter satisfies
  the multi-agent memory-isolation need without re-litigating a decision that has no new evidence
  against it.

## Consequences

- `pipeline_orchestrator.py`'s specialist-execution stage calls a new
  `application/agent_execution_service.py` (replacing the free-function surface of
  `specialist_runner.py`) which in turn calls `AgentExecutorPort` — `application/` stops importing
  `infrastructure.llm.prompt_builder`/`infrastructure.llm.json_extract` directly for this path,
  narrowing (though not yet fully closing — `committee_service.py`, `mentor_service.py`, and
  `knowledge_service.py` still import those helpers directly) the layering gap the 2026-08-04 audit
  flagged for `application/`.
- Every seeded specialist keeps `execution_strategy = "completion"` and `provider_override = None`
  at launch — this ADR changes no observable pipeline behavior by itself. It only becomes visible
  once a second `AgentExecutorPort` implementation or a second `AIProvider` is actually added.
- Módulo 12 (Multi Providers) gets a concrete target shape (`AIProviderRegistry` +
  `provider_override`) instead of the open design question the roadmap currently lists
  ("platform-wide env var vs. per-specialist override") — this ADR resolves that question in favor
  of per-specialist, since `AIProviderRegistry` supports both (a platform-wide default is just
  `registry.get(None)`).
- `ToolPort`/`ToolRegistryPort` existing as declared-but-unimplemented `Protocol`s is an explicit,
  documented exception to "don't add abstraction without a consumer" — justified because the cost
  of declaring an unused `Protocol` is near zero and the cost of designing it later under a real
  deadline (Módulo 09 or 15) is higher.

## Related Documents

- `docs/decisions/0005-graphiti-unified-memory-and-knowledge-graph.md` — `GraphMemoryPort`, not
  reopened, only additively extended here.
- `docs/decisions/0002-context-engine-filesystem-scanner.md` — precedent for declaring a `Protocol`
  one module ahead of its first real consumer (`ContextEngine`/Módulo 07 ahead of Módulo 08).
- `docs/decisions/0006-unit-of-work-and-composition-root-completion.md` — companion ADR from the
  same session; both extend `container.py`'s wiring to close the same class of gap found in the
  2026-08-04 audit.
- `docs/ROADMAP.md` — Módulo 12 (Multi Providers) design note, superseded in favor of the
  `AIProviderRegistry` shape decided here; Módulo 09 (Auditor) and Módulo 15 (Evolutionary
  Intelligence) are the anticipated first consumers of `ToolPort`/`ToolRegistryPort`.
