# PsyCortex — Potencial e Roteiro de Demonstração

> Este documento é diferente do `README.md` (setup/instalação) e dos ADRs em `docs/decisions/`
> (decisões técnicas). Aqui o objetivo é outro: **o que o
> PsyCortex já prova de verdade, e como mostrar isso**. Tudo listado como "já rodou" tem prova
> concreta (custo real, achado real, teste passando) — nada aqui é aspiracional sem estar marcado
> como tal na seção final.

## Pitch de 30 segundos

PsyCortex é uma plataforma de engenharia cognitiva: você descreve uma demanda técnica em texto
livre, e ela é roteada automaticamente para os especialistas certos (de um roster de 14, cada um
uma persona de IA com conhecimento próprio), revisada por um Comitê Técnico multi-especialista que
consolida um veredito único, documentada automaticamente, registrada num grafo de conhecimento
persistente, e vira uma lição para o Mentor Técnico explicar depois. Tudo com rastreabilidade
total — toda decisão de IA é auditável por um humano não-técnico.

Além do fluxo reativo (responder a uma demanda), o **Auditor** roda proativamente sobre um
repositório inteiro e produz achados de segurança/arquitetura/qualidade sem alterar nenhum
arquivo — como uma auditoria externa, mas em minutos e por uma fração do custo.

## Prova real já rodada — não é só arquitetura no papel

