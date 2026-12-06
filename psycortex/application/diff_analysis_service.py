"""PLANO-DIFSEC E3 — reads a pull request's diff and builds the `ContextoAnalise` the rules run on
(domain/rule_catalog.py:AnalysisContext): which files changed, which were ignored, each hunk with
its lines mapped to elements, every procedure of a changed `.sql` classified against the target
version, and the new invocations of a changed `.cs`/`.vb`.

The "versão de destino" is the merge-base of the review's three-dot diff (Demand.base_commit),
the same comparison the reviewers read: what the target branch received after the PR branched off
is not the PR's change. Parsing is the .NET sidecar's job (infrastructure/parsing/
analyzer_sidecar.py); when it can't run, the context still has the files and hunks, without
elements, and says so in `avisos`.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from psycortex.container import get_repository_provider
from psycortex.domain.diff_context import (
    ELEMENTO_ALTERADO,
    ELEMENTO_NAO_TOCADO,
    ELEMENTO_NOVO,
    CodeElement,
    DiffHunk,
    NewCall,
    classify,
    element_at,
    file_situation,
    is_ignored,
    parse_hunks,
    procedure_key,
)
from psycortex.domain.rule_catalog import AnalysisContext, AnalyzedFile
from psycortex.infrastructure.db import catalog_seed_e2
from psycortex.infrastructure.parsing import analyzer_sidecar
from psycortex.infrastructure.parsing.analyzer_sidecar import AnalyzerUnavailable, SourceFile, language_of
from psycortex.infrastructure.parsing.source_decoding import decode_source, is_probably_binary
from psycortex.infrastructure.vcs import git_diff_reader as git

logger = logging.getLogger(__name__)

CONTEXT_LINES_KEY = "ContextoLinhasDiff"
IGNORED_FILES_KEY = "ArquivosIgnorados"

# A procedure missing from its own file in the target is looked for in the rest of the target
# tree (it may only have moved). Bounded: each candidate file is parsed.
_MAX_CANDIDATES_PER_PROCEDURE = 5
_MAX_CANDIDATES = 40


class DiffUnavailable(RuntimeError):
    """git couldn't list the change at all."""


# --- ConfiguracaoReview ------------------------------------------------------------------------

def _config_value(repos, key: str) -> str:
    value = repos.catalog.get_config(key)
    return value if value is not None else catalog_seed_e2.CONFIGURACAO_REVIEW[key]


def _patterns(raw: str) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        logger.error("ConfiguracaoReview.%s não é uma lista JSON — nenhum arquivo ignorado", IGNORED_FILES_KEY)
        return []
    return [str(p) for p in value if str(p).strip()] if isinstance(value, list) else []


def ignored_file_patterns(repos=None) -> list[str]:
    if repos is not None:
        return _patterns(_config_value(repos, IGNORED_FILES_KEY))
    with get_repository_provider() as own:
        return _patterns(_config_value(own, IGNORED_FILES_KEY))


def context_lines(repos) -> int:
    try:
        return max(0, int(_config_value(repos, CONTEXT_LINES_KEY)))
    except ValueError:
        return int(catalog_seed_e2.CONFIGURACAO_REVIEW[CONTEXT_LINES_KEY])


# --- Building the context ----------------------------------------------------------------------

@dataclass
class _Pending:
    """A changed file on its way to an AnalyzedFile."""

    changed: git.ChangedFile
    conteudo: str
    conteudo_destino: str | None
    hunks: list[DiffHunk]
    linguagem: str | None
    pr: dict | None = None
    destino: dict | None = None
    erros: list[str] = field(default_factory=list)


def _fallback_hunks(target: str | None, pr: str, context: int) -> list[DiffHunk]:
    """When git reads a file as binary (UTF-16 scripts, unless the repository says otherwise) its
    diff has no hunks; the same unified diff is computed here from the decoded text."""
    diff = difflib.unified_diff((target or "").splitlines(), pr.splitlines(), lineterm="", n=context)
    return parse_hunks("\n".join(diff))


def _parse_errors(answer: dict | None) -> list[str]:
    return [f"linha {e['linha']}, coluna {e['coluna']}: {e['mensagem']}" for e in (answer or {}).get("erros", [])]


