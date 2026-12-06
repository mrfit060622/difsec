// PLANO-DIFSEC E3 — the parsing sidecar. Parses only and answers in JSON; every decision
// (classification, rules, severities) stays in Python (decision of 2026-10-22).
//
// stdin:  {"arquivos": [{"id": "...", "linguagem": "sql" | "cs" | "vb", "conteudo": "...", "linhas": [3, 4]}]}
// stdout: {"arquivos": [{"id": "...", "erros": [...], "procedures": [...], "membros": [...], "invocacoes": [...]}]}
//
// sql: every CREATE / ALTER / CREATE OR ALTER PROCEDURE, parsed with TSql130Parser (SQL Server
//      2016) and normalized with Sql130ScriptGenerator, so whitespace, comments, keyword case,
//      semicolons and identifier brackets don't count as a change.
//      E5 (OBR-02): for the whole file, every built-in function call (name, argument count,
//      line), every COLLATE name, and the code with comments and string literals blanked out
//      (same lines and columns), for the syntax patterns of itens_proibidos.
// cs/vb: the members (methods, constructors, properties) with their line range, and the
//      invocations whose argument list opens on one of `linhas` (the diff's added lines).

using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.CodeAnalysis;
using Microsoft.SqlServer.TransactSql.ScriptDom;
using CS = Microsoft.CodeAnalysis.CSharp;
using CSS = Microsoft.CodeAnalysis.CSharp.Syntax;
using VB = Microsoft.CodeAnalysis.VisualBasic;
using VBS = Microsoft.CodeAnalysis.VisualBasic.Syntax;

namespace DifSec.Analyzer;

public record FileRequest(string id, string linguagem, string conteudo, List<int>? linhas);
public record Request(List<FileRequest>? arquivos);

public record ParseError(int linha, int coluna, string mensagem);
// E4 (OBR-01): one BEGIN TRAN and the TRY/CATCH that answers for it — the innermost one whose CATCH
// rolls back, else the innermost one around it at all (catch_linha null when there is none).
public record TransactionFact(
    int linha, bool dentro_try, bool protegida, int? catch_linha,
    bool catch_tem_rollback, bool catch_tem_throw, bool rollback_protegido);
// A string handed to dynamic SQL (EXEC, sp_executesql, a variable) that opens a transaction.
public record DynamicTransaction(int linha, string trecho);
public record TransactionFacts(List<TransactionFact> transacoes, bool xact_abort_on, List<DynamicTransaction> sql_dinamico);
public record Procedure(
    string schema, string nome, string nome_completo, string declaracao, int linha_inicio, int linha_fim,
    string normalizado, TransactionFacts transacao);
// E5 (OBR-02): what the 2016 SP1 compatibility check needs from the whole file.
public record FunctionUse(string nome, int argumentos, int linha, int coluna);
public record CollationUse(string nome, int linha, int coluna);
public record CompatibilityFacts(List<FunctionUse> funcoes, List<CollationUse> collations, string codigo);
public record Member(string nome, string tipo, int linha_inicio, int linha_fim);
public record Invocation(string nome, string tipo, string expressao, int linha, List<string> argumentos);
public record FileResult(
    string id, List<ParseError> erros, List<Procedure> procedures, List<Member> membros, List<Invocation> invocacoes,
    CompatibilityFacts? compatibilidade = null);
public record Response(List<FileResult> arquivos);

public static class Program
{
    const int MaxText = 300;