| Data | O quê | Resultado real |
|---|---|---|
| 2026-08-22 | Auditoria real contra repositório de cliente (legacy-app, ASP.NET Core) | **16 achados reais**, custo **$0,238**, via Batch API |
| 2026-08-23 | Neo4j/Graphiti contra infraestrutura real (Aura, não fake) | 5 bugs reais encontrados e corrigidos; suíte **155 passed, 0 failed** rodada 2x seguidas |
| 2026-08-22 | Cache de prompt validado contra API real da Anthropic | 1ª chamada gravou `cache_write_tokens=2764`; 2ª leu `cache_read_tokens=2764` — economia de custo real, não simulada |
| 2026-08-22 | Triagem seletiva do Comitê validada contra API real | Roster discricionário de 3 reduzido pra 1 pelo próprio modelo, com justificativa correta; piso obrigatório manteve `security-engineer` |
| 2026-08-22 | Batch API validada contra API real | `service_tier: "batch"` confirmado na resposta — prova independente, não fallback silencioso |
| **2026-08-29** | **Auditoria real contra repositório público (yofi, C#/ASP.NET Core, sem relação com o usuário)** | **23 achados reais**, custo **$0,236**, via Batch API — achado crítico: pipeline de CI compila a app com flag que remove autenticação, disparável por qualquer tag |
| 2026-08-26 | Sampling seguro de segredos, validado ponta a ponta | Segredo real de config nunca aparece em `prompt_sent`/`raw_output` persistido |

## Capacidades demonstráveis (uma por uma)

Cada item abaixo é algo que você pode literalmente mostrar rodando, não só descrever.

### 1. Pipeline completo de demanda
`intake → routing → specialist_execution → committee → documentation → knowledge_registration → mentor → completion`
— `scripts/submit_example_demand.py` roda isso ao vivo contra a API real e imprime o trace inteiro.
Prova visual forte: uma frase em texto vira código revisado, documentado e registrado sozinha.

### 2. Comitê Técnico multi-especialista
14 especialistas (roster completo: arquitetura, segurança, compliance, banco, QA, DevOps,
documentação, refatoração, integração, performance/debug, suporte, mentor técnico, engenheiro de
software, code review) — cada um uma persona com prompt próprio, convocado por palavra-chave ou
por regra obrigatória (`always_include_in_committee_for`). O Comitê consolida vários vereditos
individuais num veredito único e rastreável.

### 3. Auditor proativo (o mais visual para demo)
Roda contra um repositório **inteiro**, sem precisar de uma demanda — e nunca altera código, só
recomenda. É o que acabamos de rodar contra o yofi: `POST /projects/{slug}/audits`, relatório
HTML gerado automaticamente em `data/generated_docs/{slug}/audits/{run_id}/`. **É a capacidade
mais fácil de mostrar pra alguém não-técnico**, porque o resultado é um relatório legível, não um
diff de código.

### 4. Orquestração de custo de IA (5 etapas, todas fechadas)
- **A** — todo custo é derivado a cada leitura de `model_pricing.yaml`, nunca hardcoded
- **B** — prompt caching real (Anthropic `cache_control`), economia comprovada
- **C** — roteamento por tier de modelo (economy/standard/premium) por especialista
- **D** — triagem seletiva: uma chamada barata decide quem do Comitê *realmente* precisa revisar
- **E** — Batch API para o Auditor — a mesma auditoria via batch custa o mesmo, mas sem consumir
  rate-limit síncrono; a página de detalhe da auditoria mostra "quanto foi gasto vs. quanto teria
  custado sem batch"

Isso é diferencial forte pra mostrar: a maioria das ferramentas de IA não expõe custo real por
chamada, e essa expõe até a economia de cache/tier/batch, tudo derivado, nunca fabricado.

### 5. Multi-provider de IA
Anthropic e OpenAI por trás da mesma abstração (`AIProvider`) — trocar de provedor é uma variável
de ambiente (`AI_PROVIDER=openai`), zero mudança em código de aplicação. Teste de paridade prova
que os dois produzem o mesmo formato de resultado.

### 6. Knowledge Graph unificado (Graphiti/Neo4j)
Um único grafo cobre tanto a estrutura/decisões do projeto quanto o histórico de aprendizado do
Mentor. Visualização Mermaid em `/projects/{slug}/knowledge-graph`. Validado contra Neo4j real
(AuraDB), não só fake em teste.

### 7. Mentor Técnico com quiz de compreensão
Depois de cada demanda entregue, gera uma explicação didática + quiz baseado na decisão real do
Comitê — nunca bloqueia a entrega, só sinaliza "precisa de reforço" quando a resposta erra.

### 8. Trilha de decisão para auditor não-técnico
`/projects/{slug}/decisions` — toda decisão de IA (quem decidiu, por quê, com que confiança, qual
playbook seguiu) é consultável em linguagem simples, com busca e filtro por papel. Pensado
explicitamente para compliance/PLD-AML.

### 9. Isolamento multi-tenant
Cada projeto é isolado por `project_id` em toda rota — 4 vazamentos cross-tenant reais foram
encontrados e corrigidos numa auditoria própria; hoje há teste estrutural que varre todas as rotas
da aplicação procurando esse padrão de vazamento de novo.

### 10. Sampling seguro de segredos
Antes de qualquer arquivo virar contexto para um specialist ou para o Auditor, passa por um filtro
configurável (`sensitive_file_patterns.yaml`) que bloqueia `.env*`, `appsettings*.json`,
certificados, e qualquer nome contendo `secret`/`password`/`credential`. Motivado por um incidente
real (segredo de cliente quase vazado num prompt).

### 11. Relatórios gerados automaticamente
Toda demanda e toda auditoria produz um documento Markdown+HTML sem intervenção manual — parecer
do Comitê, estudo diário do Mentor, relatório de auditoria consolidado por severidade.

### 12. Autenticação opcional
HTTP Basic, um par usuário/senha por deployment, desligado por padrão (sem fricção local),
cobrindo até `/docs`/`/openapi.json` via middleware ASGI.

## Roteiro sugerido de demonstração (ordem de impacto)

1. **Abertura (30s)** — pitch de 30 segundos acima, mostra o dashboard rodando.
2. **Auditor ao vivo (2-3min)** — dispara uma auditoria real contra um repositório público
   conhecido do público (ex.: yofi) e deixa rodando em tela enquanto explica o conceito.
3. **Achado real (1-2min)** — abre o relatório HTML gerado, foca no achado de maior severidade
   (ex.: o bypass de autenticação encontrado no yofi) — é o momento de maior impacto visual.
4. **Custo real (30s-1min)** — mostra `AuditCostSummary` na página de detalhe: quanto custou de
   verdade, quanto teria custado sem batch. Prova que não é só uma demo de IA cara.
5. **Pipeline reativo (2-3min)** — roda `submit_example_demand.py` ou dispara pela API, mostra o
   Comitê decidindo, o documento sendo gerado.
6. **Knowledge Graph (1min)** — mostra a visualização Mermaid, explica que é o mesmo grafo que
   alimenta o Mentor.
7. **Trilha de decisão (1min)** — mostra `/projects/{slug}/decisions` como resposta a "como eu
   audito o que a IA decidiu".
8. **Fechamento** — recapitula: pipeline completo, dado real, achado real, custo real,
   rastreabilidade real.

## O que NÃO mostrar ainda como pronto (honestidade > brilho)

- **Inteligência Evolutiva (Módulo 15)** — o detector de padrão existe e funciona contra dado
  sintético seedado em teste, mas nunca rodou contra 5 rodadas reais acumuladas do Comitê. Não
  apresentar como "a IA já está se ajustando sozinha" — ela ainda não teve chance real de fazer
  isso, e mesmo quando tiver, é só uma *sugestão* revisável, nunca aplicação automática.
- **GitLab / Azure DevOps / conectores de banco / integrações de IDE (Módulo 14)** — só GitHub
  está implementado. Se um parceiro perguntar sobre outro sistema de versionamento, é honesto
  dizer "arquitetura já suporta, conector específico ainda não foi construído" (decisão
  deliberada YAGNI, não lacuna esquecida).
- **Deployment multi-cliente real simultâneo** — o isolamento é validado estruturalmente (testes,
  auditoria de código), mas nunca rodou em produção com dois clientes pagantes ao mesmo tempo.
- **OpenAI ponta-a-ponta com chamada real paga** — a paridade de interface é testada com mock do
  SDK oficial; uma execução completa do pipeline contra a OpenAI real (não Anthropic) ainda não
  rodou por falta de crédito disponível numa sessão anterior.

## Números de referência (não estimativas)

- **14 especialistas** seedados no projeto `default` (confirme com `scripts/seed_project.py default`)
- **Suíte de testes**: 183 passed, 0 failed (última medição, 2026-08-26)
- **Auditoria legacy-app**: 16 achados, $0,238
- **Auditoria yofi**: 23 achados, $0,236
- **Módulos do roadmap concluídos**: 13 de 15 completos; 2 parciais (Integrações, Inteligência Evolutiva)

## Referência rápida

```bash
# Subir o dashboard
.venv/Scripts/python.exe -m uvicorn psycortex.main:app --reload
# http://127.0.0.1:8000/

# Disparar uma auditoria real contra um projeto configurado
.venv/Scripts/python.exe scripts/run_yofi_audit.py     # ou via API: POST /projects/{slug}/audits

# Rodar a demanda de exemplo (pipeline completo, API real)
.venv/Scripts/python.exe scripts/submit_example_demand.py

# Páginas do dashboard mais fortes pra demo
/projects/{slug}/audits              # lista de auditorias
/projects/{slug}/audits/{run_id}     # achados + custo real
/projects/{slug}/decisions           # trilha de decisão não-técnica
/projects/{slug}/knowledge-graph     # grafo Mermaid
/projects/{slug}/metrics             # custo/cache/tempo agregado
```

Para o detalhe técnico completo de cada módulo (o que foi decidido, o que ficou de fora e por
quê), ver `docs/decisions/`.
