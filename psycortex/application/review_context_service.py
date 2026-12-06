"""PLANO-DIFSEC E7 — what a git-diff review sends to the model: only what changed and what matters,
and never the same hunk twice.

Behind ConfiguracaoReview.ContextoReduzidoE7 (off by default — the E7 is only turned on after the
golden-set comparison). When on, for each review, built once before its pipeline runs:
- the diff in the demand becomes only the hunks of the change (E3's ContextoAnalise, with
  ContextoLinhasDiff lines of context), each headed by the signature of the method/procedure that
  contains it; ignored files are already out (E3); a hunk this PR's review already saw
  (difsec.CacheHunk, keyed by PrId and the SHA-256 of the hunk's changed lines) is left out;
- the verification material no longer carries whole files: a changed procedure goes whole
  (normalized: trailing spaces and runs of blank lines removed), the files the diff only mentions
  go as the excerpts that mention its identifiers, and the precedent search stays as it is;
- the catalog rules' findings go in as facts already confirmed, with the instruction not to repeat
  them;
- if the estimate for the whole review passes OrcamentoTokensPr, the material is cut down in steps
  and the review is marked "PR grande demais".
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from psycortex.application import diff_analysis_service, review_material_service, rule_catalog_service
from psycortex.domain.diff_context import DiffHunk
from psycortex.domain.entities import Demand, Project
from psycortex.domain.rule_catalog import AnalysisContext, AnalyzedFile
from psycortex.infrastructure.context.secret_scanner import load_secret_patterns, redact_secret_content
from psycortex.infrastructure.context.sensitive_file_loader import is_sensitive_filename, load_sensitive_file_patterns

logger = logging.getLogger(__name__)

ATIVO_CONFIG_KEY = "ContextoReduzidoE7"
ORCAMENTO_CONFIG_KEY = "OrcamentoTokensPr"
# Every specialist and committee call of a review receives the same diff and material.
CHAMADAS_ESTIMADAS = 10
CHARS_POR_TOKEN = 3.5
_MAX_PROCEDURE_CHARS = 40_000
_MAX_PROCEDURES_TOTAL = 80_000
_MAX_REFERENCED_EXCERPT = 6_000
_MAX_REFERENCED_TOTAL = 30_000
_REDUCED_CONTEXT = 5
AVISO_PR_GRANDE = "PR grande demais"
_DIFF_MARKER = "\nDiff:\n"


def enabled(repos) -> bool:
    try:
        return (repos.catalog.get_config(ATIVO_CONFIG_KEY) or "").strip().lower() in ("true", "1", "sim")
    except Exception:  # noqa: BLE001 — unreadable configuration: today's behavior
        return False


def budget(repos) -> int:
    try:
        return max(0, int((repos.catalog.get_config(ORCAMENTO_CONFIG_KEY) or "0").strip()))
    except (TypeError, ValueError):
        return 0


def hunk_hash(path: str, hunk: DiffHunk) -> str:
    """Only the changed lines count: the same change keeps its hash when the lines around it move,
    and changing one line changes only the hash of the hunk that holds it."""
    changed = "\n".join(f"{line.tipo}{line.texto.rstrip()}" for line in hunk.linhas if line.tipo in "+-")
    return hashlib.sha256(f"{path}\n{changed}".encode("utf-8")).hexdigest()


def normalize_code(text: str) -> str:
    lines = [line.rstrip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if not line and out and not out[-1]:
            continue
        out.append(line)
    return "\n".join(out).strip("\n")


@dataclass
class ReducedReview:
    description: str
    material: str
    pr_id: str
    hunks: list[tuple[str, str]] = field(default_factory=list)  # (hash, path) of the hunks sent
    hunks_ja_revisados: int = 0
    avisos: list[str] = field(default_factory=list)
    tokens_estimados: int = 0


def _signature(arquivo: AnalyzedFile, hunk: DiffHunk) -> str:
    changed = hunk.linhas_adicionadas or [hunk.inicio_novo]
    element = arquivo.elemento_na_linha(changed[0])
    if element is None:
        return ""
    lines = arquivo.conteudo.splitlines()
    header = lines[element.linha_inicio - 1].strip() if 0 < element.linha_inicio <= len(lines) else ""
    return f"{element.tipo} {element.nome}" + (f" — {header[:160]}" if header else "")


def _trim(hunk: DiffHunk, context: int) -> list:
    """The hunk's lines with at most `context` unchanged lines around each change."""
    changed = [i for i, line in enumerate(hunk.linhas) if line.tipo in "+-"]
    keep = {j for i in changed for j in range(i - context, i + context + 1)}
    return [line for i, line in enumerate(hunk.linhas) if i in keep]


