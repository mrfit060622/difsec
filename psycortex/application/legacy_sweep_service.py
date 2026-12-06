"""PLANO-DIFSEC E4/E5, task 9 — the legacy sweep: a mandatory rule run over every `.sql` file of
the repository at one commit, its violations recorded as the initial technical debt.

Every procedure and every line counts as elemento_nao_tocado (nobody is changing it), so only
violations come out — no recommendations, no dynamic-SQL warnings — and each is stored with
severity `divida`. A rule about procedures only (OBR-01, alvo sql_proc) is reported per procedure;
one that also covers loose scripts (OBR-02) per file.

Stored in difsec.Achado with ExecucaoId NULL (no review behind it) and PrId `legado-<commit>`, plus
RegraVersao: traceable to the exact commit and rule version. Running the same sweep again
replaces its own rows only (SqlRuleCatalogRepository.replace_legacy_findings). It never touches a
review's findings and decides nothing: a review only reads the findings of its own ExecucaoId.
"""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from psycortex.application import diff_analysis_service, rule_catalog_service
from psycortex.container import get_repository_provider
from psycortex.domain.diff_context import ELEMENTO_NAO_TOCADO, CodeElement, is_ignored
from psycortex.domain.rule_catalog import AnalysisContext, AnalyzedFile, CatalogFinding, CatalogValidationError
from psycortex.infrastructure.parsing import analyzer_sidecar
from psycortex.infrastructure.parsing.analyzer_sidecar import SourceFile
from psycortex.infrastructure.parsing.source_decoding import decode_source, is_probably_binary
from psycortex.infrastructure.vcs import git_diff_reader as git

SEVERIDADE_LEGADO = "divida"


def legacy_pr_id(commit: str) -> str:
    return f"legado-{commit}"  # 47 characters: fits Achado.PrId VARCHAR(50)


@dataclass
class ProcedureRow:
    arquivo: str
    procedure: str
    linha_inicio: int
    linha_fim: int
    transacoes: int
    fora_do_try: int
    catch_sem_rollback: int

    @property
    def status(self) -> str:
        if not self.transacoes:
            return "sem_transacao"
        return "violacao" if self.fora_do_try or self.catch_sem_rollback else "ok"


@dataclass
class FileRow:
    arquivo: str
    procedures: int
    erros_parse: int


@dataclass
class SweepResult:
    regra_id: str
    regra_versao: int
    ref: str
    commit: str
    pr_id: str
    executado_em: datetime
    arquivos: int = 0
    procedures: list[ProcedureRow] = field(default_factory=list)
    arquivos_lidos: list[FileRow] = field(default_factory=list)
    por_procedure: bool = True
    findings: list[CatalogFinding] = field(default_factory=list)
    erros_parse: list[tuple[str, str]] = field(default_factory=list)
    gravado: bool = False
    removidos: int = 0


def _resolve(repository_path: Path, ref: str) -> str:
    for candidate in (ref, f"origin/{ref}"):
        result = git._run_git(["rev-parse", "--verify", f"{candidate}^{{commit}}"], cwd=repository_path)
        if result is not None and result.returncode == 0 and result.stdout:
            return result.stdout.strip()
    raise CatalogValidationError(f"a referência '{ref}' não existe em {repository_path}")


