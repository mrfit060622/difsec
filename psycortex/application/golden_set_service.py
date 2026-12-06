"""PLANO-DIFSEC E1 — the golden set: past PRs with a known problem, each with the findings a good
review must report, and `difsec golden run`, which reviews every case and measures

    recall   = expected findings found / expected findings
    precisão = reported findings that match an expected one / reported findings

Two modes:
- `deterministico`: only the checks that need no AI (today, the secret scanner; E4/E5/E14 add the
  catalog rules to DETERMINISTIC_ANALYZERS). No tokens, and two runs over the same cases must
  give item-by-item identical results — E1's reproducibility criterion.
- `completo`: also runs the real AI review (the normal git-diff review pipeline) on each case.
  Costs a full committee per case, so it's only ever run on explicit request.

Also mines candidate cases from a repository's history (`difsec golden candidatos`): heuristic,
regex-level detection of the plan's mandatory categories, written to a JSON file for the tech
lead to curate before `difsec golden importar` loads them. The heuristics only *find candidates*;
they are not the OBR-01/OBR-02 verifiers (those come with E4/E5, on ScriptDom).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path, PurePosixPath
from typing import Callable

from psycortex.container import get_repository_provider
from psycortex.domain.difsec import (
    GoldenCase,
    GoldenCaseResult,
    GoldenExpected,
    GoldenRunSummary,
    ReportedFinding,
)
from psycortex.domain.entities import CommitteeDecision
from psycortex.infrastructure.context.secret_scanner import find_secrets_in_text, load_secret_patterns
from psycortex.infrastructure.vcs import git_history
from psycortex.infrastructure.vcs.git_history import FileDiff

logger = logging.getLogger(__name__)

MODES = ("deterministico", "completo")

# How far apart an expected and a reported line may be and still be the same finding — a
# reviewer pointing at the BEGIN TRAN vs. the procedure header two lines above it, say.
LINE_TOLERANCE = 5

# The plan's mandatory categories (E1, tarefa 5), as stored in GoldenSetCaso.Categoria.
CATEGORIES = {
    "transacao_sem_try": "procedure com transação sem TRY/CATCH",
    "catch_sem_rollback": "CATCH sem ROLLBACK",
    "funcao_pos_2016": "função posterior ao SQL Server 2016",
    "proc_nova_tp_manut": "procedure nova com @TP_MANUT",
    "segredo": "segredo exposto (chave, senha ou connection string)",
    "bug_producao": "bug que chegou a produção",
}

SECRET_RULE_ID = "SEGREDO"


# --- Matching --------------------------------------------------------------------------------

def normalize_path(path: str) -> str:
    p = path.strip().replace("\\", "/").lower()
    for prefix in ("a/", "b/", "./"):
        if p.startswith(prefix):
            p = p[len(prefix):]
    return p.lstrip("/")


def _same_file(expected: str, reported: str) -> bool:
    e, r = normalize_path(expected), normalize_path(reported)
    if not e or not r:
        return False
    return e == r or e.endswith("/" + r) or r.endswith("/" + e)


def finding_matches(expected: GoldenExpected, reported: ReportedFinding) -> bool:
    """Same file; same line within LINE_TOLERANCE when both sides have one; and, when both name a
    rule, the same rule. An AI finding (no rule) on the right file/line counts for an expected
    rule finding — before E4/E5 exist, that's the only way today's DifSec can find one."""
    if not _same_file(expected.arquivo, reported.arquivo):
        return False
    if expected.linha is not None and reported.linha is not None and abs(expected.linha - reported.linha) > LINE_TOLERANCE:
        return False
    if expected.regra_id and reported.regra_id and expected.regra_id != reported.regra_id:
        return False
    return True


def score_case(case: GoldenCase, reported: list[ReportedFinding], modo: str) -> GoldenCaseResult:
    found = sum(1 for e in case.esperados if any(finding_matches(e, r) for r in reported))
    correct = sum(1 for r in reported if any(finding_matches(e, r) for e in case.esperados))
    return GoldenCaseResult(
        caso_id=case.caso_id or 0, modo=modo, esperados=len(case.esperados), esperados_encontrados=found,
        reportados=len(reported), reportados_corretos=correct, achados=canonical(reported),
    )


def canonical(findings: list[ReportedFinding]) -> list[ReportedFinding]:
    """Deduplicated, sorted — two runs that found the same things compare equal."""
    unique = set(findings)
    return sorted(unique, key=lambda f: (normalize_path(f.arquivo), f.linha or 0, f.regra_id or "", f.origem, f.descricao))


def _ratio(numerator: int, denominator: int) -> Decimal:
    # Nothing reported means no false positive: precision 1, not 0 (and nothing expected, recall 1).
    if denominator == 0:
        return Decimal("1.0000")
    return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def summarize(results: list[GoldenCaseResult]) -> tuple[Decimal, Decimal]:
    scored = [r for r in results if r.erro is None]
    recall = _ratio(sum(r.esperados_encontrados for r in scored), sum(r.esperados for r in scored))
    precision = _ratio(sum(r.reportados_corretos for r in scored), sum(r.reportados for r in scored))
    return recall, precision


# --- Deterministic analyzers -----------------------------------------------------------------

Analyzer = Callable[[Path, GoldenCase, list[FileDiff]], list[ReportedFinding]]


def secret_analyzer(repo: Path, case: GoldenCase, diffs: list[FileDiff]) -> list[ReportedFinding]:
    """The secret scanner the review already runs on every diff (it redacts what it finds before
    the AI sees it), reported with the file and new-side line of each added line it matches."""
    patterns = load_secret_patterns()
    findings = []
    for file_diff in diffs:
        for line_number, text in file_diff.added_lines.items():
            for match in find_secrets_in_text(text, patterns):
                findings.append(ReportedFinding(
                    origem="regra", arquivo=file_diff.path, linha=line_number, regra_id=SECRET_RULE_ID,
                    descricao=f"segredo exposto (padrão {match.pattern_name})",
                ))
    return findings


# E4 (OBR-01), E5 (OBR-02) and E14 (SQL-PROC-001) register their verifiers here.
DETERMINISTIC_ANALYZERS: list[Analyzer] = [secret_analyzer]


def run_deterministic(repo: Path, case: GoldenCase) -> list[ReportedFinding]:
    diffs = [d for d in git_history.diff_between(repo, case.commit_base, case.commit_head) if not d.deleted_file]
    findings: list[ReportedFinding] = []
    for analyzer in DETERMINISTIC_ANALYZERS:
        findings.extend(analyzer(repo, case, diffs))
    return findings


# --- Full (AI) review ------------------------------------------------------------------------

_LINE_IN_TEXT = re.compile(r"(?:linhas?\s*|:)(\d{1,6})\b", re.IGNORECASE)


def findings_from_decision(decision: CommitteeDecision, changed_files: list[str]) -> list[ReportedFinding]:
    """The committee's items that point at a problem (rejected, risks, pending — not approved
    items or general recommendations), one finding per changed file each item mentions. An item
    that names no changed file still counts as reported (and can never be correct)."""
    findings = []
    for item in [*decision.rejected_items, *decision.risks, *decision.pending_items]:
        text = str(item)
        lowered = text.lower()
        mentioned = [
            f for f in changed_files
            if normalize_path(f) in lowered.replace("\\", "/") or PurePosixPath(normalize_path(f)).name in lowered
        ]
        line_match = _LINE_IN_TEXT.search(text)
        line = int(line_match.group(1)) if line_match else None
        for f in mentioned or [""]:
            findings.append(ReportedFinding(origem="ia", arquivo=f, linha=line, descricao=text[:300]))
    return findings


def run_full_review(project_slug: str, case: GoldenCase) -> tuple[list[ReportedFinding], int | None]:
    """The real review, exactly as a PR gets it today (submit_git_diff_review +
    run_pipeline_for_demand, synchronously). Returns the AI findings and the ExecucaoId the
    review recorded, so the baseline can exclude it."""
    from psycortex.application.code_review_service import submit_git_diff_review
    from psycortex.application.demand_service import run_pipeline_for_demand

    demand = submit_git_diff_review(project_slug, case.commit_base, case.commit_head)
    run_pipeline_for_demand(demand.id)
    with get_repository_provider() as repos:
        run = repos.pipelines.get_run_by_demand(demand.id)
        decisions = repos.pipelines.list_committee_decisions(run.id) if run else []
        changed = [a.file_path for a in repos.demand_file_artifacts.list_for_demand(demand.id)]
        execucao_id = repos.difsec.get_review_execution_id_for_demand(demand.id)
    if not decisions:
        raise RuntimeError(f"o review da demanda #{demand.id} terminou sem decisão do comitê")
    if not decisions[-1].consolidated_verdict.is_judgment:
        # A failed model call yields rodada_incompleta: scoring it would read as "the AI found
        # nothing" (recall 0) instead of "the review never happened".
        raise RuntimeError(
            f"o review da demanda #{demand.id} não chegou a um veredito ({decisions[-1].consolidated_verdict})"
        )
    return findings_from_decision(decisions[-1], changed), execucao_id


# --- Run -------------------------------------------------------------------------------------

def run_golden_set(
    repo: Path, modo: str, versao_difsec: str, project_slug: str | None = None, persist: bool = True,
    caso_ids: set[int] | None = None,
) -> GoldenRunSummary:
    """`caso_ids` limits the run to those cases (a first, isolated check before the whole set)."""
    if modo not in MODES:
        raise ValueError(f"modo inválido: {modo!r} (use {', '.join(MODES)})")
    if modo == "completo" and not project_slug:
        raise ValueError("o modo completo precisa do projeto (--projeto) cujo pipeline vai revisar os casos")
    with get_repository_provider() as repos:
        cases = repos.difsec.list_golden_cases()
    if caso_ids:
        cases = [c for c in cases if c.caso_id in caso_ids]
    if not cases:
        raise ValueError("o golden set está vazio — importe os casos com `difsec golden importar` primeiro")

    results = []
    for case in cases:
        try:
            reported = run_deterministic(repo, case)
            execucao_id = None
            if modo == "completo":
                ai_findings, execucao_id = run_full_review(project_slug, case)
                reported += ai_findings
            result = score_case(case, reported, modo)
            result.execucao_id = execucao_id
        except Exception as exc:  # noqa: BLE001 — one broken case must not void the whole run
            logger.exception("golden case %s failed", case.caso_id)
            result = GoldenCaseResult(
                caso_id=case.caso_id or 0, modo=modo, esperados=len(case.esperados), esperados_encontrados=0,
                reportados=0, reportados_corretos=0, erro=str(exc)[:2000],
            )
        results.append(result)

    recall, precision = summarize(results)
    summary = GoldenRunSummary(
        golden_execucao_id=None, versao_difsec=versao_difsec, modo=modo, recall=recall, precisao=precision, resultados=results,
    )
    if persist:
        with get_repository_provider() as repos:
            summary.golden_execucao_id = repos.difsec.save_golden_run(summary)
    return summary


def compare_runs(first: list[GoldenCaseResult], second: list[GoldenCaseResult]) -> list[str]:
    """Item-by-item differences between two runs' results (empty when identical)."""
    by_case = {r.caso_id: r for r in second}
    differences = []
    for a in first:
        b = by_case.get(a.caso_id)
        if b is None:
            differences.append(f"caso {a.caso_id}: ausente na segunda execução")
        elif (a.erro, [asdict(f) for f in a.achados]) != (b.erro, [asdict(f) for f in b.achados]):
            differences.append(f"caso {a.caso_id}: achados diferentes")
    return differences


