"""Shared fixed-retry-with-backoff policy for outbound calls to external systems — the AI
provider (application/specialist_runner.py) and the Azure DevOps REST API
(infrastructure/vcs/azure_devops_client.py) used to each implement this independently, with
their own copies of the same attempt-count/backoff constants (Plano de Saneamento M9, 2026-10-10).

ADR-0033 (observed in practice: the claude_bridge provider intermittently 500s, then the very
next call succeeds): a transient failure shouldn't cost the caller a lost call when a brief pause
and a second attempt would likely have worked. Capped at one retry, not more — a genuinely broken
dependency should fail fast into whatever graceful-degradation path the caller already has,
rather than compound delay for no benefit.

Plano de Saneamento M2 (2026-10-10), real incident 2026-10-08 (demanda #26): a call that failed
only after consuming its *entire* timeout budget must not get a blind retry — that already paid
for one attempt and reads as the dependency being genuinely slow, not transiently broken; a
second attempt is very likely to cost the same again for no better odds. There's no single
exception type to key this off without leaking provider-specific types (httpx, openai, ...)
across module boundaries, so the signal used here is simply how long the failed attempt took.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

RETRY_ATTEMPTS = 2  # the original call + 1 retry
RETRY_BACKOFF_SECONDS = 4.0
MAX_FAILURE_SECONDS_WORTH_RETRYING = 30.0


def call_with_retry(fn: Callable[[], T], *, description: str) -> T:
    """Calls `fn` (a zero-arg callable — callers close over whatever arguments they need),
    retrying once after RETRY_BACKOFF_SECONDS if the failed attempt took no longer than
    MAX_FAILURE_SECONDS_WORTH_RETRYING. `description` is only for the warning log line (e.g.
    "AIProvider call for specialist=code-reviewer" or "Azure DevOps REST call POST <url>") —
    never parsed, never part of the retry decision itself.
    """
    last_exc: Exception | None = None
    for attempt in range(RETRY_ATTEMPTS):
        started = time.monotonic()
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 — retried once, then re-raised for the caller's own handling
            elapsed = time.monotonic() - started
            last_exc = exc
            if attempt >= RETRY_ATTEMPTS - 1:
                break
            if elapsed > MAX_FAILURE_SECONDS_WORTH_RETRYING:
                logger.warning(
                    "%s failed after %.0fs — skipping retry (took too long to read as a transient blip): %s",
                    description, elapsed, exc,
                )
                break
            logger.warning(
                "%s failed (attempt %s/%s), retrying in %ss: %s",
                description, attempt + 1, RETRY_ATTEMPTS, RETRY_BACKOFF_SECONDS, exc,
            )
            time.sleep(RETRY_BACKOFF_SECONDS)
    assert last_exc is not None
    raise last_exc