def sweep_legacy(repository_path: Path, ref: str, regra_id: str = "OBR-01", record: bool = True) -> SweepResult:
    repository_path = Path(repository_path)
    commit = _resolve(repository_path, ref)
    rule = next((r for r in rule_catalog_service.rules_in_force() if r.regra_id == regra_id), None)
    checker = rule_catalog_service.CHECKERS.get(regra_id)
    if rule is None or checker is None:
        raise CatalogValidationError(f"{regra_id} não está em vigor ou não tem verificador — nada a varrer")
    with get_repository_provider() as repos:
        ignored = diff_analysis_service.ignored_file_patterns(repos)

    paths = [
        p for p in git.list_files_at_ref(repository_path, commit)
        if p.lower().endswith(".sql") and not is_ignored(p, ignored)
    ]
    sources, contents = [], {}
    for i, path in enumerate(paths):
        data = git.read_blob(repository_path, commit, path)
        if data is None or is_probably_binary(data):
            continue
        contents[str(i)] = decode_source(data)
        sources.append(SourceFile(str(i), "sql", contents[str(i)]))
    answers = analyzer_sidecar.analyze(sources)

    result = SweepResult(
        regra_id=regra_id, regra_versao=rule.versao, ref=ref, commit=commit, pr_id=legacy_pr_id(commit),
        executado_em=datetime.now(timezone.utc).replace(tzinfo=None), arquivos=len(sources),
        por_procedure=list(rule.alvo) == ["sql_proc"],
    )
    contexto = AnalysisContext(pr_id=result.pr_id)
    for file_id, answer in sorted(answers.items(), key=lambda kv: paths[int(kv[0])]):
        path = paths[int(file_id)]
        for erro in answer.get("erros", []):
            result.erros_parse.append((path, f"linha {erro['linha']}: {erro['mensagem']}"))
        result.arquivos_lidos.append(FileRow(path, len(answer.get("procedures", [])), len(answer.get("erros", []))))
        elements = []
        for proc in answer.get("procedures", []):
            facts = proc.get("transacao") or {}
            transactions = facts.get("transacoes") or []
            elements.append(CodeElement(
                arquivo=path, nome=proc["nome_completo"], tipo="sql_proc", situacao=ELEMENTO_NAO_TOCADO,
                linha_inicio=proc["linha_inicio"], linha_fim=proc["linha_fim"], declaracao=proc["declaracao"],
                normalizado=proc["normalizado"], dados={"transacao": facts},
            ))
            result.procedures.append(ProcedureRow(
                arquivo=path, procedure=proc["nome_completo"], linha_inicio=proc["linha_inicio"], linha_fim=proc["linha_fim"],
                transacoes=len(transactions),
                fora_do_try=sum(1 for t in transactions if not t["dentro_try"]),
                catch_sem_rollback=sum(1 for t in transactions if t["dentro_try"] and not t["protegida"]),
            ))
        contexto.arquivos.append(AnalyzedFile(
            caminho=path, conteudo=contents[file_id], situacao=ELEMENTO_NAO_TOCADO, linguagem="sql",
            elementos=elements, arvore=answer,
        ))

    result.findings = [
        CatalogFinding(
            regra_id=regra_id, regra_versao=rule.versao, severidade=SEVERIDADE_LEGADO, arquivo=f.arquivo,
            mensagem=f.mensagem, situacao=ELEMENTO_NAO_TOCADO, linha=f.linha, elemento=f.elemento,
        )
        for f in checker.verificar(contexto, rule)
        if f.situacao == ELEMENTO_NAO_TOCADO
    ]
    if record:
        with get_repository_provider() as repos:
            result.removidos = repos.catalog.replace_legacy_findings(result.pr_id, regra_id, result.findings)
            repos.commit()
        result.gravado = True
    return result


# --- Reports -----------------------------------------------------------------------------------

def write_csv(result: SweepResult, path: Path) -> None:
    """One row per procedure, or per file for a rule that covers loose scripts (`;` and a BOM, so
    Excel in pt-BR opens it as is)."""
    if not result.por_procedure:
        _write_file_csv(result, path)
        return
    findings_by_proc = Counter((f.arquivo, f.elemento) for f in result.findings)
    with Path(path).open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, delimiter=";")
        writer.writerow([
            "arquivo", "procedure", "linha_inicio", "linha_fim", "transacoes", "fora_do_try",
            "catch_sem_rollback", "status", "achados", "regra", "regra_versao", "commit",
        ])
        for row in sorted(result.procedures, key=lambda r: (r.arquivo.lower(), r.linha_inicio)):
            writer.writerow([
                row.arquivo, row.procedure, row.linha_inicio, row.linha_fim, row.transacoes, row.fora_do_try,
                row.catch_sem_rollback, row.status, findings_by_proc[(row.arquivo, row.procedure)],
                result.regra_id, result.regra_versao, result.commit,
            ])


def _lines_by_file(result: SweepResult) -> dict[str, list[int]]:
    lines: dict[str, list[int]] = {}
    for f in result.findings:
        lines.setdefault(f.arquivo, []).append(f.linha or 0)
    return {arquivo: sorted(set(n)) for arquivo, n in lines.items()}


def _write_file_csv(result: SweepResult, path: Path) -> None:
    findings_by_file = Counter(f.arquivo for f in result.findings)
    lines = _lines_by_file(result)
    with Path(path).open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, delimiter=";")
        writer.writerow(["arquivo", "procedures", "erros_parse", "status", "achados", "linhas", "regra", "regra_versao", "commit"])
        for row in sorted(result.arquivos_lidos, key=lambda r: r.arquivo.lower()):
            achados = findings_by_file[row.arquivo]
            writer.writerow([
                row.arquivo, row.procedures, row.erros_parse, "violacao" if achados else "ok", achados,
                ",".join(str(n) for n in lines.get(row.arquivo, [])), result.regra_id, result.regra_versao, result.commit,
            ])


def _traceability(result: SweepResult, csv_name: str, detalhe: str) -> list[str]:
    return [
        "## Rastreabilidade",
        "",
        "| Item | Valor |",
        "| --- | --- |",
        f"| Referência | `{result.ref}` |",
        f"| Commit | `{result.commit}` |",
        f"| Regra | {result.regra_id}, versão {result.regra_versao} |",
        f"| Gravação | `difsec.Achado`, `PrId = {result.pr_id}`, `ExecucaoId` nulo, severidade `{SEVERIDADE_LEGADO}` "
        f"({'gravado: ' + str(len(result.findings)) + ' achado(s), ' + str(result.removidos) + ' da carga anterior substituído(s)' if result.gravado else 'não gravado'}) |",
        f"| {detalhe} | `{csv_name}` |",
        "",
    ]


