"""Persistence for the rule catalog (PLANO-DIFSEC E2, Anexo B: difsec.Regra and its child tables,
RegraHistorico, Achado, ConfiguracaoReview) — same Session-per-unit-of-work shape as
difsec_repository.py, exposed as `RepositoryProvider.catalog`.

A rule's current version is the Regra row plus its RegraParametro/RegraSeveridade/RegraExemplo
rows; every earlier version is a RegraHistorico row holding the whole rule as JSON.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from psycortex.domain.rule_catalog import CatalogFinding, Rule, RuleExample, RuleHistoryEntry
from psycortex.domain.suppression import Suppression
from psycortex.infrastructure.db import difsec_models as d


def encode_param(value) -> str:
    """Anexo B: JSON when the value is a list or a map; the plain text otherwise."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def decode_param(text: str):
    stripped = text.strip()
    if stripped[:1] in ("[", "{"):
        try:
            return json.loads(stripped)
        except ValueError:
            pass
    return text


class SqlRuleCatalogRepository:
    def __init__(self, session: Session):
        self._s = session

    # --- Regra (current version) -------------------------------------------------------------

    def list_versions(self) -> list[tuple[str, int, str]]:
        """(RegraId, Versao, Status) of every rule — the cheap query the review's cache keys on."""
        rows = self._s.execute(select(d.RegraModel.regra_id, d.RegraModel.versao, d.RegraModel.status)).all()
        return sorted((r[0], r[1], r[2]) for r in rows)

    def list_rules(self) -> list[Rule]:
        ids = self._s.execute(select(d.RegraModel.regra_id).order_by(d.RegraModel.regra_id)).scalars().all()
        return [self.get_rule(i) for i in ids]

    def get_rule(self, regra_id: str) -> Rule | None:
        row = self._s.get(d.RegraModel, regra_id)
        if row is None:
            return None
        parametros = self._s.execute(
            select(d.RegraParametroModel).where(d.RegraParametroModel.regra_id == regra_id).order_by(d.RegraParametroModel.chave)
        ).scalars().all()
        severidades = self._s.execute(
            select(d.RegraSeveridadeModel).where(d.RegraSeveridadeModel.regra_id == regra_id)
        ).scalars().all()
        exemplos = self._s.execute(
            select(d.RegraExemploModel).where(d.RegraExemploModel.regra_id == regra_id).order_by(d.RegraExemploModel.exemplo_id)
        ).scalars().all()
        return Rule(
            regra_id=row.regra_id, nome=row.nome, categoria=row.categoria, tipo=row.tipo,
            alvo=[a for a in row.alvo.split(",") if a], descricao=row.descricao, remediacao=row.remediacao,
            referencia=row.referencia, status=row.status, versao=row.versao,
            parametros={p.chave: decode_param(p.valor) for p in parametros},
            severidade={s.situacao: s.severidade for s in severidades},
            exemplos=[RuleExample(tipo=e.tipo, descricao=e.descricao, conteudo=e.conteudo, exemplo_id=e.exemplo_id) for e in exemplos],
            atualizado_em=row.atualizado_em, atualizado_por=row.atualizado_por,
        )

    def write_rule(self, rule: Rule) -> None:
        """Replaces the rule's current version (row and child rows) with `rule` as given —
        versioning and history are the service's job (rule_catalog_service.save_rule)."""
        row = self._s.get(d.RegraModel, rule.regra_id)
        if row is None:
            row = d.RegraModel(regra_id=rule.regra_id)
            self._s.add(row)
        row.nome = rule.nome
        row.categoria = rule.categoria
        row.tipo = rule.tipo
        row.alvo = ",".join(rule.alvo)
        row.descricao = rule.descricao
        row.remediacao = rule.remediacao
        row.referencia = rule.referencia
        row.status = rule.status
        row.versao = rule.versao
        row.atualizado_em = rule.atualizado_em or datetime.now(timezone.utc).replace(tzinfo=None)
        row.atualizado_por = rule.atualizado_por
        self._s.flush()
        for model in (d.RegraParametroModel, d.RegraSeveridadeModel, d.RegraExemploModel):
            self._s.execute(delete(model).where(model.regra_id == rule.regra_id))
        for chave, valor in rule.parametros.items():
            self._s.add(d.RegraParametroModel(regra_id=rule.regra_id, chave=chave, valor=encode_param(valor)))
        for situacao, severidade in rule.severidade.items():
            self._s.add(d.RegraSeveridadeModel(regra_id=rule.regra_id, situacao=situacao, severidade=severidade))
        for exemplo in rule.exemplos:
            self._s.add(d.RegraExemploModel(
                regra_id=rule.regra_id, tipo=exemplo.tipo, descricao=exemplo.descricao, conteudo=exemplo.conteudo,
            ))
        self._s.flush()

    # --- RegraHistorico ----------------------------------------------------------------------

    def add_history(self, rule: Rule, motivo: str, alterado_por: str) -> None:
        self._s.add(d.RegraHistoricoModel(
            regra_id=rule.regra_id, versao=rule.versao,
            conteudo_json=json.dumps(rule.to_json(), ensure_ascii=False), motivo=motivo, alterado_por=alterado_por,
        ))
        self._s.flush()

    def list_history(self, regra_id: str) -> list[RuleHistoryEntry]:
        rows = self._s.execute(
            select(d.RegraHistoricoModel).where(d.RegraHistoricoModel.regra_id == regra_id)
            .order_by(d.RegraHistoricoModel.versao.desc(), d.RegraHistoricoModel.historico_id.desc())
        ).scalars().all()
        return [
            RuleHistoryEntry(
                historico_id=r.historico_id, regra_id=r.regra_id, versao=r.versao,
                regra=Rule.from_json(json.loads(r.conteudo_json)), motivo=r.motivo,
                alterado_por=r.alterado_por, alterado_em=r.alterado_em,
            )
            for r in rows
        ]

    # --- ConfiguracaoReview ------------------------------------------------------------------

    def get_config(self, chave: str) -> str | None:
        row = self._s.get(d.ConfiguracaoReviewModel, chave)
        return row.valor if row else None

    def set_config(self, chave: str, valor: str) -> None:
        row = self._s.get(d.ConfiguracaoReviewModel, chave)
        if row is None:
            self._s.add(d.ConfiguracaoReviewModel(chave=chave, valor=valor))
        else:
            row.valor = valor
        self._s.flush()

    # --- Achado ------------------------------------------------------------------------------

    def replace_rule_findings(self, execucao_id: int, pr_id: str, findings: list[CatalogFinding]) -> None:
        """Idempotent per review: re-checking a review replaces its catalog findings (origem
        'regra'); AI findings are left alone."""
        self._s.execute(
            delete(d.AchadoModel).where(d.AchadoModel.execucao_id == execucao_id, d.AchadoModel.origem == "regra")
        )
        for f in findings:
            self._s.add(d.AchadoModel(
                execucao_id=execucao_id, pr_id=pr_id, regra_id=f.regra_id or None, regra_versao=f.regra_versao or None, origem="regra",
                arquivo=f.arquivo[:400], linha=f.linha, elemento=(f.elemento or None) and f.elemento[:256],
                situacao=f.situacao, severidade=f.severidade, mensagem=f.mensagem,
            ))
        self._s.flush()

    def replace_legacy_findings(self, pr_id: str, regra_id: str, findings: list[CatalogFinding]) -> int:
        """E4, task 9: a legacy sweep's findings — no review behind them (ExecucaoId NULL), keyed by
        the sweep's PrId (`legado-<commit>`) and the rule. Re-running the same sweep replaces its
        rows, never another sweep's nor any review's. Returns how many rows it removed."""
        removed = self._s.execute(
            delete(d.AchadoModel).where(
                d.AchadoModel.execucao_id.is_(None), d.AchadoModel.pr_id == pr_id,
                d.AchadoModel.regra_id == regra_id, d.AchadoModel.origem == "regra",
            )
        ).rowcount or 0
        for f in findings:
            self._s.add(d.AchadoModel(
                execucao_id=None, pr_id=pr_id, regra_id=f.regra_id, regra_versao=f.regra_versao, origem="regra",
                arquivo=f.arquivo[:400], linha=f.linha, elemento=(f.elemento or None) and f.elemento[:256],
                situacao=f.situacao, severidade=f.severidade, mensagem=f.mensagem,
            ))
        self._s.flush()
        return removed

    def list_legacy_findings(self, pr_id: str, regra_id: str) -> list[CatalogFinding]:
        rows = self._s.execute(
            select(d.AchadoModel).where(
                d.AchadoModel.execucao_id.is_(None), d.AchadoModel.pr_id == pr_id, d.AchadoModel.regra_id == regra_id,
            ).order_by(d.AchadoModel.achado_id)
        ).scalars().all()
        return [self._finding(r) for r in rows]

    @staticmethod
    def _finding(r) -> CatalogFinding:
        return CatalogFinding(
            regra_id=r.regra_id or "", regra_versao=r.regra_versao or 0, severidade=r.severidade, arquivo=r.arquivo,
            mensagem=r.mensagem, situacao=r.situacao or "", linha=r.linha, elemento=r.elemento,
        )

    def list_findings(self, execucao_id: int) -> list[CatalogFinding]:
        rows = self._s.execute(
            select(d.AchadoModel).where(d.AchadoModel.execucao_id == execucao_id).order_by(d.AchadoModel.achado_id)
        ).scalars().all()
        return [
            CatalogFinding(
                regra_id=r.regra_id or "", regra_versao=r.regra_versao or 0, severidade=r.severidade, arquivo=r.arquivo,
                mensagem=r.mensagem, situacao=r.situacao or "", linha=r.linha, elemento=r.elemento,
            )
            for r in rows
        ]

    def list_finding_rows(self, execucao_id: int) -> list[d.AchadoModel]:
        """Every finding of a review, both origins, as stored (E6 consolidation)."""
        return list(self._s.execute(
            select(d.AchadoModel).where(d.AchadoModel.execucao_id == execucao_id).order_by(d.AchadoModel.achado_id)
        ).scalars().all())

    def replace_ai_findings(self, execucao_id: int, pr_id: str, rows: list[dict]) -> None:
        """E6 task 1: the AI's considerations of a review (origem 'ia', RegraId NULL). Idempotent
        per review, like replace_rule_findings for the rules."""
        self._s.execute(
            delete(d.AchadoModel).where(d.AchadoModel.execucao_id == execucao_id, d.AchadoModel.origem == "ia")
        )
        for row in rows:
            self._s.add(d.AchadoModel(execucao_id=execucao_id, pr_id=pr_id, origem="ia", regra_id=None, regra_versao=None, **row))
        self._s.flush()

    # --- Supressao (E6) ----------------------------------------------------------------------

    @staticmethod
    def _suppression(r: d.SupressaoModel) -> Suppression:
        return Suppression(
            regra_id=r.regra_id, arquivo=r.arquivo, elemento=r.elemento, motivo=r.motivo, pr_id=r.pr_id,
            aprovado_por=r.aprovado_por, aprovado_em=r.aprovado_em, ativa=r.ativa, supressao_id=r.supressao_id,
        )

    def list_active_suppressions(self, arquivos: list[str] | None = None) -> list[Suppression]:
        query = select(d.SupressaoModel).where(d.SupressaoModel.ativa.is_(True))
        if arquivos is not None:
            if not arquivos:
                return []
            query = query.where(d.SupressaoModel.arquivo.in_(arquivos))
        return [self._suppression(r) for r in self._s.execute(query.order_by(d.SupressaoModel.supressao_id)).scalars().all()]

    def add_suppression(self, s: Suppression) -> int:
        row = d.SupressaoModel(
            regra_id=s.regra_id, arquivo=s.arquivo[:400], elemento=s.elemento[:256], motivo=s.motivo[:400], pr_id=s.pr_id,
            ativa=True,
        )
        self._s.add(row)
        self._s.flush()
        return row.supressao_id

    def approve_pending_suppressions(self, pr_id: str, aprovado_por: str, aprovado_em: datetime) -> int:
        rows = self._s.execute(
            select(d.SupressaoModel).where(
                d.SupressaoModel.pr_id == pr_id, d.SupressaoModel.ativa.is_(True), d.SupressaoModel.aprovado_em.is_(None),
            )
        ).scalars().all()
        for row in rows:
            row.aprovado_por = aprovado_por[:100]
            row.aprovado_em = aprovado_em
        self._s.flush()
        return len(rows)

    def deactivate_suppressions(self, ids: list[int]) -> None:
        for supressao_id in ids:
            row = self._s.get(d.SupressaoModel, supressao_id)
            if row is not None:
                row.ativa = False
        self._s.flush()
