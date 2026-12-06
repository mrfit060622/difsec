"""PLANO-DIFSEC E3 — what a pull request touched, element by element, so the rules act only on new
or changed code and never on untouched legacy.

The pieces of `ContextoAnalise` (domain/rule_catalog.py:AnalysisContext): the diff's hunks with
every line mapped to the element that contains it, the classified elements (each procedure of a
`.sql`: elemento_novo / elemento_alterado / elemento_nao_tocado; each member of a `.cs`/`.vb`) and
the new invocations in C#/VB (chamada_nova). Pure logic — application/diff_analysis_service.py
reads git and runs the parsing sidecar.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

ELEMENTO_NOVO = "elemento_novo"
ELEMENTO_ALTERADO = "elemento_alterado"
ELEMENTO_NAO_TOCADO = "elemento_nao_tocado"
CHAMADA_NOVA = "chamada_nova"


# --- Ignored files (ConfiguracaoReview.ArquivosIgnorados) --------------------------------------

def is_ignored(path: str, patterns: list[str]) -> bool:
    """`bin/` (trailing slash): a folder of that name anywhere in the path. Anything else is a
    glob over the file name, or over the whole path when it has a slash. Case-insensitive, like
    the Windows checkouts the reviews read."""
    normalized = path.replace("\\", "/").strip("/").lower()
    parts = normalized.split("/")
    name = parts[-1]
    for raw in patterns:
        pattern = raw.replace("\\", "/").strip().lower()
        if not pattern:
            continue
        if pattern.endswith("/"):
            folder = pattern.strip("/")
            if "/" in folder:
                if normalized.startswith(folder + "/") or f"/{folder}/" in f"/{normalized}":
                    return True
            elif any(fnmatch.fnmatchcase(part, folder) for part in parts[:-1]):
                return True
        elif "/" in pattern:
            if fnmatch.fnmatchcase(normalized, pattern.lstrip("/")):
                return True
        elif fnmatch.fnmatchcase(name, pattern):
            return True
    return False


# --- Hunks -------------------------------------------------------------------------------------

@dataclass
class DiffLine:
    tipo: str  # "+", "-" or " "
    texto: str
    linha_antiga: int | None
    linha_nova: int | None
    # Name of the element containing the line: for "+"/" " in the PR version, for "-" in the
    # target version. None outside any element (a table script, a `using`).
    elemento: str | None = None


@dataclass
class DiffHunk:
    inicio_antigo: int
    qtd_antiga: int
    inicio_novo: int
    qtd_nova: int
    linhas: list[DiffLine] = field(default_factory=list)

    @property
    def linhas_adicionadas(self) -> list[int]:
        return [l.linha_nova for l in self.linhas if l.tipo == "+" and l.linha_nova is not None]

    @property
    def linhas_removidas(self) -> list[int]:
        return [l.linha_antiga for l in self.linhas if l.tipo == "-" and l.linha_antiga is not None]


_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_hunks(file_diff: str) -> list[DiffHunk]:
    """The `@@` hunks of one file's unified diff (headers before the first `@@` are skipped)."""
    hunks: list[DiffHunk] = []
    current: DiffHunk | None = None
    old = new = 0
    for raw in file_diff.splitlines():
        header = _HUNK_HEADER.match(raw)
        if header:
            old, new = int(header.group(1)), int(header.group(3))
            current = DiffHunk(
                old, int(header.group(2) or 1), new, int(header.group(4) or 1),
            )
            hunks.append(current)
            continue
        if current is None or raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        tipo, texto = (raw[:1] or " "), raw[1:].rstrip("\r")
        if tipo == "+":
            current.linhas.append(DiffLine("+", texto, None, new))
            new += 1
        elif tipo == "-":
            current.linhas.append(DiffLine("-", texto, old, None))
            old += 1
        elif tipo == " ":
            current.linhas.append(DiffLine(" ", texto, old, new))
            old += 1
            new += 1
    return hunks


# --- Elements ----------------------------------------------------------------------------------

@dataclass
class CodeElement:
    arquivo: str
    nome: str  # sql_proc: schema.nome; cs/vb: Tipo.Membro
    tipo: str  # sql_proc, metodo, construtor, propriedade, funcao_local
    situacao: str
    linha_inicio: int
    linha_fim: int
    # Lines of the PR version, inside the element, that the diff adds.
    linhas_alteradas: list[int] = field(default_factory=list)
    # sql_proc only: CREATE / ALTER / CREATE OR ALTER, and the script normalized by
    # Sql130ScriptGenerator (whitespace, comments, keyword case, brackets don't count).
    declaracao: str | None = None
    normalizado: str | None = None
    # sql_proc only: where the target version was found when it isn't the same file (moved).
    arquivo_destino: str | None = None
    # Facts the parsing sidecar extracted for the rules, so they never parse again — for a
    # sql_proc, `transacao` (E4, OBR-01: every BEGIN TRAN and its TRY/CATCH, XACT_ABORT, dynamic SQL).
    dados: dict = field(default_factory=dict)

    def contem(self, linha: int) -> bool:
        return self.linha_inicio <= linha <= self.linha_fim


@dataclass
class NewCall:
    """An invocation (or `new`) whose argument list opens on a line the diff adds."""

    arquivo: str
    nome: str
    tipo: str  # invocacao, criacao
    expressao: str
    linha: int
    argumentos: list[str] = field(default_factory=list)
    elemento: str | None = None
    situacao: str = CHAMADA_NOVA


def procedure_key(nome_completo: str) -> str:
    """SQL Server names are case-insensitive here (LegacyApp's collation)."""
    return nome_completo.casefold()


def classify(pr_normalized: str, target_normalized: str | None) -> str:
    """E3, task 4. `target_normalized` is the same procedure's normalized script in the target
    version, None when the target doesn't have it — which is also how a renamed procedure (old
    name removed, new name created) lands in elemento_novo (task 5)."""
    if target_normalized is None:
        return ELEMENTO_NOVO
    return ELEMENTO_NAO_TOCADO if pr_normalized == target_normalized else ELEMENTO_ALTERADO


def element_at(elements: list[CodeElement], linha: int) -> CodeElement | None:
    """The innermost element containing the line (a local function inside a method wins)."""
    containing = [e for e in elements if e.contem(linha)]
    return min(containing, key=lambda e: e.linha_fim - e.linha_inicio) if containing else None


def file_situation(status: str, elements: list[CodeElement]) -> str:
    """One situation for the whole file, for a checker that doesn't look at elements: the most
    demanding of its elements; a file without elements is new when added, changed otherwise."""
    situations = {e.situacao for e in elements}
    for situacao in (ELEMENTO_NOVO, ELEMENTO_ALTERADO, ELEMENTO_NAO_TOCADO):
        if situacao in situations:
            return situacao
    return ELEMENTO_NOVO if status == "A" else ELEMENTO_ALTERADO
