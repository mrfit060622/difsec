"""PLANO-DIFSEC E3 — the client of the .NET parsing sidecar (sidecar/DifSec.Analyzer/Program.cs):
ScriptDom (TSql130Parser + Sql130ScriptGenerator) for SQL, Roslyn for C# and VB. One process per
call, every file of a review in the same call; the request and the answer are JSON over
stdin/stdout. The sidecar only parses — every decision is made on this side.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from psycortex.config import get_settings

_TIMEOUT_SECONDS = 180
LANGUAGES = {".sql": "sql", ".cs": "cs", ".vb": "vb"}


class AnalyzerUnavailable(RuntimeError):
    """The sidecar couldn't run (not built, no dotnet, crashed, timed out)."""


@dataclass
class SourceFile:
    id: str
    linguagem: str
    conteudo: str
    # cs/vb only: the lines whose invocations count (the diff's added lines).
    linhas: list[int] | None = None


def language_of(path: str) -> str | None:
    return LANGUAGES.get(Path(path).suffix.lower())


def analyzer_path() -> Path:
    configured = get_settings().difsec_analyzer_path
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[3] / "sidecar" / "bin" / "DifSec.Analyzer.dll"


def analyze(files: list[SourceFile]) -> dict[str, dict]:
    """The sidecar's answer per file id: `erros`, `procedures`, `membros`, `invocacoes`."""
    if not files:
        return {}
    dll = analyzer_path()
    dotnet = shutil.which("dotnet")
    if dotnet is None:
        raise AnalyzerUnavailable("dotnet não está instalado neste servidor")
    if not dll.is_file():
        raise AnalyzerUnavailable(f"sidecar não encontrado em {dll} (rode `dotnet publish -c Release -o sidecar/bin`)")
    request = {"arquivos": [
        {"id": f.id, "linguagem": f.linguagem, "conteudo": f.conteudo, "linhas": f.linhas or []} for f in files
    ]}
    try:
        result = subprocess.run(
            [dotnet, str(dll)], input=json.dumps(request).encode("utf-8"), capture_output=True,
            timeout=_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AnalyzerUnavailable(f"sidecar não respondeu: {exc}") from exc
    if result.returncode != 0:
        raise AnalyzerUnavailable(f"sidecar saiu com código {result.returncode}: {result.stderr.decode('utf-8', 'replace')[:500]}")
    try:
        answer = json.loads(result.stdout.decode("utf-8"))
    except ValueError as exc:
        raise AnalyzerUnavailable(f"resposta inválida do sidecar: {exc}") from exc
    return {f["id"]: f for f in answer.get("arquivos", [])}
