"""`difsec` command line — PLANO-DIFSEC's operational commands (E1: review baseline and golden
set). Installed as the `difsec` console script (pyproject.toml); also runnable as
`python -m psycortex.interface.cli`.

    difsec baseline registrar                 backfill difsec.ExecucaoReview from history
    difsec baseline relatorio [--saida F]     baseline numbers (Markdown)
    difsec golden candidatos --saida F        mine candidate cases from the repository history
    difsec golden importar F                  load curated cases into the golden set
    difsec golden status                      cases per mandatory category
    difsec golden run [--modo M]              review the golden set, record recall/precision
    difsec golden comparar ID1 ID2            item-by-item difference between two runs
    difsec catalogo listar                    rules, version and status (E2)
    difsec catalogo exportar --saida F        the whole catalog as JSON
    difsec catalogo importar F --por N --motivo M   bring an exported catalog into this environment
    difsec catalogo varrer-legado [--ref R]   a rule over every .sql file: initial technical debt (E4, E5)
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import date
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from psycortex.application import (
    golden_set_service,
    legacy_sweep_service,
    review_baseline_service,
    review_outcome_service,
    rule_catalog_service,
)
from psycortex.container import get_repository_provider
from psycortex.domain.rule_catalog import CatalogPermissionError, CatalogValidationError

DEFAULT_PROJECT = "default"


def _difsec_version() -> str:
    try:
        return f"psycortex-{version('psycortex')}"
    except PackageNotFoundError:
        return "psycortex-dev"


def _repo_path(args: argparse.Namespace) -> Path:
    if getattr(args, "repo", None):
        return Path(args.repo)
    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(args.projeto)
    if project is None or not project.repository_path:
        raise SystemExit(f"projeto '{args.projeto}' sem repository_path — passe --repo")
    return Path(project.repository_path)


def _fmt_int(value: float) -> str:
    return f"{value:,.0f}".replace(",", ".")


def baseline_report_markdown(baseline: review_baseline_service.Baseline) -> str:
    first = baseline.primeiro_review.strftime("%d/%m/%Y") if baseline.primeiro_review else "—"
    last = baseline.ultimo_review.strftime("%d/%m/%Y") if baseline.ultimo_review else "—"
    decisions = "\n".join(f"| {k} | {v} |" for k, v in sorted(baseline.por_decisao.items())) or "| — | 0 |"
    models = "\n".join(f"| {k} | {v} |" for k, v in sorted(baseline.por_modelo.items())) or "| — | 0 |"
    return f"""## Números da linha de base

Período: {first} a {last} · {baseline.reviews} review(s) de PR · demandas {", ".join(f"#{d}" for d in baseline.demandas) or "—"}

| Métrica | Valor |
| --- | --- |
| Tokens médios por PR (entrada + saída) | {_fmt_int(baseline.tokens_medios_por_pr)} |
| Tokens de entrada médios por PR | {_fmt_int(baseline.tokens_entrada_medios_por_pr)} |
| Tokens de saída médios por PR | {_fmt_int(baseline.tokens_saida_medios_por_pr)} |
| Chamadas de agente médias por PR | {baseline.chamadas_medias_por_pr:.1f} |
| Duração média até a decisão | {baseline.duracao_media_ms / 60000:.1f} min |
| PRs bloqueados (pararam para decisão humana) | {baseline.percentual_bloqueados:.0f}% |

Decisão (mapeada do veredito do comitê):

| Decisão | PRs |
| --- | --- |
{decisions}

Chamadas por modelo:

| Modelo | Chamadas |
| --- | --- |
{models}
"""


def golden_run_markdown(summary) -> str:
    rows = "\n".join(
        f"| {r.caso_id} | {r.esperados_encontrados}/{r.esperados} | {r.reportados_corretos}/{r.reportados} | {r.erro or ''} |"
        for r in summary.resultados
    )
    return (
        f"Execução #{summary.golden_execucao_id} · modo {summary.modo} · {summary.versao_difsec}\n\n"
        f"Recall {summary.recall} · Precisão {summary.precisao}\n\n"
        f"| Caso | Esperados encontrados | Reportados corretos | Erro |\n| --- | --- | --- | --- |\n{rows}\n"
    )


def cmd_baseline_registrar(args: argparse.Namespace) -> int:
    recorded = review_baseline_service.backfill_review_executions()
    print(f"{len(recorded)} review(s) registrado(s) em difsec.ExecucaoReview: {', '.join(f'#{d}' for d in recorded) or '—'}")
    return 0


def cmd_baseline_relatorio(args: argparse.Namespace) -> int:
    text = baseline_report_markdown(review_baseline_service.compute_baseline())
    if args.saida:
        Path(args.saida).write_text(text, encoding="utf-8")
        print(f"relatório gravado em {args.saida}")
    else:
        print(text)
    return 0


def cmd_golden_candidatos(args: argparse.Namespace) -> int:
    repo = _repo_path(args)
    print("garimpando procedures e scripts .sql…", file=sys.stderr)
    candidates = golden_set_service.mine_sql_candidates(repo, max_commits=args.max_commits, per_category=args.por_categoria)
    print("garimpando segredos…", file=sys.stderr)
    candidates += golden_set_service.mine_secret_candidates(repo, limit=args.por_categoria)
    print("garimpando bugs do Azure Boards…", file=sys.stderr)
    bugs, reason = golden_set_service.mine_bug_candidates(repo, args.projeto, limit=args.bugs)
    candidates += bugs
    payload = {
        "gerado_em": date.today().isoformat(),
        "repositorio": str(repo),
        "instrucoes": (
            "Revise cada caso: marque \"incluir\": false nos que não servem e corrija \"esperados\" "
            "(arquivo, linha, regra_id ou null quando só a IA acharia). Depois: difsec golden importar <este arquivo>."
        ),
        "observacao_bugs": reason,
        "casos": candidates,
    }
    Path(args.saida).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    counts = {c: 0 for c in golden_set_service.CATEGORIES}
    for c in candidates:
        counts[c["categoria"]] += 1
    print(f"{len(candidates)} candidato(s) em {args.saida}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    if reason:
        print(f"bugs do Azure Boards: {reason}")
    return 0


def cmd_golden_importar(args: argparse.Namespace) -> int:
    cases = golden_set_service.load_cases_file(Path(args.arquivo))
    imported, skipped = golden_set_service.import_cases(_repo_path(args), cases)
    print(f"{imported} caso(s) importado(s), {skipped} já existente(s)")
    return cmd_golden_status(args)


def cmd_golden_status(args: argparse.Namespace) -> int:
    with get_repository_provider() as repos:
        cases = repos.difsec.list_golden_cases()
    counts = golden_set_service.coverage(cases)
    print(f"golden set: {len(cases)} caso(s), {sum(len(c.esperados) for c in cases)} achado(s) esperado(s)")
    for category, label in golden_set_service.CATEGORIES.items():
        print(f"  {category:<20} {counts.get(category, 0):>3}  {label}")
    return 0


def cmd_golden_run(args: argparse.Namespace) -> int:
    summary = golden_set_service.run_golden_set(
        _repo_path(args), args.modo, args.versao or _difsec_version(), project_slug=args.projeto,
        caso_ids=set(args.caso or []) or None,
    )
    print(golden_run_markdown(summary))
    return 1 if any(r.erro for r in summary.resultados) else 0


def cmd_golden_comparar(args: argparse.Namespace) -> int:
    with get_repository_provider() as repos:
        first = repos.difsec.list_golden_results(args.primeira)
        second = repos.difsec.list_golden_results(args.segunda)
    if not first or not second:
        print("execução sem resultados — confira os ids")
        return 2
    differences = golden_set_service.compare_runs(first, second)
    if differences:
        print("\n".join(differences))
        return 1
    print(f"execuções #{args.primeira} e #{args.segunda} idênticas: {len(first)} caso(s), mesmos achados em cada um")
    return 0


def cmd_catalogo_listar(args: argparse.Namespace) -> int:
    for rule in rule_catalog_service.list_rules():
        checker = "com verificador" if rule.regra_id in rule_catalog_service.CHECKERS else "sem verificador"
        print(f"{rule.regra_id:<14} v{rule.versao:<3} {rule.status:<9} {checker:<16} {rule.nome}")
    return 0


def cmd_catalogo_exportar(args: argparse.Namespace) -> int:
    payload = rule_catalog_service.export_catalog()
    Path(args.saida).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(payload['regras'])} regra(s) exportada(s) para {args.saida}")
    return 0


def cmd_catalogo_importar(args: argparse.Namespace) -> int:
    payload = json.loads(Path(args.arquivo).read_text(encoding="utf-8"))
    items = rule_catalog_service.import_catalog(payload, args.por, args.motivo)
    for item in items:
        print(f"{item.regra_id:<14} {item.resultado:<12} v{item.versao}" + (f"  {item.detalhe}" if item.detalhe else ""))
    return 1 if any(i.resultado == "rascunho" for i in items) else 0


def cmd_catalogo_varrer_legado(args: argparse.Namespace) -> int:
    result = legacy_sweep_service.sweep_legacy(_repo_path(args), args.ref, args.regra, record=not args.sem_gravar)
    relatorio = Path(args.relatorio or f"docs/DIVIDA-{args.regra.replace('-', '')}.md")
    planilha = relatorio.with_suffix(".csv")
    legacy_sweep_service.write_csv(result, planilha)
    legacy_sweep_service.write_markdown(result, relatorio, planilha.name)
    if result.por_procedure:
        violating = sum(1 for r in result.procedures if r.status == "violacao")
        lidos = f"{len(result.procedures)} procedure(s), {violating} com violação"
    else:
        lidos = f"{result.arquivos} arquivo(s), {len({f.arquivo for f in result.findings})} com achado"
    print(
        f"{args.regra} v{result.regra_versao} em {result.commit[:10]} ({args.ref}): {lidos}, "
        f"{len(result.findings)} achado(s) de dívida"
        + (f" gravados como {result.pr_id} ({result.removidos} substituído(s))" if result.gravado else " (não gravados)")
    )
    print(f"relatório: {relatorio} · por {'procedure' if result.por_procedure else 'arquivo'}: {planilha}")
    return 0


def _print_outcome(outcome: dict) -> None:
    contagem = ", ".join(f"{k}: {v}" for k, v in outcome["contagem"].items())
    print(f"PR {outcome['pr_id']} · commit {outcome['commit'][:10]} · ExecucaoId {outcome['execucao_id']}")
    print(f"recomendação técnica (não é decisão): {outcome['recomendacao_tecnica']}")
    print(f"achados: {contagem}; supressões pendentes: {outcome['supressoes_pendentes']}")
    for f in outcome["achados"]:
        alvo = f["elemento"] or f["arquivo"] or "(PR)"
        extra = " [suprimido]" if f["suprimido_por"] else (" [supressão pendente]" if f["supressao_pendente"] else "")
        print(f"  {f['origem']:<5} {f['regra_id'] or '-':<14} {f['severidade']:<14} {alvo} linha {f['linha'] or '-'}{extra}")
    decisao = outcome["decisao_humana"] or "aguardando a decisão humana no PsyCortex"
    print(f"decisão humana: {decisao}" + (f" ({outcome['decidido_por']})" if outcome["decidido_por"] else ""))
    for a in outcome["acoes_azure"]:
        print(f"  azure {a['tipo']:<22} {a['estado']:<12} tentativas {a['tentativas']}" + (f"  {a['detalhe']}" if a["detalhe"] else ""))


def cmd_review_parecer(args: argparse.Namespace) -> int:
    outcome = review_outcome_service.demand_outcome(args.demanda)
    if outcome is None:
        print(f"demanda {args.demanda}: sem review registrado no DifSec", file=sys.stderr)
        return 1
    _print_outcome(outcome)
    return 0


def cmd_review_reavaliar(args: argparse.Namespace) -> int:
    outcome = review_outcome_service.reevaluate(args.demanda)
    if outcome is None:
        print(f"demanda {args.demanda}: sem review registrado no DifSec", file=sys.stderr)
        return 1
    _print_outcome(outcome)
    return 0


def cmd_review_reenviar_decisao(args: argparse.Namespace) -> int:
    from psycortex.application.demand_service import resend_decision_to_azure_devops

    try:
        pendente = resend_decision_to_azure_devops(args.demanda)
    except ValueError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    print(f"demanda {args.demanda}: " + (f"pendente — {pendente}" if pendente else "decisão humana executada no Azure DevOps"))
    return 1 if pendente else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="difsec", description="Comandos do plano do DifSec (docs/PLANO-DIFSEC.md)")
    groups = parser.add_subparsers(dest="grupo", required=True)

    baseline = groups.add_parser("baseline", help="linha de base dos reviews (E1)").add_subparsers(dest="acao", required=True)
    baseline.add_parser("registrar", help="grava em difsec.ExecucaoReview todo review do histórico").set_defaults(func=cmd_baseline_registrar)
    relatorio = baseline.add_parser("relatorio", help="números da linha de base")
    relatorio.add_argument("--saida")
    relatorio.set_defaults(func=cmd_baseline_relatorio)

    golden = groups.add_parser("golden", help="golden set (E1, E10)").add_subparsers(dest="acao", required=True)

    def with_repo(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--projeto", default=DEFAULT_PROJECT)
        p.add_argument("--repo", help="checkout local (padrão: repository_path do projeto)")
        return p

    candidatos = with_repo(golden.add_parser("candidatos", help="garimpa casos candidatos no histórico do repositório"))
    candidatos.add_argument("--saida", required=True)
    candidatos.add_argument("--max-commits", type=int, default=2000)
    candidatos.add_argument("--por-categoria", type=int, default=15)
    candidatos.add_argument("--bugs", type=int, default=20)
    candidatos.set_defaults(func=cmd_golden_candidatos)

    importar = with_repo(golden.add_parser("importar", help="carrega casos revisados de um arquivo JSON"))
    importar.add_argument("arquivo")
    importar.set_defaults(func=cmd_golden_importar)

    golden.add_parser("status", help="casos por categoria obrigatória").set_defaults(func=cmd_golden_status)

    run = with_repo(golden.add_parser("run", help="roda o review sobre o golden set e grava recall/precisão"))
    run.add_argument("--modo", choices=golden_set_service.MODES, default="deterministico")
    run.add_argument("--versao", help="rótulo gravado em GoldenSetExecucao.VersaoDifSec")
    run.add_argument("--caso", type=int, action="append", help="só este CasoId (repetível)")
    run.set_defaults(func=cmd_golden_run)

    comparar = golden.add_parser("comparar", help="compara duas execuções caso a caso")
    comparar.add_argument("primeira", type=int)
    comparar.add_argument("segunda", type=int)
    comparar.set_defaults(func=cmd_golden_comparar)

    catalogo = groups.add_parser("catalogo", help="catálogo de regras (E2)").add_subparsers(dest="acao", required=True)
    catalogo.add_parser("listar", help="regras, versão e status").set_defaults(func=cmd_catalogo_listar)
    exportar = catalogo.add_parser("exportar", help="grava o catálogo inteiro em JSON")
    exportar.add_argument("--saida", required=True)
    exportar.set_defaults(func=cmd_catalogo_exportar)
    importar_cat = catalogo.add_parser("importar", help="importa um catálogo exportado (nova versão por regra alterada)")
    importar_cat.add_argument("arquivo")
    importar_cat.add_argument("--por", required=True, help="nome de quem importa (precisa estar em UsuariosAdminCatalogo)")
    importar_cat.add_argument("--motivo", required=True)
    importar_cat.set_defaults(func=cmd_catalogo_importar)
    varrer = with_repo(catalogo.add_parser("varrer-legado", help="aplica uma regra a todos os .sql do repositório e grava a dívida inicial"))
    varrer.add_argument("--regra", default="OBR-01")
    varrer.add_argument("--ref", default="origin/develop")
    varrer.add_argument("--relatorio", help="Markdown (padrão: docs/DIVIDA-<regra>.md); o CSV sai ao lado")
    varrer.add_argument("--sem-gravar", action="store_true", help="só os relatórios, sem gravar em difsec.Achado")
    varrer.set_defaults(func=cmd_catalogo_varrer_legado)

    review = groups.add_parser("review", help="parecer técnico e decisão humana de um PR (E6)").add_subparsers(dest="acao", required=True)
    parecer = review.add_parser("parecer", help="achados, recomendação técnica, decisão humana e ações no Azure")
    parecer.add_argument("demanda", type=int)
    parecer.set_defaults(func=cmd_review_parecer)
    reavaliar = review.add_parser("reavaliar", help="roda de novo só as regras (sem IA) e relê os votos do PR")
    reavaliar.add_argument("demanda", type=int)
    reavaliar.set_defaults(func=cmd_review_reavaliar)
    reenviar = review.add_parser("reenviar-decisao", help="executa no Azure a decisão humana já registrada (só o que falta)")
    reenviar.add_argument("demanda", type=int)
    reenviar.set_defaults(func=cmd_review_reenviar_decisao)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (CatalogPermissionError, CatalogValidationError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
