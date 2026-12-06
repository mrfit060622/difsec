"""Builds the "material de verificação" a git-diff review's specialists and Committee members get
alongside the diff: the changed files in full, and the files that define what the diff only
mentions by name (a stored procedure it calls, a table's script).

Why this exists (real incident, PR 11031 / ExecutaSerasa.cs, 2026-10-13): reviewers have no tool
to open a file — every call is a single text completion (claude_sdk/claude_bridge.py runs with
`tools=[]`; the API providers have none either) — and the only repository content they ever saw
was the diff itself. Two specialists blocked that review on doubts whose answer sat one file away:
a parameter type "precisando de confirmação" that PR_ADAPP_ARQUIVOS.sql's own signature already
declared, and a value "sem documentação" the same file already used outside the changed hunk.
Telling a reviewer to "verify before raising a doubt" (infrastructure/llm/prompt_builder.py) only
means something if what it needs to verify against is actually in front of it — this is that.

Read at the demand's pinned `analyzed_commit`, never a branch tip, through the same sensitive-
filename exclusion and content-level secret redaction a diff already goes through. Best-effort by
contract: anything that can't be read is simply left out, and a demand with nothing to add (not a
git-diff review, commit not available locally) gets an empty string — never an error.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path, PurePosixPath

from psycortex.application.diff_analysis_service import ignored_file_patterns
from psycortex.container import get_repository_source
from psycortex.domain.diff_context import is_ignored
from psycortex.domain.entities import Demand, Project
from psycortex.infrastructure.context.sensitive_file_loader import is_sensitive_filename, load_sensitive_file_patterns
from psycortex.infrastructure.vcs.git_diff_reader import grep_at_ref, list_files_at_ref, read_file_at_ref

logger = logging.getLogger(__name__)

# Sized against the real incident application/code_review_service.py documents (a ~817,000-char
# prompt made most specialists fail outright): the whole block stays well under a fifth of that.
_MAX_TOTAL_CHARS = 140_000
_MAX_FULL_FILE_CHARS = 60_000
_MAX_REFERENCED_FILES = 8
_MAX_REFERENCED_FILE_CHARS = 20_000
_MAX_PATHS_PER_IDENTIFIER = 2
# A changed file too big to include whole is reduced to the lines that mention what the diff
# touches (plus a little context) — the "does this value/pattern already exist elsewhere in the
# file?" question is exactly a search for those names.
_MAX_OCCURRENCE_LINES = 400
_OCCURRENCE_CONTEXT_LINES = 2
_MAX_OCCURRENCES_PER_IDENTIFIER = 40
_MAX_LINE_CHARS = 240

_IDENTIFIER_PATTERN = re.compile(r"@?[A-Za-z_][A-Za-z0-9_]{3,}")
_MIN_FILE_STEM_CHARS = 6
# A code-like literal (a number, or a quoted token with no spaces) given to a name of its own.
# Deliberately not a member access (`.Value = "..."` says nothing about which value this is) and
# not free text (a description string never has a "precedent", and reporting "none found" for
# one would manufacture exactly the false doubt this module exists to remove).
_LITERAL_ASSIGNMENT_PATTERN = re.compile(
    r"(?<![\w.@])(@?[A-Za-z_][A-Za-z0-9_]{3,})\s*(?:==|=|:)\s*('[A-Za-z0-9_.-]{1,30}'|\"[A-Za-z0-9_.-]{1,30}\"|-?\d+(?:\.\d+)?)(?![\w.])"
)
_MAX_PRECEDENT_SEARCHES = 6
_MAX_PRECEDENT_EXAMPLES = 5
_SOURCE_SUFFIXES = {".sql", ".cs", ".vb", ".py", ".java", ".ts", ".tsx", ".js", ".jsx", ".go", ".proto"}


def _changed_line_identifiers(diff_text: str) -> Counter[str]:
    """Identifiers on the diff's added/removed lines only — context lines aren't what changed."""
    identifiers: Counter[str] = Counter()
    for line in diff_text.splitlines():
        if line[:1] in "+-" and not line.startswith(("+++", "---")):
            identifiers.update(_IDENTIFIER_PATTERN.findall(line[1:]))
    return identifiers


def _hunk_context_identifiers(diff_text: str) -> Counter[str]:
    """Identifiers on the unchanged lines a hunk carries around the change. The object a changed
    line belongs to is often named there, not on the line itself: `exec PR_ADAPP_FASES_INTEGRACOES`
    opens a statement three lines above the parameter the diff actually edits."""
    identifiers: Counter[str] = Counter()
    for line in diff_text.splitlines():
        if line.startswith(" "):
            identifiers.update(_IDENTIFIER_PATTERN.findall(line[1:]))
    return identifiers


def _new_literal_assignments(diff_text: str) -> list[tuple[str, str]]:
    """(name, literal) for each `name = <number or quoted string>` an added line carries and no
    removed line already had — the values this change brings in."""
    added: list[tuple[str, str]] = []
    removed: set[tuple[str, str]] = set()
    for line in diff_text.splitlines():
        if line.startswith(("+++", "---")) or line[:1] not in ("+", "-"):
            continue
        pairs = [(name, value.strip("'\"")) for name, value in _LITERAL_ASSIGNMENT_PATTERN.findall(line[1:])]
        if line[0] == "-":
            removed.update(pairs)
        else:
            added.extend(pair for pair in pairs if pair not in added)
    return [pair for pair in added if pair not in removed][:_MAX_PRECEDENT_SEARCHES]


def _precedent_search(repository_path: Path, commit: str, diff_text: str, changed_files: set[str], sensitive_patterns) -> str:
    """For each value the change brings in: where else in the whole repository the same name
    already receives the same value. "Zero" is the evidence a reviewer otherwise has no way to
    get — and what separates a value that follows an existing convention from one invented here."""
    added_lines = {line[1:].strip() for line in diff_text.splitlines() if line.startswith("+") and not line.startswith("+++")}
    blocks: list[str] = []
    for name, value in _new_literal_assignments(diff_text):
        # POSIX ERE (git grep -E): no \s, no \b.
        # Without the "@": a column or variable of the same name holding the value is precedent too.
        regex = rf"{re.escape(name.lstrip('@'))}[[:space:]]*(=|==|:)[[:space:]]*['\"]?{re.escape(value)}([^0-9A-Za-z_.]|$)"
        matches = grep_at_ref(repository_path, commit, regex)
        if matches is None:
            continue
        elsewhere = [
            (path, number, text) for path, number, text in matches
            if not (path in changed_files and text.strip() in added_lines)
            and not is_sensitive_filename(Path(path).name, sensitive_patterns)
        ]
        header = f"`{name} = {value}`: "
        if not elsewhere:
            blocks.append(header + "nenhuma outra ocorrência no repositório inteiro. Este valor só existe na linha adicionada por esta mudança.")
            continue
        examples = "\n".join(f"  {path}:{number}: {text.strip()[:_MAX_LINE_CHARS]}" for path, number, text in elsewhere[:_MAX_PRECEDENT_EXAMPLES])
        files = len({path for path, _number, _text in elsewhere})
        blocks.append(header + f"{len(elsewhere)} outra(s) ocorrência(s) em {files} arquivo(s) do repositório. Exemplos:\n{examples}")
    return "\n".join(blocks)


def _diff_text_of(demand: Demand) -> str:
    """The diff as embedded in the demand text by application/code_review_service.py."""
    match = re.search(r"```diff\n(.*?)\n```", demand.description or "", re.DOTALL)
    return match.group(1) if match else ""


def _occurrences(content: str, identifiers: Counter[str]) -> str:
    lines = content.splitlines()
    hits_by_identifier: list[list[int]] = []
    for identifier in identifiers:
        pattern = re.compile(rf"(?<![A-Za-z0-9_@]){re.escape(identifier)}(?![A-Za-z0-9_])")
        hits = [index for index, line in enumerate(lines) if pattern.search(line)]
        # Something all over the file (a keyword, a ubiquitous type) locates nothing.
        if hits and len(hits) <= _MAX_OCCURRENCES_PER_IDENTIFIER:
            hits_by_identifier.append(hits)
    # Rarest first: when the line budget runs out, what's dropped is the most common names, never
    # whatever happens to sit at the end of the file.
    wanted: set[int] = set()
    for hits in sorted(hits_by_identifier, key=len):
        window = {
            line for index in hits
            for line in range(max(0, index - _OCCURRENCE_CONTEXT_LINES), min(len(lines), index + _OCCURRENCE_CONTEXT_LINES + 1))
        }
        if len(wanted | window) > _MAX_OCCURRENCE_LINES:
            break
        wanted |= window
    output: list[str] = []
    previous = None
    for index in sorted(wanted):
        if previous is not None and index != previous + 1:
            output.append("...")
        output.append(f"{index + 1}: {lines[index][:_MAX_LINE_CHARS]}")
        previous = index
    return "\n".join(output)


def _referenced_paths(identifiers: Counter[str], tree: list[str], changed_files: set[str]) -> list[str]:
    """Files whose own name is an identifier the diff's changed lines mention (`PR_ADAPP_ARQUIVOS`
    -> `.../PR_ADAPP_ARQUIVOS.sql`), most-mentioned first."""
    by_stem: dict[str, list[str]] = {}
    for path in tree:
        pure = PurePosixPath(path)
        if pure.suffix.lower() in _SOURCE_SUFFIXES:
            by_stem.setdefault(pure.stem.lower(), []).append(path)
    paths: list[str] = []
    # Only names shaped like this repository's own objects (`PR_ADAPP_ARQUIVOS`,
    # `TRG_ADAPP_CONTRAPARTES_WEBHOOK`): an ordinary word on a changed line ("Arquivo", "tables")
    # matches some unrelated file of the same name far more often than a real definition.
    object_names = [(name, count) for name, count in identifiers.most_common() if "_" in name.strip("_@")]
    for identifier, count in object_names:
        stem = identifier.lstrip("@").lower()
        if len(stem) < _MIN_FILE_STEM_CHARS:
            continue
        # The database script is the definition; a name only seen in the hunk's context (count 0)
        # gets that one file, not every wrapper of the same name.
        candidates = sorted(by_stem.get(stem, []), key=lambda path: not path.lower().endswith(".sql"))
        for path in candidates[: _MAX_PATHS_PER_IDENTIFIER if count else 1]:
            if path not in changed_files and path not in paths:
                paths.append(path)
        if len(paths) >= _MAX_REFERENCED_FILES:
            break
    return paths[:_MAX_REFERENCED_FILES]


def _resolve_repository_path(project: Project) -> Path | None:
    # Same precedence (and same reason) as application/code_review_service.py:
    # _resolve_repository_path — the app-managed github_repo cache is a depth-1 clone that
    # usually doesn't even contain the commit under review.
    if project.repository_path and Path(project.repository_path).is_dir():
        return Path(project.repository_path)
    local_path = get_repository_source().fetch_local_path(project)
    return Path(local_path) if local_path else None


def build_review_material(project: Project, demand: Demand, changed_files: list[str]) -> str:
    if not demand.analyzed_commit or not changed_files or not demand.consult_repository:
        return ""
    repository_path = _resolve_repository_path(project)
    if repository_path is None:
        return ""

    commit = demand.analyzed_commit
    sensitive_patterns = load_sensitive_file_patterns()
    # PLANO-DIFSEC E3: ConfiguracaoReview.ArquivosIgnorados never reach a reviewer.
    ignored_patterns = ignored_file_patterns()
    changed_files = [f for f in changed_files if not is_ignored(f, ignored_patterns)]
    diff_text = _diff_text_of(demand)
    identifiers = _changed_line_identifiers(diff_text)
    sections: list[str] = []
    remaining = _MAX_TOTAL_CHARS

    def add(header: str, body: str) -> None:
        nonlocal remaining
        if body and len(body) <= remaining:
            sections.append(f"### {header}\n```\n{body}\n```")
            remaining -= len(body)

    for file_path in changed_files:
        if is_sensitive_filename(Path(file_path).name, sensitive_patterns):
            continue
        content = read_file_at_ref(repository_path, commit, file_path)
        if content is None:
            continue
        if len(content) <= min(_MAX_FULL_FILE_CHARS, remaining):
            add(f"Arquivo alterado, conteúdo completo: {file_path}", content)
        else:
            add(
                f"Arquivo alterado, grande demais para vir inteiro ({len(content.splitlines())} linhas): {file_path}\n"
                "Abaixo, todas as linhas do arquivo (com o número da linha e um pouco de contexto) que mencionam "
                "os identificadores tocados pelo diff. Um identificador que não aparece aqui fora do trecho "
                "alterado não ocorre em nenhum outro ponto do arquivo, a menos que seja comum demais para listar "
                f"(mais de {_MAX_OCCURRENCES_PER_IDENTIFIER} ocorrências).",
                _occurrences(content, identifiers),
            )

    precedents = _precedent_search(repository_path, commit, diff_text, set(changed_files), sensitive_patterns)
    if precedents:
        sections.insert(0, (
            "### Busca de precedente no repositório\n"
            "Para cada valor literal que esta mudança passa a atribuir, onde mais no repositório inteiro (no mesmo "
            "commit) o mesmo nome já recebe o mesmo valor, fora das linhas adicionadas por esta mudança:\n" + precedents
        ))
        remaining -= len(precedents)

    # Changed-line names first; the hunk's own context only fills what's left of the file budget.
    object_names = Counter(identifiers)
    for name in _hunk_context_identifiers(diff_text):
        object_names.setdefault(name, 0)
    if object_names:
        referenced = _referenced_paths(object_names, list_files_at_ref(repository_path, commit), set(changed_files))
        for file_path in referenced:
            if is_sensitive_filename(Path(file_path).name, sensitive_patterns) or is_ignored(file_path, ignored_patterns):
                continue
            content = read_file_at_ref(repository_path, commit, file_path)
            if content is None:
                continue
            if len(content) > _MAX_REFERENCED_FILE_CHARS:
                content = content[:_MAX_REFERENCED_FILE_CHARS] + "\n... [arquivo truncado por tamanho] ..."
            add(f"Arquivo não alterado, citado pelo diff (definição de um objeto que o diff usa): {file_path}", content)

    if not sections:
        return ""
    logger.info("demand=%s review material: %s seção(ões), %s chars", demand.id, len(sections), _MAX_TOTAL_CHARS - remaining)
    return (
        f"Material de verificação (lido do repositório no commit {commit[:12]}, o mesmo commit do diff acima). "
        "Não faz parte da mudança: serve para você conferir, antes de levantar uma dúvida, o que está fora do "
        "trecho alterado.\n\n" + "\n\n".join(sections)
    )