# --- Import ----------------------------------------------------------------------------------

def load_cases_file(path: Path) -> list[GoldenCase]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = []
    for item in data.get("casos", data if isinstance(data, list) else []):
        if item.get("incluir", True) is False:
            continue
        if item["categoria"] not in CATEGORIES:
            raise ValueError(f"categoria desconhecida: {item['categoria']!r} (use {', '.join(CATEGORIES)})")
        if not item.get("esperados"):
            raise ValueError(f"caso {item.get('pr_origem_id')} sem achados esperados")
        cases.append(GoldenCase(
            pr_origem_id=str(item["pr_origem_id"])[:50], commit_base=item["commit_base"], commit_head=item["commit_head"],
            categoria=item["categoria"], descricao=item["descricao"][:400],
            esperados=[
                GoldenExpected(arquivo=e["arquivo"], descricao=e["descricao"][:400], regra_id=e.get("regra_id"), linha=e.get("linha"))
                for e in item["esperados"]
            ],
        ))
    return cases


def import_cases(repo: Path, cases: list[GoldenCase]) -> tuple[int, int]:
    """Resolves each commit to its full sha (so abbreviated shas in the file are fine) and skips a
    case already in the set (same base and head). Returns (imported, skipped)."""
    imported = skipped = 0
    for case in cases:
        case.commit_base = git_history.resolve_commit(repo, case.commit_base)
        case.commit_head = git_history.resolve_commit(repo, case.commit_head)
        with get_repository_provider() as repos:
            if repos.difsec.find_golden_case(case.commit_base, case.commit_head):
                skipped += 1
                continue
            repos.difsec.create_golden_case(case)
            imported += 1
    return imported, skipped


