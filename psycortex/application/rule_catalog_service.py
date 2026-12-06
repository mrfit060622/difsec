"""PLANO-DIFSEC E2 — the rule catalog's use-cases: editing a rule (new version + history, Fluxo 3),
validating its examples against its checker before it can be published, loading the rules in
force for a review (cached by version), running the registered checkers, and exporting/importing
the catalog as JSON.

Detection is code: one RuleChecker per RegraId, registered in CHECKERS (E4: OBR-01, E5: OBR-02,
E14: SQL-PROC-001 — application/rules). Everything adjustable — texts, status, severity per situation, parameters,
examples — comes from the database, so changing it through the screen needs no deploy.

Who may change the catalog: the names in ConfiguracaoReview.UsuariosAdminCatalogo. Until per-user
authentication exists (deferred to the end of the plan, decided 2026-10-22) the name is the one
the person types when acting — this stops mistakes, not someone determined to bypass it.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from psycortex.application import diff_analysis_service
from psycortex.application.rules import BUILTIN_CHECKERS
from psycortex.application.system_warning_service import record_system_warning
from psycortex.container import get_repository_provider
from psycortex.domain.diff_context import ELEMENTO_ALTERADO, ELEMENTO_NOVO, is_ignored
from psycortex.domain.rule_catalog import (
    STATUS_EM_VIGOR,
    AnalysisContext,
    AnalyzedFile,
    CatalogFinding,
    CatalogPermissionError,
    CatalogValidationError,
    ExampleResult,
    Rule,
    RuleChecker,
    RuleFinding,
    RuleHistoryEntry,
    ValidationResult,
)
from psycortex.domain.suppression import SUPRESSAO_IGNORADA, find_suppressions, suppression_target

logger = logging.getLogger(__name__)

ADMINS_CONFIG_KEY = "UsuariosAdminCatalogo"
EXPORT_FORMAT_VERSION = 1
MAX_MOTIVO = 400

# RegraId -> its detection. Filled by the etapas that implement each rule (application/rules).
CHECKERS: dict[str, RuleChecker] = {c.regra_id: c for c in BUILTIN_CHECKERS}


def register_checker(checker: RuleChecker) -> None:
    CHECKERS[checker.regra_id] = checker


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- Permission --------------------------------------------------------------------------------

def catalog_admins() -> list[str]:
    with get_repository_provider() as repos:
        raw = repos.catalog.get_config(ADMINS_CONFIG_KEY)
    try:
        names = json.loads(raw or "[]")
    except ValueError:
        logger.error("ConfiguracaoReview.%s não é uma lista JSON — ninguém pode editar o catálogo", ADMINS_CONFIG_KEY)
        return []
    return [str(n).strip() for n in names if str(n).strip()] if isinstance(names, list) else []


def is_catalog_admin(actor: str | None) -> bool:
    wanted = (actor or "").strip().casefold()
    return bool(wanted) and wanted in {n.casefold() for n in catalog_admins()}


def require_catalog_admin(actor: str | None) -> str:
    if not is_catalog_admin(actor):
        raise CatalogPermissionError(
            f"'{(actor or '').strip() or '(sem nome)'}' não está no perfil Administrador do catálogo "
            f"(ConfiguracaoReview.{ADMINS_CONFIG_KEY}) — só consulta."
        )
    return actor.strip()


# --- Reading -----------------------------------------------------------------------------------

def list_rules() -> list[Rule]:
    with get_repository_provider() as repos:
        return repos.catalog.list_rules()


def get_rule(regra_id: str) -> Rule | None:
    with get_repository_provider() as repos:
        return repos.catalog.get_rule(regra_id)


def get_history(regra_id: str) -> list[RuleHistoryEntry]:
    with get_repository_provider() as repos:
        return repos.catalog.list_history(regra_id)


# --- Checking ----------------------------------------------------------------------------------

def _effective_severity(rule: Rule, situacao: str) -> str:
    severidade = rule.severidade.get(situacao, "aviso")
    # Anexo A: while a rule is in `aviso` (until E17), every finding is only a comment.
    if rule.status == "aviso" and severidade in ("bloqueante", "exige_correcao"):
        return "aviso"
    return severidade


def apply_rule(rule: Rule, contexto: AnalysisContext, checker: RuleChecker | None = None) -> list[CatalogFinding]:
    """The rule's checker over the context, each finding given the catalog's severity for its
    situation. Findings whose severity is `ignorar` are dropped."""
    checker = checker or CHECKERS.get(rule.regra_id)
    if checker is None:
        return []
    findings = []
    raw = checker.verificar(contexto, rule)
    if rule.tipo == "obrigatoria":
        raw = raw + _ignored_suppressions(rule, contexto)
    for f in raw:
        severidade = _effective_severity(rule, f.situacao)
        if severidade == "ignorar":
            continue
        findings.append(CatalogFinding(
            regra_id=rule.regra_id, regra_versao=rule.versao, severidade=severidade, arquivo=f.arquivo,
            mensagem=f.mensagem, situacao=f.situacao, linha=f.linha, elemento=f.elemento,
        ))
    return findings


def _ignored_suppressions(rule: Rule, contexto: AnalysisContext) -> list[RuleFinding]:
    """Anexo A, "Supressão": a mandatory rule can't be suppressed — the comment changes nothing
    and the attempt shows in the review (E4). Only attempts the PR makes or keeps in code it
    touches: a line it adds, or a new or changed element the comment belongs to."""
    findings = []
    for arquivo in contexto.arquivos:
        added = set(arquivo.linhas_adicionadas)
        for comment in find_suppressions(arquivo.conteudo):
            if comment.regra_id != rule.regra_id:
                continue
            target = suppression_target(arquivo.elementos, comment.linha)
            if comment.linha not in added and not (target and target.situacao in (ELEMENTO_NOVO, ELEMENTO_ALTERADO)):
                continue
            motivo = f' (motivo informado: "{comment.motivo}")' if comment.motivo else ""
            findings.append(RuleFinding(
                arquivo=arquivo.caminho, linha=comment.linha, situacao=SUPRESSAO_IGNORADA,
                elemento=target.nome if target else None,
                mensagem=(
                    f"Tentativa de suprimir {rule.regra_id} com difsec:ignore na linha {comment.linha}{motivo}: "
                    f"{rule.regra_id} é obrigatória e não aceita supressão — o comentário foi ignorado e a regra "
                    "continua valendo."
                ),
            ))
    return findings


def validate_examples(rule: Rule) -> ValidationResult:
    """Fluxo 3, step 2. A `certo` example passes when the checker reports nothing on it; an
    `errado` one when it reports at least one finding. Each runs as a new element (the strictest
    situation, parsed by the sidecar like a review's file — E3). A rule needs at least one
    example of each kind to be published."""
    checker = CHECKERS.get(rule.regra_id)
    if checker is None:
        return ValidationResult(
            verificado=False,
            mensagem=f"{rule.regra_id} ainda não tem verificador registrado — os exemplos não puderam rodar.",
        )
    results = []
    for exemplo in rule.exemplos:
        try:
            contexto = diff_analysis_service.analyze_snippet(_example_path(rule), exemplo.conteudo)
            if contexto.avisos:
                raise RuntimeError("; ".join(contexto.avisos))
            achados = apply_rule(rule, contexto, checker)
        except Exception as exc:  # noqa: BLE001 — a crashing checker fails the example, not the request
            results.append(ExampleResult(exemplo.tipo, exemplo.descricao, False, f"o verificador falhou: {exc}"))
            continue
        if exemplo.tipo == "certo":
            passou = not achados
            detalhe = "" if passou else f"esperado nenhum achado; veio: {achados[0].mensagem}"
        else:
            passou = bool(achados)
            detalhe = "" if passou else "esperado ao menos um achado; o verificador não reportou nada"
        results.append(ExampleResult(exemplo.tipo, exemplo.descricao, passou, detalhe))
    for tipo in ("certo", "errado"):
        if not any(e.tipo == tipo for e in rule.exemplos):
            results.append(ExampleResult(tipo, f"(nenhum exemplo {tipo})", False, f"cadastre ao menos um exemplo {tipo}"))
    return ValidationResult(verificado=True, exemplos=results)


@dataclass
class _RulesCache:
    key: tuple = ()
    rules: list[Rule] = field(default_factory=list)


_cache = _RulesCache()


def rules_in_force() -> list[Rule]:
    """Task 4: the rules a review applies — status `aviso` or `ativa`. A rule whose newest
    version is a `rascunho` (its examples failed) keeps applying its last published version.
    Cached by version: only a change in some rule's (version, status) reloads the catalog."""
    with get_repository_provider() as repos:
        versions = tuple(repos.catalog.list_versions())
        if versions == _cache.key:
            return list(_cache.rules)
        rules = []
        for regra_id, versao, status in versions:
            if status in STATUS_EM_VIGOR:
                rule = repos.catalog.get_rule(regra_id)
            elif status == "rascunho":
                published = [
                    h.regra for h in repos.catalog.list_history(regra_id)
                    if h.versao < versao and h.regra.status in STATUS_EM_VIGOR
                ]
                rule = published[0] if published else None
            else:
                rule = None
            if rule is not None:
                rules.append(rule)
    _cache.key, _cache.rules = versions, rules
    return list(rules)


def check(contexto: AnalysisContext) -> list[CatalogFinding]:
    findings = []
    for rule in rules_in_force():
        findings.extend(apply_rule(rule, contexto))
    return findings


class SqlNotChecked(RuntimeError):
    """The mandatory rules couldn't run on a SQL text (the parsing sidecar is unavailable)."""


MANDATORY_SQL_RULES = ("OBR-01", "OBR-02")


def check_generated_sql(conteudo: str, caminho: str = "sugestao.sql") -> list[CatalogFinding]:
    """E5 task 8, for E16: SQL written by the AI goes through OBR-01 and OBR-02 (the versions in
    force) before it becomes a suggestion — as a brand-new file, the strictest situation. Fails
    closed: when the sidecar can't parse it, raises instead of returning "no findings"."""
    contexto = diff_analysis_service.analyze_snippet(caminho, conteudo)
    if contexto.avisos:
        raise SqlNotChecked("; ".join(contexto.avisos))
    findings = []
    for rule in rules_in_force():
        if rule.regra_id in MANDATORY_SQL_RULES:
            findings.extend(apply_rule(rule, contexto))
    return findings


def _example_path(rule: Rule) -> str:
    """The examples are written in the language of the rule's target (`alvo`)."""
    for alvo in rule.alvo:
        linguagem = alvo.split("_")[0].lower()
        if linguagem in ("cs", "vb"):
            return f"exemplo.{linguagem}"
    return "exemplo.sql"


def _review_context(repos, demand_id: int) -> tuple[AnalysisContext, int, str] | None:
    """E3: the review's ContextoAnalise, from its merge-base (Demand.base_commit) to the commit it
    analyzed. A demand recorded before E3 has no base_commit: its files (read at the analyzed
    commit) all count as changed, minus the ignored ones."""
    from psycortex.application.review_baseline_service import pr_id_for
    from psycortex.infrastructure.vcs.git_history import show_file

    demand = repos.demands.get(demand_id)
    execucao_id = repos.difsec.get_review_execution_id_for_demand(demand_id)
    if demand is None or execucao_id is None:
        return None
    project = repos.projects.get_by_id(demand.project_id)
    repo_path = Path(project.repository_path) if project and project.repository_path else None
    pr_id = pr_id_for(demand)
    ignored = diff_analysis_service.ignored_file_patterns(repos)
    if repo_path and demand.base_commit and demand.analyzed_commit:
        contexto = diff_analysis_service.analyze_diff(
            repo_path, demand.base_commit, demand.analyzed_commit,
            context=diff_analysis_service.context_lines(repos), ignored_patterns=ignored, pr_id=pr_id,
        )
        return contexto, execucao_id, pr_id
    contexto = AnalysisContext(pr_id=pr_id)
    for artifact in repos.demand_file_artifacts.list_for_demand(demand_id):
        if is_ignored(artifact.file_path, ignored):
            contexto.arquivos_ignorados.append(artifact.file_path)
            continue
        conteudo = artifact.content
        if conteudo is None and repo_path and demand.analyzed_commit:
            conteudo = show_file(repo_path, demand.analyzed_commit, artifact.file_path)
        if conteudo is not None:
            contexto.arquivos.append(AnalyzedFile(caminho=artifact.file_path, conteudo=conteudo))
    return contexto, execucao_id, pr_id


def check_review(demand_id: int) -> list[CatalogFinding] | None:
    """Runs the catalog over a recorded review and stores its findings in difsec.Achado, each with
    the rule version used — plus the PR's suppressions (E6: pending ones recorded, invalid ones as
    findings) and the review's technical recommendation (ExecucaoReview.Decisao). None when the
    demand has no recorded review (not a code review)."""
    from psycortex.application import review_outcome_service, suppression_service

    if not CHECKERS:
        return []
    with get_repository_provider() as repos:
        built = _review_context(repos, demand_id)
    if built is None:
        return None
    contexto, execucao_id, pr_id = built
    findings = check(contexto)
    with get_repository_provider() as repos:
        # Only a real PR's review may record or end suppressions: a golden-set or pasted-diff
        # review reads old commits, and would deactivate suppressions that still hold today.
        demand = repos.demands.get(demand_id)
        if demand is not None and (demand.external_reference or {}).get("pull_request_id"):
            findings = findings + suppression_service.process_review(repos, contexto, pr_id)
        repos.catalog.replace_rule_findings(execucao_id, pr_id, findings)
        review_outcome_service.refresh_recommendation(repos, execucao_id)
        repos.commit()
    return findings


def check_review_safely(demand_id: int, project_id: int | None = None) -> None:
    """The pipeline's hook. E6: the findings orient the human reviewer and never decide the PR,
    so a failure here must never affect the review's outcome either."""
    try:
        check_review(demand_id)
    except Exception as exc:  # noqa: BLE001 — see docstring
        logger.exception("demand=%s: falha ao verificar as regras do catálogo (não afeta o review)", demand_id)
        record_system_warning("rule_catalog_service.check_review", str(exc), project_id=project_id, demand_id=demand_id)


# --- Editing (Fluxo 3) -------------------------------------------------------------------------

@dataclass
class SaveOutcome:
    rule: Rule
    validacao: ValidationResult
    alterada: bool = True
    # The status asked for. Differs from rule.status when failing examples held it in rascunho.
    status_pedido: str = ""

    @property
    def publicada(self) -> bool:
        return self.rule.status in STATUS_EM_VIGOR


def save_rule(rule: Rule, actor: str, motivo: str) -> SaveOutcome:
    """Every change is a new version; each version goes to RegraHistorico with who, when and why.
    Asking for `aviso` or `ativa` runs the examples first: if one fails, the version is saved as
    `rascunho` and the review keeps applying the last published version."""
    actor = require_catalog_admin(actor)
    motivo = (motivo or "").strip()
    if not motivo:
        raise CatalogValidationError("o motivo da alteração é obrigatório")
    if len(motivo) > MAX_MOTIVO:
        raise CatalogValidationError(f"motivo: até {MAX_MOTIVO} caracteres")
    rule.validate()

    status_pedido = rule.status
    validacao = validate_examples(rule) if status_pedido in STATUS_EM_VIGOR else ValidationResult(verificado=False)
    if validacao.verificado and not validacao.aprovada:
        rule.status = "rascunho"

    with get_repository_provider() as repos:
        current = repos.catalog.get_rule(rule.regra_id)
        if current is not None and current.content_key() == rule.content_key():
            return SaveOutcome(rule=current, validacao=validacao, alterada=False, status_pedido=status_pedido)
        if current is not None and not any(h.versao == current.versao for h in repos.catalog.list_history(rule.regra_id)):
            # Versions created by the seed (or before E2's history existed) enter the history the
            # first time they are replaced, so every version stays retrievable.
            repos.catalog.add_history(current, "versão inicial", current.atualizado_por)
        rule.versao = (current.versao if current else 0) + 1
        rule.atualizado_por = actor
        rule.atualizado_em = _utcnow()
        repos.catalog.write_rule(rule)
        repos.catalog.add_history(rule, motivo, actor)
        repos.commit()
        saved = repos.catalog.get_rule(rule.regra_id)
    return SaveOutcome(rule=saved, validacao=validacao, status_pedido=status_pedido)


# --- Export / import ---------------------------------------------------------------------------

def export_catalog() -> dict:
    return {
        "formato": "difsec-catalogo",
        "versao_formato": EXPORT_FORMAT_VERSION,
        "exportado_em": _utcnow().isoformat(timespec="seconds") + "Z",
        "regras": [r.to_json() for r in list_rules()],
    }


@dataclass
class ImportItem:
    regra_id: str
    resultado: str  # 'criada', 'atualizada', 'sem_mudanca', 'rascunho'
    versao: int
    detalhe: str = ""


def import_catalog(payload: dict, actor: str, motivo: str) -> list[ImportItem]:
    """Brings an exported catalog into this environment: each rule that differs becomes a new
    version here (same validation as the screen); identical rules are left untouched, so
    importing twice changes nothing."""
    require_catalog_admin(actor)
    if not isinstance(payload, dict) or payload.get("formato") != "difsec-catalogo":
        raise CatalogValidationError("arquivo não é uma exportação do catálogo do DifSec")
    if payload.get("versao_formato") != EXPORT_FORMAT_VERSION:
        raise CatalogValidationError(f"versão de formato não suportada: {payload.get('versao_formato')!r}")
    rules = [Rule.from_json(r) for r in payload.get("regras") or []]
    for rule in rules:
        rule.validate()
    items = []
    for rule in rules:
        existed = get_rule(rule.regra_id) is not None
        outcome = save_rule(rule, actor, motivo)
        if not outcome.alterada:
            resultado = "sem_mudanca"
        elif outcome.rule.status != outcome.status_pedido:
            resultado = "rascunho"
        else:
            resultado = "atualizada" if existed else "criada"
        detalhe = "; ".join(f"{e.descricao}: {e.detalhe}" for e in outcome.validacao.exemplos if not e.passou)
        items.append(ImportItem(rule.regra_id, resultado, outcome.rule.versao, detalhe))
    return items