def _declaration_regex(nome: str) -> str | None:
    if not re.fullmatch(r"[A-Za-z0-9_#$@]+", nome):
        return None
    name = re.escape(nome).replace("\\#", "#")
    return (
        r"(CREATE|ALTER)[[:space:]]+(OR[[:space:]]+ALTER[[:space:]]+)?PROC(EDURE)?[[:space:]]+"
        rf"([[\"]?[A-Za-z0-9_]+[]\"]?[.])?[[\"]?{name}[]\"]?([^A-Za-z0-9_#$@]|$)"
    )


def _find_moved_procedures(
    repository_path: Path, base_sha: str, wanted: dict[str, str], skip_paths: set[str],
) -> dict[str, tuple[str, str]]:
    """procedure key -> (normalized script, path) for procedures the target has in some other
    file. `wanted` is key -> bare name. git grep finds the declaration in text files; a file named
    after the procedure covers the UTF-16 ones git grep skips."""
    if not wanted:
        return {}
    by_stem: dict[str, list[str]] = {}
    for path in git.list_files_at_ref(repository_path, base_sha):
        pure = PurePosixPath(path)
        if pure.suffix.lower() == ".sql":
            by_stem.setdefault(pure.stem.casefold(), []).append(path)
    candidates: list[str] = []
    for nome in wanted.values():
        found = list(by_stem.get(nome.casefold(), []))
        regex = _declaration_regex(nome)
        if regex:
            found += git.grep_files_at_ref(repository_path, base_sha, regex, "*.sql") or []
        for path in [p for p in dict.fromkeys(found) if p not in skip_paths][:_MAX_CANDIDATES_PER_PROCEDURE]:
            if path not in candidates:
                candidates.append(path)
    candidates = candidates[:_MAX_CANDIDATES]

    sources = []
    for i, path in enumerate(candidates):
        data = git.read_blob(repository_path, base_sha, path)
        if data is not None and not is_probably_binary(data):
            sources.append(SourceFile(f"c{i}", "sql", decode_source(data)))
    found_at: dict[str, tuple[str, str]] = {}
    for file_id, answer in analyzer_sidecar.analyze(sources).items():
        path = candidates[int(file_id[1:])]
        for proc in answer.get("procedures", []):
            key = procedure_key(proc["nome_completo"])
            if key in wanted and key not in found_at:
                found_at[key] = (proc["normalizado"], path)
    return found_at


def _sql_elements(item: _Pending, moved: dict[str, tuple[str, str]], target_complete: bool) -> list[CodeElement]:
    target = {procedure_key(p["nome_completo"]): p["normalizado"] for p in (item.destino or {}).get("procedures", [])}
    added = [n for h in item.hunks for n in h.linhas_adicionadas]
    elements = []
    for proc in (item.pr or {}).get("procedures", []):
        key = procedure_key(proc["nome_completo"])
        arquivo_destino = None
        if key in target:
            situacao = classify(proc["normalizado"], target[key])
            arquivo_destino = item.changed.caminho_anterior
        elif key in moved:
            situacao = classify(proc["normalizado"], moved[key][0])
            arquivo_destino = moved[key][1]
        elif not target_complete:
            # The target version didn't parse: "not found" may just mean "not read".
            situacao = ELEMENTO_ALTERADO
        else:
            situacao = ELEMENTO_NOVO
        inicio, fim = proc["linha_inicio"], proc["linha_fim"]
        elements.append(CodeElement(
            arquivo=item.changed.caminho, nome=proc["nome_completo"], tipo="sql_proc", situacao=situacao,
            linha_inicio=inicio, linha_fim=fim, linhas_alteradas=[n for n in added if inicio <= n <= fim],
            declaracao=proc["declaracao"], normalizado=proc["normalizado"], arquivo_destino=arquivo_destino,
            dados={"transacao": proc.get("transacao") or {}},
        ))
    return elements