def coverage(cases: list[GoldenCase]) -> dict[str, int]:
    counts = {category: 0 for category in CATEGORIES}
    for case in cases:
        counts[case.categoria] = counts.get(case.categoria, 0) + 1
    return counts


# --- Candidate mining ------------------------------------------------------------------------

_SQL_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_SQL_STRING = re.compile(r"N?'(?:[^']|'')*'")
_BLOCK_TOKEN = re.compile(r"\b(BEGIN\s+TRY|END\s+TRY|BEGIN\s+CATCH|END\s+CATCH)\b", re.IGNORECASE)
_BEGIN_TRAN = re.compile(r"\bBEGIN\s+TRAN(?:SACTION)?\b", re.IGNORECASE)
_ROLLBACK = re.compile(r"\bROLLBACK\b", re.IGNORECASE)
_CREATE_PROC = re.compile(r"\b(?:CREATE|ALTER)(?:\s+OR\s+ALTER)?\s+PROC(?:EDURE)?\b", re.IGNORECASE)
_TP_MANUT = re.compile(r"@TP_MANUT\b", re.IGNORECASE)
_POST_2016_FUNCTION = re.compile(
    r"\b(STRING_AGG|CONCAT_WS|TRANSLATE|TRIM|APPROX_COUNT_DISTINCT|GREATEST|LEAST|DATETRUNC|DATE_BUCKET|"
    r"GENERATE_SERIES|JSON_OBJECT|JSON_ARRAY)\s*\(",
    re.IGNORECASE,
)
# No *.xml: what matched there was only the API documentation shipped next to library DLLs
# (Ionic.Zip.xml, Microsoft.Data.SqlClient.xml) — real config secrets live in *.config.
_SECRET_FILES = ["*.config", "*.cs", "*.vb", "*.json", "*.ps1", "*.bat", "*.udl"]

