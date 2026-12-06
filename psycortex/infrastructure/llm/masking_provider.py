"""PLANO-DIFSEC E7, task 7 — the last filter before anything reaches a model.

Wraps whatever AIProvider container.get_ai_provider() built, and masks every request — system
prompt, user message and the cacheable prefix alike — right before the call. It sits on top of the
content-level secret redaction the diff and the review material already go through
(infrastructure/context/secret_scanner.py), and adds what that one doesn't cover:
- the secret patterns again (anything a path forgot to redact);
- connection-string credentials (Password= / Pwd= / User ID= ... up to the next ; or quote);
- personal data of KYC customers: CPF, CNPJ, e-mail and phone numbers, in their written forms.

Each value becomes a marker naming what it was ([CPF], [EMAIL], ...): the reviewer still knows a
CPF was there, never which one. Bare 11/14-digit numbers are not masked — in code they are mostly
ids and constants, and masking them would hide real logic from the review.
"""

from __future__ import annotations

import re
from dataclasses import replace

from psycortex.domain.ports import AIProvider, BatchAIProvider, BatchCompletionRequest, BatchJob, CompletionRequest, CompletionResult
from psycortex.infrastructure.context.secret_scanner import load_secret_patterns, redact_secret_content

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # Connection-string credentials: the value after the key, up to ; or a quote. Only where a
    # connection string has its keys — after ; or a quote, or at a line start: `@Password = @p`
    # or `password = txtSenha.Text` is code, not a credential.
    ("SENHA_CONNECTION_STRING", re.compile(r"(?im)((?:(?<=[;\"'])|^)\s*(?:password|pwd)\s*=)\s*(?![\"']?\s*[&+])[^;\"'\r\n]{1,128}")),
    ("CPF", re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")),
    ("CNPJ", re.compile(r"(?<!\d)\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)")),
    ("EMAIL", re.compile(r"(?i)\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b")),
    ("TELEFONE", re.compile(r"(?<![\w(])(?:\+55\s?)?\(\d{2}\)\s?9?\d{4}-\d{4}(?!\d)")),
]

# The literal right after `Password=" & "...` (a VB/C# concatenated connection string).
_CONCATENATED_PASSWORD = re.compile(r"(?i)\b(password|pwd)\s*=\s*\"\s*[&+]\s*\"([^\"\r\n]{1,128})\"")


def mask_sensitive(text: str) -> tuple[str, list[str]]:
    """(masked text, names of what was masked). Never raises."""
    if not text:
        return text, []
    masked, found = redact_secret_content(text, load_secret_patterns())

    def _password(match: re.Match[str]) -> str:
        return f'{match.group(1)}=" & "[SENHA_CONNECTION_STRING]"'

    masked, n = _CONCATENATED_PASSWORD.subn(_password, masked)
    if n:
        found.append("SENHA_CONNECTION_STRING")
    for name, pattern in _PATTERNS:
        if name == "SENHA_CONNECTION_STRING":
            masked, n = pattern.subn(lambda m: f"{m.group(1)}[{name}]", masked)
        else:
            masked, n = pattern.subn(f"[{name}]", masked)
        if n:
            found.append(name)
    return masked, sorted(set(found))


def _mask_request(request: CompletionRequest) -> CompletionRequest:
    system_prompt, _ = mask_sensitive(request.system_prompt)
    user_message, _ = mask_sensitive(request.user_message)
    prefix = request.cacheable_system_prefix
    if prefix is not None:
        prefix, _ = mask_sensitive(prefix)
        if not system_prompt.startswith(prefix):
            prefix = None  # a match straddling the boundary: cache nothing rather than break the contract
    return replace(request, system_prompt=system_prompt, user_message=user_message, cacheable_system_prefix=prefix)


class MaskingAIProvider:
    """AIProvider decorator: same calls, masked content."""

    def __init__(self, inner: AIProvider):
        self._inner = inner

    def complete(self, request: CompletionRequest) -> CompletionResult:
        return self._inner.complete(_mask_request(request))


class MaskingBatchAIProvider(MaskingAIProvider):
    """The same for a provider that also has a Batch API: batch requests are masked too, and
    `isinstance(provider, BatchAIProvider)` keeps telling the truth."""

    def submit_batch(self, requests: list[BatchCompletionRequest]) -> BatchJob:
        return self._inner.submit_batch([replace(r, request=_mask_request(r.request)) for r in requests])

    def poll_batch(self, batch_id: str) -> BatchJob:
        return self._inner.poll_batch(batch_id)

    def fetch_batch_results(self, batch_id: str) -> dict[str, CompletionResult | None]:
        return self._inner.fetch_batch_results(batch_id)


def masked(provider: AIProvider) -> AIProvider:
    if isinstance(provider, BatchAIProvider):
        return MaskingBatchAIProvider(provider)
    return MaskingAIProvider(provider)
