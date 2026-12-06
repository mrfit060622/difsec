"""ADR-0027: bridge_launcher starts the claude_sdk bridge only when needed and never raises."""

from __future__ import annotations

from pathlib import Path

import psycortex.infrastructure.llm.bridge_launcher as launcher


def test_reuses_bridge_that_is_already_running(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(launcher, "_is_up", lambda url: True)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not spawn")))

    assert launcher.start_bridge_if_needed("http://127.0.0.1:8765", tmp_path) is None


def test_does_not_start_bridge_for_non_local_url(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not spawn")))

    assert launcher.start_bridge_if_needed("http://10.0.0.5:8765", tmp_path) is None


def test_missing_bridge_folder_is_logged_not_raised(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(launcher, "_is_up", lambda url: False)

    assert launcher.start_bridge_if_needed("http://127.0.0.1:8765", tmp_path) is None


def test_starts_bridge_and_returns_process_once_healthy(monkeypatch, tmp_path: Path):
    (tmp_path / ".venv" / "Scripts").mkdir(parents=True)
    (tmp_path / ".venv" / "Scripts" / "python.exe").write_text("")
    (tmp_path / "claude_bridge.py").write_text("")

    class _FakeProcess:
        pid = 1
        returncode = None

        def poll(self):
            return None

    health = iter([False, True])  # not running before spawn, healthy right after
    monkeypatch.setattr(launcher, "_is_up", lambda url: next(health))
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda cmd, cwd: _FakeProcess())

    assert isinstance(launcher.start_bridge_if_needed("http://127.0.0.1:8765", tmp_path), _FakeProcess)


def test_stop_bridge_accepts_none():
    launcher.stop_bridge(None)


def test_relative_bridge_dir_is_resolved_so_script_path_is_not_doubled(monkeypatch, tmp_path: Path):
    bridge = tmp_path / "claude_sdk"
    (bridge / ".venv" / "Scripts").mkdir(parents=True)
    (bridge / ".venv" / "Scripts" / "python.exe").write_text("")
    (bridge / "claude_bridge.py").write_text("")
    monkeypatch.chdir(tmp_path)
    spawned: list = []

    class _FakeProcess:
        pid = 1

        def poll(self):
            return None

    health = iter([False, True])
    monkeypatch.setattr(launcher, "_is_up", lambda url: next(health))
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda cmd, cwd: spawned.append((cmd, cwd)) or _FakeProcess())

    launcher.start_bridge_if_needed("http://127.0.0.1:8765", Path("./claude_sdk"))

    assert all(Path(part).is_absolute() for part in spawned[0][0])
