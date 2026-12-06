"""The rule catalog's initial content (PLANO-DIFSEC E2, task 2), inserted by migration
e5f6a7b8c9d0 — OBR-01 and OBR-02 `ativa`, SQL-PROC-001 `aviso`, with Anexo A's parameters,
severities and right/wrong examples, plus Anexo B's ConfiguracaoReview defaults.

Frozen: the migration that already ran in production used exactly this. Later changes to a rule
go through the "Regras" screen (a new version, with history); later configuration keys come with
their own migration.
"""

from __future__ import annotations

import json

SEED_AUTHOR = "seed-E2"

# UsuariosAdminCatalogo: the catalog admins, as they type their name when acting (auth per user
# is deferred to the end of the plan — decided 2026-10-22).
CATALOG_ADMINS = ["dev5", "dev9"]

CONFIGURACAO_REVIEW = {
    "SlaMinutos": "15",
    "AmostragemBaixoRisco": "0.10",
    "LimiteLinhasPr": "400",
    "ContextoLinhasDiff": "30",
    "OrcamentoTokensPr": "0",
    "DiasAlertaSupressao": "90",
    "MinutosHealthCheck": "5",
    "EstadoReabertoWorkItem": "Active",
    "ArquivosIgnorados": '["*.Designer.cs","*.resx","bin/","obj/","packages/","*.lock","*.dll","*.exe","*.pdb"]',
    "CaminhosAltoRisco": "[]",
    "ModeloEconomico": "",
    "ModeloForte": "",
    "UsuariosAdminCatalogo": json.dumps(CATALOG_ADMINS),
}

_OBR01_CERTO = """CREATE OR ALTER PROCEDURE dbo.usp_Exemplo
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    BEGIN TRY
        BEGIN TRANSACTION;

        UPDATE dbo.Cliente SET Ativo = 1 WHERE ClienteId = 1;

        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;

        THROW;
    END CATCH
END
"""

_OBR01_SEM_TRY = """CREATE PROCEDURE dbo.usp_SemTry
AS
BEGIN
    SET NOCOUNT ON;
    BEGIN TRANSACTION;
    UPDATE dbo.Cliente SET Ativo = 1 WHERE ClienteId = 1;
    COMMIT TRANSACTION;
END
"""

_OBR01_ANTES_DO_TRY = """CREATE PROCEDURE dbo.usp_TranAntesDoTry
AS
BEGIN
    SET NOCOUNT ON;
    BEGIN TRANSACTION;
    BEGIN TRY
        UPDATE dbo.Cliente SET Ativo = 1 WHERE ClienteId = 1;
        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;
        THROW;
    END CATCH
END
"""

_OBR01_CATCH_SEM_ROLLBACK = """CREATE PROCEDURE dbo.usp_CatchSemRollback
AS
BEGIN
    SET NOCOUNT ON;
    BEGIN TRY
        BEGIN TRANSACTION;
        UPDATE dbo.Cliente SET Ativo = 1 WHERE ClienteId = 1;
        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        SELECT ERROR_MESSAGE() AS Erro;
    END CATCH
END
"""

_OBR01_DUAS_TRANSACOES = """CREATE PROCEDURE dbo.usp_DuasTransacoes
AS
BEGIN
    SET NOCOUNT ON;
    BEGIN TRY
        BEGIN TRANSACTION;
        UPDATE dbo.Cliente SET Ativo = 1 WHERE ClienteId = 1;
        COMMIT TRANSACTION;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;
        THROW;
    END CATCH

    BEGIN TRANSACTION;
    DELETE FROM dbo.ClienteLog WHERE ClienteId = 1;
    COMMIT TRANSACTION;
END
"""

_OBR02_CERTO = """CREATE OR ALTER PROCEDURE dbo.usp_ListarNomes
    @Lista VARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;

    SELECT LTRIM(RTRIM(s.value)) AS Item
    FROM STRING_SPLIT(@Lista, ',') AS s;

    SELECT STUFF((
        SELECT ',' + c.Nome
        FROM dbo.Cliente AS c
        FOR XML PATH(''), TYPE).value('.', 'NVARCHAR(MAX)'), 1, 1, '') AS Nomes;
END
"""