# A commit touching more files than this isn't a reviewable PR — e.g. the TFS -> Git migration,
# which imported the whole repository at once. Its diff is no case anyone could review.
MAX_FILES_PER_CANDIDATE_COMMIT = 100


def _mask(sql: str) -> str:
    """Comments and string literals blanked out (same length, newlines kept) so offsets and
    line numbers still line up with the original text."""
    def blank(match: re.Match) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))
    return _SQL_STRING.sub(blank, _SQL_COMMENT.sub(blank, sql))


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _try_catch_blocks(masked: str) -> list[tuple[int, int, int, int]]:
    """(try_start, try_end, catch_start, catch_end) offsets of each TRY/CATCH, nesting-aware."""
    blocks = []
    stack: list[dict] = []
    for match in _BLOCK_TOKEN.finditer(masked):
        token = re.sub(r"\s+", " ", match.group(1).upper())
        if token == "BEGIN TRY":
            stack.append({"try_start": match.start()})
        elif token == "END TRY" and stack:
            stack[-1]["try_end"] = match.start()
        elif token == "BEGIN CATCH" and stack:
            stack[-1]["catch_start"] = match.end()
        elif token == "END CATCH" and stack:
            block = stack.pop()
            if "try_end" in block and "catch_start" in block:
                blocks.append((block["try_start"], block["try_end"], block["catch_start"], match.start()))
    return blocks


def sql_transaction_problems(sql: str) -> list[tuple[str, int]]:
    """[(category, line)] for each BEGIN TRAN outside every TRY ('transacao_sem_try'), or inside
    TRYs none of whose CATCH has a ROLLBACK ('catch_sem_rollback'). Procedures only."""
    masked = _mask(sql)
    if not _CREATE_PROC.search(masked):
        return []
    blocks = _try_catch_blocks(masked)
    problems = []
    for tran in _BEGIN_TRAN.finditer(masked):
        enclosing = [b for b in blocks if b[0] < tran.start() < b[1]]
        if not enclosing:
            problems.append(("transacao_sem_try", _line_of(sql, tran.start())))
        elif not any(_ROLLBACK.search(masked, b[2], b[3]) for b in enclosing):
            problems.append(("catch_sem_rollback", _line_of(sql, tran.start())))
    return problems


