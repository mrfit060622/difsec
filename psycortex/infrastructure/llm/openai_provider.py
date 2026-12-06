"""Módulo 12 (Multi Providers): the second real AIProvider implementation — proves the
Protocol boundary actually is provider-agnostic, not just declared that way. This is the ONLY
file in the codebase allowed to import the `openai` SDK, same rule anthropic_provider.py follows
for `anthropic`.
"""

from __future__ import annotations

import openai

from psycortex.domain.ports import CompletionRequest, CompletionResult


class OpenAIProvider:
    def __init__(self, api_key: str, default_model: str):
        self._client = openai.OpenAI(api_key=api_key)
        self._default_model = default_model

    def complete(self, request: CompletionRequest) -> CompletionResult:
        model = request.metadata.get("model_override") or self._default_model
        response = self._client.chat.completions.create(
            model=model,
            max_completion_tokens=request.max_tokens,
            messages=[
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_message},
            ],
        )
        choice = response.choices[0]
        usage = None
        if response.usage:
            # AI cost-orchestration (ADR-0017): OpenAI's prompt caching is automatic (no
            # cache_control markup, Etapa B has nothing to add here) and exposed as
            # usage.prompt_tokens_details.cached_tokens — only present on SDK versions/models that
            # support it, hence the defensive getattr chain. There is no separate "cache write"
            # step on this provider, so cache_write_tokens always stays 0.
            prompt_details = getattr(response.usage, "prompt_tokens_details", None)
            cached_tokens = getattr(prompt_details, "cached_tokens", 0) if prompt_details else 0
            usage = {
                "input_tokens": response.usage.prompt_tokens,
                "output_tokens": response.usage.completion_tokens,
                "cache_write_tokens": 0,
                "cache_read_tokens": cached_tokens or 0,
            }
        return CompletionResult(
            text=choice.message.content or "",
            model=response.model,
            stop_reason=choice.finish_reason,
            usage=usage,
            raw_response=response.model_dump(mode="json"),
            provider="openai",
        )
