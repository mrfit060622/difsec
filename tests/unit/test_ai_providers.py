"""Módulo 12 (Multi Providers): parity check between the two real AIProvider implementations.
Mocks each provider's own SDK client class (never a hand-written fake standing in for the whole
provider) so both AnthropicProvider.complete and OpenAIProvider.complete are exercised for real —
proving the CompletionRequest/CompletionResult boundary is genuinely provider-agnostic, not just
declared that way by a shared Protocol.
"""

from __future__ import annotations

import psycortex.infrastructure.llm.anthropic_provider as anthropic_provider_module
import psycortex.infrastructure.llm.openai_provider as openai_provider_module
from psycortex.domain.ports import CompletionRequest, CompletionResult
from psycortex.infrastructure.llm.anthropic_provider import AnthropicProvider
from psycortex.infrastructure.llm.openai_provider import OpenAIProvider


def _assert_completion_result_shape(result: CompletionResult) -> None:
    assert isinstance(result.text, str) and result.text
    assert isinstance(result.model, str) and result.model
    assert isinstance(result.stop_reason, str)
    assert isinstance(result.usage, dict)
    # AI cost-orchestration (ADR-0017): cache_write_tokens/cache_read_tokens are always present
    # (0 when unused), never omitted — see anthropic_provider.py/openai_provider.py.
    assert set(result.usage) == {"input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens"}
    assert all(isinstance(v, int) for v in result.usage.values())
    assert isinstance(result.raw_response, dict)
    assert result.provider in {"anthropic", "openai"}


class _FakeAnthropicContentBlock:
    def __init__(self, text: str):
        self.type = "text"
        self.text = text


class _FakeAnthropicUsage:
    input_tokens = 10
    output_tokens = 20
    cache_creation_input_tokens = 5
    cache_read_input_tokens = 7


class _FakeAnthropicResponse:
    def __init__(self, model: str):
        self.content = [_FakeAnthropicContentBlock("hello from anthropic")]
        self.model = model
        self.stop_reason = "end_turn"
        self.usage = _FakeAnthropicUsage()

    def model_dump(self, mode: str = "json") -> dict:
        return {"fake": "anthropic-response"}


class _FakeAnthropicBatch:
    def __init__(self, batch_id: str, status: str):
        self.id = batch_id
        self.processing_status = status


class _FakeAnthropicBatchResult:
    def __init__(self, type_: str, message=None):
        self.type = type_
        self.message = message


class _FakeAnthropicIndividualResponse:
    def __init__(self, custom_id: str, result):
        self.custom_id = custom_id
        self.result = result


class _FakeAnthropicBatches:
    """AI cost-orchestration Etapa E (ADR-0021): fakes messages.batches.create/retrieve/results —
    status_sequence lets a test script "in_progress" then "ended" across successive retrieve()
    calls, to exercise submit_batch's/poll_batch's polling loop for real."""

    def __init__(self, status_sequence: list[str] | None = None, results: list | None = None):
        self.create_calls: list[dict] = []
        self.retrieve_calls: list[str] = []
        self._status_sequence = list(status_sequence or ["ended"])
        self._results = results or []

    def create(self, **kwargs):
        self.create_calls.append(kwargs)
        return _FakeAnthropicBatch("batch-fake-1", self._status_sequence[0])

    def retrieve(self, batch_id):
        self.retrieve_calls.append(batch_id)
        status = self._status_sequence.pop(0) if len(self._status_sequence) > 1 else self._status_sequence[0]
        return _FakeAnthropicBatch(batch_id, status)

    def results(self, batch_id):
        return self._results


class _FakeAnthropicMessages:
    def __init__(self, batches: "_FakeAnthropicBatches | None" = None):
        self.calls: list[dict] = []
        self.batches = batches or _FakeAnthropicBatches()

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeAnthropicResponse(model=kwargs["model"])


class _FakeAnthropicClient:
    def __init__(self, api_key=None):
        self.messages = _FakeAnthropicMessages()


class _FakeOpenAIMessage:
    def __init__(self, content: str):
        self.content = content


class _FakeOpenAIChoice:
    def __init__(self):
        self.message = _FakeOpenAIMessage("hello from openai")
        self.finish_reason = "stop"


class _FakeOpenAIPromptTokensDetails:
    cached_tokens = 6


class _FakeOpenAIUsage:
    prompt_tokens = 15
    completion_tokens = 25
    prompt_tokens_details = _FakeOpenAIPromptTokensDetails()