def _candidate(commit: git_history.CommitInfo, categoria: str, descricao: str, esperados: list[dict]) -> dict:
    pr = re.search(r"#(\d+)", commit.subject)
    return {
        "incluir": True,
        "pr_origem_id": pr.group(1) if pr else commit.sha[:12],
        "commit_base": commit.parent,
        "commit_head": commit.sha,
        "categoria": categoria,
        "descricao": f"{CATEGORIES[categoria]} — {descricao}"[:400],
        "data": commit.date,
        "mensagem_commit": commit.subject[:300],
        "esperados": esperados,
    }


def mine_sql_candidates(repo: Path, max_commits: int = 2000, per_category: int = 15) -> list[dict]:
    found: dict[str, list[dict]] = {c: [] for c in ("transacao_sem_try", "catch_sem_rollback", "funcao_pos_2016", "proc_nova_tp_manut")}
    seen_files: set[tuple[str, str]] = set()
    for commit in git_history.list_commits(repo, ["*.sql"], limit=max_commits):
        if commit.parent is None:
            continue
        if all(len(v) >= per_category for v in found.values()):
            break
        try:
            diffs = git_history.diff_between(repo, commit.parent, commit.sha)
        except git_history.GitHistoryError:
            continue
        if len(diffs) > MAX_FILES_PER_CANDIDATE_COMMIT:
            continue
        for file_diff in diffs:
            if not file_diff.path.lower().endswith(".sql") or file_diff.deleted_file or not file_diff.added_lines:
                continue
            key_file = normalize_path(file_diff.path)
            content = git_history.show_file(repo, commit.sha, file_diff.path) or ""
            masked = _mask(content)
            added = set(file_diff.added_lines)

            for category, line in sql_transaction_problems(content):
                if line in added and len(found[category]) < per_category and (category, key_file) not in seen_files:
                    seen_files.add((category, key_file))
                    found[category].append(_candidate(commit, category, file_diff.path, [{
                        "regra_id": "OBR-01", "arquivo": file_diff.path, "linha": line,
                        "descricao": "BEGIN TRAN fora de BEGIN TRY" if category == "transacao_sem_try" else "CATCH sem ROLLBACK",
                    }]))

            if len(found["funcao_pos_2016"]) < per_category and ("funcao_pos_2016", key_file) not in seen_files:
                masked_lines = masked.splitlines()
                for line in sorted(added):
                    if line - 1 < len(masked_lines):
                        match = _POST_2016_FUNCTION.search(masked_lines[line - 1])
                        if match:
                            seen_files.add(("funcao_pos_2016", key_file))
                            found["funcao_pos_2016"].append(_candidate(commit, "funcao_pos_2016", file_diff.path, [{
                                "regra_id": "OBR-02", "arquivo": file_diff.path, "linha": line,
                                "descricao": f"{match.group(1).upper()} não existe no SQL Server 2016 SP1",
                            }]))
                            break

            if (file_diff.added_file and len(found["proc_nova_tp_manut"]) < per_category
                    and _CREATE_PROC.search(masked) and ("proc_nova_tp_manut", key_file) not in seen_files):
                tp = _TP_MANUT.search(masked)
                if tp:
                    seen_files.add(("proc_nova_tp_manut", key_file))
                    found["proc_nova_tp_manut"].append(_candidate(commit, "proc_nova_tp_manut", file_diff.path, [{
                        "regra_id": "SQL-PROC-001", "arquivo": file_diff.path, "linha": _line_of(content, tp.start()),
                        "descricao": "procedure nova com o parâmetro multiuso @TP_MANUT",
                    }]))
    return [c for category in found.values() for c in category]


