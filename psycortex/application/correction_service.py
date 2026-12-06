"""Demanda de correção: a new demand that re-checks a fixed version of the code against the
committee findings of an earlier demand (ADR-0028). The original demand stays untouched — its
verdict, human decision and audit trail keep describing the code that was actually analyzed — and
the correction gets the original's findings as context (via `Demand.origin_context`, never mixed
into `description` — see build_origin_context and ADR-0029) plus the diff of the fix.
"""

from __future__ import annotations

from psycortex.application.code_review_service import submit_git_diff_review, submit_pasted_diff_review
from psycortex.container import get_repository_provider
from psycortex.domain.entities import CommitteeDecision, Demand
from psycortex.domain.enums import DemandStatus

# Statuses where the origin's committee analysis is final enough to be corrected. A pending/running
# demand has no verdict yet; a failed one has nothing to compare against.
CORRECTABLE_STATUSES = frozenset(
    str(s) for s in (DemandStatus.NEEDS_HUMAN_REVIEW, DemandStatus.PAUSED, DemandStatus.REJECTED, DemandStatus.COMPLETED)
)

_MAX_ITEMS_PER_LIST = 10
_MAX_ITEM_CHARS = 500
_MAX_SUMMARY_CHARS = 1500


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _bullets(title: str, items: list[str]) -> list[str]:
    if not items:
        return []
    lines = ["", f"{title}:"]
    lines += [f"- {_clip(item, _MAX_ITEM_CHARS)}" for item in items[:_MAX_ITEMS_PER_LIST]]
    if len(items) > _MAX_ITEMS_PER_LIST:
        lines.append(f"- (+{len(items) - _MAX_ITEMS_PER_LIST} item(ns) omitido(s) por tamanho)")
    return lines


# Both code_review_service.py's submit_git_diff_review and submit_pasted_diff_review build their
# description as "<prose>\n\nDiff:\n```diff\n<diff>\n```" — splitting on this exact marker mirrors
# frontend/src/lib/diff/splitDescription.ts, so the origin's diff itself is never duplicated into
# the correction's context (it's a different diff being reviewed here); only the human-written
# reasoning/context behind it is. A plain-text demand (no diff at all) has no such marker, so the
# whole description is the "prose" already.
_DIFF_MARKER = "\n\nDiff:\n```diff\n"


def _origin_description_summary(description: str) -> str:
    prose = description.split(_DIFF_MARKER, 1)[0].strip()
    return _clip(prose, _MAX_SUMMARY_CHARS) if prose else "(sem descrição em texto — a demanda original era só um diff)"


def build_origin_context(origin: Demand, decision: CommitteeDecision) -> str:
    """Built from the persisted committee decision (not from the knowledge graph), so it's
    deterministic and always about this exact origin demand."""
    lines = [
        f"Demanda de correção da demanda #{origin.id} (\"{origin.title}\").",
        "",
        f"Descrição original da demanda #{origin.id}:",
        _origin_description_summary(origin.description),
    ]
    if origin.business_notes:
        lines += [
            "",
            "Observação de negócio registrada nesta demanda (regra de negócio confirmada por um humano — "
            "trate como fato, não como algo a questionar):",
            _clip(origin.business_notes, _MAX_SUMMARY_CHARS),
        ]
    lines += [
        "",
        f"Parecer anterior do Comitê Técnico (veredito: {decision.consolidated_verdict}):",
        _clip(decision.summary, _MAX_SUMMARY_CHARS),
    ]
    lines += _bullets("Riscos apontados", decision.risks)
    lines += _bullets("Itens reprovados", decision.rejected_items)
    lines += _bullets("Pendências", decision.pending_items)
    lines += _bullets("Recomendações", decision.recommendations)
    if decision.approved_by:
        lines += ["", f"Decisão humana anterior: aprovada por {decision.approved_by}. Justificativa: {decision.approval_justification}"]
    if decision.rejected_by:
        lines += ["", f"Decisão humana anterior: reprovada por {decision.rejected_by}. Justificativa: {decision.rejection_justification}"]
    lines += [
        "",
        "Objetivo desta revisão: verificar, item a item, se os riscos, itens reprovados, pendências e "
        "recomendações acima foram atendidos pelo diff da correção, e se a correção introduziu problemas "
        "novos. Analise o diff como correção do trabalho anterior, não como código novo isolado.",
    ]
    return "\n".join(lines)


def submit_correction_demand(
    project_slug: str, origin_demand_id: int, head_ref: str | None = None, base_ref: str | None = None,
    before_code: str | None = None, after_code: str | None = None, file_path: str | None = None, note: str = "",
    submitted_by: str | None = None, submitted_by_level: str | None = None,
) -> Demand:
    """Two ways to supply the fix, exactly one of which must be given: `head_ref` (git; the diff is
    `base_ref`...`head_ref`, with `base_ref` defaulting to the commit the origin demand analyzed) or
    `before_code` + `after_code` + `file_path` (pasted — `file_path` optional, same fallback-to-
    slugified-title behavior as submit_pasted_diff_review). Raises ValueError for every
    precondition failure, same convention as create_demand/submit_git_diff_review."""
    git_mode = bool(head_ref)
    pasted_mode = bool(before_code and after_code)
    if git_mode == pasted_mode:
        raise ValueError("Informe head_ref (revisão via git) ou before_code e after_code (código colado), não os dois nem nenhum.")

    with get_repository_provider() as repos:
        project = repos.projects.get_by_slug(project_slug)
        if project is None:
            raise ValueError(f"Projeto desconhecido: '{project_slug}'. Rode scripts/seed_project.py primeiro.")
        origin = repos.demands.get(origin_demand_id)
        if origin is None or origin.project_id != project.id:
            raise ValueError(f"Demanda de origem {origin_demand_id} não encontrada neste projeto.")
        if origin.status not in CORRECTABLE_STATUSES:
            raise ValueError(f"Demanda {origin_demand_id} ainda não tem análise final para corrigir (status atual: {origin.status}).")
        run = repos.pipelines.get_run_by_demand(origin_demand_id)
        decisions = repos.pipelines.list_committee_decisions(run.id) if run else []
        if not decisions:
            raise ValueError(f"Demanda {origin_demand_id} não tem parecer do comitê para comparar.")
        decision = max(decisions, key=lambda d: d.round_number)

    context = build_origin_context(origin, decision)

    if git_mode:
        base = base_ref or origin.analyzed_commit
        if not base:
            raise ValueError(
                f"A demanda {origin_demand_id} não registra o commit analisado (não veio de uma revisão git ou é anterior a este "
                "recurso). Informe base_ref."
            )
        return submit_git_diff_review(project_slug, base, head_ref, origin=origin, origin_context=context)

    description = f"Observação do analista: {note.strip()}" if note.strip() else ""
    return submit_pasted_diff_review(
        project_slug, f"Correção #{origin.id} — revisão de código (diff colado)", description, before_code, after_code,
        file_path, submitted_by, submitted_by_level, origin_demand_id=origin.id, origin_context=context,
    )