def _render_diff(files: list[tuple[AnalyzedFile, list[DiffHunk]]], context: int | None, short: set[str] = frozenset()) -> str:
    """`context` None keeps every context line E3 read; `short` names the files whose changed
    procedure already goes whole in the material — their hunks keep only _REDUCED_CONTEXT lines."""
    out: list[str] = []
    for arquivo, hunks in files:
        file_context = _REDUCED_CONTEXT if arquivo.caminho in short and context is None else context
        out.append(f"--- a/{arquivo.caminho_anterior or arquivo.caminho}\n+++ b/{arquivo.caminho}")
        for hunk in hunks:
            signature = _signature(arquivo, hunk)
            out.append(f"@@ -{hunk.inicio_antigo},{hunk.qtd_antiga} +{hunk.inicio_novo},{hunk.qtd_nova} @@" + (f" {signature}" if signature else ""))
            lines = hunk.linhas if file_context is None else _trim(hunk, file_context)
            out.extend(f"{line.tipo}{line.texto}" for line in lines)
    return "\n".join(out)


def _rule_facts(contexto: AnalysisContext) -> str:
    findings = [f for f in rule_catalog_service.check(contexto) if f.severidade != "divida"]
    if not findings:
        return ""
    items = [
        f"- [{f.regra_id}] {f.severidade} — {f.arquivo}" + (f":{f.linha}" if f.linha else "") + (f" ({f.elemento})" if f.elemento else "")
        + f": {f.mensagem}"
        for f in findings
    ]
    return (
        "### Fatos já confirmados pelas regras do catálogo\n"
        "As regras determinísticas do DifSec já encontraram e vão comunicar estes pontos ao revisor humano. "
        "Considere-os verdadeiros e **não os repita** como achado seu; use o seu tempo para o que as regras não cobrem.\n"
        + "\n".join(items)
    )


def _procedures(files: list[tuple[AnalyzedFile, list[DiffHunk]]]) -> list[tuple[str, str, str]]:
    """(header, normalized body, file) of each new/changed procedure a sent hunk touches."""
    sections, total = [], 0
    for arquivo, hunks in files:
        changed = {n for h in hunks for n in h.linhas_adicionadas}
        lines = arquivo.conteudo.splitlines()
        for element in arquivo.elementos:
            if element.tipo != "sql_proc" or element.situacao not in ("elemento_novo", "elemento_alterado"):
                continue
            if not any(element.contem(n) for n in changed):
                continue
            body = normalize_code("\n".join(lines[element.linha_inicio - 1:element.linha_fim]))
            if len(body) > _MAX_PROCEDURE_CHARS or total + len(body) > _MAX_PROCEDURES_TOTAL:
                continue
            total += len(body)
            sections.append((f"Procedure alterada, inteira e normalizada: {element.nome} ({arquivo.caminho}, a partir da linha {element.linha_inicio})", body, arquivo.caminho))
    return sections


def _referenced(repository_path: Path, commit: str, diff_text: str, changed: set[str]) -> list[tuple[str, str]]:
    identifiers = review_material_service._changed_line_identifiers(diff_text)
    names = Counter(identifiers)
    for name in review_material_service._hunk_context_identifiers(diff_text):
        names.setdefault(name, 0)
    if not names:
        return []
    sensitive = load_sensitive_file_patterns()
    ignored = review_material_service.ignored_file_patterns()
    paths = review_material_service._referenced_paths(names, review_material_service.list_files_at_ref(repository_path, commit), changed)
    sections, total = [], 0
    for path in paths:
        if is_sensitive_filename(Path(path).name, sensitive) or review_material_service.is_ignored(path, ignored):
            continue
        content = review_material_service.read_file_at_ref(repository_path, commit, path)
        if not content:
            continue
        excerpt = review_material_service._occurrences(content, identifiers or names)[:_MAX_REFERENCED_EXCERPT]
        if not excerpt or total + len(excerpt) > _MAX_REFERENCED_TOTAL:
            continue
        total += len(excerpt)
        sections.append((f"Arquivo não alterado, citado pelo diff — só os trechos que mencionam os identificadores da mudança: {path}", excerpt))
    return sections


def _material(commit: str, facts: str, precedents: str, procedures: list, referenced: list) -> str:
    parts = [facts] if facts else []
    if precedents:
        parts.append(
            "### Busca de precedente no repositório\nPara cada valor literal que esta mudança passa a atribuir, onde mais "
            "no repositório inteiro (no mesmo commit) o mesmo nome já recebe o mesmo valor, fora das linhas adicionadas:\n" + precedents
        )
    parts += [f"### {header}\n```\n{body}\n```" for header, body, *_ in [*procedures, *referenced]]
    if not parts:
        return ""
    return (
        f"Material de verificação (lido do repositório no commit {commit[:12]}). Não faz parte da mudança: serve para "
        "você conferir, antes de levantar uma dúvida, o que está fora do trecho alterado.\n\n" + "\n\n".join(parts)
    )


