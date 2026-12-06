"""PLANO-DIFSEC E5 — OBR-02's complete `itens_proibidos` (Anexo A's lista-base plus the system's
own compatibility convention, task 5), each item with its origin, and one `errado` example per
item (task 7). Published as OBR-02 version 2 through the catalog's normal path (save_rule: the
examples run first, the change goes to RegraHistorico with who and why) — never by migration, so
the screen stays the only way the list changes afterwards.

Where the convention was found (docs/OBR02-E5.md has the full search):
- psycortex/projects/default/specialists/database-engineer.md (ADR-0040,
  psycortex/docs/decisions/0040-sql-server-2016-compatibility-review.md): STRING_AGG, TRIM "de
  um argumento só", CONCAT_WS, TRANSLATE, graph tables NODE/EDGE, UTF-8 collations, resumable
  online index rebuild;
- psycortex/application/golden_set_service.py (_POST_2016_FUNCTION): the same functions as the
  lista-base, nothing beyond it.
Nothing in the LegacyApp code: no list of forbidden functions, validation or pattern comment.
"""

from __future__ import annotations

PUBLISHED_BY = "dev9"  # the tech lead, 2026-10-24
MOTIVO = (
    "E5: lista itens_proibidos completa (lista-base do Anexo A + convenção do sistema, com origem), "
    "padrões das construções sintáticas e um exemplo errado por item"
)

_BASE = "Lista-base (Anexo A)"
_CONVENCAO = "Convenção do sistema: psycortex/projects/default/specialists/database-engineer.md (ADR-0040)"
_BASE_E_CONVENCAO = f"{_BASE}; também na convenção (database-engineer.md, ADR-0040)"
_BASE_E_GOLDEN = f"{_BASE}; também em golden_set_service._POST_2016_FUNCTION"

# A table body: balanced parentheses two levels deep (VARCHAR(10), DEFAULT (GETDATE())), so an
# alias "COUNT(*) AS NODE" in a query is never taken for a graph table.
_CORPO_TABELA = r"\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)"

ITENS_PROIBIDOS = [
    {"item": "STRING_AGG", "desde": "2017", "verificacao": "funcao", "origem": _BASE_E_CONVENCAO},
    {"item": "TRIM", "desde": "2017", "verificacao": "funcao", "origem": _BASE_E_CONVENCAO},
    {"item": "CONCAT_WS", "desde": "2017", "verificacao": "funcao", "origem": _BASE_E_CONVENCAO},
    {"item": "TRANSLATE", "desde": "2017", "verificacao": "funcao", "origem": _BASE_E_CONVENCAO},
    {"item": "APPROX_COUNT_DISTINCT", "desde": "2019", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "_UTF8", "desde": "2019", "verificacao": "collation", "origem": _BASE_E_CONVENCAO},
    {"item": "GREATEST", "desde": "2022", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "LEAST", "desde": "2022", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "DATETRUNC", "desde": "2022", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "DATE_BUCKET", "desde": "2022", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "GENERATE_SERIES", "desde": "2022", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "JSON_OBJECT", "desde": "2022", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "JSON_ARRAY", "desde": "2022", "verificacao": "funcao", "origem": _BASE_E_GOLDEN},
    {"item": "LTRIM", "desde": "2022", "verificacao": "argumentos", "max_argumentos": 1, "origem": _BASE},
    {"item": "RTRIM", "desde": "2022", "verificacao": "argumentos", "max_argumentos": 1, "origem": _BASE},
    {"item": "STRING_SPLIT", "desde": "2022", "verificacao": "argumentos", "max_argumentos": 2, "origem": _BASE},
    {"item": "IS [NOT] DISTINCT FROM", "desde": "2022", "verificacao": "sintaxe",
     "padrao": r"\bIS\s+(NOT\s+)?DISTINCT\s+FROM\b", "origem": _BASE},
    {"item": "WINDOW", "desde": "2022", "verificacao": "sintaxe",
     "padrao": r"\bWINDOW\s+\w+\s+AS\s*\(", "origem": _BASE},
    {"item": "Tabela de grafo (AS NODE / AS EDGE)", "desde": "2017", "verificacao": "sintaxe",
     "padrao": rf"\bCREATE\s+TABLE\s+[^\s(]+\s*{_CORPO_TABELA}\s*AS\s+(NODE|EDGE)\b", "origem": _CONVENCAO},
    {"item": "Rebuild de índice retomável (RESUMABLE = ON)", "desde": "2017", "verificacao": "sintaxe",
     "padrao": r"\bRESUMABLE\s*=\s*ON\b", "origem": _CONVENCAO},
]


def _proc(nome: str, corpo: str, parametros: str = "") -> str:
    return f"CREATE PROCEDURE dbo.{nome}{parametros}\nAS\nBEGIN\n    SET NOCOUNT ON;\n{corpo}END\n"


