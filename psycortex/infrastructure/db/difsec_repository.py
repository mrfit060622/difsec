"""Persistence for the `difsec` schema (infrastructure/db/difsec_models.py) — same Session-per-
unit-of-work shape as every Sql*Repository in repositories.py, exposed as
`RepositoryProvider.difsec`.
"""

from __future__ import annotations

import json
from dataclasses import asdict

from datetime import datetime, timezone

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from psycortex.domain.difsec import (
    AgentExecutionRecord,
    AzureAction,
    GoldenCase,
    GoldenCaseResult,
    GoldenExpected,
    GoldenRunSummary,
    ReportedFinding,
    ReviewExecutionRecord,
)
from psycortex.infrastructure.db import difsec_models as d


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _azure_action(r: d.AcaoAzureModel) -> AzureAction:
    return AzureAction(
        demanda_id=r.demanda_id, pr_id=r.pr_id, tipo=r.tipo, chave=r.chave, estado=r.estado, tentativas=r.tentativas,
        commit_hash=r.commit_hash, detalhe=r.detalhe, criada_em=r.criada_em, atualizada_em=r.atualizada_em,
    )


class SqlDifSecRepository:
    def __init__(self, session: Session):
        self._s = session

    # --- ExecucaoReview / ExecucaoAgente -----------------------------------------------------

    def replace_review_execution(self, record: ReviewExecutionRecord) -> int:
        """Idempotent per demand: re-recording a demand (a backfill re-run, a redone analysis)
        replaces its previous row and agent rows instead of adding a second one."""
        previous_ids = self._s.execute(
            select(d.ExecucaoReviewModel.execucao_id).where(d.ExecucaoReviewModel.demanda_id == record.demanda_id)
        ).scalars().all()

        row = d.ExecucaoReviewModel(
            pr_id=record.pr_id,
            commit_hash=record.commit_hash,
            nivel_risco=record.nivel_risco,
            decisao=record.decisao,
            sla_estourado=record.sla_estourado,
            duracao_ms=record.duracao_ms,
            iniciado_em=record.iniciado_em,
            demanda_id=record.demanda_id,
            decisao_humana=record.decisao_humana,
            decidido_por=record.decidido_por,
            decidido_em=record.decidido_em,
        )
        self._s.add(row)
        self._s.flush()
        for agent in record.agentes:
            self._s.add(d.ExecucaoAgenteModel(execucao_id=row.execucao_id, **asdict(agent)))
        if previous_ids:
            # E2: findings (difsec.Achado, with their feedback) follow the review to its new row.
            self._s.execute(
                update(d.AchadoModel).where(d.AchadoModel.execucao_id.in_(previous_ids)).values(execucao_id=row.execucao_id)
            )
            self._s.execute(delete(d.ExecucaoAgenteModel).where(d.ExecucaoAgenteModel.execucao_id.in_(previous_ids)))
            self._s.execute(delete(d.ExecucaoReviewModel).where(d.ExecucaoReviewModel.execucao_id.in_(previous_ids)))
        self._s.flush()
        return row.execucao_id

    def list_review_executions(self) -> list[ReviewExecutionRecord]:
        reviews = self._s.execute(select(d.ExecucaoReviewModel).order_by(d.ExecucaoReviewModel.execucao_id)).scalars().all()
        agents = self._s.execute(select(d.ExecucaoAgenteModel)).scalars().all()
        by_review: dict[int, list[AgentExecutionRecord]] = {}
        for a in agents:
            by_review.setdefault(a.execucao_id, []).append(
                AgentExecutionRecord(a.agente, a.modelo, a.tokens_entrada, a.tokens_saida, a.duracao_ms)
            )
        return [
            ReviewExecutionRecord(
                demanda_id=r.demanda_id, pr_id=r.pr_id, commit_hash=r.commit_hash, decisao=r.decisao,
                duracao_ms=r.duracao_ms, iniciado_em=r.iniciado_em, agentes=by_review.get(r.execucao_id, []),
                nivel_risco=r.nivel_risco, sla_estourado=r.sla_estourado, execucao_id=r.execucao_id,
            )
            for r in reviews
        ]

    def get_review_execution(self, execucao_id: int) -> ReviewExecutionRecord | None:
        r = self._s.get(d.ExecucaoReviewModel, execucao_id)
        if r is None:
            return None
        return ReviewExecutionRecord(
            demanda_id=r.demanda_id, pr_id=r.pr_id, commit_hash=r.commit_hash, decisao=r.decisao,
            duracao_ms=r.duracao_ms, iniciado_em=r.iniciado_em, nivel_risco=r.nivel_risco, sla_estourado=r.sla_estourado,
            execucao_id=r.execucao_id, decisao_humana=r.decisao_humana, decidido_por=r.decidido_por, decidido_em=r.decidido_em,
        )

    def set_recommendation(self, execucao_id: int, decisao: str) -> None:
        """E6: Decisao is the technical recommendation, recomputed whenever the findings change."""
        row = self._s.get(d.ExecucaoReviewModel, execucao_id)
        if row is not None:
            row.decisao = decisao
            self._s.flush()

    # --- AcaoAzure (E6) ----------------------------------------------------------------------

    def get_azure_action(self, chave: str) -> AzureAction | None:
        row = self._s.execute(select(d.AcaoAzureModel).where(d.AcaoAzureModel.chave == chave)).scalars().first()
        return _azure_action(row) if row else None

    def list_azure_actions(self, demanda_id: int) -> list[AzureAction]:
        rows = self._s.execute(
            select(d.AcaoAzureModel).where(d.AcaoAzureModel.demanda_id == demanda_id).order_by(d.AcaoAzureModel.acao_id)
        ).scalars().all()
        return [_azure_action(r) for r in rows]

    def claim_azure_action(
        self, chave: str, demanda_id: int, pr_id: str, tipo: str, commit_hash: str | None, stale_before: datetime,
    ) -> bool:
        """Takes the action for this caller: creates it, or moves it from pendente/falhou (or an
        em_andamento abandoned before `stale_before`) to em_andamento. False when it is already
        done, blocked, or being done by someone else right now. The unique Chave plus the
        conditional UPDATE are what make a duplicate request a no-op."""
        now = _utcnow()
        existing = self._s.execute(select(d.AcaoAzureModel.acao_id).where(d.AcaoAzureModel.chave == chave)).scalars().first()
        if existing is None:
            # Meant for a unit of work of its own (the caller commits right after): on a lost race
            # the rollback only discards this insert.
            try:
                self._s.add(d.AcaoAzureModel(
                    demanda_id=demanda_id, pr_id=pr_id[:50], tipo=tipo, chave=chave, estado="em_andamento",
                    tentativas=1, commit_hash=commit_hash, criada_em=now, atualizada_em=now,
                ))
                self._s.flush()
                return True
            except IntegrityError:
                self._s.rollback()  # someone else created it in between: fall through to the conditional update
        result = self._s.execute(
            update(d.AcaoAzureModel)
            .where(
                d.AcaoAzureModel.chave == chave,
                or_(
                    d.AcaoAzureModel.estado.in_(("pendente", "falhou")),
                    and_(d.AcaoAzureModel.estado == "em_andamento", d.AcaoAzureModel.atualizada_em < stale_before),
                ),
            )
            .values(estado="em_andamento", tentativas=d.AcaoAzureModel.tentativas + 1, atualizada_em=now, commit_hash=commit_hash)
            .execution_options(synchronize_session=False)
        )
        self._s.flush()
        return (result.rowcount or 0) == 1

    def finish_azure_action(self, chave: str, estado: str, detalhe: str | None = None) -> None:
        row = self._s.execute(select(d.AcaoAzureModel).where(d.AcaoAzureModel.chave == chave)).scalars().first()
        if row is not None:
            row.estado = estado
            row.detalhe = detalhe
            row.atualizada_em = _utcnow()
            self._s.flush()

    # --- FilaRevisaoPr / CicloPollingPr (E6 polling) -----------------------------------------

    def get_queue_item(self, chave: str) -> d.FilaRevisaoPrModel | None:
        return self._s.execute(select(d.FilaRevisaoPrModel).where(d.FilaRevisaoPrModel.chave == chave)).scalars().first()

    def add_queue_item(self, **values) -> bool:
        """False when the key is already queued (another cycle or process got there first)."""
        now = _utcnow()
        try:
            self._s.add(d.FilaRevisaoPrModel(estado="pendente", tentativas=0, criado_em=now, atualizado_em=now, **values))
            self._s.flush()
            return True
        except IntegrityError:
            self._s.rollback()
            return False

    def list_queue_items(self, estados: tuple[str, ...] | None = None) -> list[d.FilaRevisaoPrModel]:
        query = select(d.FilaRevisaoPrModel).order_by(d.FilaRevisaoPrModel.criado_em, d.FilaRevisaoPrModel.fila_id)
        if estados is not None:
            query = query.where(d.FilaRevisaoPrModel.estado.in_(estados))
        return list(self._s.execute(query).scalars().all())

    def set_queue_state(self, fila_id: int, estado: str, detalhe: str | None = None, demanda_id: int | None = None) -> None:
        row = self._s.get(d.FilaRevisaoPrModel, fila_id)
        if row is None:
            return
        row.estado = estado
        row.detalhe = detalhe
        row.possuido_ate = None
        if demanda_id is not None:
            row.demanda_id = demanda_id
        row.atualizado_em = _utcnow()
        self._s.flush()

    def claim_queue_item(self, fila_id: int, now: datetime, lease_until: datetime, max_tentativas: int) -> bool:
        """pendente, falhou with attempts left, or em_andamento whose lease ran out -> em_andamento,
        in one conditional UPDATE: of two cycles (or processes) only one gets it."""
        result = self._s.execute(
            update(d.FilaRevisaoPrModel)
            .where(
                d.FilaRevisaoPrModel.fila_id == fila_id,
                or_(
                    d.FilaRevisaoPrModel.estado == "pendente",
                    and_(d.FilaRevisaoPrModel.estado == "falhou", d.FilaRevisaoPrModel.tentativas < max_tentativas),
                    and_(d.FilaRevisaoPrModel.estado == "em_andamento", d.FilaRevisaoPrModel.possuido_ate < now),
                ),
            )
            .values(estado="em_andamento", possuido_ate=lease_until, tentativas=d.FilaRevisaoPrModel.tentativas + 1, atualizado_em=now)
            .execution_options(synchronize_session=False)
        )
        self._s.flush()
        return (result.rowcount or 0) == 1

    def start_polling_cycle(self) -> int:
        row = d.CicloPollingPrModel(iniciado_em=_utcnow())
        self._s.add(row)
        self._s.flush()
        return row.ciclo_id

    def finish_polling_cycle(self, ciclo_id: int, **counts) -> None:
        row = self._s.get(d.CicloPollingPrModel, ciclo_id)
        if row is None:
            return
        for key, value in counts.items():
            setattr(row, key, value)
        row.finalizado_em = _utcnow()
        self._s.flush()

    def last_polling_cycle(self) -> d.CicloPollingPrModel | None:
        return self._s.execute(
            select(d.CicloPollingPrModel).order_by(d.CicloPollingPrModel.ciclo_id.desc())
        ).scalars().first()

    def acquire_polling_lock(self, now: datetime, until: datetime) -> bool:
        """ConfiguracaoReview.PollingTravaAte as a lease: free when empty or in the past. One
        conditional UPDATE, so two processes can't both run a cycle."""
        result = self._s.execute(
            update(d.ConfiguracaoReviewModel)
            .where(
                d.ConfiguracaoReviewModel.chave == "PollingTravaAte",
                or_(d.ConfiguracaoReviewModel.valor == "", d.ConfiguracaoReviewModel.valor < now.isoformat(timespec="seconds")),
            )
            .values(valor=until.isoformat(timespec="seconds"))
            .execution_options(synchronize_session=False)
        )
        self._s.flush()
        return (result.rowcount or 0) == 1

    def release_polling_lock(self) -> None:
        self._s.execute(
            update(d.ConfiguracaoReviewModel).where(d.ConfiguracaoReviewModel.chave == "PollingTravaAte").values(valor="")
            .execution_options(synchronize_session=False)
        )
        self._s.flush()

    # --- CacheHunk (E7) ----------------------------------------------------------------------

    def list_hunk_hashes(self, pr_id: str) -> set[str]:
        return set(self._s.execute(select(d.CacheHunkModel.hash_hunk).where(d.CacheHunkModel.pr_id == pr_id)).scalars().all())

    def add_hunks(self, pr_id: str, hunks: list[tuple[str, str]]) -> int:
        """Idempotent: a hunk already recorded for this PR is skipped. Returns how many were new."""
        known = self.list_hunk_hashes(pr_id)
        added = 0
        for hash_hunk, arquivo in hunks:
            if hash_hunk in known:
                continue
            known.add(hash_hunk)
            self._s.add(d.CacheHunkModel(pr_id=pr_id[:50], hash_hunk=hash_hunk, arquivo=arquivo[:400], revisado_em=_utcnow()))
            added += 1
        self._s.flush()
        return added

    def get_review_execution_id_for_demand(self, demand_id: int) -> int | None:
        return self._s.execute(
            select(d.ExecucaoReviewModel.execucao_id).where(d.ExecucaoReviewModel.demanda_id == demand_id)
        ).scalars().first()

    # --- Golden set --------------------------------------------------------------------------

    def create_golden_case(self, case: GoldenCase) -> GoldenCase:
        row = d.GoldenSetCasoModel(
            pr_origem_id=case.pr_origem_id, commit_base=case.commit_base, commit_head=case.commit_head,
            categoria=case.categoria, descricao=case.descricao,
        )
        self._s.add(row)
        self._s.flush()
        for expected in case.esperados:
            self._s.add(d.GoldenSetEsperadoModel(
                caso_id=row.caso_id, regra_id=expected.regra_id, arquivo=expected.arquivo,
                linha=expected.linha, descricao=expected.descricao,
            ))
        self._s.flush()
        return self._golden_case(row)

    def find_golden_case(self, commit_base: str, commit_head: str) -> GoldenCase | None:
        row = self._s.execute(
            select(d.GoldenSetCasoModel).where(
                d.GoldenSetCasoModel.commit_base == commit_base, d.GoldenSetCasoModel.commit_head == commit_head,
            )
        ).scalars().first()
        return self._golden_case(row) if row else None

    def list_golden_cases(self) -> list[GoldenCase]:
        rows = self._s.execute(select(d.GoldenSetCasoModel).order_by(d.GoldenSetCasoModel.caso_id)).scalars().all()
        return [self._golden_case(r) for r in rows]

    def _golden_case(self, row: d.GoldenSetCasoModel) -> GoldenCase:
        expected = self._s.execute(
            select(d.GoldenSetEsperadoModel)
            .where(d.GoldenSetEsperadoModel.caso_id == row.caso_id)
            .order_by(d.GoldenSetEsperadoModel.esperado_id)
        ).scalars().all()
        return GoldenCase(
            caso_id=row.caso_id, pr_origem_id=row.pr_origem_id, commit_base=row.commit_base.strip(),
            commit_head=row.commit_head.strip(), categoria=row.categoria, descricao=row.descricao,
            esperados=[
                GoldenExpected(arquivo=e.arquivo, descricao=e.descricao, regra_id=e.regra_id, linha=e.linha, esperado_id=e.esperado_id)
                for e in expected
            ],
        )

    def save_golden_run(self, summary: GoldenRunSummary) -> int:
        run = d.GoldenSetExecucaoModel(versao_difsec=summary.versao_difsec, recall=summary.recall, precisao=summary.precisao)
        self._s.add(run)
        self._s.flush()
        for result in summary.resultados:
            self._s.add(d.GoldenSetResultadoModel(
                golden_execucao_id=run.golden_execucao_id, caso_id=result.caso_id, modo=result.modo,
                esperados=result.esperados, esperados_encontrados=result.esperados_encontrados,
                reportados=result.reportados, reportados_corretos=result.reportados_corretos,
                achados_json=json.dumps([asdict(f) for f in result.achados], ensure_ascii=False, sort_keys=True),
                execucao_id=result.execucao_id, erro=result.erro,
            ))
        self._s.flush()
        return run.golden_execucao_id

    def list_golden_review_execution_ids(self) -> set[int]:
        """Reviews a golden run created ('completo' mode) — excluded from the baseline, which
        must describe real PRs only."""
        return set(self._s.execute(
            select(d.GoldenSetResultadoModel.execucao_id).where(d.GoldenSetResultadoModel.execucao_id.is_not(None))
        ).scalars().all())

    def list_golden_results(self, golden_execucao_id: int) -> list[GoldenCaseResult]:
        rows = self._s.execute(
            select(d.GoldenSetResultadoModel)
            .where(d.GoldenSetResultadoModel.golden_execucao_id == golden_execucao_id)
            .order_by(d.GoldenSetResultadoModel.caso_id)
        ).scalars().all()
        return [
            GoldenCaseResult(
                caso_id=r.caso_id, modo=r.modo, esperados=r.esperados, esperados_encontrados=r.esperados_encontrados,
                reportados=r.reportados, reportados_corretos=r.reportados_corretos,
                achados=[ReportedFinding(**f) for f in json.loads(r.achados_json)], execucao_id=r.execucao_id, erro=r.erro,
            )
            for r in rows
        ]
