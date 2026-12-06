"""File-level backup/restore/replace for a deploy's web-directory or Windows-Service-binaries
target. Backup is a real zip of the current directory's full content, taken before anything is
touched — restore_directory is its exact inverse (empty the destination, unzip the backup back
in), which is what makes revert_deployment possible at all for the file side of a deploy.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class FileOpResult:
    success: bool
    detail: str
    error: str | None = None
    backup_path: str | None = None


def backup_directory(source_dir: Path, backup_dir: Path, label: str) -> FileOpResult:
    source_dir = Path(source_dir)
    if not source_dir.is_dir():
        return FileOpResult(success=False, detail="", error=f"'{source_dir}' não existe ou não é um diretório.")

    backup_dir = Path(backup_dir)
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        archive_base = backup_dir / f"{label}-{stamp}"
        archive_path = shutil.make_archive(str(archive_base), "zip", root_dir=str(source_dir))
    except OSError as exc:
        return FileOpResult(success=False, detail="", error=str(exc))

    return FileOpResult(success=True, detail=f"Backup de '{source_dir}' salvo em '{archive_path}'.", backup_path=archive_path)


def restore_directory(backup_path: Path, destination_dir: Path) -> FileOpResult:
    backup_path = Path(backup_path)
    if not backup_path.is_file():
        return FileOpResult(success=False, detail="", error=f"Arquivo de backup '{backup_path}' não encontrado.")

    destination_dir = Path(destination_dir)
    try:
        if destination_dir.exists():
            shutil.rmtree(destination_dir)
        destination_dir.mkdir(parents=True, exist_ok=True)
        shutil.unpack_archive(str(backup_path), str(destination_dir), "zip")
    except (OSError, shutil.ReadError) as exc:
        return FileOpResult(success=False, detail="", error=str(exc))

    return FileOpResult(success=True, detail=f"'{destination_dir}' restaurado a partir de '{backup_path}'.")


def _has_any_file(path: Path) -> bool:
    return any(p.is_file() for p in path.rglob("*"))


def replace_directory(source_dir: Path, destination_dir: Path) -> FileOpResult:
    """Mirrors `source_dir` (the build's publish output) into `destination_dir` (the live web
    directory / service install path) — always call backup_directory on destination_dir first;
    this function does not take its own backup. Uses robocopy (Windows-native, handles files
    locked by a just-stopped process far more reliably than a plain Python copy) with /MIR
    (destination becomes an exact mirror of source, including deleting anything not in source)
    — deliberate: a stale file left behind in the destination is exactly the kind of drift a
    deploy is supposed to eliminate.

    Real incident (2026-09-22): `source_dir.is_dir()` alone isn't enough — an *empty* publish_dir
    (a build/copy step that silently produced nothing) still passes that check, and `/MIR` against
    an empty source deletes every file already in `destination_dir`, which is exactly what
    happened to a live IIS site. Refusing an empty source outright is a hard, unambiguous guard
    with no legitimate case it blocks: a real deploy always ships at least one file.
    """
    source_dir = Path(source_dir)
    destination_dir = Path(destination_dir)
    if not source_dir.is_dir():
        return FileOpResult(success=False, detail="", error=f"Diretório de origem '{source_dir}' não existe.")
    if not _has_any_file(source_dir):
        return FileOpResult(
            success=False,
            detail="",
            error=(
                f"Diretório de origem '{source_dir}' está vazio (0 arquivos) — recusando espelhar com /MIR, "
                f"que apagaria todo o conteúdo de '{destination_dir}'. Verifique se a etapa de build/cópia "
                "realmente gerou o artefato antes de tentar novamente."
            ),
        )

    destination_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(
            ["robocopy", str(source_dir), str(destination_dir), "/MIR", "/R:2", "/W:2"],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return FileOpResult(success=False, detail="", error=str(exc))

    # robocopy's own exit-code convention: 0-7 are all "succeeded" (bit flags for
    # copied/skipped/mismatched files), only >=8 is a real failure.
    if result.returncode >= 8:
        return FileOpResult(success=False, detail=result.stdout[-4000:], error=f"robocopy retornou código {result.returncode}.")
    return FileOpResult(success=True, detail=f"'{source_dir}' copiado para '{destination_dir}' (robocopy /MIR).")
