"""PLANO-DIFSEC E6, task 5 — the suppression flow for `convencao` rules.

`-- difsec:ignore <RegraId> motivo: <texto>` that a PR adds (or keeps in code it touches):
- for a `convencao` rule, with a motivo: a difsec.Supressao row, pending until any reviewer of the
  PR approves the PR on Azure Repos (decision taken in the plan's section 3: any reviewer, the tech
  lead included when they are the author). Once approved it holds for that element, in later PRs
  too, until the comment leaves the code — a re-analysis of the file then deactivates it;
- without a motivo, or naming a rule the catalog doesn't have: invalid, shown as a finding;
- for an `obrigatoria` rule: ignored and shown as a finding — E4, rule_catalog_service.apply_rule.

A suppression only changes how a finding is presented to the human reviewer (and the technical
recommendation, review_outcome.recommend). It never approves anything.
"""

from __future__ import annotations

from datetime import datetime, timezone

from psycortex.domain.diff_context import ELEMENTO_ALTERADO, ELEMENTO_NOVO
from psycortex.domain.rule_catalog import AnalysisContext, AnalyzedFile, CatalogFinding, Rule
from psycortex.domain.suppression import (
    ARQUIVO_INTEIRO,
    SUPRESSAO_INVALIDA,
    Suppression,
    SuppressionComment,
    find_suppressions,
    suppression_target,
)

# Azure Repos votes: 10 approved, 5 approved with suggestions.
VOTO_APROVACAO = 5


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _element(arquivo: AnalyzedFile, comment: SuppressionComment) -> tuple[str, bool]:
    """(the element the comment speaks for, whether the PR touches it)."""
    target = suppression_target(arquivo.elementos, comment.linha)
    touched = comment.linha in set(arquivo.linhas_adicionadas) or bool(
        target and target.situacao in (ELEMENTO_NOVO, ELEMENTO_ALTERADO)
    )
    return (target.nome if target else ARQUIVO_INTEIRO), touched


def _invalid(arquivo: str, comment: SuppressionComment, elemento: str, rule: Rule | None, motivo: str) -> CatalogFinding:
    return CatalogFinding(
        regra_id=rule.regra_id if rule else comment.regra_id, regra_versao=rule.versao if rule else 0,
        severidade="aviso", arquivo=arquivo, situacao=SUPRESSAO_INVALIDA, linha=comment.linha,
        elemento=None if elemento == ARQUIVO_INTEIRO else elemento,
        mensagem=f"Supressão inválida na linha {comment.linha}: {motivo} O comentário não tem efeito.",
    )


def process_review(repos, contexto: AnalysisContext, pr_id: str) -> list[CatalogFinding]:
    """Records the PR's new suppressions as pending, deactivates the approved ones whose comment
    left the code, and returns the invalid ones as findings. `repos` is an open provider; the
    caller commits."""
    findings: list[CatalogFinding] = []
    present: set[tuple[str, str, str]] = set()
    wanted: dict[tuple[str, str, str], str] = {}
    rules: dict[str, Rule | None] = {}

    for arquivo in contexto.arquivos:
        for comment in find_suppressions(arquivo.conteudo):
            elemento, touched = _element(arquivo, comment)
            if comment.regra_id not in rules:
                rules[comment.regra_id] = repos.catalog.get_rule(comment.regra_id) if comment.regra_id else None
            rule = rules[comment.regra_id]
            if rule is not None and rule.tipo == "obrigatoria":
                continue  # E4: rule_catalog_service._ignored_suppressions already reports it
            key = (comment.regra_id, arquivo.caminho, elemento)
            if rule is not None and comment.motivo:
                present.add(key)
            if not touched:
                continue
            if rule is None:
                nome = f"a regra {comment.regra_id!r} não existe no catálogo." if comment.regra_id else "falta o RegraId."
                findings.append(_invalid(arquivo.caminho, comment, elemento, None, nome))
            elif not comment.motivo:
                findings.append(_invalid(
                    arquivo.caminho, comment, elemento, rule,
                    f"falta o motivo (formato: difsec:ignore {rule.regra_id} motivo: <texto>).",
                ))
            else:
                wanted.setdefault(key, comment.motivo)

    analyzed = [a.caminho for a in contexto.arquivos]
    active = repos.catalog.list_active_suppressions(analyzed)
    # "Vale até ser removida do código": a file this review read no longer carries the comment.
    repos.catalog.deactivate_suppressions([
        s.supressao_id for s in active if (s.regra_id, s.arquivo, s.elemento) not in present
    ])
    kept = {(s.regra_id, s.arquivo, s.elemento) for s in active if (s.regra_id, s.arquivo, s.elemento) in present}
    for (regra_id, caminho, elemento), motivo in wanted.items():
        if (regra_id, caminho, elemento) not in kept:
            repos.catalog.add_suppression(Suppression(
                regra_id=regra_id, arquivo=caminho, elemento=elemento, motivo=motivo, pr_id=pr_id,
            ))
    return findings


def approving_reviewer(reviewers: list[dict]) -> str | None:
    """The reviewer whose vote approves the PR's suppressions, if any (Azure Repos' reviewers, as
    infrastructure/vcs/azure_devops_client._normalize_pull_request lists them)."""
    approving = sorted((r for r in reviewers if int(r.get("vote") or 0) >= VOTO_APROVACAO), key=lambda r: -int(r["vote"]))
    if not approving:
        return None
    first = approving[0]
    return first.get("unique_name") or first.get("name") or None


def apply_votes(repos, pr_id: str, reviewers: list[dict]) -> int:
    """Approves the PR's pending suppressions when a reviewer approved the PR. Returns how many."""
    reviewer = approving_reviewer(reviewers)
    if reviewer is None:
        return 0
    return repos.catalog.approve_pending_suppressions(pr_id, reviewer, _utcnow())


def covering(suppressions: list[Suppression], regra_id: str | None, arquivo: str, elemento: str | None) -> Suppression | None:
    """The active suppression that speaks for a finding, preferring an approved one."""
    alvo = elemento or ARQUIVO_INTEIRO
    matches = [s for s in suppressions if s.ativa and s.regra_id == regra_id and s.arquivo == arquivo and s.elemento == alvo]
    matches.sort(key=lambda s: not s.aprovada)
    return matches[0] if matches else None
