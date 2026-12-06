---
titulo: "Toda alteração de T-SQL revisada verifica compatibilidade com SQL Server 2016 (mínimo de produção)"
status: Implemented
date: 2026-10-05
---

# ADR-0040 — Revisão de Compatibilidade com SQL Server 2016

**Scope:** `projects/default/specialists/database-engineer.md` (persona "Greed"), seed de
specialists via `scripts/seed_project.py`.
**Status:** Implemented (2026-10-05)
**Date:** 2026-10-05

## Contexto

Pedido explícito do usuário: toda alteração de SQL revisada pelo Comitê deve ser verificada
contra compatibilidade com versões mais antigas do SQL Server realmente em produção; quando um
recurso só funciona em versão mais nova, isso deve virar uma recomendação de ajuste, nunca
aprovado em silêncio. Confirmado com o usuário: a versão mínima real de produção do LegacyApp é
**SQL Server 2016**.

## Decisão

`database-engineer.md` (Greed) ganhou um critério de revisão obrigatório: toda alteração de
T-SQL (procedure, function, script, trigger, view) precisa ser compatível com SQL Server 2016.
Uma incompatibilidade real e confirmada é um achado bloqueante com recomendação concreta de
ajuste (o equivalente compatível com 2016, nunca um "ajustar isso" vago) — e, quando a persona
não tem certeza real sobre em que versão um recurso específico foi introduzido, ela nomeia essa
incerteza explicitamente em vez de aprovar ou bloquear por suposição.

Reaproveita o roteamento já existente (`trigger_keywords` de `database-engineer.md` já cobre
"sql", "stored procedure", "select", "insert into", "nolock", etc. — muito abrangente para o
conteúdo real de uma mudança em T-SQL) em vez de alterar `committee_convocation.yaml` para
garantir a presença do especialista em todo `git_diff_review`/`manual_diff_review` — o roteamento
por palavra-chave já cobre de forma confiável uma mudança de SQL real neste repositório
(confirmado pelos diffs reais já revisados nesta sessão, cheios de arquivos `.sql`).

## Achado colateral, corrigido no processo

`projects/default/project.yaml` estava desatualizado (`repository_path: null`, sem `github_repo`)
enquanto o banco real já tinha os dois valores configurados pela UI de Configurações
(`C:\GIT` + a URL do Azure DevOps). `scripts/seed_project.py` (necessário para publicar esta
mudança de persona) sobrescreve `repository_path`/`github_repo` a partir deste arquivo
incondicionalmente (`infrastructure/config_loader.py:seed_project_settings`) — rodá-lo sem
corrigir o arquivo primeiro teria apagado a configuração real de repositório. Corrigido
atualizando `project.yaml` para refletir os valores reais antes de rodar o seed; confirmado
depois que `repository_path`/`github_repo` continuam intactos no banco.

## Consequências

- Nenhuma mudança de código — é conteúdo de persona (prompt) + alinhamento de um arquivo de
  configuração com a realidade já configurada.
- `project.yaml` agora é a fonte de verdade real para `repository_path`/`github_repo` do projeto
  "default" — qualquer mudança futura feita só pela UI de Configurações deve ser replicada aqui
  também, ou `scripts/seed_project.py` voltará a apagá-la na próxima vez que rodar.
