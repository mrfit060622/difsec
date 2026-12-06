"""Generic subprocess runner — the one place in the deployment module that runs a command whose
exact text is user-configured (Project.deployment_profile["build_command"]) rather than fixed
Python code building an argv list. It is still never chosen by the pipeline/Committee/LLM — only
a human sets it, once, in the settings panel; this module just executes exactly that string,
the same trust boundary scripts/*.py already sit on (operator tooling, not demand-driven).
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CommandResult:
    success: bool
    exit_code: int | None
    stdout: str
    stderr: str
    error: str | None = None


def run_command(command: str, cwd: Path, timeout_seconds: int = 900) -> CommandResult:
    """Runs `command` through the system shell (PowerShell on Windows, via subprocess's own
    shell=True — needed because a build command is arbitrary shell syntax the user wrote, e.g.
    `dotnet publish -c Release -o {publish_dir}`, not a fixed argv list). Never raises — a
    command that can't even start (bad path, no such tool) comes back as a failed CommandResult
    exactly like a command that ran and exited non-zero, so callers have one failure shape to
    check, not two.
    """
    if not command or not command.strip():
        return CommandResult(success=False, exit_code=None, stdout="", stderr="", error="Nenhum comando configurado.")
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return CommandResult(success=False, exit_code=None, stdout="", stderr="", error=str(exc))

    return CommandResult(
        success=result.returncode == 0,
        exit_code=result.returncode,
        stdout=result.stdout[-8000:],
        stderr=result.stderr[-8000:],
        error=None if result.returncode == 0 else f"Comando terminou com código {result.returncode}.",
    )
