"""infrastructure/retry.py:call_with_retry — the shared policy Plano de Saneamento M9 (2026-10-10)
consolidated out of application/specialist_runner.py and infrastructure/vcs/azure_devops_client.py,
which used to each carry their own independent, drifting copy of the same fixed-retry-with-backoff
loop. See tests/integration/test_specialist_runner.py for the integration-level smoke test
confirming the AI-provider call path still wires into this correctly.
"""

from __future__ import annotations

import pytest

from psycortex.infrastructure.retry import MAX_FAILURE_SECONDS_WORTH_RETRYING, call_with_retry


def test_succeeds_on_the_first_attempt_without_any_retry():
    calls = []

    def fn():
        calls.append(1)
        return "ok"

    assert call_with_retry(fn, description="test") == "ok"
    assert len(calls) == 1


def test_retries_once_after_a_fast_failure_and_succeeds(monkeypatch):
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    calls = []

    def fn():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("transient")
        return "ok"

    assert call_with_retry(fn, description="test") == "ok"
    assert len(calls) == 2  # the original call + exactly one retry


def test_gives_up_after_one_retry_not_more(monkeypatch):
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    calls = []

    def fn():
        calls.append(1)
        raise RuntimeError("persistently broken")

    with pytest.raises(RuntimeError, match="persistently broken"):
        call_with_retry(fn, description="test")
    assert len(calls) == 2  # original call + exactly one retry, never more


def test_skips_the_retry_when_the_failure_took_too_long(monkeypatch):
    """Real incident (demanda #26, 2026-10-08): a call that failed only after consuming its
    entire timeout budget must not get a blind retry — simulated here without a real sleep by
    controlling time.monotonic() directly."""
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    fake_times = iter([0.0, MAX_FAILURE_SECONDS_WORTH_RETRYING + 15])
    monkeypatch.setattr("psycortex.infrastructure.retry.time.monotonic", lambda: next(fake_times))
    calls = []

    def fn():
        calls.append(1)
        raise RuntimeError("slow failure")

    with pytest.raises(RuntimeError, match="slow failure"):
        call_with_retry(fn, description="test")
    assert len(calls) == 1  # no retry attempted — the one failure took too long


def test_does_not_retry_a_slow_failure_right_at_the_threshold_boundary(monkeypatch):
    """Exactly at the threshold still counts as "fast enough" (strictly-greater-than skips it)."""
    monkeypatch.setattr("psycortex.infrastructure.retry.time.sleep", lambda *_: None)
    # Two time.monotonic() reads per failed attempt (started, then elapsed = monotonic() - started)
    # plus one more for the retry's own `started` — 0.0, then exactly the threshold, then anything.
    fake_times = iter([0.0, MAX_FAILURE_SECONDS_WORTH_RETRYING, 1000.0])
    monkeypatch.setattr("psycortex.infrastructure.retry.time.monotonic", lambda: next(fake_times))
    calls = []

    def fn():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("right at the edge")
        return "ok"

    assert call_with_retry(fn, description="test") == "ok"
    assert len(calls) == 2
