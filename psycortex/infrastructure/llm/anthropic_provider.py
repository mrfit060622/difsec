"""The MVP's one real AIProvider implementation. This is the ONLY file in the codebase allowed
to import the `anthropic` SDK — every use-case depends on domain.ports.AIProvider instead, so
adding a second provider later means one new file here plus a config switch, never a change to
business logic.
"""

from __future__ import annotations

import anthropic

from psycortex.domain.ports import BatchCompletionRequest, BatchJob, CompletionRequest, CompletionResult


def _build_system_param(request: CompletionRequest) -> str | list[dict]:
    """AI cost-orchestration Etapa B (ADR-0018): when `cacheable_system_prefix` is a real prefix
    of `system_prompt`, split into two content blocks so only the stable prefix carries
    `cache_control` — the remainder (e.g. per-demand-type playbook guidance) is sent uncached
    right after it, in the same request, so it's never left out of the model's context.

    Falls back to the old plain-string `system` param whenever there's nothing to cache (no
    prefix given, or it doesn't actually match — never raises either way): a caller that doesn't
    care about caching gets byte-identical behavior to before this Etapa.
    """
    prefix = request.cacheable_system_prefix
    if not prefix or not request.system_prompt.startswith(prefix):
        return request.system_prompt
    remainder = request.system_prompt[len(prefix):]
    blocks = [{"type": "text", "text": prefix, "cache_control": {"type": "ephemeral"}}]
    if remainder:
        blocks.append({"type": "text", "text": remainder})
    return blocks


def _completion_result_from_message(message) -> CompletionResult:
    """Shared between `complete()` and `fetch_batch_results()` — a batch item's successful result
    is a full `Message` object, same shape the synchronous endpoint returns, so both paths extract
    it identically (AI cost-orchestration Etapa E, ADR-0021)."""
    text = "".join(block.text for block in message.content if block.type == "text")
    # AI cost-orchestration (ADR-0017): cache_creation/cache_read are only present once a
    # request actually uses prompt caching (Etapa B) — normalized to always-present
    # cache_write_tokens/cache_read_tokens keys (0 when unused) so domain/cost.py and the
    # metrics dashboard never special-case "key missing" vs "key present but zero".
    usage = {
        "input_tokens": message.usage.input_tokens,
        "output_tokens": message.usage.output_tokens,
        "cache_write_tokens": getattr(message.usage, "cache_creation_input_tokens", 0) or 0,
        "cache_read_tokens": getattr(message.usage, "cache_read_input_tokens", 0) or 0,
    }
    return CompletionResult(
        text=text,
        model=message.model,
        stop_reason=message.stop_reason,
        usage=usage,
        raw_response=message.model_dump(mode="json"),
        provider="anthropic",
    )


class AnthropicProvider:
    def __init__(self, api_key: str, default_model: str):
        self._client = anthropic.Anthropic(api_key=api_key)
        self._default_model = default_model

    def complete(self, request: CompletionRequest) -> CompletionResult:
        model = request.metadata.get("model_override") or self._default_model
        response = self._client.messages.create(
            model=model,
            max_tokens=request.max_tokens,
            system=_build_system_param(request),
            messages=[{"role": "user", "content": request.user_message}],
        )
        return _completion_result_from_message(response)

    # --- BatchAIProvider (AI cost-orchestration Etapa E, ADR-0021) ------------------------------

    def submit_batch(self, requests: list[BatchCompletionRequest]) -> BatchJob:
        batch = self._client.messages.batches.create(
            requests=[
                {
                    "custom_id": item.custom_id,
                    "params": {
                        "model": item.request.metadata.get("model_override") or self._default_model,
                        "max_tokens": item.request.max_tokens,
                        "system": _build_system_param(item.request),
                        "messages": [{"role": "user", "content": item.request.user_message}],
                    },
                }
                for item in requests
            ]
        )
        return BatchJob(batch_id=batch.id, status=batch.processing_status)

    def poll_batch(self, batch_id: str) -> BatchJob:
        batch = self._client.messages.batches.retrieve(batch_id)
        return BatchJob(batch_id=batch.id, status=batch.processing_status)

    def fetch_batch_results(self, batch_id: str) -> dict[str, CompletionResult | None]:
        results: dict[str, CompletionResult | None] = {}
        for item in self._client.messages.batches.results(batch_id):
            if item.result.type == "succeeded":
                results[item.custom_id] = _completion_result_from_message(item.result.message)
            else:
                # errored | canceled | expired — no Message to extract; caller (specialist_runner)
                # persists this as a failed SpecialistExecution, same as a synchronous call error.
                results[item.custom_id] = None
        return results
