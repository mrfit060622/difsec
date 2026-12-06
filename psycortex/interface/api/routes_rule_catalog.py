"""PLANO-DIFSEC E2 — the rule catalog's API, used by the "Regras" screen. Global, not
project-scoped: the catalog is one for the whole system (Anexo B).

Reading is open to everyone; every write takes `alterado_por` (the person's name, as typed —
per-user auth is deferred to the end of the plan) and is refused with 403 unless that name is in
ConfiguracaoReview.UsuariosAdminCatalogo. Checked here, server-side, not only in the screen.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from psycortex.application import rule_catalog_service as catalog
from psycortex.domain.rule_catalog import (
    SEVERIDADES,
    SITUACOES,
    STATUS,
    TIPOS,
    CatalogPermissionError,
    CatalogValidationError,
    Rule,
    RuleHistoryEntry,
    ValidationResult,
)

router = APIRouter(prefix="/catalog", tags=["catalog"])


def _rule_json(rule: Rule) -> dict[str, Any]:
    data = rule.to_json()
    data["atualizado_em"] = rule.atualizado_em
    data["atualizado_por"] = rule.atualizado_por
    data["tem_verificador"] = rule.regra_id in catalog.CHECKERS
    return data


def _validation_json(result: ValidationResult) -> dict[str, Any]:
    return {
        "verificado": result.verificado,
        "aprovada": result.aprovada,
        "mensagem": result.mensagem,
        "exemplos": [asdict(e) for e in result.exemplos],
    }


def _history_json(entry: RuleHistoryEntry) -> dict[str, Any]:
    return {
        "historico_id": entry.historico_id,
        "versao": entry.versao,
        "motivo": entry.motivo,
        "alterado_por": entry.alterado_por,
        "alterado_em": entry.alterado_em,
        "regra": entry.regra.to_json(),
    }


class RuleWriteRequest(BaseModel):
    regra: dict[str, Any]
    alterado_por: str
    motivo: str


class ValidateRequest(BaseModel):
    regra: dict[str, Any]


class ImportRequest(BaseModel):
    catalogo: dict[str, Any]
    alterado_por: str
    motivo: str


def _errors_as_http(fn):
    try:
        return fn()
    except CatalogPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CatalogValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/meta")
def get_meta() -> JSONResponse:
    """The fixed vocabularies the screen offers, and who may edit."""
    return JSONResponse(content={
        "tipos": list(TIPOS), "status": list(STATUS), "severidades": list(SEVERIDADES), "situacoes": list(SITUACOES),
        "administradores": catalog.catalog_admins(),
    })


@router.get("/rules")
def list_rules() -> JSONResponse:
    return JSONResponse(content=jsonable_encoder([_rule_json(r) for r in catalog.list_rules()]))


@router.get("/rules/{regra_id}")
def get_rule(regra_id: str) -> JSONResponse:
    rule = catalog.get_rule(regra_id)
    if rule is None:
        raise HTTPException(status_code=404, detail=f"Regra desconhecida: '{regra_id}'")
    return JSONResponse(content=jsonable_encoder(_rule_json(rule)))


@router.get("/rules/{regra_id}/history")
def get_history(regra_id: str) -> JSONResponse:
    return JSONResponse(content=jsonable_encoder([_history_json(h) for h in catalog.get_history(regra_id)]))


@router.post("/rules/{regra_id}/validate")
def validate_rule(regra_id: str, body: ValidateRequest) -> JSONResponse:
    """Runs the examples of the rule as edited (not yet saved) — the screen's "Validar" button."""
    def run():
        rule = Rule.from_json({**body.regra, "id": regra_id})
        rule.validate()
        return catalog.validate_examples(rule)
    return JSONResponse(content=_validation_json(_errors_as_http(run)))


@router.put("/rules/{regra_id}")
def save_rule(regra_id: str, body: RuleWriteRequest) -> JSONResponse:
    """Creates or changes a rule: always a new version. Status `aviso`/`ativa` with a failing
    example is saved as `rascunho` (200, with `publicada: false` and the validation result)."""
    def run():
        return catalog.save_rule(Rule.from_json({**body.regra, "id": regra_id}), body.alterado_por, body.motivo)
    outcome = _errors_as_http(run)
    return JSONResponse(content=jsonable_encoder({
        "regra": _rule_json(outcome.rule),
        "alterada": outcome.alterada,
        "publicada": outcome.publicada,
        "status_pedido": outcome.status_pedido,
        "validacao": _validation_json(outcome.validacao),
    }))


@router.get("/export")
def export_catalog() -> JSONResponse:
    return JSONResponse(
        content=jsonable_encoder(catalog.export_catalog()),
        headers={"Content-Disposition": 'attachment; filename="difsec-catalogo.json"'},
    )


@router.post("/import")
def import_catalog(body: ImportRequest) -> JSONResponse:
    items = _errors_as_http(lambda: catalog.import_catalog(body.catalogo, body.alterado_por, body.motivo))
    return JSONResponse(content=[asdict(i) for i in items])
