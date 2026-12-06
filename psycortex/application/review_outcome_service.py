"""PLANO-DIFSEC E6 — a review's findings, consolidated for the human reviewer.

The decision on a PR is always a human's, in PsyCortex (tech lead, 2026-10-24). This module only:
- records the AI's considerations in difsec.Achado (origem 'ia', task 1), next to the rules';
- reads a review's own findings (its ExecucaoId only — the legacy sweep's debt rows, ExecucaoId
  NULL, never enter) with the suppressions that cover them;
- keeps difsec.ExecucaoReview.Decisao as the technical recommendation (domain/review_outcome.py)
  — what the findings point to, never an approval or a rejection by itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from psycortex.application import suppression_service
from psycortex.domain.entities import CommitteeDecision
from psycortex.domain.review_outcome import (
    ORIGEM_IA,
    SEVERIDADE_IA,
    OutcomeFinding,
    count_by_severity,
    recommend,
)


@dataclass
class ReviewOutcome:
    execucao_id: int
    pr_id: str
    commit_hash: str
    recomendacao: str
    contagem: dict[str, int]
    achados: list[OutcomeFinding] = field(default_factory=list)
    supressoes_pendentes: int = 0
    decisao_humana: str | None = None
    decidido_por: str | None = None


def ai_finding_rows(decision: CommitteeDecision | None) -> list[dict]:
    """One row per committee member that had something to say: its findings, risks and
    recommendations. The AI doesn't point at lines today, so a row is about the whole PR."""
    if decision is None:
        return []
    rows = []
    for verdict in decision.individual_verdicts:
        partes = [
            (titulo, (texto or "").strip())
            for titulo, texto in (("Achados", verdict.findings), ("Riscos", verdict.risks), ("Recomendações", verdict.recommendations))
        ]
        partes = [(t, x) for t, x in partes if x and x.lower() not in ("nenhum", "nenhuma", "n/a", "-")]
        if not partes:
            continue
        rows.append({
            "arquivo": "", "linha": None, "elemento": verdict.specialist_key[:256], "situacao": None,
            "severidade": SEVERIDADE_IA,
            "mensagem": "\n\n".join(f"{t}: {x}" for t, x in partes),
        })
    return rows


def outcome_findings(repos, execucao_id: int) -> tuple[list[OutcomeFinding], int]:
    """(the review's findings with their suppression state, how many suppressions of its PR are
    still waiting for a reviewer)."""
    rows = repos.catalog.list_finding_rows(execucao_id)
    arquivos = sorted({r.arquivo for r in rows if r.origem != ORIGEM_IA})
    suppressions = repos.catalog.list_active_suppressions(arquivos)
    findings = []
    for r in rows:
        coberta = (
            suppression_service.covering(suppressions, r.regra_id, r.arquivo, r.elemento)
            if r.origem != ORIGEM_IA and r.severidade == "exige_correcao" else None
        )
        findings.append(OutcomeFinding(
            origem=r.origem, severidade=r.severidade, arquivo=r.arquivo, mensagem=r.mensagem, regra_id=r.regra_id,
            regra_versao=r.regra_versao, linha=r.linha, elemento=r.elemento, situacao=r.situacao,
            suprimido_por=coberta.aprovado_por if coberta and coberta.aprovada else None,
            supressao_pendente=bool(coberta and not coberta.aprovada),
        ))
    pr_id = rows[0].pr_id if rows else None
    pendentes = sum(1 for s in repos.catalog.list_active_suppressions() if s.pr_id == pr_id and not s.aprovada) if pr_id else 0
    return findings, pendentes


def refresh_recommendation(repos, execucao_id: int) -> str | None:
    """Recomputes ExecucaoReview.Decisao from what is stored now. The caller commits."""
    if repos.difsec.get_review_execution(execucao_id) is None:
        return None
    findings, _ = outcome_findings(repos, execucao_id)
    decisao = recommend(findings)
    repos.difsec.set_recommendation(execucao_id, decisao)
    return decisao


def get_outcome(repos, execucao_id: int) -> ReviewOutcome | None:
    row = repos.difsec.get_review_execution(execucao_id)
    if row is None:
        return None
    findings, pendentes = outcome_findings(repos, execucao_id)
    return ReviewOutcome(
        execucao_id=execucao_id, pr_id=row.pr_id, commit_hash=row.commit_hash, recomendacao=recommend(findings),
        contagem=count_by_severity(findings), achados=findings, supressoes_pendentes=pendentes,
        decisao_humana=row.decisao_humana, decidido_por=row.decidido_por,
    )


def demand_outcome(demand_id: int) -> dict | None:
    """What PsyCortex shows the reviewer for a demand (API and CLI): the technical
    recommendation, the counts, every finding, the human decision and what DifSec did on Azure
    DevOps for it. None when the demand has no recorded review."""
    from dataclasses import asdict

    from psycortex.container import get_repository_provider

    with get_repository_provider() as repos:
        execucao_id = repos.difsec.get_review_execution_id_for_demand(demand_id)
        outcome = get_outcome(repos, execucao_id) if execucao_id is not None else None
        actions = repos.difsec.list_azure_actions(demand_id)
    if outcome is None:
        return None
    return {
        "execucao_id": outcome.execucao_id,
        "pr_id": outcome.pr_id,
        "commit": outcome.commit_hash,
        "recomendacao_tecnica": outcome.recomendacao,
        "contagem": outcome.contagem,
        "supressoes_pendentes": outcome.supressoes_pendentes,
        "decisao_humana": outcome.decisao_humana,
        "decidido_por": outcome.decidido_por,
        "achados": [asdict(f) for f in outcome.achados],
        "acoes_azure": [asdict(a) for a in actions],
    }


def reevaluate(demand_id: int) -> dict | None:
    """Runs the catalog again over the same analyzed commit and re-reads the reviewers' votes —
    rules only, no AI call, seconds. Republishes the analysis when PublicarNoAzure is on."""
    from psycortex.application import review_publication_service, rule_catalog_service

    if rule_catalog_service.check_review(demand_id) is None:
        return None
    review_publication_service.refresh_suppression_votes(demand_id)
    review_publication_service.publish_analysis(demand_id)
    return demand_outcome(demand_id)