def _estimate(description: str, material: str) -> int:
    return int((len(description) + len(material)) / CHARS_POR_TOKEN * CHAMADAS_ESTIMADAS)


def prepare(repos, project: Project, demand: Demand, pr_id: str) -> ReducedReview | None:
    """None when the demand can't be reduced (not a git-diff review with both commits, or no local
    repository): the caller then keeps today's description and material."""
    repository_path = review_material_service._resolve_repository_path(project)
    if repository_path is None or not demand.base_commit or not demand.analyzed_commit or _DIFF_MARKER not in demand.description:
        return None
    ignored = diff_analysis_service.ignored_file_patterns(repos)
    contexto = diff_analysis_service.analyze_diff(
        repository_path, demand.base_commit, demand.analyzed_commit,
        context=diff_analysis_service.context_lines(repos), ignored_patterns=ignored, pr_id=pr_id,
    )
    sensitive = load_sensitive_file_patterns()
    contexto.arquivos = [a for a in contexto.arquivos if not is_sensitive_filename(Path(a.caminho).name, sensitive)]
    seen = repos.difsec.list_hunk_hashes(pr_id)

    files: list[tuple[AnalyzedFile, list[DiffHunk]]] = []
    sent: list[tuple[str, str]] = []
    skipped = 0
    for arquivo in contexto.arquivos:
        new = []
        for hunk in arquivo.hunks:
            h = hunk_hash(arquivo.caminho, hunk)
            if h in seen:
                skipped += 1
                continue
            new.append(hunk)
            sent.append((h, arquivo.caminho))
        if new:
            files.append((arquivo, new))

    patterns = load_secret_patterns()
    head = demand.description.split(_DIFF_MARKER, 1)[0]
    note = (f"\n\nRevisão incremental: {skipped} trecho(s) deste PR já revisado(s) num commit anterior "
            "não estão abaixo; revise só os trechos novos.") if skipped else ""

    procedures = _procedures(files)
    whole = {path for *_, path in procedures}

    def describe(context: int | None) -> str:
        diff_text, _ = redact_secret_content(_render_diff(files, context, whole), patterns) if files else ("", [])
        body = f"```diff\n{diff_text}\n```" if files else "(nenhum trecho novo desde a última revisão deste PR)"
        return f"{head}{note}{_DIFF_MARKER}{body}"

    description = describe(None)
    diff_only = _render_diff(files, None)
    facts = _rule_facts(AnalysisContext(arquivos=[a for a, _ in files], pr_id=pr_id)) if files else ""
    commit = demand.analyzed_commit
    precedents = review_material_service._precedent_search(
        repository_path, commit, diff_only, {a.caminho for a, _ in files}, sensitive,
    ) if files else ""
    referenced = _referenced(repository_path, commit, diff_only, {a.caminho for a, _ in files}) if files else []
    material = _material(commit, facts, precedents, procedures, referenced)

    avisos: list[str] = []
    limit = budget(repos)
    if limit and _estimate(description, material) > limit:
        # Step by step, the least useful first; the facts and the hunks themselves stay.
        for cut in ("referenced", "procedures", "context", "truncate"):
            if cut == "referenced":
                referenced = []
            elif cut == "procedures":
                procedures, whole = [], set()
                description = describe(None)
            elif cut == "context":
                description = describe(_REDUCED_CONTEXT)
            else:
                allowed = int(limit / CHAMADAS_ESTIMADAS * CHARS_POR_TOKEN) - len(material)
                description = description[:max(2_000, allowed)] + "\n... [diff truncado: PR grande demais] ...\n```"
            material = _material(commit, facts, precedents, procedures, referenced)
            if _estimate(description, material) <= limit:
                break
        avisos.append(AVISO_PR_GRANDE)
        description = description.replace(_DIFF_MARKER, (
            f"\n\nAviso: {AVISO_PR_GRANDE} — o contexto desta revisão foi resumido para caber no orçamento de "
            f"{limit} tokens por PR (OrcamentoTokensPr). Considere dividir o PR.{_DIFF_MARKER}"
        ), 1)

    reduced = ReducedReview(
        description=description, material=material, pr_id=pr_id, hunks=sent, hunks_ja_revisados=skipped,
        avisos=avisos, tokens_estimados=_estimate(description, material),
    )
    logger.info(
        "demand=%s E7: %s trecho(s) novo(s), %s já revisado(s), ~%s tokens estimados%s",
        demand.id, len(sent), skipped, reduced.tokens_estimados, f" ({', '.join(avisos)})" if avisos else "",
    )
    return reduced


def record_reviewed(repos, reduced: ReducedReview) -> None:
    """After the review ran: these hunks need no second look in this PR's later commits."""
    repos.difsec.add_hunks(reduced.pr_id, reduced.hunks)