# item -> (descrição, conteúdo): exactly one per entry of ITENS_PROIBIDOS.
EXEMPLOS_ERRADOS = {
    "STRING_AGG": ("STRING_AGG (2017)", _proc(
        "usp_NomesStringAgg", "    SELECT STRING_AGG(c.Nome, ',') AS Nomes FROM dbo.Cliente AS c;\n")),
    "TRIM": ("TRIM (2017)", _proc(
        "usp_NomeTrim", "    SELECT TRIM(@Nome) AS Nome;\n", "\n    @Nome VARCHAR(100)")),
    "CONCAT_WS": ("CONCAT_WS (2017)", _proc(
        "usp_Endereco", "    SELECT CONCAT_WS(', ', c.Rua, c.Cidade) AS Endereco FROM dbo.Cliente AS c;\n")),
    "TRANSLATE": ("TRANSLATE (2017)", _proc(
        "usp_SoNumeros", "    SELECT REPLACE(TRANSLATE(@Documento, '.-/', '   '), ' ', '') AS Documento;\n",
        "\n    @Documento VARCHAR(20)")),
    "APPROX_COUNT_DISTINCT": ("APPROX_COUNT_DISTINCT (2019)", _proc(
        "usp_ClientesDistintos", "    SELECT APPROX_COUNT_DISTINCT(p.ClienteId) AS Clientes FROM dbo.Pedido AS p;\n")),
    "_UTF8": ("Collation UTF-8 (2019), num script de tabela", (
        "CREATE TABLE dbo.Mensagem (\n    MensagemId INT NOT NULL,\n"
        "    Texto VARCHAR(400) COLLATE Latin1_General_100_CI_AS_SC_UTF8 NULL\n);\n")),
    "GREATEST": ("GREATEST (2022)", _proc(
        "usp_MaiorData", "    SELECT GREATEST(@A, @B) AS Maior;\n", "\n    @A DATE,\n    @B DATE")),
    "LEAST": ("LEAST (2022)", _proc(
        "usp_MenorData", "    SELECT LEAST(@A, @B) AS Menor;\n", "\n    @A DATE,\n    @B DATE")),
    "DATETRUNC": ("DATETRUNC (2022)", _proc(
        "usp_InicioDoMes", "    SELECT DATETRUNC(month, @Data) AS InicioMes;\n", "\n    @Data DATE")),
    "DATE_BUCKET": ("DATE_BUCKET (2022)", _proc(
        "usp_Semana", "    SELECT DATE_BUCKET(week, 1, @Data) AS Semana;\n", "\n    @Data DATE")),
    "GENERATE_SERIES": ("GENERATE_SERIES (2022)", _proc(
        "usp_Sequencia", "    SELECT s.value AS Numero FROM GENERATE_SERIES(1, 10) AS s;\n")),
    "JSON_OBJECT": ("JSON_OBJECT (2022)", _proc(
        "usp_ClienteJson", "    SELECT JSON_OBJECT('id': c.ClienteId, 'nome': c.Nome) AS Cliente FROM dbo.Cliente AS c;\n")),
    "JSON_ARRAY": ("JSON_ARRAY (2022)", _proc(
        "usp_ListaJson", "    SELECT JSON_ARRAY(c.ClienteId, c.Nome) AS Item FROM dbo.Cliente AS c;\n")),
    "LTRIM": ("LTRIM com segundo argumento (2022)", _proc(
        "usp_SemZerosEsquerda", "    SELECT LTRIM(@Codigo, '0') AS Codigo;\n", "\n    @Codigo VARCHAR(20)")),
    "RTRIM": ("RTRIM com segundo argumento (2022)", _proc(
        "usp_SemPontoFinal", "    SELECT RTRIM(@Texto, '.') AS Texto;\n", "\n    @Texto VARCHAR(200)")),
    "STRING_SPLIT": ("STRING_SPLIT com terceiro argumento (2022)", _proc(
        "usp_ListaOrdenada", "    SELECT s.value, s.ordinal FROM STRING_SPLIT(@Lista, ',', 1) AS s;\n",
        "\n    @Lista VARCHAR(MAX)")),
    "IS [NOT] DISTINCT FROM": ("IS DISTINCT FROM (2022)", _proc(
        "usp_Diferentes", "    SELECT CASE WHEN @A IS DISTINCT FROM @B THEN 1 ELSE 0 END AS Diferente;\n",
        "\n    @A INT,\n    @B INT")),
    "WINDOW": ("Cláusula WINDOW (2022)", _proc(
        "usp_TotalPorCliente",
        "    SELECT p.ClienteId, SUM(p.Valor) OVER w AS Total\n    FROM dbo.Pedido AS p\n"
        "    WINDOW w AS (PARTITION BY p.ClienteId);\n")),
    "Tabela de grafo (AS NODE / AS EDGE)": ("Tabela de grafo AS NODE (2017), num script de tabela", (
        "CREATE TABLE dbo.Pessoa (\n    PessoaId INT NOT NULL,\n    Nome VARCHAR(100) NOT NULL\n) AS NODE;\n")),
    "Rebuild de índice retomável (RESUMABLE = ON)": ("ALTER INDEX com RESUMABLE = ON (2017), num script", (
        "ALTER INDEX IX_Pedido_Cliente ON dbo.Pedido\n    REBUILD WITH (ONLINE = ON, RESUMABLE = ON);\n")),
}


def obr02_version_2(current: dict) -> dict:
    """OBR-02 as the catalog has it now, with the complete list and one wrong example per item.
    The `certo` examples are kept; the `errado` ones are replaced by the per-item set."""
    rule = dict(current)
    rule["parametros"] = {**current.get("parametros", {}), "itens_proibidos": ITENS_PROIBIDOS}
    certos = [e for e in current.get("exemplos", []) if e["tipo"] == "certo"]
    rule["exemplos"] = certos + [
        {"tipo": "errado", "descricao": descricao, "conteudo": conteudo}
        for descricao, conteudo in EXEMPLOS_ERRADOS.values()
    ]
    return rule