def mine_secret_candidates(repo: Path, max_commits: int = 3000, limit: int = 15) -> list[dict]:
    patterns = load_secret_patterns()
    candidates = []
    seen_files: set[str] = set()
    commits = git_history.list_commits(
        repo, _SECRET_FILES, limit=max_commits,
        extra_args=["-G", "([Pp]assword|PASSWORD|[Pp]wd|PWD|[Ss]enha|[Ss]ecret|[Aa]pi[Kk]ey|AccountKey|SharedAccessKey)"],
    )
    for commit in commits:
        if len(candidates) >= limit:
            break
        if commit.parent is None:
            continue
        try:
            diffs = git_history.diff_between(repo, commit.parent, commit.sha)
        except git_history.GitHistoryError:
            continue
        if len(diffs) > MAX_FILES_PER_CANDIDATE_COMMIT:
            continue
        for file_diff in diffs:
            if normalize_path(file_diff.path) in seen_files:
                continue
            hits = [
                (line, m.pattern_name) for line, text in sorted(file_diff.added_lines.items())
                for m in find_secrets_in_text(text, patterns)
            ]
            if hits:
                seen_files.add(normalize_path(file_diff.path))
                line, pattern = hits[0]
                candidates.append(_candidate(commit, "segredo", file_diff.path, [{
                    "regra_id": None, "arquivo": file_diff.path, "linha": line,
                    "descricao": f"segredo exposto no código (padrão {pattern})",
                }]))
                break
    return candidates


def mine_bug_candidates(repo: Path, project_slug: str, limit: int = 20, max_bugs: int = 500) -> tuple[list[dict], str | None]:
    """A Bug work item's fix PR, *reversed*: base = the fixed code, head = the code before the fix.
    Reviewing that diff is reviewing the change that put the bug there; the expected findings are
    the lines the fix changed. Needs the project's Azure DevOps URL and PAT; returns
    (candidates, reason it couldn't) without raising."""
    from psycortex.config import get_settings
    from psycortex.container import get_azure_devops_client
    from psycortex.infrastructure.vcs.azure_devops_url import parse_azure_devops_repo_url

    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
    azure = parse_azure_devops_repo_url((project.github_repo if project else None) or "")
    if azure is None or not get_settings().azure_devops_pat:
        return [], "projeto sem URL do Azure DevOps ou sem PAT configurado"
    organization, azure_project, repository = azure
    client = get_azure_devops_client()
    candidates = []
    try:
        bugs = client.list_bug_work_items(organization, azure_project, top=max_bugs)
        repository_info = client.get_repository(organization, azure_project, repository)
    except Exception as exc:  # noqa: BLE001
        return [], f"consulta de bugs no Azure Boards falhou: {exc}"
    if repository_info is None:
        return [], f"repositório {repository} não encontrado no Azure Repos"
    checked = with_pr = 0
    for bug in bugs:
        if len(candidates) >= limit:
            break
        checked += 1
        try:
            refs = client.list_work_item_pull_request_refs(organization, azure_project, bug["id"])
        except Exception:  # noqa: BLE001
            continue
        # Only this repository's PRs: older bugs link PRs of repositories that no longer exist.
        pr_ids = [pr_id for repository_id, pr_id in refs if repository_id == repository_info["id"]]
        with_pr += bool(pr_ids)
        for pr_id in pr_ids:
            pr = client.get_repository_pull_request(organization, azure_project, repository_info["id"], pr_id)
            if not pr or pr.get("status") != "completed":
                continue
            fixed, before = pr.get("source_commit"), pr.get("target_commit")
            if not fixed or not before:
                continue
            try:
                merge_base = git_history.run_git(repo, ["merge-base", before, fixed]).strip()
                # The reversed diff's new side is the pre-fix code: its `+` lines are what the fix
                # replaced — where the bug was.
                reversed_diff = git_history.diff_between(repo, fixed, merge_base)
            except git_history.GitHistoryError:
                continue  # commits not in the local checkout
            esperados = [
                {
                    "regra_id": None, "arquivo": rd.path, "linha": min(rd.added_lines),
                    "descricao": f"bug #{bug['id']}: {bug['title']}"[:400],
                }
                # A file the fix only created has no pre-fix lines; one it only deleted is noise.
                for rd in reversed_diff if rd.added_lines and not rd.added_file and not rd.deleted_file
            ][:3]
            if not esperados:
                continue
            candidates.append({
                "incluir": True, "pr_origem_id": str(pr_id), "commit_base": fixed, "commit_head": merge_base,
                "categoria": "bug_producao",
                "descricao": f"{CATEGORIES['bug_producao']} — bug #{bug['id']}: {bug['title']}"[:400],
                "data": pr.get("created_at"), "mensagem_commit": pr.get("title", "")[:300], "esperados": esperados,
                "observacao": "diff invertido do PR de correção: base = código corrigido, head = código antes da correção",
            })
            break
    seen = {c["commit_base"] for c in candidates}
    if len(candidates) < limit:
        # Fallback: the team's commit messages name the work item ("[R38980]", "#38980") — a bug's
        # fix commits are found that way even when its PR links point at a repository that no
        # longer exists (the case for this project's whole bug history, 2026-10-22).
        candidates += _bug_candidates_from_commit_messages(repo, bugs, limit - len(candidates), seen, "Bug")
    if len(candidates) < limit:
        # This team mostly files a production defect as a Requirement titled "Correção ..."
        # (R37978 "Correcao de erro na inclusao de Dados Bancarios", ...), not as a Bug.
        corrections = _correction_requirements(repo, client, organization, azure_project)
        candidates += _bug_candidates_from_commit_messages(repo, corrections, limit - len(candidates), seen, "Requirement de correção")
    if not candidates:
        return [], f"{checked} bug(s) consultado(s), {with_pr} com PR deste repositório; nenhum commit de correção citando esses bugs"
    return candidates, None


