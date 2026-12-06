"""Starts the local `claude_sdk/` bridge together with PsyCortex when AI_PROVIDER=claude_bridge
(ADR-0027), so no second terminal/script is needed. Never blocks or breaks startup: any problem is
logged and the app keeps running — the provider then fails per request with a clear connection error.
"""

from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_STARTUP_TIMEOUT_SECONDS = 30.0


def _is_up(base_url: str) -> bool:
    try:
        return httpx.get(f"{base_url}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def start_bridge_if_needed(base_url: str, bridge_dir: Path) -> subprocess.Popen | None:
    """Returns the process this call started (caller must stop it on shutdown), or None when the
    bridge was already running, isn't local, or couldn't be started."""
    base_url = base_url.rstrip("/")
    if urlparse(base_url).hostname not in _LOCAL_HOSTS:
        return None
    if _is_up(base_url):
        logger.info("Claude bridge already running at %s — reusing it.", base_url)
        return None

    bridge_dir = bridge_dir.resolve()
    python = bridge_dir / ".venv" / "Scripts" / "python.exe"
    script = bridge_dir / "claude_bridge.py"
    if not python.exists() or not script.exists():
        logger.warning("Claude bridge not found in %s (run claude_sdk/iniciar.ps1 once to create its .venv) — not started.", bridge_dir)
        return None

    process = subprocess.Popen([str(python), str(script)], cwd=bridge_dir)
    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            logger.warning("Claude bridge exited during startup (code %s).", process.returncode)
            return None
        if _is_up(base_url):
            logger.info("Claude bridge started at %s (pid %s).", base_url, process.pid)
            return process
        time.sleep(0.5)
    logger.warning("Claude bridge did not answer /health within %.0fs — leaving it running.", _STARTUP_TIMEOUT_SECONDS)
    return process


def stop_bridge(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