    static readonly JsonSerializerOptions Json = new()
    {
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    public static int Main()
    {
        var utf8 = new UTF8Encoding(false);
        string input;
        using (var reader = new StreamReader(Console.OpenStandardInput(), utf8))
            input = reader.ReadToEnd();

        Request? request;
        try
        {
            request = JsonSerializer.Deserialize<Request>(input, Json);
        }
        catch (JsonException ex)
        {
            Console.Error.WriteLine($"entrada inválida: {ex.Message}");
            return 2;
        }
        if (request?.arquivos is null)
        {
            Console.Error.WriteLine("entrada inválida: falta 'arquivos'");
            return 2;
        }

        var results = request.arquivos.Select(Analyze).ToList();
        using var stdout = new StreamWriter(Console.OpenStandardOutput(), utf8);
        stdout.Write(JsonSerializer.Serialize(new Response(results), Json));
        return 0;
    }

    static FileResult Analyze(FileRequest file)
    {
        var lines = new HashSet<int>(file.linhas ?? new List<int>());
        try
        {
            return file.linguagem switch
            {
                "sql" => AnalyzeSql(file),
                "cs" => AnalyzeCSharp(file, lines),
                "vb" => AnalyzeVisualBasic(file, lines),
                _ => Failed(file, $"linguagem não suportada: {file.linguagem}"),
            };
        }
        catch (Exception ex)
        {
            return Failed(file, $"falha no parser: {ex.GetType().Name}: {ex.Message}");
        }
    }

    static FileResult Failed(FileRequest file, string message) =>
        new(file.id, new List<ParseError> { new(0, 0, message) }, new(), new(), new());

    static string Clip(string text)
    {
        var flat = Regex.Replace(text, @"\s+", " ").Trim();
        return flat.Length <= MaxText ? flat : flat[..MaxText] + "…";
    }

    // --- SQL ---------------------------------------------------------------------------------

    static readonly Regex Header = new(@"^\s*(CREATE\s+OR\s+ALTER|CREATE|ALTER)\s+PROC(EDURE)?\b", RegexOptions.IgnoreCase);

    static readonly SqlScriptGeneratorOptions GeneratorOptions = new()
    {
        SqlVersion = SqlVersion.Sql130,
        KeywordCasing = KeywordCasing.Uppercase,
        IncludeSemicolons = true,
    };

    /// Brackets around a name are not a change: every identifier is compared bracketed.
    sealed class BracketAll : TSqlFragmentVisitor
    {
        public override void Visit(Identifier node)
        {
            if (node.QuoteType == QuoteType.NotQuoted && !node.Value.StartsWith('@'))
                node.QuoteType = QuoteType.SquareBracket;
        }
    }

    static FileResult AnalyzeSql(FileRequest file)
    {
        var parser = new TSql130Parser(initialQuotedIdentifiers: true);
        TSqlFragment fragment;
        IList<Microsoft.SqlServer.TransactSql.ScriptDom.ParseError> parseErrors;
        using (var reader = new StringReader(file.conteudo))
            fragment = parser.Parse(reader, out parseErrors);

        var errors = parseErrors.Select(e => new ParseError(e.Line, e.Column, e.Message)).ToList();
        var procedures = new List<Procedure>();
        if (fragment is TSqlScript script)
        {
            var generator = new Sql130ScriptGenerator(GeneratorOptions);
            foreach (var statement in script.Batches.SelectMany(b => b.Statements))
            {
                var (body, declaracao) = statement switch
                {
                    CreateOrAlterProcedureStatement s => ((ProcedureStatementBody)s, "create_or_alter"),
                    CreateProcedureStatement s => (s, "create"),
                    AlterProcedureStatement s => (s, "alter"),
                    _ => ((ProcedureStatementBody?)null, ""),
                };
                if (body?.ProcedureReference?.Name is not SchemaObjectName name) continue;

                var lastToken = script.ScriptTokenStream[body.LastTokenIndex];
                var schema = name.SchemaIdentifier?.Value ?? "dbo";
                var nome = name.BaseIdentifier.Value;

                var transacao = Transactions(body, script.ScriptTokenStream);

                body.Accept(new BracketAll());
                generator.GenerateScript(body, out var generated);
                // CREATE vs ALTER vs CREATE OR ALTER is deployment, not the procedure's content.
                var normalized = Header.Replace(generated, "PROCEDURE", 1).Trim();

                procedures.Add(new Procedure(
                    schema, nome, $"{schema}.{nome}", declaracao,
                    body.StartLine, lastToken.Line + lastToken.Text.Count(c => c == '\n'), normalized, transacao));
            }
        }
        return new FileResult(file.id, errors, procedures, new(), new(), Compatibility(file.conteudo, fragment));
    }

    // --- SQL: compatibility facts (E5, OBR-02) ------------------------------------------------

    static readonly HashSet<TSqlTokenType> Blanked = new()
    {
        TSqlTokenType.SingleLineComment, TSqlTokenType.MultilineComment,
        TSqlTokenType.AsciiStringLiteral, TSqlTokenType.UnicodeStringLiteral,
    };

    static string Blank(string text) => new(text.Select(c => c is '\r' or '\n' ? c : ' ').ToArray());

    static CompatibilityFacts Compatibility(string conteudo, TSqlFragment? fragment)
    {
        // The token stream comes from the lexer alone, so it exists even when the parse failed.
        var parser = new TSql130Parser(initialQuotedIdentifiers: true);
        IList<TSqlParserToken> tokens;
        using (var reader = new StringReader(conteudo))
            tokens = parser.GetTokenStream(reader, out _);

        var code = new StringBuilder(conteudo.Length);
        var collations = new List<CollationUse>();
        for (var i = 0; i < tokens.Count; i++)
        {
            var token = tokens[i];
            code.Append(Blanked.Contains(token.TokenType) ? Blank(token.Text) : token.Text);
            if (!string.Equals(token.Text, "COLLATE", StringComparison.OrdinalIgnoreCase)) continue;
            var next = i + 1;
            while (next < tokens.Count && (tokens[next].TokenType == TSqlTokenType.WhiteSpace || Blanked.Contains(tokens[next].TokenType)))
                next++;
            if (next < tokens.Count)
                collations.Add(new CollationUse(tokens[next].Text.Trim('[', ']', '"'), tokens[next].Line, tokens[next].Column));
        }

        // Built-in calls only: a schema-qualified call (dbo.TRIM(...)) is the database's own
        // function, and a column named like a function is not a call at all.
        var functions = new List<FunctionUse>();
        foreach (var call in All<FunctionCall>(fragment))
            if (call.CallTarget is null)
                functions.Add(new FunctionUse(call.FunctionName.Value, call.Parameters.Count, call.StartLine, call.StartColumn));
        foreach (var call in All<GlobalFunctionTableReference>(fragment))
            functions.Add(new FunctionUse(call.Name.Value, call.Parameters.Count, call.StartLine, call.StartColumn));
        foreach (var call in All<SchemaObjectFunctionTableReference>(fragment))
            if (call.SchemaObject.SchemaIdentifier is null)
                functions.Add(new FunctionUse(call.SchemaObject.BaseIdentifier.Value, call.Parameters.Count, call.StartLine, call.StartColumn));
        functions.Sort((a, b) => a.linha != b.linha ? a.linha.CompareTo(b.linha) : a.coluna.CompareTo(b.coluna));

        return new CompatibilityFacts(functions, collations, code.ToString());
    }

    // --- SQL: transaction facts (E4, OBR-01) --------------------------------------------------

    /// Anexo A's ColetorDe<T>: every node of a type inside a fragment.
    sealed class Collector<T> : TSqlFragmentVisitor where T : TSqlFragment
    {
        public List<T> Items { get; } = new();
        public override void Visit(TSqlFragment node)
        {
            if (node is T item) Items.Add(item);
        }
    }

    static List<T> All<T>(TSqlFragment? fragment) where T : TSqlFragment
    {
        var collector = new Collector<T>();
        fragment?.Accept(collector);
        return collector.Items;
    }

    // ScriptDom keeps no parent pointer: containment is by token range.
    static bool Inside(TSqlFragment inner, TSqlFragment? outer) =>
        outer is not null && outer.FirstTokenIndex >= 0
        && outer.FirstTokenIndex <= inner.FirstTokenIndex && inner.LastTokenIndex <= outer.LastTokenIndex;

    static int Size(TSqlFragment fragment) => fragment.LastTokenIndex - fragment.FirstTokenIndex;

    static string TokenText(TSqlFragment fragment, IList<TSqlParserToken> tokens)
    {
        var text = new StringBuilder();
        for (var i = fragment.FirstTokenIndex; i >= 0 && i <= fragment.LastTokenIndex; i++)
            text.Append(tokens[i].Text);
        return text.ToString();
    }

    static readonly Regex OpensTransaction = new(@"\bBEGIN\s+(DISTRIBUTED\s+)?TRAN(SACTION)?\b", RegexOptions.IgnoreCase);
    static readonly Regex TransactionGuard = new(@"@@TRANCOUNT|XACT_STATE\s*\(", RegexOptions.IgnoreCase);

    sealed record CatchFacts(int Line, bool Rollback, bool Throw, bool RollbackGuarded);

    static CatchFacts Catch(TryCatchStatement tryCatch, IList<TSqlParserToken> tokens)
    {
        var catchBlock = tryCatch.CatchStatements;
        var rollbacks = All<RollbackTransactionStatement>(catchBlock);
        // IF @@TRANCOUNT > 0 / IF XACT_STATE() <> 0 guarding the ROLLBACK (in its THEN branch).
        var guards = All<IfStatement>(catchBlock)
            .Where(i => TransactionGuard.IsMatch(TokenText(i.Predicate, tokens)))
            .Select(i => (TSqlFragment)i.ThenStatement)
            .ToList();
        // The BEGIN CATCH line: the first CATCH keyword after the TRY block (the block itself may be empty).
        var catchLine = tryCatch.StartLine;
        for (var i = tryCatch.TryStatements.LastTokenIndex + 1; i <= tryCatch.LastTokenIndex; i++)
        {
            // CATCH is not a reserved token type in ScriptDom: it comes as an identifier.
            if (string.Equals(tokens[i].Text, "CATCH", StringComparison.OrdinalIgnoreCase))
            {
                catchLine = tokens[i].Line;
                break;
            }
        }
        return new CatchFacts(
            catchLine,
            rollbacks.Count > 0,
            All<ThrowStatement>(catchBlock).Count > 0,
            rollbacks.Count > 0 && rollbacks.All(r => guards.Any(g => Inside(r, g))));
    }

    static TransactionFacts Transactions(ProcedureStatementBody body, IList<TSqlParserToken> tokens)
    {
        var tryCatches = All<TryCatchStatement>(body);
        var catches = tryCatches.ToDictionary(t => t, t => Catch(t, tokens));
        var facts = new List<TransactionFact>();
        foreach (var begin in All<BeginTransactionStatement>(body))
        {
            var around = tryCatches.Where(t => Inside(begin, t.TryStatements)).OrderBy(t => Size(t.TryStatements)).ToList();
            var protecting = around.Where(t => catches[t].Rollback).ToList();
            var answering = protecting.FirstOrDefault() ?? around.FirstOrDefault();
            var c = answering is null ? null : catches[answering];
            facts.Add(new TransactionFact(
                begin.StartLine, around.Count > 0, protecting.Count > 0, c?.Line,
                c?.Rollback ?? false, c?.Throw ?? false, c?.RollbackGuarded ?? false));
        }

        var xactAbort = All<PredicateSetStatement>(body)
            .Any(s => s.IsOn && (s.Options & SetOptions.XactAbort) == SetOptions.XactAbort);

        // Only strings that become code: EXEC('...'), sp_executesql N'...', or a variable that will.
        // A PRINT or a SELECT of a message that mentions "begin tran" is not dynamic SQL.
        var holders = new List<TSqlFragment>();
        holders.AddRange(All<ExecuteStatement>(body));
        holders.AddRange(All<SetVariableStatement>(body));
        holders.AddRange(All<DeclareVariableElement>(body));
        holders.AddRange(All<SelectSetVariable>(body));
        var dynamic = holders.SelectMany(All<StringLiteral>)
            .Where(s => OpensTransaction.IsMatch(s.Value))
            .GroupBy(s => s.FirstTokenIndex).Select(g => g.First())
            .OrderBy(s => s.StartLine)
            .Select(s => new DynamicTransaction(s.StartLine, Clip(s.Value)))
            .ToList();

        return new TransactionFacts(facts, xactAbort, dynamic);
    }

    // --- C# ----------------------------------------------------------------------------------

    static int Line(Location location) => location.GetLineSpan().StartLinePosition.Line + 1;
    static int EndLine(Location location) => location.GetLineSpan().EndLinePosition.Line + 1;

    static List<string> Arguments(IEnumerable<SyntaxNode>? arguments) =>
        arguments?.Select(a => Clip(a.ToString())).ToList() ?? new List<string>();

    static string CSharpContainer(SyntaxNode node) =>
        string.Join(".", node.Ancestors().OfType<CSS.BaseTypeDeclarationSyntax>().Reverse().Select(t => t.Identifier.Text));

    static FileResult AnalyzeCSharp(FileRequest file, HashSet<int> lines)
    {
        var tree = CS.CSharpSyntaxTree.ParseText(file.conteudo);
        var root = tree.GetRoot();
        var errors = tree.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error)
            .Select(d => new ParseError(Line(d.Location), d.Location.GetLineSpan().StartLinePosition.Character + 1, d.GetMessage()))
            .ToList();

        var members = new List<Member>();
        foreach (var node in root.DescendantNodes())
        {
            var (nome, tipo) = node switch
            {
                CSS.MethodDeclarationSyntax m => (m.Identifier.Text, "metodo"),
                CSS.ConstructorDeclarationSyntax c => (c.Identifier.Text, "construtor"),
                CSS.PropertyDeclarationSyntax p => (p.Identifier.Text, "propriedade"),
                CSS.LocalFunctionStatementSyntax f => (f.Identifier.Text, "funcao_local"),
                _ => ("", ""),
            };
            if (tipo == "") continue;
            var container = CSharpContainer(node);
            members.Add(new Member(container == "" ? nome : $"{container}.{nome}", tipo, Line(node.GetLocation()), EndLine(node.GetLocation())));
        }

        var invocations = new List<Invocation>();
        foreach (var node in root.DescendantNodes())
        {
            switch (node)
            {
                case CSS.InvocationExpressionSyntax inv:
                {
                    var line = Line(inv.ArgumentList.OpenParenToken.GetLocation());
                    if (!lines.Contains(line)) break;
                    var nome = inv.Expression switch
                    {
                        CSS.MemberAccessExpressionSyntax ma => ma.Name.Identifier.Text,
                        CSS.MemberBindingExpressionSyntax mb => mb.Name.Identifier.Text,
                        CSS.SimpleNameSyntax sn => sn.Identifier.Text,
                        var other => other.ToString(),
                    };
                    invocations.Add(new Invocation(nome, "invocacao", Clip(inv.ToString()), line, Arguments(inv.ArgumentList.Arguments)));
                    break;
                }
                case CSS.BaseObjectCreationExpressionSyntax created when created.ArgumentList is not null:
                {
                    var line = Line(created.ArgumentList.OpenParenToken.GetLocation());
                    if (!lines.Contains(line)) break;
                    var nome = created is CSS.ObjectCreationExpressionSyntax oc ? oc.Type.ToString() : "new";
                    invocations.Add(new Invocation(nome, "criacao", Clip(created.ToString()), line, Arguments(created.ArgumentList.Arguments)));
                    break;
                }
            }
        }
        return new FileResult(file.id, errors, new(), members, invocations);
    }

