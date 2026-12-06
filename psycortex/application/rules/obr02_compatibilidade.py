"""PLANO-DIFSEC E5 — OBR-02, "Compatibilidade com SQL Server 2016 SP1" (Anexo A).

Every `.sql` file of the change — procedures and loose scripts, views, functions and triggers
alike (alvo sql_proc + sql_script) — in two layers, both from the sidecar's parse (no new parse):

1. the TSql130Parser parse: a parse error rejects, with line and column. When the line matches an
   item of the list, the message names it (IS DISTINCT FROM, WINDOW, AS NODE... never parse in 130);
2. the catalog's `itens_proibidos`, for what the parser accepts but 2016 SP1 doesn't have. Each
   item says how it is checked (`verificacao`):
   - `funcao`: a built-in call by that name (dbo.TRIM(...) is the database's own function, a
     column named TRIM is not a call, and nothing inside a comment or a string counts);
   - `argumentos`: that call with more than `max_argumentos` arguments (LTRIM(x, '0'));
   - `collation`: a COLLATE name containing the item (`_UTF8`);
   - `sintaxe`: the regex `padrao` (case-insensitive) over the code with comments and strings
     blanked out — how a construction the screen adds is caught without a deploy.

The list is read from the rule version in force, so an item added through the screen applies in
the next review. CREATE OR ALTER is 2016 SP1 and parses: never a finding.

Situation of each finding: inside a procedure, the procedure's own (E3); outside one (a script,
view, trigger), the line's: new file -> elemento_novo, a line the PR adds -> elemento_alterado,
an old line -> elemento_nao_tocado (debt). An item with an invalid configuration is reported as
`configuracao_invalida` (no severity in the catalog, so `aviso`), which also fails the rule's
`certo` example — a broken list can't be published.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from psycortex.domain.diff_context import ELEMENTO_ALTERADO, ELEMENTO_NAO_TOCADO, ELEMENTO_NOVO
from psycortex.domain.rule_catalog import AnalysisContext, AnalyzedFile, Rule, RuleFinding

REGRA_ID = "OBR-02"
CONFIGURACAO_INVALIDA = "configuracao_invalida"
VERIFICACOES = ("funcao", "argumentos", "collation", "sintaxe")


@dataclass(frozen=True)
class ForbiddenItem:
    item: str
    verificacao: str
    desde: str = ""
    origem: str = ""
    max_argumentos: int | None = None
    padrao: re.Pattern | None = None

    @property
    def rotulo(self) -> str:
        return f"{self.item} (SQL Server {self.desde})" if self.desde else self.item

    def marca_na_linha(self, linha: str) -> bool:
        """Whether a line that failed to parse shows this item — to name it in the message."""
        if self.verificacao == "sintaxe":
            return bool(self.padrao and self.padrao.search(linha))
        if self.verificacao == "collation":
            return self.item.casefold() in linha.casefold()
        return re.search(rf"\b{re.escape(self.item)}\s*\(", linha, re.IGNORECASE) is not None


def forbidden_items(config: Rule) -> tuple[list[ForbiddenItem], list[str]]:
    """The rule's itens_proibidos, and what is wrong with the entries that can't be used."""
    raw = config.parametros.get("itens_proibidos") or []
    if not isinstance(raw, list):
        return [], ["itens_proibidos deve ser uma lista de itens (JSON)"]
    items, problems = [], []
    for n, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict) or not str(entry.get("item") or "").strip():
            problems.append(f"item {n}: informe ao menos \"item\" e \"verificacao\"")
            continue
        nome = str(entry["item"]).strip()
        verificacao = str(entry.get("verificacao") or "").strip()
        if verificacao not in VERIFICACOES:
            problems.append(f"{nome}: verificacao deve ser uma de {', '.join(VERIFICACOES)}")
            continue
        max_argumentos, padrao = None, None
        if verificacao == "argumentos":
            try:
                max_argumentos = int(entry.get("max_argumentos"))
            except (TypeError, ValueError):
                problems.append(f"{nome}: verificacao argumentos exige max_argumentos (número)")
                continue
        if verificacao == "sintaxe" and entry.get("padrao"):
            try:
                padrao = re.compile(str(entry["padrao"]), re.IGNORECASE)
            except re.error as exc:
                problems.append(f"{nome}: padrao não é uma expressão regular válida ({exc})")
                continue
        items.append(ForbiddenItem(
            item=nome, verificacao=verificacao, desde=str(entry.get("desde") or ""),
            origem=str(entry.get("origem") or ""), max_argumentos=max_argumentos, padrao=padrao,
        ))
    return items, problems


class ObrigatoriaCompatibilidade2016:
    regra_id = REGRA_ID

    def verificar(self, contexto: AnalysisContext, config: Rule) -> list[RuleFinding]:
        items, problems = forbidden_items(config)
        findings = [
            RuleFinding(arquivo="(catálogo)", situacao=CONFIGURACAO_INVALIDA,
                        mensagem=f"OBR-02: item da lista itens_proibidos ignorado — {p}")
            for p in problems
        ]
        versao = config.parametros.get("versao_alvo") or "2016 SP1"
        for arquivo in contexto.arquivos:
            if arquivo.linguagem == "sql" and arquivo.arvore is not None:
                findings += _file(arquivo, items, versao)
        return findings


def situation_at(arquivo: AnalyzedFile, linha: int) -> tuple[str, str | None]:
    """(situação, elemento) of one line of the PR version."""
    element = arquivo.elemento_na_linha(linha)
    if element is not None:
        return element.situacao, element.nome
    if arquivo.status == "A":
        return ELEMENTO_NOVO, None
    if not arquivo.hunks:
        # No diff to go by: the file's own summary (the legacy sweep sets nao_tocado; a review
        # recorded before E3 counts every file as changed).
        return arquivo.situacao, None
    return (ELEMENTO_ALTERADO if linha in set(arquivo.linhas_adicionadas) else ELEMENTO_NAO_TOCADO), None


_GO = re.compile(r"^[ \t]*GO[ \t]*(\d+[ \t]*)?$", re.IGNORECASE | re.MULTILINE)


def _statement_span(codigo: str, offset: int) -> tuple[int, int]:
    """The statement around `offset`, by `;` and GO lines (comments and strings are already
    blanked, so neither hides a separator)."""
    starts = [codigo.rfind(";", 0, offset) + 1] + [m.end() for m in _GO.finditer(codigo, 0, offset)]
    end_semicolon = codigo.find(";", offset)
    go_after = _GO.search(codigo, offset)
    ends = [e for e in (end_semicolon + 1 if end_semicolon >= 0 else -1, go_after.start() if go_after else -1) if e >= 0]
    return max(starts), min(ends) if ends else len(codigo)


def _offset(lines: list[str], linha: int, coluna: int) -> int:
    before = sum(len(line) + 1 for line in lines[: max(0, linha - 1)])
    return before + max(0, coluna - 1)


def _file(arquivo: AnalyzedFile, items: list[ForbiddenItem], versao: str) -> list[RuleFinding]:
    facts = arquivo.arvore.get("compatibilidade") or {}
    codigo = facts.get("codigo") or ""
    lines = codigo.split("\n")
    found: dict[int, list[str]] = {}  # line -> messages, one finding per (line, message)
    syntax_matches: list[tuple[int, int, int, str]] = []  # (start, end, line, message) of `sintaxe` items

    def add(linha: int, mensagem: str) -> None:
        if mensagem not in found.setdefault(linha, []):
            found[linha].append(mensagem)

    calls = facts.get("funcoes") or []
    for item in items:
        if item.verificacao == "funcao":
            for call in calls:
                if call["nome"].casefold() == item.item.casefold():
                    add(call["linha"], f"{item.rotulo} não existe no SQL Server {versao} (linha {call['linha']}, coluna {call['coluna']}).")
        elif item.verificacao == "argumentos":
            for call in calls:
                if call["nome"].casefold() == item.item.casefold() and call["argumentos"] > item.max_argumentos:
                    add(call["linha"], (
                        f"{item.item} com {call['argumentos']} argumentos só existe a partir do SQL Server {item.desde or 'posterior'}; "
                        f"no {versao} aceita até {item.max_argumentos} (linha {call['linha']}, coluna {call['coluna']})."
                    ))
        elif item.verificacao == "collation":
            for collation in facts.get("collations") or []:
                if item.item.casefold() in collation["nome"].casefold():
                    add(collation["linha"], (
                        f"A collation {collation['nome']} ({item.rotulo}) não existe no SQL Server {versao} "
                        f"(linha {collation['linha']}, coluna {collation['coluna']})."
                    ))
        elif item.padrao is not None:
            for match in item.padrao.finditer(codigo):
                # The line where the match ends: the forbidden part (AS NODE) closes a pattern
                # that may start lines above (CREATE TABLE ...).
                linha = codigo.count("\n", 0, max(match.start(), match.end() - 1)) + 1
                mensagem = f"{item.rotulo} não existe no SQL Server {versao} (linha {linha})."
                add(linha, mensagem)
                syntax_matches.append((match.start(), match.end(), linha, mensagem))

    for erro in arquivo.arvore.get("erros") or []:
        linha, coluna = erro["linha"], erro["coluna"]
        parse = f"o TSql130Parser recusa o script na linha {linha}, coluna {coluna}: {erro['mensagem']}"
        # A construction the parser rejects is reported once, as its item: the parse error is
        # usually raised a few tokens before or after it (WINDOW makes "OVER w" the bad token).
        if linha > 0 and syntax_matches:
            start, end = _statement_span(codigo, _offset(lines, linha, coluna))
            explained = [m for m in syntax_matches if m[0] < end and m[1] > start]
            if explained:
                for _, _, item_linha, mensagem in explained:
                    messages = found[item_linha]
                    index = next(i for i, m in enumerate(messages) if m.startswith(mensagem))
                    if parse not in messages[index]:
                        messages[index] += f" Barrado também pelo parse: {parse}."
                continue
        texto = lines[linha - 1] if 0 < linha <= len(lines) else ""
        named = [i for i in items if i.marca_na_linha(texto)]
        provavel = f" Provável causa: {', '.join(i.rotulo for i in named)}." if named else ""
        add(linha, (
            f"O script não passa no parse do SQL Server {versao} (TSql130Parser), linha {linha}, coluna "
            f"{coluna}: {erro['mensagem']}{provavel}"
        ))

    findings = []
    for linha in sorted(found):
        situacao, elemento = situation_at(arquivo, linha)
        for mensagem in found[linha]:
            findings.append(RuleFinding(arquivo=arquivo.caminho, mensagem=mensagem, situacao=situacao, linha=linha, elemento=elemento))
    return findings
