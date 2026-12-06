# DifSec / PsyCortex — Comitê técnico de IA para revisão de código

> 🇧🇷 Português · [🇺🇸 English below](#english)

O **PsyCortex** é uma plataforma de engenharia cognitiva. Ela recebe uma demanda (uma tarefa em texto livre ou um diff de Pull Request), roteia para os especialistas de IA certos e consolida os pareceres num **Comitê Técnico**. Depois documenta a decisão e registra tudo num grafo de conhecimento, com rastreabilidade completa.

O **DifSec** é a camada de revisão de PR construída sobre ela. Ele combina **regras determinísticas** (parsers reais de SQL, C# e VB.NET) com **julgamento de LLM**, para revisar mudanças em sistemas legados .NET + SQL Server com custo controlado e decisões auditáveis.

> Projeto desenvolvido por mim como tech lead. Esta é uma versão pública e sanitizada: nomes de empresa, repositórios, pessoas e o vertical de cliente foram removidos ou trocados por nomes genéricos.

## O problema

Revisão de código depende de quais seniores estão disponíveis e, depois de aprovada, não deixa rastro. Em contexto regulado, "alguém revisou" precisa ser uma afirmação verificável. Um caso real motivou o projeto: um script de instalação com `BEGIN CATCH` que só fazia `PRINT`, engolindo o erro, passou na revisão. O DifSec transforma esse tipo de achado em regra explícita, para o mesmo erro de julgamento não se repetir.

## O que ele faz

**Pipeline do PsyCortex**

```mermaid
flowchart LR
    A[Demanda / diff de PR] --> B[Roteamento]
    B --> C[Especialistas<br/>14 personas]
    C --> D[Comitê Técnico<br/>veredito consolidado]
    D --> E[Documentação]
    E --> F[Grafo de conhecimento<br/>Graphiti + Neo4j]
    F --> G[Modo Mentor<br/>humano no loop]
```

Cada estágio comita de forma independente. O progresso aparece em tempo real e uma falha no meio nunca desfaz os estágios já concluídos.

**Camada DifSec (revisão de PR)**

- **Polling de PRs no Azure DevOps**: revisa automaticamente os PRs do time e publica o parecer como comentário ou evidência no próprio PR.
- **Diff contra a base certa**: deduz a branch de origem pelo nome (`Feature/.../X-on-Hotfix`) e compara só o que mudou, não o repositório inteiro.
- **Sidecar de parsing em .NET** (`sidecar/DifSec.Analyzer`): usa ScriptDom (T-SQL 2016) e Roslyn (C# e VB.NET). Normaliza procedures, para que espaço, comentário e caixa não contem como mudança, e extrai membros e invocações nas linhas alteradas. O sidecar só faz o parsing; toda decisão fica no Python.
- **Catálogo de regras versionado**:
  - **OBR-01**: toda procedure com transação precisa ter `TRY/CATCH` com `ROLLBACK`.
  - **OBR-02**: compatibilidade com SQL Server 2016 SP1 (funções, `COLLATE` e sintaxe proibidas).
  - Exportação e importação do catálogo entre ambientes, e varredura do legado para medir a dívida técnica inicial.
- **Golden set e linha de base**: casos curados com recall e precisão medidos a cada execução, e comparação item a item entre rodadas (`difsec golden run`, `difsec golden comparar`).
- **Contexto mínimo para o LLM**: envia só o material relevante do diff, mascarando segredos e dados pessoais (CPF, CNPJ, e-mail, connection strings) antes de qualquer chamada.

**Outros módulos**

- **Auditor proativo**: audita um repositório inteiro sem alterar código e gera um relatório HTML. Numa auditoria real de repositório público, encontrou 23 achados por US$ 0,24 via Batch API.
- **Scanner de segredos**: detecção sem LLM, sobre o repositório inteiro.
- **Implantações rastreadas**: backup, publicação em IIS e serviços Windows, e rollback, cada um registrado como evento.
- **Custo de IA sob controle**: prompt caching, roteamento por tier de modelo, triagem seletiva do comitê, Batch API e preços configuráveis em YAML.
- **Provedores de IA intercambiáveis**: Anthropic, OpenAI ou `claude_bridge` (usa uma sessão logada do Claude Code), trocados por variável de ambiente.
- **Segurança**: credenciais criptografadas com Windows DPAPI, HTTP Basic Auth, headers de segurança, rate limiting e Markdown sem HTML cru (mitiga XSS via prompt injection).

## Arquitetura

Arquitetura hexagonal: o domínio não importa nenhum framework. Especialistas, playbooks, skills e templates são **dados** em `projects/<slug>/`, não código. Adicionar um especialista não exige mudar nenhuma linha de Python.

```
psycortex/
├── domain/           # entidades + ports (Protocols), zero dependência de framework
├── application/      # casos de uso: orquestrador, comitê, revisão de código, regras DifSec
├── infrastructure/   # SQLAlchemy/Alembic, provedores de IA, VCS (GitHub/Azure DevOps), deploy
└── interface/        # FastAPI (API JSON) + CLI `difsec`
docgen/               # motor de documentação (Markdown/HTML + Mermaid)
frontend/             # SPA React + TypeScript + Vite + TanStack Query
sidecar/              # DifSec.Analyzer (.NET: ScriptDom + Roslyn)
projects/default/     # 14 especialistas, playbooks, skills e templates
docs/decisions/       # 35 ADRs
tests/                # unit, integration, e2e + suíte DifSec
```

**Stack:** Python 3.11+, FastAPI, SQLAlchemy 2, Alembic (migrações sempre retrocompatíveis), SQLite em dev e SQL Server em produção, Graphiti + Neo4j (opcional), React 19 + TypeScript, .NET (Roslyn e ScriptDom), pytest e Vitest.

## Como rodar

```bash
python -m venv .venv && .venv/Scripts/activate        # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # AI_PROVIDER, ANTHROPIC_API_KEY/OPENAI_API_KEY, DATABASE_URL
alembic upgrade head
python scripts/seed_project.py default
uvicorn psycortex.main:app --reload                   # API em http://127.0.0.1:8000

cd frontend && npm install && npm run dev             # SPA em http://localhost:5173
```

Grafo de conhecimento (opcional): `docker compose up -d neo4j` e depois `python scripts/init_graphiti.py`.

Sidecar .NET (necessário para as regras OBR-01/OBR-02): `dotnet publish sidecar/DifSec.Analyzer -c Release -o sidecar/bin`.

Testes: `pytest tests/unit tests/difsec` e `cd frontend && npm test`. Os testes de integração em `tests/integration` e `tests/e2e` precisam de Neo4j e acesso a git remoto.

## Documentação

- [`docs/SHOWCASE.md`](docs/SHOWCASE.md): o que já foi provado em execução real, e como demonstrar.
- [`docs/decisions/`](docs/decisions): ADRs de cada decisão de arquitetura.

---

<a id="english"></a>

## 🇺🇸 English

**PsyCortex** is a cognitive engineering platform. It routes a development demand (free-text task or Pull Request diff) to a roster of 14 AI specialist personas. A **Technical Committee** consolidates their opinions into a single, auditable verdict, then the platform documents the decision and stores it in a knowledge graph (Graphiti + Neo4j).

**DifSec** is the PR-review layer built on top of it, for legacy .NET + SQL Server systems:

- Polls Azure DevOps PRs and posts the verdict back to the PR.
- A **.NET parsing sidecar** (T-SQL 2016 ScriptDom + Roslyn for C#/VB.NET) feeds **deterministic, versioned rules**: OBR-01 requires `TRY/CATCH` with `ROLLBACK` in transactional procedures, and OBR-02 checks SQL Server 2016 compatibility. The LLM judges only what rules can't.
- A **golden set** measures recall and precision on every run. Secrets and personal data are masked before any LLM call.
- AI cost control: prompt caching, model-tier routing, selective committee triage and the Batch API (one full repository audit cost US$ 0.24). The AI provider (Anthropic, OpenAI or Claude Code bridge) is swapped with one environment variable.

**Stack:** FastAPI, SQLAlchemy/Alembic, SQL Server, React + TypeScript, .NET (Roslyn/ScriptDom), Graphiti/Neo4j. Hexagonal architecture, 35 ADRs, pytest + Vitest.

> Built by me as tech lead. This is a sanitized public version: company, repository and people names were removed or replaced with generic ones.