    // --- Visual Basic ------------------------------------------------------------------------

    static string VisualBasicContainer(SyntaxNode node) =>
        string.Join(".", node.Ancestors().OfType<VBS.TypeBlockSyntax>().Reverse().Select(t => t.BlockStatement.Identifier.Text));

    static FileResult AnalyzeVisualBasic(FileRequest file, HashSet<int> lines)
    {
        var tree = VB.VisualBasicSyntaxTree.ParseText(file.conteudo);
        var root = tree.GetRoot();
        var errors = tree.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error)
            .Select(d => new ParseError(Line(d.Location), d.Location.GetLineSpan().StartLinePosition.Character + 1, d.GetMessage()))
            .ToList();

        var members = new List<Member>();
        foreach (var node in root.DescendantNodes())
        {
            var (nome, tipo) = node switch
            {
                VBS.MethodBlockSyntax m => (m.SubOrFunctionStatement.Identifier.Text, "metodo"),
                VBS.ConstructorBlockSyntax => ("New", "construtor"),
                VBS.PropertyBlockSyntax p => (p.PropertyStatement.Identifier.Text, "propriedade"),
                _ => ("", ""),
            };
            if (tipo == "") continue;
            var container = VisualBasicContainer(node);
            members.Add(new Member(container == "" ? nome : $"{container}.{nome}", tipo, Line(node.GetLocation()), EndLine(node.GetLocation())));
        }

