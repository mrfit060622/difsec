// PLANO-DIFSEC E2 — "Regras": the rule catalog's maintenance screen (Fluxo 3). Everything a rule
// lets you adjust lives here — texts, status, severity per situation, parameters and the
// right/wrong examples its checker is tested against. Saving always creates a new version; a
// failing example keeps it as rascunho, and reviews go on using the last published version.
//
// Global, not per project: the catalog is one for the whole system. Only the names in
// ConfiguracaoReview.UsuariosAdminCatalogo can save or import — the server checks it too.

import { useEffect, useMemo, useRef, useState } from "react"
import { BookCheck, Download, FlaskConical, History, Plus, Save, Trash2, Upload } from "lucide-react"
import {
  useCatalogMeta,
  useCatalogRules,
  useExportCatalog,
  useImportCatalog,
  useRuleHistory,
  useSaveRule,
  useValidateRule,
} from "../lib/api/queries"
import type {
  CatalogImportItem,
  CatalogMeta,
  CatalogRule,
  RuleExample,
  RuleHistoryEntry,
  RuleSaveResult,
  RuleStatus,
  RuleValidation,
} from "../lib/api/types"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { Badge } from "../components/ui/Badge"
import { Button } from "../components/ui/Button"
import { Input, Label, Textarea } from "../components/ui/Field"
import { Spinner } from "../components/ui/Spinner"
import { EmptyState } from "../components/ui/EmptyState"
import { cn, formatDateTime } from "../lib/utils"

const selectClasses =
  "w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-sm text-[var(--color-text)] focus:border-[var(--color-accent)] focus:outline-none"

const ACTOR_STORAGE_KEY = "difsec.catalogo.nome"

const STATUS_TONE: Record<RuleStatus, "neutral" | "success" | "warning" | "danger"> = {
  ativa: "success",
  aviso: "warning",
  rascunho: "neutral",
  inativa: "danger",
}

const STATUS_HELP: Record<RuleStatus, string> = {
  ativa: "Aplicada em todo review, com as severidades abaixo.",
  aviso: "Aplicada, mas todo achado vira só comentário (bloqueante e exige_correcao viram aviso).",
  rascunho: "Não publicada. O review continua usando a última versão publicada.",
  inativa: "Não é aplicada.",
}

function StatusBadge({ status }: { status: RuleStatus }) {
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{status}</Badge>
}

function readStoredActor(): string {
  try {
    return localStorage.getItem(ACTOR_STORAGE_KEY) ?? ""
  } catch {
    return ""
  }
}

function storeActor(name: string) {
  try {
    localStorage.setItem(ACTOR_STORAGE_KEY, name)
  } catch {
    // Storage blocked: the name just isn't remembered next time.
  }
}

// Parameter values: plain text, or JSON when it is a list or a map (Anexo B).
function paramToText(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2)
}

function textToParam(text: string): unknown {
  const trimmed = text.trim()
  if (trimmed.startsWith("[") || trimmed.startsWith("{")) {
    try {
      return JSON.parse(trimmed)
    } catch {
      return text
    }
  }
  return text
}

const EMPTY_RULE: CatalogRule = {
  id: "",
  nome: "",
  categoria: "",
  tipo: "obrigatoria",
  alvo: ["sql_proc"],
  status: "rascunho",
  versao: 0,
  parametros: {},
  severidade: { elemento_novo: "bloqueante", elemento_alterado: "bloqueante", elemento_nao_tocado: "divida" },
  descricao: "",
  remediacao: "",
  referencia: null,
  exemplos: [],
}

interface Draft {
  rule: CatalogRule
  alvoText: string
  params: { key: string; text: string }[]
  severities: { situacao: string; severidade: string }[]
}

function toDraft(rule: CatalogRule): Draft {
  return {
    rule: { ...rule, exemplos: rule.exemplos.map((e) => ({ ...e })) },
    alvoText: rule.alvo.join(", "),
    params: Object.entries(rule.parametros).map(([key, value]) => ({ key, text: paramToText(value) })),
    severities: Object.entries(rule.severidade).map(([situacao, severidade]) => ({ situacao, severidade })),
  }
}