_OBR02_STRING_AGG = """CREATE PROCEDURE dbo.usp_NomesStringAgg
AS
BEGIN
    SET NOCOUNT ON;
    SELECT STRING_AGG(c.Nome, ',') AS Nomes FROM dbo.Cliente AS c;
END
"""

_OBR02_TRIM = """CREATE PROCEDURE dbo.usp_NomeTrim
    @Nome VARCHAR(100)
AS
BEGIN
    SET NOCOUNT ON;
    SELECT TRIM(@Nome) AS Nome;
END
"""

_OBR02_TRANSLATE = """CREATE PROCEDURE dbo.usp_SoNumeros
    @Documento VARCHAR(20)
AS
BEGIN
    SET NOCOUNT ON;
    SELECT REPLACE(TRANSLATE(@Documento, '.-/', '   '), ' ', '') AS Documento;
END
"""

_OBR02_GREATEST = """CREATE PROCEDURE dbo.usp_MaiorData
    @A DATE,
    @B DATE
AS
BEGIN
    SET NOCOUNT ON;
    SELECT GREATEST(@A, @B) AS Maior;
END
"""

_OBR02_DISTINCT_FROM = """CREATE PROCEDURE dbo.usp_Diferentes
    @A INT,
    @B INT
AS
BEGIN
    SET NOCOUNT ON;
    SELECT CASE WHEN @A IS DISTINCT FROM @B THEN 1 ELSE 0 END AS Diferente;
END
"""

_OBR02_LTRIM_DOIS_ARGUMENTOS = """CREATE PROCEDURE dbo.usp_SemZerosEsquerda
    @Codigo VARCHAR(20)
AS
BEGIN
    SET NOCOUNT ON;
    SELECT LTRIM(@Codigo, '0') AS Codigo;
END
"""

_PROC001_CERTO_INDIVIDUAL = """CREATE PROCEDURE dbo.SP_CLIENTE_INS
    @NOME VARCHAR(100)
AS
BEGIN
    SET NOCOUNT ON;
    INSERT INTO dbo.Cliente (Nome) VALUES (@NOME);
END
"""

_PROC001_CERTO_DISPATCHER = """CREATE PROCEDURE dbo.SP_CLIENTE
    @TP_MANUT CHAR(1),
    @ID INT = NULL,
    @NOME VARCHAR(100) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    IF @TP_MANUT = 'I'
        EXEC dbo.SP_CLIENTE_INS @NOME = @NOME;
    ELSE IF @TP_MANUT = 'A'
        EXEC dbo.SP_CLIENTE_UPD @ID = @ID, @NOME = @NOME;
    ELSE IF @TP_MANUT = 'E'
    BEGIN
        EXEC dbo.SP_CLIENTE_DEL @ID = @ID;
        RETURN;
    END
END
"""

_PROC001_MULTIUSO = """CREATE PROCEDURE dbo.SP_CLIENTE
    @TP_MANUT CHAR(1),
    @ID INT = NULL,
    @NOME VARCHAR(100) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    IF @TP_MANUT = 'I'
        INSERT INTO dbo.Cliente (Nome) VALUES (@NOME);
    ELSE IF @TP_MANUT = 'A'
        UPDATE dbo.Cliente SET Nome = @NOME WHERE ClienteId = @ID;
    ELSE IF @TP_MANUT = 'E'
        DELETE FROM dbo.Cliente WHERE ClienteId = @ID;
END
"""

_PROC001_MULTIUSO_VIA_VARIAVEL = """CREATE PROCEDURE dbo.SP_CONTRATO
    @TP_MANUT CHAR(1),
    @ID INT
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @OPERACAO CHAR(1);
    SET @OPERACAO = @TP_MANUT;

    IF @OPERACAO = 'E'
        DELETE FROM dbo.Contrato WHERE ContratoId = @ID;
    ELSE
        SELECT ContratoId, Valor FROM dbo.Contrato WHERE ContratoId = @ID;
END
"""