_WORK_ITEM_IN_MESSAGE = re.compile(r"(?:\[R|#|\bR)(\d{4,7})\b")


_CORRECTION_TITLE = re.compile(r"\b(corre[cç][aã]o|correcao|corrigir|crash|erro)\b", re.IGNORECASE)


def _correction_requirements(repo: Path, client, organization: str, azure_project: str) -> list[dict]:
    """Work items named by correction-looking commit messages whose own title confirms it."""
    ids = sorted({
        int(n) for commit in git_history.list_commits(repo, ["."])
        if _CORRECTION_TITLE.search(commit.subject) for n in _WORK_ITEM_IN_MESSAGE.findall(commit.subject)
    })
    try:
        items = client.get_work_items(organization, azure_project, ids)
    except Exception:  # noqa: BLE001
        return []
    return [i for i in items if i["type"] in ("Requirement", "Bug") and _CORRECTION_TITLE.search(i["title"])]


def _bug_candidates_from_commit_messages(repo: Path, bugs: list[dict], limit: int, seen: set[str], fonte: str) -> list[dict]:
    titles = {bug["id"]: bug["title"] for bug in bugs}
    used_work_items: set[int] = set()
    candidates = []
    for commit in git_history.list_commits(repo, ["."]):
        if len(candidates) >= limit:
            break
        bug_ids = [int(n) for n in _WORK_ITEM_IN_MESSAGE.findall(commit.subject) if int(n) in titles and int(n) not in used_work_items]
        if not bug_ids or commit.parent is None or commit.sha in seen:
            continue
        bug_id = bug_ids[0]
        try:
            # Reversed: base = the fix, head = its parent — the code with the bug.
            reversed_diff = git_history.diff_between(repo, commit.sha, commit.parent)
        except git_history.GitHistoryError:
            continue
        if not reversed_diff or len(reversed_diff) > MAX_FILES_PER_CANDIDATE_COMMIT:
            continue
        esperados = [
            {"regra_id": None, "arquivo": rd.path, "linha": min(rd.added_lines), "descricao": f"bug #{bug_id}: {titles[bug_id]}"[:400]}
            for rd in reversed_diff if rd.added_lines and not rd.added_file and not rd.deleted_file
        ][:3]
        if not esperados:
            continue
        seen.add(commit.sha)
        used_work_items.add(bug_id)  # one case per work item: its newest fix commit
        pr = re.search(r"#(\d+)", commit.subject)
        candidates.append({
            "incluir": True, "pr_origem_id": pr.group(1) if pr else commit.sha[:12],
            "commit_base": commit.sha, "commit_head": commit.parent, "categoria": "bug_producao",
            "descricao": f"{CATEGORIES['bug_producao']} — bug #{bug_id}: {titles[bug_id]}"[:400],
            "data": commit.date, "mensagem_commit": commit.subject[:300], "esperados": esperados,
            "observacao": f"fonte: {fonte} #{bug_id}; diff invertido do commit de correção: base = código corrigido, head = código antes da correção",
        })
    return candidates