def _member_elements(item: _Pending) -> list[CodeElement]:
    """C#/VB members. They aren't normalized and compared like procedures (the plan asks that of
    `.sql` only): a member the target file doesn't have is new; otherwise it is changed when the
    diff adds a line inside it."""
    added = [n for h in item.hunks for n in h.linhas_adicionadas]
    target_names = {m["nome"].casefold() for m in (item.destino or {}).get("membros", [])}
    elements = []
    for member in (item.pr or {}).get("membros", []):
        inicio, fim = member["linha_inicio"], member["linha_fim"]
        linhas = [n for n in added if inicio <= n <= fim]
        if item.changed.status == "A" or (item.destino is not None and member["nome"].casefold() not in target_names):
            situacao = ELEMENTO_NOVO
        else:
            situacao = ELEMENTO_ALTERADO if linhas else ELEMENTO_NAO_TOCADO
        elements.append(CodeElement(
            arquivo=item.changed.caminho, nome=member["nome"], tipo=member["tipo"], situacao=situacao,
            linha_inicio=inicio, linha_fim=fim, linhas_alteradas=linhas,
        ))
    return elements


def _target_elements(item: _Pending) -> list[CodeElement]:
    """The target version's elements, only to name the element a removed line belonged to."""
    answer = item.destino or {}
    ranges = [(p["nome_completo"], p["linha_inicio"], p["linha_fim"]) for p in answer.get("procedures", [])]
    ranges += [(m["nome"], m["linha_inicio"], m["linha_fim"]) for m in answer.get("membros", [])]
    return [
        CodeElement(arquivo=item.changed.caminho_anterior or item.changed.caminho, nome=n, tipo="", situacao="", linha_inicio=a, linha_fim=b)
        for n, a, b in ranges
    ]


def _new_calls(item: _Pending, elements: list[CodeElement]) -> list[NewCall]:
    calls = []
    for inv in (item.pr or {}).get("invocacoes", []):
        owner = element_at(elements, inv["linha"])
        calls.append(NewCall(
            arquivo=item.changed.caminho, nome=inv["nome"], tipo=inv["tipo"], expressao=inv["expressao"],
            linha=inv["linha"], argumentos=list(inv["argumentos"]), elemento=owner.nome if owner else None,
        ))
    return calls


def _map_lines(hunks: list[DiffHunk], pr_elements: list[CodeElement], target_elements: list[CodeElement]) -> None:
    for hunk in hunks:
        for line in hunk.linhas:
            if line.tipo == "-":
                owner = element_at(target_elements, line.linha_antiga)
            else:
                owner = element_at(pr_elements, line.linha_nova)
            line.elemento = owner.nome if owner else None


def analyze_diff(
    repository_path: Path, base_sha: str, head_sha: str, *, context: int, ignored_patterns: list[str], pr_id: str = "",
) -> AnalysisContext:
    """E3: the whole ContextoAnalise for `base_sha` (the merge-base) -> `head_sha`."""
    repository_path = Path(repository_path)
    changed_files = git.read_name_status(repository_path, base_sha, head_sha)
    if changed_files is None:
        raise DiffUnavailable(f"não foi possível listar o diff {base_sha[:10]}..{head_sha[:10]} em {repository_path}")

    contexto = AnalysisContext(pr_id=pr_id)
    pending: list[_Pending] = []
    for changed in changed_files:
        if is_ignored(changed.caminho, ignored_patterns) or (
            changed.caminho_anterior and is_ignored(changed.caminho_anterior, ignored_patterns)
        ):
            contexto.arquivos_ignorados.append(changed.caminho)
            continue
        if changed.status == "D":
            contexto.arquivos_removidos.append(changed.caminho)
            continue
        data = git.read_blob(repository_path, head_sha, changed.caminho)
        if data is None:
            contexto.avisos.append(f"{changed.caminho}: não foi possível ler a versão do PR")
            continue
        if is_probably_binary(data):
            continue
        conteudo = decode_source(data)
        conteudo_destino = None
        if changed.status != "A":
            target_data = git.read_blob(repository_path, base_sha, changed.caminho_anterior or changed.caminho)
            conteudo_destino = decode_source(target_data) if target_data is not None else None
        file_diff = git.read_file_diff(repository_path, base_sha, head_sha, changed, context)
        hunks = parse_hunks(file_diff or "")
        if not hunks and conteudo != (conteudo_destino or ""):
            hunks = _fallback_hunks(conteudo_destino, conteudo, context)
        pending.append(_Pending(changed, conteudo, conteudo_destino, hunks, language_of(changed.caminho)))

    moved = _parse_all(repository_path, base_sha, pending, contexto)

    for item in pending:
        if item.linguagem == "sql":
            elements = _sql_elements(item, moved, target_complete=not _parse_errors(item.destino))
        elif item.linguagem in ("cs", "vb"):
            elements = _member_elements(item)
        else:
            elements = []
        _map_lines(item.hunks, elements, _target_elements(item))
        contexto.arquivos.append(AnalyzedFile(
            caminho=item.changed.caminho, conteudo=item.conteudo, situacao=file_situation(item.changed.status, elements),
            status=item.changed.status, caminho_anterior=item.changed.caminho_anterior, linguagem=item.linguagem,
            conteudo_destino=item.conteudo_destino, hunks=item.hunks, elementos=elements,
            chamadas_novas=_new_calls(item, elements) if item.linguagem in ("cs", "vb") else [],
            arvore=item.pr, erros_parse=_parse_errors(item.pr),
        ))
    return contexto