        var invocations = new List<Invocation>();
        foreach (var node in root.DescendantNodes())
        {
            switch (node)
            {
                case VBS.InvocationExpressionSyntax inv:
                {
                    var line = inv.ArgumentList is not null
                        ? Line(inv.ArgumentList.OpenParenToken.GetLocation())
                        : EndLine(inv.GetLocation());
                    if (!lines.Contains(line)) break;
                    var nome = inv.Expression switch
                    {
                        VBS.MemberAccessExpressionSyntax ma => ma.Name.Identifier.Text,
                        VBS.SimpleNameSyntax sn => sn.Identifier.Text,
                        null => "",
                        var other => other.ToString(),
                    };
                    invocations.Add(new Invocation(nome, "invocacao", Clip(inv.ToString()), line, Arguments(inv.ArgumentList?.Arguments)));
                    break;
                }
                case VBS.ObjectCreationExpressionSyntax created when created.ArgumentList is not null:
                {
                    var line = Line(created.ArgumentList.OpenParenToken.GetLocation());
                    if (!lines.Contains(line)) break;
                    invocations.Add(new Invocation(created.Type.ToString(), "criacao", Clip(created.ToString()), line, Arguments(created.ArgumentList.Arguments)));
                    break;
                }
            }
        }
        return new FileResult(file.id, errors, new(), members, invocations);
    }
}