function fromDraft(draft: Draft): CatalogRule {
  return {
    ...draft.rule,
    id: draft.rule.id.trim(),
    alvo: draft.alvoText.split(",").map((a) => a.trim()).filter(Boolean),
    parametros: Object.fromEntries(draft.params.filter((p) => p.key.trim()).map((p) => [p.key.trim(), textToParam(p.text)])),
    severidade: Object.fromEntries(
      draft.severities.filter((s) => s.situacao.trim()).map((s) => [s.situacao.trim(), s.severidade]),
    ),
  }
}

// --- History ------------------------------------------------------------------------------------

const FIELD_LABELS: Record<string, string> = {
  nome: "Nome",
  categoria: "Categoria",
  tipo: "Tipo",
  alvo: "Alvo",
  status: "Status",
  parametros: "Parâmetros",
  severidade: "Severidades",
  descricao: "Descrição",
  remediacao: "Remediação",
  referencia: "Referência",
  exemplos: "Exemplos",
}

function describeChanges(newer: CatalogRule, older: CatalogRule): string[] {
  const changes: string[] = []
  for (const key of Object.keys(FIELD_LABELS) as (keyof CatalogRule)[]) {
    const before = older[key]
    const after = newer[key]
    if (JSON.stringify(before) === JSON.stringify(after)) continue
    if (key === "severidade") {
      const situations = new Set([...Object.keys(older.severidade), ...Object.keys(newer.severidade)])
      for (const s of situations) {
        if (older.severidade[s] !== newer.severidade[s]) {
          changes.push(`Severidade de ${s}: ${older.severidade[s] ?? "—"} → ${newer.severidade[s] ?? "—"}`)
        }
      }
    } else if (key === "status" || key === "tipo" || key === "categoria" || key === "nome") {
      changes.push(`${FIELD_LABELS[key]}: ${String(before)} → ${String(after)}`)
    } else if (key === "exemplos") {
      changes.push(`Exemplos: ${older.exemplos.length} → ${newer.exemplos.length} (conteúdo alterado)`)
    } else {
      changes.push(`${FIELD_LABELS[key]} alterado(a)`)
    }
  }
  return changes
}

function HistoryView({ regraId }: { regraId: string }) {
  const { data: history, isLoading } = useRuleHistory(regraId)
  if (isLoading) return <Spinner />
  if (!history || history.length === 0) {
    return (
      <p className="text-sm text-[var(--color-text-muted)]">
        Nenhuma alteração ainda — a versão atual é a do cadastro inicial. O histórico começa na primeira alteração.
      </p>
    )
  }
  return (
    <ol className="space-y-3">
      {history.map((entry: RuleHistoryEntry, i) => {
        const older = history[i + 1]
        const changes = older ? describeChanges(entry.regra, older.regra) : ["Versão inicial"]
        return (
          <li key={entry.historico_id} className="rounded-lg border border-[var(--color-border)] p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold">v{entry.versao}</span>
              <StatusBadge status={entry.regra.status} />
              <span className="text-[var(--color-text-muted)]">
                {entry.alterado_por} · {formatDateTime(entry.alterado_em)}
              </span>
            </div>
            <p className="mt-1.5">
              <span className="text-[var(--color-text-muted)]">Motivo: </span>
              {entry.motivo}
            </p>
            <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-xs text-[var(--color-text-muted)]">
              {changes.length > 0 ? changes.map((c) => <li key={c}>{c}</li>) : <li>Sem mudança de conteúdo</li>}
            </ul>
          </li>
        )
      })}
    </ol>
  )
}

// --- Validation / save results -------------------------------------------------------------------

