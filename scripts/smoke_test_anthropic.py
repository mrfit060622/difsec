"""Manual smoke test: one real call to the Anthropic API to confirm the AnthropicProvider works
end to end. Not run in CI (costs money, needs a real ANTHROPIC_API_KEY in .env).

Usage:
    .venv/Scripts/python.exe scripts/smoke_test_anthropic.py
"""

from __future__ import annotations

from psycortex.config import get_settings
from psycortex.domain.ports import CompletionRequest
from psycortex.infrastructure.llm.anthropic_provider import AnthropicProvider


def main() -> None:
    settings = get_settings()
    if not settings.anthropic_api_key:
        raise SystemExit("ANTHROPIC_API_KEY is not set in .env — add a real key before running this script.")

    provider = AnthropicProvider(api_key=settings.anthropic_api_key, default_model=settings.anthropic_model)
    result = provider.complete(
        CompletionRequest(
            system_prompt="You are a terse software engineer.",
            user_message="In one sentence, what is the smallest-diff principle?",
        )
    )
    print(f"model={result.model} stop_reason={result.stop_reason} usage={result.usage}")
    print(result.text)


if __name__ == "__main__":
    main()
