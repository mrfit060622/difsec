"""Windows Service start/stop — one fixed PowerShell cmdlet per operation, the service name
always coming from Project.deployment_profile (human-configured), never composed from anything
the Committee/LLM produced.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass


@dataclass
class ServiceOpResult:
    success: bool
    detail: str
    error: str | None = None


def _run_powershell(script: str, timeout_seconds: int = 60) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def stop_windows_service(service_name: str) -> ServiceOpResult:
    if not service_name:
        return ServiceOpResult(success=False, detail="", error="Nenhum nome de serviço configurado.")
    result = _run_powershell(f"Stop-Service -Name '{service_name}' -Force -ErrorAction Stop")
    if result is None or result.returncode != 0:
        stderr = result.stderr.strip() if result else "PowerShell não pôde ser executado."
        return ServiceOpResult(success=False, detail="", error=f"Falha ao parar o serviço '{service_name}': {stderr}")
    return ServiceOpResult(success=True, detail=f"Serviço '{service_name}' parado.")


def start_windows_service(service_name: str) -> ServiceOpResult:
    if not service_name:
        return ServiceOpResult(success=False, detail="", error="Nenhum nome de serviço configurado.")
    result = _run_powershell(f"Start-Service -Name '{service_name}' -ErrorAction Stop")
    if result is None or result.returncode != 0:
        stderr = result.stderr.strip() if result else "PowerShell não pôde ser executado."
        return ServiceOpResult(success=False, detail="", error=f"Falha ao iniciar o serviço '{service_name}': {stderr}")
    return ServiceOpResult(success=True, detail=f"Serviço '{service_name}' iniciado.")