function ValidationView({ validation }: { validation: RuleValidation }) {
  if (!validation.verificado) {
    return (
      <p className="rounded-lg bg-[var(--color-warning)]/10 p-3 text-xs text-[var(--color-warning)]">
        {validation.mensagem || "Os exemplos não rodaram."} A regra pode ser publicada, mas não é aplicada nos reviews
        até o verificador dela existir.
      </p>
    )
  }
  return (
    <div className="space-y-1.5">
      <p className={cn("text-xs font-medium", validation.aprovada ? "text-[var(--color-success)]" : "text-[var(--color-danger)]")}>
        {validation.aprovada ? "Todos os exemplos passaram." : "Algum exemplo falhou — a versão não pode ser ativada."}
      </p>
      <ul className="space-y-1 text-xs">
        {validation.exemplos.map((e, i) => (
          <li key={i} className="flex items-start gap-2">
            <Badge tone={e.passou ? "success" : "danger"}>{e.passou ? "passou" : "falhou"}</Badge>
            <span>
              <span className="text-[var(--color-text-muted)]">{e.tipo}:</span> {e.descricao}
              {e.detalhe && <span className="block text-[var(--color-danger)]">{e.detalhe}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function SaveResultView({ result }: { result: RuleSaveResult }) {
  if (!result.alterada) {
    return <p className="text-xs text-[var(--color-text-muted)]">Nada mudou em relação à versão atual — nenhuma versão nova.</p>
  }
  return (
    <div className="space-y-2">
      <p
        className={cn(
          "rounded-lg p-3 text-xs",
          result.publicada || result.status_pedido === result.regra.status
            ? "bg-[var(--color-success)]/10 text-[var(--color-success)]"
            : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]",
        )}
      >
        Versão {result.regra.versao} gravada como <strong>{result.regra.status}</strong>
        {result.status_pedido !== result.regra.status &&
          ` (pedido: ${result.status_pedido}) — algum exemplo falhou; o review continua usando a última versão publicada`}
        .
      </p>
      {result.status_pedido !== "rascunho" && result.status_pedido !== "inativa" && (
        <ValidationView validation={result.validacao} />
      )}
    </div>
  )
}

// --- Editor -------------------------------------------------------------------------------------

function ExampleEditor({
  example,
  onChange,
  onRemove,
  disabled,
}: {
  example: RuleExample
  onChange: (next: RuleExample) => void
  onRemove: () => void
  disabled: boolean
}) {
  return (
    <div className="space-y-2 rounded-lg border border-[var(--color-border)] p-3">
      <div className="flex gap-2">
        <select
          className={cn(selectClasses, "w-28")}
          value={example.tipo}
          disabled={disabled}
          onChange={(e) => onChange({ ...example, tipo: e.target.value as RuleExample["tipo"] })}
        >
          <option value="certo">certo</option>
          <option value="errado">errado</option>
        </select>
        <Input
          value={example.descricao}
          disabled={disabled}
          maxLength={200}
          placeholder="O que este exemplo mostra"
          onChange={(e) => onChange({ ...example, descricao: e.target.value })}
        />
        <Button type="button" variant="ghost" size="sm" disabled={disabled} onClick={onRemove} aria-label="Remover exemplo">
          <Trash2 className="size-3.5" />
        </Button>
      </div>
      <Textarea
        className="min-h-40 font-mono text-xs"
        spellCheck={false}
        value={example.conteudo}
        disabled={disabled}
        onChange={(e) => onChange({ ...example, conteudo: e.target.value })}
      />
    </div>
  )
}

function RuleEditor({
  rule,
  isNew,
  meta,
  actor,
  canEdit,
  onSaved,
}: {
  rule: CatalogRule
  isNew: boolean
  meta: CatalogMeta
  actor: string
  canEdit: boolean
  onSaved: (regraId: string) => void
}) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(rule))
  const [motivo, setMotivo] = useState("")
  const [tab, setTab] = useState<"editar" | "historico">("editar")
  const validate = useValidateRule()
  const save = useSaveRule()
  const disabled = !canEdit

  const setRule = <K extends keyof CatalogRule>(key: K, value: CatalogRule[K]) =>
    setDraft((d) => ({ ...d, rule: { ...d.rule, [key]: value } }))
  const setExamples = (exemplos: RuleExample[]) => setRule("exemplos", exemplos)

  const handleSave = async () => {
    const result = await save.mutateAsync({ regra: fromDraft(draft), alterado_por: actor.trim(), motivo })
    if (result.alterada) {
      setMotivo("")
      setDraft(toDraft(result.regra))
    }
    onSaved(result.regra.id)
  }

  const error = (save.error ?? validate.error) as Error | null

  return (
    <Card>
      <CardHeader
        title={
          isNew ? (
            "Nova regra"
          ) : (
            <span className="flex flex-wrap items-center gap-2">
              {rule.id} · v{rule.versao} <StatusBadge status={rule.status} />
              {!rule.tem_verificador && <Badge tone="neutral">sem verificador</Badge>}
            </span>
          )
        }
        subtitle={
          isNew
            ? "Cadastre textos, severidades e exemplos. A detecção é código: a regra só é aplicada quando o verificador dela existir."
            : `Última alteração: ${rule.atualizado_por || "—"} · ${formatDateTime(rule.atualizado_em ?? null)}`
        }
        action={
          !isNew && (
            <div className="flex gap-1">
              <Button size="sm" variant={tab === "editar" ? "secondary" : "ghost"} onClick={() => setTab("editar")}>
                Editar
              </Button>
              <Button size="sm" variant={tab === "historico" ? "secondary" : "ghost"} onClick={() => setTab("historico")}>
                <History className="size-3.5" />
                Histórico
              </Button>
            </div>
          )
        }
      />
      <CardBody className="space-y-5">
        {tab === "historico" ? (
          <HistoryView regraId={rule.id} />
        ) : (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label>Id</Label>
                <Input
                  value={draft.rule.id}
                  disabled={!isNew || disabled}
                  placeholder="Ex.: OBR-03"
                  onChange={(e) => setRule("id", e.target.value.toUpperCase())}
                />
              </div>
              <div>
                <Label>Status pedido</Label>
                <select
                  className={selectClasses}
                  value={draft.rule.status}
                  disabled={disabled}
                  onChange={(e) => setRule("status", e.target.value as RuleStatus)}
                >
                  {meta.status.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
                <p className="mt-1 text-xs text-[var(--color-text-faint)]">{STATUS_HELP[draft.rule.status]}</p>
              </div>
              <div className="sm:col-span-2">
                <Label>Nome</Label>
                <Input value={draft.rule.nome} maxLength={200} disabled={disabled} onChange={(e) => setRule("nome", e.target.value)} />
              </div>
              <div>
                <Label>Categoria</Label>
                <Input
                  value={draft.rule.categoria}
                  maxLength={50}
                  disabled={disabled}
                  placeholder="integridade, compatibilidade, performance…"
                  onChange={(e) => setRule("categoria", e.target.value)}
                />
              </div>
              <div>
                <Label>Tipo</Label>
                <select
                  className={selectClasses}
                  value={draft.rule.tipo}
                  disabled={disabled}
                  onChange={(e) => setRule("tipo", e.target.value)}
                >
                  {meta.tipos.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </div>
              <div className="sm:col-span-2">
                <Label>Alvo (separado por vírgula)</Label>
                <Input
                  value={draft.alvoText}
                  disabled={disabled}
                  placeholder="sql_proc, sql_script, csharp, vb"
                  onChange={(e) => setDraft((d) => ({ ...d, alvoText: e.target.value }))}
                />
              </div>
              <div className="sm:col-span-2">
                <Label>Descrição (o problema que a regra evita)</Label>
                <Textarea value={draft.rule.descricao} disabled={disabled} onChange={(e) => setRule("descricao", e.target.value)} />
              </div>
              <div className="sm:col-span-2">
                <Label>Remediação (o padrão aceito)</Label>
                <Textarea value={draft.rule.remediacao} disabled={disabled} onChange={(e) => setRule("remediacao", e.target.value)} />
              </div>
              <div className="sm:col-span-2">
                <Label>Referência</Label>
                <Input
                  value={draft.rule.referencia ?? ""}
                  maxLength={400}
                  disabled={disabled}
                  onChange={(e) => setRule("referencia", e.target.value || null)}
                />
              </div>
            </div>

            <section className="space-y-2">
              <h3 className="text-sm font-semibold">Severidade por situação</h3>
              <div className="space-y-2">
                {draft.severities.map((row, i) => (
                  <div key={i} className="flex gap-2">
                    <Input
                      list="difsec-situacoes"
                      value={row.situacao}
                      disabled={disabled}
                      placeholder="situação"
                      onChange={(e) =>
                        setDraft((d) => ({
                          ...d,
                          severities: d.severities.map((s, j) => (j === i ? { ...s, situacao: e.target.value } : s)),
                        }))
                      }
                    />
                    <select
                      className={cn(selectClasses, "w-44")}
                      value={row.severidade}
                      disabled={disabled}
                      onChange={(e) =>
                        setDraft((d) => ({
                          ...d,
                          severities: d.severities.map((s, j) => (j === i ? { ...s, severidade: e.target.value } : s)),
                        }))
                      }
                    >
                      {meta.severidades.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={disabled}
                      aria-label="Remover situação"
                      onClick={() => setDraft((d) => ({ ...d, severities: d.severities.filter((_, j) => j !== i) }))}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </div>
                ))}
                <datalist id="difsec-situacoes">
                  {meta.situacoes.map((s) => (
                    <option key={s} value={s} />
                  ))}
                </datalist>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={disabled}
                  onClick={() => setDraft((d) => ({ ...d, severities: [...d.severities, { situacao: "", severidade: "aviso" }] }))}
                >
                  <Plus className="size-3.5" />
                  Situação
                </Button>
              </div>
            </section>

            <section className="space-y-2">
              <h3 className="text-sm font-semibold">Parâmetros</h3>
              <p className="text-xs text-[var(--color-text-faint)]">Texto simples, ou JSON quando o valor for lista ou mapa.</p>
              {draft.params.map((row, i) => (
                <div key={i} className="space-y-1.5 rounded-lg border border-[var(--color-border)] p-3">
                  <div className="flex gap-2">
                    <Input
                      value={row.key}
                      disabled={disabled}
                      placeholder="chave"
                      onChange={(e) =>
                        setDraft((d) => ({ ...d, params: d.params.map((p, j) => (j === i ? { ...p, key: e.target.value } : p)) }))
                      }
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={disabled}
                      aria-label="Remover parâmetro"
                      onClick={() => setDraft((d) => ({ ...d, params: d.params.filter((_, j) => j !== i) }))}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </div>
                  <Textarea
                    className={cn("font-mono text-xs", row.text.includes("\n") ? "min-h-40" : "min-h-10")}
                    spellCheck={false}
                    value={row.text}
                    disabled={disabled}
                    onChange={(e) =>
                      setDraft((d) => ({ ...d, params: d.params.map((p, j) => (j === i ? { ...p, text: e.target.value } : p)) }))
                    }
                  />
                </div>
              ))}
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={disabled}
                onClick={() => setDraft((d) => ({ ...d, params: [...d.params, { key: "", text: "" }] }))}
              >
                <Plus className="size-3.5" />
                Parâmetro
              </Button>
            </section>

            <section className="space-y-2">
              <h3 className="text-sm font-semibold">Exemplos</h3>
              <p className="text-xs text-[var(--color-text-faint)]">
                Rodam contra o verificador antes de publicar: um exemplo certo não pode gerar achado, um errado tem que gerar.
                Precisa de ao menos um de cada.
              </p>
              {draft.rule.exemplos.map((example, i) => (
                <ExampleEditor
                  key={i}
                  example={example}
                  disabled={disabled}
                  onChange={(next) => setExamples(draft.rule.exemplos.map((e, j) => (j === i ? next : e)))}
                  onRemove={() => setExamples(draft.rule.exemplos.filter((_, j) => j !== i))}
                />
              ))}
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={disabled}
                onClick={() => setExamples([...draft.rule.exemplos, { tipo: "errado", descricao: "", conteudo: "" }])}
              >
                <Plus className="size-3.5" />
                Exemplo
              </Button>
            </section>

            <section className="space-y-3 border-t border-[var(--color-border)] pt-4">
              <div>
                <Label>Motivo da alteração (obrigatório, fica no histórico)</Label>
                <Textarea
                  className="min-h-16"
                  maxLength={400}
                  value={motivo}
                  disabled={disabled}
                  onChange={(e) => setMotivo(e.target.value)}
                />
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={!draft.rule.id.trim()}
                  isLoading={validate.isPending}
                  onClick={() => validate.mutate(fromDraft(draft))}
                >
                  <FlaskConical className="size-3.5" />
                  Rodar exemplos
                </Button>
                <Button
                  type="button"
                  disabled={disabled || !motivo.trim() || !draft.rule.id.trim()}
                  isLoading={save.isPending}
                  onClick={handleSave}
                >
                  <Save className="size-3.5" />
                  Salvar nova versão
                </Button>
              </div>
              {error && <p className="text-xs text-[var(--color-danger)]">{error.message}</p>}
              {validate.data && !save.data && <ValidationView validation={validate.data} />}
              {save.data && <SaveResultView result={save.data} />}
            </section>
          </>
        )}
      </CardBody>
    </Card>
  )
}

// --- Import ---------------------------------------------------------------------------------------

const IMPORT_RESULT_LABEL: Record<CatalogImportItem["resultado"], string> = {
  criada: "criada",
  atualizada: "nova versão",
  sem_mudanca: "sem mudança",
  rascunho: "rascunho (exemplo falhou)",
}

function ImportPanel({ actor, canEdit, onDone }: { actor: string; canEdit: boolean; onDone: () => void }) {
  const fileInput = useRef<HTMLInputElement>(null)
  const [payload, setPayload] = useState<unknown>(null)
  const [fileName, setFileName] = useState("")
  const [parseError, setParseError] = useState("")
  const [motivo, setMotivo] = useState("")
  const importCatalog = useImportCatalog()

  const readFile = async (file: File) => {
    setFileName(file.name)
    setParseError("")
    try {
      setPayload(JSON.parse(await file.text()))
    } catch {
      setPayload(null)
      setParseError("O arquivo não é um JSON válido.")
    }
  }

  return (
    <Card>
      <CardHeader
        title="Importar catálogo"
        subtitle="Cada regra diferente vira uma versão nova aqui, com a mesma validação da tela. Regras iguais não mudam."
      />
      <CardBody className="space-y-3">
        <input
          ref={fileInput}
          type="file"
          accept="application/json,.json"
          className="hidden"
          onChange={(e) => e.target.files?.[0] && readFile(e.target.files[0])}
        />
        <Button type="button" variant="secondary" size="sm" onClick={() => fileInput.current?.click()}>
          <Upload className="size-3.5" />
          {fileName || "Escolher arquivo"}
        </Button>
        {parseError && <p className="text-xs text-[var(--color-danger)]">{parseError}</p>}
        <div>
          <Label>Motivo (fica no histórico de cada regra alterada)</Label>
          <Input value={motivo} maxLength={400} disabled={!canEdit} onChange={(e) => setMotivo(e.target.value)} />
        </div>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onDone}>
            Fechar
          </Button>
          <Button
            size="sm"
            disabled={!canEdit || !payload || !motivo.trim()}
            isLoading={importCatalog.isPending}
            onClick={() => importCatalog.mutate({ catalogo: payload, alterado_por: actor.trim(), motivo })}
          >
            Importar
          </Button>
        </div>
        {importCatalog.isError && <p className="text-xs text-[var(--color-danger)]">{(importCatalog.error as Error).message}</p>}
        {importCatalog.data && (
          <ul className="space-y-1 text-xs">
            {importCatalog.data.map((item) => (
              <li key={item.regra_id} className="flex items-start gap-2">
                <Badge tone={item.resultado === "rascunho" ? "danger" : item.resultado === "sem_mudanca" ? "neutral" : "success"}>
                  {IMPORT_RESULT_LABEL[item.resultado]}
                </Badge>
                <span>
                  {item.regra_id} · v{item.versao}
                  {item.detalhe && <span className="block text-[var(--color-danger)]">{item.detalhe}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </CardBody>
    </Card>
  )
}

// --- Page ---------------------------------------------------------------------------------------

export function RulesPage() {
  const { data: meta, isLoading: metaLoading } = useCatalogMeta()
  const { data: rules, isLoading: rulesLoading } = useCatalogRules()
  const exportCatalog = useExportCatalog()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [importing, setImporting] = useState(false)
  const [actor, setActor] = useState(readStoredActor)

  useEffect(() => storeActor(actor), [actor])

  const canEdit = useMemo(() => {
    const wanted = actor.trim().toLocaleLowerCase()
    return !!wanted && (meta?.administradores ?? []).some((name) => name.toLocaleLowerCase() === wanted)
  }, [actor, meta])

  // Nothing picked yet: the first rule.
  const currentId = creating ? null : (selectedId ?? rules?.[0]?.id ?? null)
  const selected = rules?.find((r) => r.id === currentId) ?? null

  const handleExport = async () => {
    const data = await exportCatalog.mutateAsync()
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }))
    const link = document.createElement("a")
    link.href = url
    link.download = `difsec-catalogo-${data.exportado_em.slice(0, 10)}.json`
    link.click()
    URL.revokeObjectURL(url)
  }

  if (metaLoading || rulesLoading || !meta) return <Spinner />

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title="Regras do catálogo"
          subtitle="Regras que todo review aplica. Toda alteração gera uma versão nova, com quem, quando e por quê; uma versão com exemplo falhando fica em rascunho e não é ativada."
          action={<BookCheck className="size-4 text-[var(--color-text-faint)]" />}
        />
        <CardBody className="flex flex-wrap items-end gap-3">
          <div className="w-full sm:w-64">
            <Label>Seu nome</Label>
            <Input value={actor} placeholder="Ex.: dev9" onChange={(e) => setActor(e.target.value)} />
          </div>
          <p className="flex-1 text-xs text-[var(--color-text-muted)]">
            {canEdit
              ? "Você está no perfil Administrador do catálogo: pode salvar, ativar e importar."
              : `Só consulta. Podem editar: ${meta.administradores.join(", ") || "ninguém configurado"}.`}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="secondary"
              disabled={!canEdit}
              onClick={() => {
                setCreating(true)
                setSelectedId(null)
              }}
            >
              <Plus className="size-3.5" />
              Nova regra
            </Button>
            <Button size="sm" variant="secondary" isLoading={exportCatalog.isPending} onClick={handleExport}>
              <Download className="size-3.5" />
              Exportar JSON
            </Button>
            <Button size="sm" variant="secondary" onClick={() => setImporting((v) => !v)}>
              <Upload className="size-3.5" />
              Importar JSON
            </Button>
          </div>
        </CardBody>
      </Card>

      {importing && <ImportPanel actor={actor} canEdit={canEdit} onDone={() => setImporting(false)} />}

      <div className="grid gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <Card className="self-start">
          {!rules || rules.length === 0 ? (
            <EmptyState icon={BookCheck} title="Nenhuma regra cadastrada" />
          ) : (
            <ul>
              {rules.map((rule) => (
                <li key={rule.id} className="border-b border-[var(--color-border)] last:border-0">
                  <button
                    type="button"
                    onClick={() => {
                      setCreating(false)
                      setSelectedId(rule.id)
                    }}
                    className={cn(
                      "w-full px-4 py-3 text-left hover:bg-[var(--color-border)]/30",
                      rule.id === currentId && "bg-[var(--color-border)]/40",
                    )}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold">{rule.id}</span>
                      <StatusBadge status={rule.status} />
                    </span>
                    <span className="mt-0.5 block truncate text-xs text-[var(--color-text-muted)]">{rule.nome}</span>
                    <span className="mt-0.5 block text-[10px] text-[var(--color-text-faint)]">
                      v{rule.versao} · {rule.tem_verificador ? "com verificador" : "sem verificador"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {creating ? (
          <RuleEditor
            key="__new__"
            rule={EMPTY_RULE}
            isNew
            meta={meta}
            actor={actor}
            canEdit={canEdit}
            onSaved={(id) => {
              setCreating(false)
              setSelectedId(id)
            }}
          />
        ) : selected ? (
          <RuleEditor
            key={selected.id}
            rule={selected}
            isNew={false}
            meta={meta}
            actor={actor}
            canEdit={canEdit}
            onSaved={setSelectedId}
          />
        ) : null}
      </div>
    </div>
  )
}