def _parse_all(
    repository_path: Path, base_sha: str, pending: list[_Pending], contexto: AnalysisContext,
) -> dict[str, tuple[str, str]]:
    """One sidecar call for every PR and target version (filling each item's `pr`/`destino`),
    then one more for the target files a missing procedure may have moved to — returned as
    _find_moved_procedures gives them."""
    sources = []
    for i, item in enumerate(pending):
        if item.linguagem is None:
            continue
        linhas = [n for h in item.hunks for n in h.linhas_adicionadas] if item.linguagem != "sql" else None
        sources.append(SourceFile(f"{i}:pr", item.linguagem, item.conteudo, linhas))
        if item.conteudo_destino is not None:
            sources.append(SourceFile(f"{i}:destino", item.linguagem, item.conteudo_destino, []))
    moved: dict[str, tuple[str, str]] = {}
    try:
        answers = analyzer_sidecar.analyze(sources)
        for i, item in enumerate(pending):
            item.pr, item.destino = answers.get(f"{i}:pr"), answers.get(f"{i}:destino")

        wanted: dict[str, str] = {}
        for item in pending:
            if item.linguagem != "sql" or _parse_errors(item.destino):
                continue
            own = {procedure_key(p["nome_completo"]) for p in (item.destino or {}).get("procedures", [])}
            for proc in (item.pr or {}).get("procedures", []):
                if procedure_key(proc["nome_completo"]) not in own:
                    wanted[procedure_key(proc["nome_completo"])] = proc["nome"]
        own_paths = {p.changed.caminho_anterior or p.changed.caminho for p in pending}
        moved = _find_moved_procedures(repository_path, base_sha, wanted, own_paths)
    except AnalyzerUnavailable as exc:
        logger.warning("análise do diff sem o sidecar de parse: %s", exc)
        contexto.avisos.append(f"sidecar de parse indisponível — arquivos sem classificação por elemento: {exc}")
    return moved


def analyze_snippet(caminho: str, conteudo: str) -> AnalysisContext:
    """A file that is entirely new — how a rule's catalog examples run (rule_catalog_service.
    validate_examples): every element is elemento_novo and every line is an added line."""
    linhas = conteudo.splitlines()
    hunk = parse_hunks(
        f"@@ -0,0 +1,{len(linhas)} @@\n" + "\n".join("+" + linha for linha in linhas)
    ) if linhas else []
    item = _Pending(git.ChangedFile("A", caminho), conteudo, None, hunk, language_of(caminho))
    contexto = AnalysisContext()
    if item.linguagem is not None:
        added = list(range(1, len(linhas) + 1)) if item.linguagem != "sql" else None
        try:
            item.pr = analyzer_sidecar.analyze([SourceFile("0:pr", item.linguagem, conteudo, added)]).get("0:pr")
        except AnalyzerUnavailable as exc:
            contexto.avisos.append(f"sidecar de parse indisponível: {exc}")
    if item.linguagem == "sql":
        elements = _sql_elements(item, {}, target_complete=True)
    elif item.linguagem in ("cs", "vb"):
        elements = _member_elements(item)
    else:
        elements = []
    _map_lines(item.hunks, elements, [])
    contexto.arquivos.append(AnalyzedFile(
        caminho=caminho, conteudo=conteudo, situacao=file_situation("A", elements), status="A",
        linguagem=item.linguagem, hunks=item.hunks, elementos=elements,
        chamadas_novas=_new_calls(item, elements) if item.linguagem in ("cs", "vb") else [],
        arvore=item.pr, erros_parse=_parse_errors(item.pr),
    ))
    return contexto