class _FakeOpenAIResponse:
    def __init__(self, model: str):
        self.choices = [_FakeOpenAIChoice()]
        self.model = model
        self.usage = _FakeOpenAIUsage()

    def model_dump(self, mode: str = "json") -> dict:
        return {"fake": "openai-response"}


class _FakeOpenAICompletions:
    def __init__(self):
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _FakeOpenAIResponse(model=kwargs["model"])


class _FakeOpenAIChat:
    def __init__(self):
        self.completions = _FakeOpenAICompletions()


class _FakeOpenAIClient:
    def __init__(self, api_key=None):
        self.chat = _FakeOpenAIChat()


def test_anthropic_provider_complete_matches_expected_shape(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")

    result = provider.complete(CompletionRequest(system_prompt="You are helpful.", user_message="hi"))

    _assert_completion_result_shape(result)
    assert result.text == "hello from anthropic"
    assert result.provider == "anthropic"
    assert result.usage["cache_write_tokens"] == 5
    assert result.usage["cache_read_tokens"] == 7
    assert provider._client.messages.calls[0]["model"] == "claude-default"  # default model used
    # AI cost-orchestration Etapa B (ADR-0018): no cacheable_system_prefix given -> plain string,
    # byte-identical to pre-Etapa-B behavior.
    assert provider._client.messages.calls[0]["system"] == "You are helpful."


def test_anthropic_provider_splits_system_into_cached_prefix_and_uncached_remainder(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")
    request = CompletionRequest(
        system_prompt="STABLE PERSONA.\n\nPer-demand playbook guidance.",
        user_message="hi",
        cacheable_system_prefix="STABLE PERSONA.\n\n",
    )

    provider.complete(request)

    system_param = provider._client.messages.calls[0]["system"]
    assert system_param == [
        {"type": "text", "text": "STABLE PERSONA.\n\n", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "Per-demand playbook guidance."},
    ]


def test_anthropic_provider_whole_prompt_cacheable_produces_single_cached_block(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")
    request = CompletionRequest(system_prompt="STABLE PERSONA ONLY.", user_message="hi", cacheable_system_prefix="STABLE PERSONA ONLY.")

    provider.complete(request)

    system_param = provider._client.messages.calls[0]["system"]
    assert system_param == [{"type": "text", "text": "STABLE PERSONA ONLY.", "cache_control": {"type": "ephemeral"}}]


def test_anthropic_provider_ignores_prefix_that_does_not_actually_match(monkeypatch):
    """Defensive: a caller bug (mismatched prefix) must degrade to the old plain-string
    behavior, never send a nonsensical split or raise."""
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")
    request = CompletionRequest(system_prompt="Actual system prompt.", user_message="hi", cacheable_system_prefix="This does not match.")

    provider.complete(request)

    assert provider._client.messages.calls[0]["system"] == "Actual system prompt."


def test_openai_provider_complete_matches_expected_shape(monkeypatch):
    monkeypatch.setattr(openai_provider_module.openai, "OpenAI", _FakeOpenAIClient)
    provider = OpenAIProvider(api_key="fake-key", default_model="gpt-default")

    result = provider.complete(CompletionRequest(system_prompt="You are helpful.", user_message="hi"))

    _assert_completion_result_shape(result)
    assert result.text == "hello from openai"
    assert result.provider == "openai"
    assert result.usage["cache_write_tokens"] == 0  # OpenAI has no separate cache-write step
    assert result.usage["cache_read_tokens"] == 6
    assert provider._client.chat.completions.calls[0]["model"] == "gpt-default"  # default model used


def test_openai_provider_tolerates_missing_prompt_tokens_details(monkeypatch):
    """Older SDK responses / models without caching support omit prompt_tokens_details entirely —
    must degrade to cache_read_tokens=0, never raise (AI cost-orchestration, ADR-0017)."""

    class _UsageWithoutCacheDetails:
        prompt_tokens = 15
        completion_tokens = 25
        # no prompt_tokens_details attribute at all

    class _ResponseWithoutCacheDetails(_FakeOpenAIResponse):
        def __init__(self, model: str):
            super().__init__(model)
            self.usage = _UsageWithoutCacheDetails()

    class _CompletionsWithoutCacheDetails(_FakeOpenAICompletions):
        def create(self, **kwargs):
            self.calls.append(kwargs)
            return _ResponseWithoutCacheDetails(model=kwargs["model"])

    class _ChatWithoutCacheDetails:
        def __init__(self):
            self.completions = _CompletionsWithoutCacheDetails()

    class _ClientWithoutCacheDetails:
        def __init__(self, api_key=None):
            self.chat = _ChatWithoutCacheDetails()

    monkeypatch.setattr(openai_provider_module.openai, "OpenAI", _ClientWithoutCacheDetails)
    provider = OpenAIProvider(api_key="fake-key", default_model="gpt-default")

    result = provider.complete(CompletionRequest(system_prompt="You are helpful.", user_message="hi"))

    assert result.usage["cache_read_tokens"] == 0
    assert result.usage["cache_write_tokens"] == 0


def test_both_providers_honor_model_override_from_metadata(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    monkeypatch.setattr(openai_provider_module.openai, "OpenAI", _FakeOpenAIClient)

    anthropic_provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")
    openai_provider = OpenAIProvider(api_key="fake-key", default_model="gpt-default")
    request = CompletionRequest(system_prompt="sys", user_message="hi", metadata={"model_override": "custom-model"})

    anthropic_provider.complete(request)
    openai_provider.complete(request)

    assert anthropic_provider._client.messages.calls[0]["model"] == "custom-model"
    assert openai_provider._client.chat.completions.calls[0]["model"] == "custom-model"


# --- BatchAIProvider (AI cost-orchestration Etapa E, ADR-0021) ----------------------------------


def test_anthropic_provider_submit_batch_sends_custom_id_and_params_per_request(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")

    from psycortex.domain.ports import BatchCompletionRequest

    job = provider.submit_batch(
        [
            BatchCompletionRequest(custom_id="0", request=CompletionRequest(system_prompt="sys A", user_message="msg A")),
            BatchCompletionRequest(custom_id="1", request=CompletionRequest(system_prompt="sys B", user_message="msg B", max_tokens=99)),
        ]
    )

    assert job.batch_id == "batch-fake-1"
    assert job.status == "ended"
    sent = provider._client.messages.batches.create_calls[0]["requests"]
    assert [r["custom_id"] for r in sent] == ["0", "1"]
    assert sent[0]["params"]["model"] == "claude-default"  # no model_override -> provider default
    assert sent[0]["params"]["system"] == "sys A"
    assert sent[0]["params"]["messages"] == [{"role": "user", "content": "msg A"}]
    assert sent[1]["params"]["max_tokens"] == 99


def test_anthropic_provider_submit_batch_honors_cacheable_system_prefix_per_item(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")

    from psycortex.domain.ports import BatchCompletionRequest

    provider.submit_batch(
        [BatchCompletionRequest(custom_id="0", request=CompletionRequest(system_prompt="STABLE.\n\nvariable", user_message="hi", cacheable_system_prefix="STABLE.\n\n"))]
    )

    sent = provider._client.messages.batches.create_calls[0]["requests"][0]
    assert sent["params"]["system"] == [
        {"type": "text", "text": "STABLE.\n\n", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "variable"},
    ]


def test_anthropic_provider_poll_batch_reports_current_status(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")
    provider._client.messages.batches = _FakeAnthropicBatches(status_sequence=["in_progress", "in_progress", "ended"])

    first = provider.poll_batch("batch-fake-1")
    second = provider.poll_batch("batch-fake-1")
    third = provider.poll_batch("batch-fake-1")

    assert [first.status, second.status, third.status] == ["in_progress", "in_progress", "ended"]


def test_anthropic_provider_fetch_batch_results_maps_succeeded_and_failed_items(monkeypatch):
    monkeypatch.setattr(anthropic_provider_module.anthropic, "Anthropic", _FakeAnthropicClient)
    provider = AnthropicProvider(api_key="fake-key", default_model="claude-default")
    succeeded_message = _FakeAnthropicResponse(model="claude-haiku-4-5")
    provider._client.messages.batches = _FakeAnthropicBatches(
        results=[
            _FakeAnthropicIndividualResponse("0", _FakeAnthropicBatchResult("succeeded", message=succeeded_message)),
            _FakeAnthropicIndividualResponse("1", _FakeAnthropicBatchResult("errored")),
        ]
    )

    results = provider.fetch_batch_results("batch-fake-1")

    assert results["0"] is not None
    assert results["0"].text == "hello from anthropic"
    assert results["0"].provider == "anthropic"
    assert results["1"] is None
