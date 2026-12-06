---
titulo: "Migrações de banco sempre compatíveis com versões mais antigas; incompatibilidade real é sinalizada, nunca aplicada em silêncio"
status: Implemented
date: 2026-10-05
---

# ADR-0039 — Migrações de Banco Retrocompatíveis

**Scope:** processo/engenharia — `psycortex/infrastructure/db/migrations/versions/*.py`, e qualquer
trabalho futuro que toque `infrastructure/db/models.py`.
**Status:** Implemented (regra de processo, não uma mudança de código)
**Date:** 2026-10-05

## Contexto

Pedido explícito do usuário: "toda alteração feita em banco de dados precisa ser compatível com
versões mais antigas; casos com problema de incompatibilidade devem ser sinalizados." Motivação
direta: o plano (congelado, ver `docs/ROADMAP.md`, entrada "PLANEJADO, NÃO IMPLEMENTADO
2026-10-05") de manter dois ambientes — este, de desenvolvimento ativo, e um servidor separado, como
"produção" — promovidos de um para o outro por um script simples (cópia de código + `alembic
upgrade head` + restart do serviço), não uma esteira de deploy coordenada. Nesse modelo, é comum
um ambiente rodar uma versão do código ligeiramente diferente da versão do schema por um período
(o código subiu antes da migração rodar, ou vice-versa) — uma migração que quebra a versão
anterior do código quebra exatamente esse intervalo.

## Decisão

Toda migração Alembic nova neste projeto segue estas regras, sem excepcionar por "é só um ajuste
pequeno":

1. **Aditiva por padrão.** Nova tabela, nova coluna nullable (ou `NOT NULL` com
   `server_default` real e os dados existentes já compatíveis) são sempre seguras — é o que toda
   migração deste projeto até hoje já faz (`add_column`, `create_table`, nunca `drop_column`/
   `drop_table` num schema em uso). Continuar assim é a regra, não a exceção.
2. **Nunca remover ou renomear em uma única migração.** `DROP COLUMN`, `DROP TABLE`,
   `RENAME COLUMN`/`RENAME TABLE` quebram instantaneamente qualquer processo mais antigo ainda
   rodando contra o schema novo (ele consulta um nome que não existe mais). Se uma remoção/
   renomeação for genuinamente necessária, ela precisa de duas migrações em momentos
   diferentes (adicionar o novo nome, migrar o dado, só então remover o antigo numa entrega
   futura — nunca na mesma passagem) ou ser sinalizada como quebra deliberada (ver item 4).
3. **Nunca apertar uma restrição sem checar o dado real primeiro.** Tornar uma coluna nullable em
   `NOT NULL`, encurtar um `VARCHAR`, ou qualquer mudança que rejeitaria um valor que uma versão
   mais antiga do código ainda poderia escrever, é tratada como risco de incompatibilidade —
   nunca aplicada sem antes confirmar que nenhuma linha existente (e nenhum caminho de código
   ainda em produção) depende do comportamento antigo.
4. **Incompatibilidade real é sinalizada antes de escrever a migração, nunca depois.** Quando uma
   mudança quebra de fato uma versão mais antiga (ex.: remover uma coluna que um ambiente
   defasado ainda lê), isso é explicitado ao usuário antes de qualquer código ser escrito — o quê
   quebra, pra qual versão, e o que precisa estar atualizado em qual ordem antes de aplicar. Uma
   migração assim nunca é só "mais uma migração"; é uma decisão que o usuário aprova
   conscientemente, não um efeito colateral descoberto depois.
5. **`downgrade()` sempre real**, nunca um stub vazio — já é a prática deste projeto em toda
   migração existente; continua sendo.
6. **Nunca editar uma migração já aplicada**, nem reusar um `revision id` — mesma disciplina de
   histórico append-only que o Alembic já impõe e que este projeto já segue.

## Precedente histórico (não revertido, só registrado)

A migração `e1a2b3c4d5f6` ("tradução do schema para português") usou `op.rename_table`/
`op.alter_column` deliberadamente — uma mudança que, por definição, quebra qualquer processo
rodando a versão anterior do código contra o schema novo. Foi uma decisão consciente numa época
em que só existia um ambiente, sem a preocupação de dois ambientes defasados coexistindo. Citada
aqui como o exemplo concreto do tipo de mudança que, de agora em diante, exige sinalização
explícita antes de ser feita, não como algo a desfazer.

## Consequências

- Toda migração nova continua pequena e reversível, exatamente como já vinha sendo.
- Uma mudança genuinamente incompatível não some: fica visível como uma decisão explícita antes
  de existir código, nunca descoberta só quando um ambiente mais antigo quebra depois do fato.
- Não há mudança de código nesta entrega — é a regra que passa a valer para toda migração futura.