_PROC001_CASE_WHERE = """CREATE PROCEDURE dbo.SP_CLIENTE_LISTA
    @TP_MANUT CHAR(1)
AS
BEGIN
    SET NOCOUNT ON;
    SELECT ClienteId, Nome
    FROM dbo.Cliente
    WHERE (@TP_MANUT = 'C' AND Ativo = 1) OR (@TP_MANUT = 'T');
END
"""

RULES = [
    {
        "id": "OBR-01",
        "nome": "Procedure com transação exige TRY/CATCH e ROLLBACK",
        "categoria": "integridade",
        "tipo": "obrigatoria",
        "alvo": ["sql_proc"],
        "status": "ativa",
        "severidade": {
            "elemento_novo": "bloqueante",
            "elemento_alterado": "bloqueante",
            "elemento_nao_tocado": "divida",
        },
        "parametros": {
            "recomendacoes_aviso": ["THROW no CATCH", "SET XACT_ABORT ON", "IF @@TRANCOUNT > 0 antes do ROLLBACK"],
        },
        "descricao": (
            "Transação sem TRY/CATCH e ROLLBACK pode ficar aberta após um erro, segurando locks e gravando dados parciais."
        ),
        "remediacao": "Envolver BEGIN TRAN ... COMMIT em BEGIN TRY e fazer ROLLBACK no BEGIN CATCH.",
        "referencia": "docs/PLANO-DIFSEC.md, Anexo A — OBR-01",
        "exemplos": [
            {"tipo": "certo", "descricao": "Padrão aceito: TRY/CATCH com ROLLBACK protegido e THROW", "conteudo": _OBR01_CERTO},
            {"tipo": "errado", "descricao": "BEGIN TRANSACTION sem nenhum TRY/CATCH", "conteudo": _OBR01_SEM_TRY},
            {"tipo": "errado", "descricao": "BEGIN TRANSACTION antes do BEGIN TRY", "conteudo": _OBR01_ANTES_DO_TRY},
            {"tipo": "errado", "descricao": "CATCH só faz SELECT ERROR_MESSAGE(), sem ROLLBACK", "conteudo": _OBR01_CATCH_SEM_ROLLBACK},
            {"tipo": "errado", "descricao": "Duas transações na mesma procedure, só uma dentro do TRY", "conteudo": _OBR01_DUAS_TRANSACOES},
        ],
    },
    {
        "id": "OBR-02",
        "nome": "Compatibilidade com SQL Server 2016 SP1",
        "categoria": "compatibilidade",
        "tipo": "obrigatoria",
        "alvo": ["sql_proc", "sql_script"],
        "status": "ativa",
        "severidade": {
            "elemento_novo": "bloqueante",
            "elemento_alterado": "bloqueante",
            "elemento_nao_tocado": "divida",
        },
        "parametros": {
            "versao_alvo": "2016 SP1",
            "parser": "TSql130Parser",
            # Anexo A's lista-base; E5 adds the items extracted from the system's own convention.
            "itens_proibidos": [
                {"item": "STRING_AGG", "desde": "2017", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "TRIM", "desde": "2017", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "CONCAT_WS", "desde": "2017", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "TRANSLATE", "desde": "2017", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "APPROX_COUNT_DISTINCT", "desde": "2019", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "_UTF8", "desde": "2019", "verificacao": "collation", "origem": "Lista-base"},
                {"item": "GREATEST", "desde": "2022", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "LEAST", "desde": "2022", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "DATETRUNC", "desde": "2022", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "DATE_BUCKET", "desde": "2022", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "GENERATE_SERIES", "desde": "2022", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "JSON_OBJECT", "desde": "2022", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "JSON_ARRAY", "desde": "2022", "verificacao": "funcao", "origem": "Lista-base"},
                {"item": "LTRIM", "desde": "2022", "verificacao": "argumentos", "max_argumentos": 1, "origem": "Lista-base"},
                {"item": "RTRIM", "desde": "2022", "verificacao": "argumentos", "max_argumentos": 1, "origem": "Lista-base"},
                {"item": "STRING_SPLIT", "desde": "2022", "verificacao": "argumentos", "max_argumentos": 2, "origem": "Lista-base"},
                {"item": "IS [NOT] DISTINCT FROM", "desde": "2022", "verificacao": "sintaxe", "origem": "Lista-base"},
                {"item": "WINDOW", "desde": "2022", "verificacao": "sintaxe", "origem": "Lista-base"},
            ],
        },
        "descricao": (
            "Todos os ambientes estão em SQL Server 2016 SP1 (nível de compatibilidade 130). Uma função ou sintaxe "
            "posterior compila no ambiente do desenvolvedor e falha no deploy."
        ),
        "remediacao": (
            "Trocar o recurso pela forma disponível no 2016 SP1 (ex.: STRING_AGG → FOR XML PATH com STUFF; "
            "TRIM → LTRIM(RTRIM())). CREATE OR ALTER é permitido."
        ),
        "referencia": "docs/PLANO-DIFSEC.md, Anexo A — OBR-02",
        "exemplos": [
            {"tipo": "certo", "descricao": "STRING_SPLIT com dois argumentos, FOR XML PATH e CREATE OR ALTER", "conteudo": _OBR02_CERTO},
            {"tipo": "errado", "descricao": "STRING_AGG (2017)", "conteudo": _OBR02_STRING_AGG},
            {"tipo": "errado", "descricao": "TRIM (2017)", "conteudo": _OBR02_TRIM},
            {"tipo": "errado", "descricao": "TRANSLATE (2017)", "conteudo": _OBR02_TRANSLATE},
            {"tipo": "errado", "descricao": "GREATEST (2022)", "conteudo": _OBR02_GREATEST},
            {"tipo": "errado", "descricao": "IS DISTINCT FROM (2022)", "conteudo": _OBR02_DISTINCT_FROM},
            {"tipo": "errado", "descricao": "LTRIM com segundo argumento (2022)", "conteudo": _OBR02_LTRIM_DOIS_ARGUMENTOS},
        ],
    },
    {
        "id": "SQL-PROC-001",
        "nome": "Procedure multiuso com @TP_MANUT",
        "categoria": "performance",
        "tipo": "convencao",
        "alvo": ["sql_proc", "csharp", "vb"],
        "status": "aviso",
        "severidade": {
            "elemento_novo": "bloqueante",
            "elemento_alterado": "exige_correcao",
            "elemento_nao_tocado": "divida",
            "chamada_nova": "aviso",
            "variante_case_where": "aviso",
            "dispatcher": "ignorar",
        },
        "parametros": {
            "nome_parametro": "@TP_MANUT",
            "sufixos": {"I": "_INS", "A": "_UPD", "E": "_DEL", "C": "_SEL"},
        },
        "descricao": (
            "Procedures que ramificam por @TP_MANUT compartilham um único plano de execução entre operações "
            "diferentes, causando parameter sniffing e regressões de performance imprevisíveis."
        ),
        "remediacao": (
            "Extrair cada ramo para uma procedure individual (_INS, _UPD, _DEL, _SEL) e manter a original como "
            "dispatcher fino até não haver mais chamadores."
        ),
        "referencia": "docs/PLANO-DIFSEC.md, Anexo A — SQL-PROC-001",
        "exemplos": [
            {"tipo": "certo", "descricao": "Procedure individual por operação (_INS), sem @TP_MANUT", "conteudo": _PROC001_CERTO_INDIVIDUAL},
            {"tipo": "certo", "descricao": "Dispatcher: todo ramo de @TP_MANUT só faz EXEC", "conteudo": _PROC001_CERTO_DISPATCHER},
            {"tipo": "errado", "descricao": "Procedure nova que ramifica INSERT/UPDATE/DELETE por @TP_MANUT", "conteudo": _PROC001_MULTIUSO},
            {"tipo": "errado", "descricao": "Ramifica por uma variável que recebe @TP_MANUT", "conteudo": _PROC001_MULTIUSO_VIA_VARIAVEL},
            {"tipo": "errado", "descricao": "WHERE com @TP_MANUT (variante CASE/WHERE)", "conteudo": _PROC001_CASE_WHERE},
        ],
    },
]
