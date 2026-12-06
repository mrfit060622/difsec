"""PLANO-DIFSEC — the catalog's built-in checkers, one per RegraId, registered by
application/rule_catalog_service.py. Each reads only the ContextoAnalise (E3) and the rule
version in force; severities come from the catalog, never from here."""

from psycortex.application.rules.obr01_transacao import ObrigatoriaTransacaoTryCatch
from psycortex.application.rules.obr02_compatibilidade import ObrigatoriaCompatibilidade2016

BUILTIN_CHECKERS = [ObrigatoriaTransacaoTryCatch(), ObrigatoriaCompatibilidade2016()]