def _write_file_markdown(result: SweepResult, path: Path, csv_name: str) -> None:
    by_file = Counter(f.arquivo for f in result.findings)
    lines_by_file = _lines_by_file(result)
    lines = [
        f"# DifSec — Dívida técnica inicial de {result.regra_id}",
        "",
        f"Varredura do legado (PLANO-DIFSEC, tarefa 9 da regra) em {result.executado_em:%d/%m/%Y %H:%M} UTC.",
        "",
        *_traceability(result, csv_name, "Detalhe por arquivo"),
        "Todo arquivo `.sql` (procedures e scripts avulsos) conta como `elemento_nao_tocado`: a varredura só "
        "registra dívida, não reprova nada e não entra em nenhum review (um review só lê os achados do próprio "
        "`ExecucaoId`).",
        "",
        "## Números",
        "",
        "| | Quantidade |",
        "| --- | ---: |",
        f"| Arquivos `.sql` lidos | {result.arquivos} |",
        f"| Arquivos com erro de parse | {len({a for a, _ in result.erros_parse})} |",
        f"| Arquivos com achado | {len(by_file)} |",
        f"| Achados de dívida gravados | {len(result.findings)} |",
        "",
        "## Arquivos com achado",
        "",
    ]
    if by_file:
        lines += ["| Arquivo | Achados | Linhas |", "| --- | ---: | --- |"]
        lines += [
            f"| `{arquivo}` | {n} | {', '.join(str(x) for x in lines_by_file[arquivo])} |"
            for arquivo, n in sorted(by_file.items(), key=lambda kv: kv[0].lower())
        ]
        lines += ["", "## Achados", ""]
        lines += [
            f"- `{f.arquivo}`, linha {f.linha}{' (' + f.elemento + ')' if f.elemento else ''}: {f.mensagem}"
            for f in sorted(result.findings, key=lambda f: (f.arquivo.lower(), f.linha or 0))
        ]
    else:
        lines.append("Nenhum.")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_markdown(result: SweepResult, path: Path, csv_name: str) -> None:
    if not result.por_procedure:
        _write_file_markdown(result, path, csv_name)
        return
    status = Counter(r.status for r in result.procedures)
    violating = [r for r in result.procedures if r.status == "violacao"]
    lines = [
        f"# DifSec — Dívida técnica inicial de {result.regra_id}",
        "",
        f"Varredura do legado (PLANO-DIFSEC E4, tarefa 9) em {result.executado_em:%d/%m/%Y %H:%M} UTC.",
        "",
        "## Rastreabilidade",
        "",
        "| Item | Valor |",
        "| --- | --- |",
        f"| Referência | `{result.ref}` |",
        f"| Commit | `{result.commit}` |",
        f"| Regra | {result.regra_id}, versão {result.regra_versao} |",
        f"| Gravação | `difsec.Achado`, `PrId = {result.pr_id}`, `ExecucaoId` nulo, severidade `{SEVERIDADE_LEGADO}` "
        f"({'gravado: ' + str(len(result.findings)) + ' achado(s), ' + str(result.removidos) + ' da carga anterior substituído(s)' if result.gravado else 'não gravado'}) |",
        f"| Detalhe por procedure | `{csv_name}` |",
        "",
        "Toda procedure conta como `elemento_nao_tocado`: a varredura só registra dívida, não reprova nada e "
        "não entra em nenhum review (um review só lê os achados do próprio `ExecucaoId`).",
        "",
        "## Números",
        "",
        "| | Quantidade |",
        "| --- | ---: |",
        f"| Arquivos `.sql` lidos | {result.arquivos} |",
        f"| Procedures | {len(result.procedures)} |",
        f"| Sem transação | {status['sem_transacao']} |",
        f"| Com transação, no padrão | {status['ok']} |",
        f"| Com violação | {status['violacao']} |",
        f"| Transações fora de BEGIN TRY | {sum(r.fora_do_try for r in result.procedures)} |",
        f"| Transações com CATCH sem ROLLBACK | {sum(r.catch_sem_rollback for r in result.procedures)} |",
        f"| Achados de dívida gravados | {len(result.findings)} |",
        "",
    ]
    if result.erros_parse:
        lines += [
            "## Arquivos com erro de parse",
            "",
            "As procedures desses arquivos podem não ter sido avaliadas.",
            "",
            *[f"- `{arquivo}`: {erro}" for arquivo, erro in result.erros_parse],
            "",
        ]
    lines += ["## Procedures com violação", ""]
    if violating:
        lines += ["| Arquivo | Procedure | Fora do TRY | CATCH sem ROLLBACK |", "| --- | --- | ---: | ---: |"]
        lines += [
            f"| `{r.arquivo}` | {r.procedure} | {r.fora_do_try} | {r.catch_sem_rollback} |"
            for r in sorted(violating, key=lambda r: (r.arquivo.lower(), r.linha_inicio))
        ]
    else:
        lines.append("Nenhuma.")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
