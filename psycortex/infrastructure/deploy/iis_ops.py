"""IIS app pool start/stop via appcmd.exe — always present with any IIS install (unlike the
WebAdministration PowerShell module, which needs the IIS management scripting feature enabled
separately), so this is the more portable choice. The app pool name always comes from
Project.deployment_profile (human-configured), never composed from anything the
Committee/LLM produced.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

_APPCMD = Path(r"C:\Windows\System32\inetsrv\appcmd.exe")


@dataclass
class IisOpResult:
    success: bool
    detail: str
    error: str | None = None


def _run_appcmd(*args: str) -> subprocess.CompletedProcess[str] | None:
    if not _APPCMD.is_file():
        return None
    try:
        return subprocess.run([str(_APPCMD), *args], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def stop_app_pool(app_pool_name: str) -> IisOpResult:
    if not app_pool_name:
        return IisOpResult(success=False, detail="", error="Nenhum app pool configurado.")
    result = _run_appcmd("stop", "apppool", f"/apppool.name:{app_pool_name}")
    if result is None:
        return IisOpResult(success=False, detail="", error="appcmd.exe não encontrado — IIS está instalado neste servidor?")
    if result.returncode != 0:
        return IisOpResult(success=False, detail=result.stdout, error=f"Falha ao parar o app pool '{app_pool_name}': {result.stderr.strip()}")
    return IisOpResult(success=True, detail=f"App pool '{app_pool_name}' parado.")


def start_app_pool(app_pool_name: str) -> IisOpResult:
    if not app_pool_name:
        return IisOpResult(success=False, detail="", error="Nenhum app pool configurado.")
    result = _run_appcmd("start", "apppool", f"/apppool.name:{app_pool_name}")
    if result is None:
        return IisOpResult(success=False, detail="", error="appcmd.exe não encontrado — IIS está instalado neste servidor?")
    if result.returncode != 0:
        return IisOpResult(success=False, detail=result.stdout, error=f"Falha ao iniciar o app pool '{app_pool_name}': {result.stderr.strip()}")
    return IisOpResult(success=True, detail=f"App pool '{app_pool_name}' iniciado.")
