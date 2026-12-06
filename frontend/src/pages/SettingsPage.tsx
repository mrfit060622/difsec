import { useEffect, useState } from "react"
import { Bot, CheckCircle2, Database, GitCompare, GraduationCap, KeyRound, Network, Plug, Plus, Rocket, ShieldCheck, Sliders, Trash2, XCircle } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import {
  useTestAzureDevOpsConnection,
  useTestDeploymentTargetConnection,
  usePlatformSettings,
  useTestRepositoryConnection,
  useUpdateProjectSettings,
} from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { Badge } from "../components/ui/Badge"
import { Spinner } from "../components/ui/Spinner"
import { Switch } from "../components/ui/Switch"
import { Input, Label } from "../components/ui/Field"
import { Button } from "../components/ui/Button"
import type { DeploymentTarget, DeploymentTargetType } from "../lib/api/types"

function ConfiguredBadge({ configured }: { configured: boolean }) {
  return <Badge tone={configured ? "success" : "neutral"}>{configured ? "Configurada" : "Não configurada"}</Badge>
}

const selectClasses =
  "w-full rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2 text-sm text-[var(--color-text)] focus:border-[var(--color-accent)] focus:outline-none"

// Real incident (2026-09-25): editing a target's Tipo from "iis" to "database" in Settings left
// the old app_pool_name/physical_path values sitting on the record alongside the new
// connection_string — harmless to execution (build_plan/backup_database only ever read the
// fields for the target's *current* type) but confusing enough in the form that it's how a
// database target ended up looking, at a glance, like it was still the IIS site it used to be.
// Changing Tipo now wipes every field that doesn't belong to the new type, so the form always
// starts clean for whatever type is now selected.
function changeTargetType(target: DeploymentTarget, newType: DeploymentTargetType): DeploymentTarget {
  return { name: target.name, type: newType, enabled: target.enabled }
}

function DeploymentTargetEditor({
  slug,
  target,
  onChange,
  onRemove,
}: {
  slug: string
  target: DeploymentTarget
  onChange: (next: DeploymentTarget) => void
  onRemove: () => void
}) {
  const set = <K extends keyof DeploymentTarget>(key: K, value: DeploymentTarget[K]) => onChange({ ...target, [key]: value })
  const testConnection = useTestDeploymentTargetConnection(slug)

  // Nothing typed yet, but this target already has a stored secret — tests the connection string
  // already saved server-side, since the form never has that real value to send back.
  const canTest = target.type === "database" && (!!target.connection_string?.trim() || !!target.connection_string_configured)
  const handleTestConnection = () => {
    const typed = target.connection_string?.trim()
    testConnection.mutate(typed ? { connection_string: typed } : { target_name: target.name })
  }

  return (
    <div className="space-y-3 rounded-lg border border-[var(--color-border)] p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="grid flex-1 gap-3 sm:grid-cols-2">
          <div>
            <Label>Nome (identificador único)</Label>
            <Input value={target.name} onChange={(e) => set("name", e.target.value)} placeholder="Ex.: KYC" />
          </div>
          <div>
            <Label>Tipo</Label>
            <select
              className={selectClasses}
              value={target.type}
              onChange={(e) => onChange(changeTargetType(target, e.target.value as DeploymentTargetType))}
            >
              <option value="iis">Aplicação IIS</option>
              <option value="windows_service">Serviço Windows</option>
              <option value="database">Banco de dados</option>
            </select>
          </div>
        </div>
        <div className="flex items-center gap-2 pt-5">
          <Switch checked={target.enabled} onChange={(v) => set("enabled", v)} />
          <button type="button" onClick={onRemove} className="text-[var(--color-text-faint)] hover:text-[var(--color-danger)]" title="Remover alvo">
            <Trash2 className="size-4" />
          </button>
        </div>
      </div>

      {(target.type === "iis" || target.type === "windows_service") && (
        <div className="grid gap-3 sm:grid-cols-2">
          {target.type === "iis" ? (
            <>
              <div>
                <Label>Nome do app pool</Label>
                <Input value={target.app_pool_name ?? ""} onChange={(e) => set("app_pool_name", e.target.value)} placeholder="KYC" />
              </div>
              <div>
                <Label>Diretório físico do site</Label>
                <Input value={target.physical_path ?? ""} onChange={(e) => set("physical_path", e.target.value)} placeholder="C:\APP\WEB\KYC" />
              </div>
            </>
          ) : (
            <>
              <div>
                <Label>Nome do serviço</Label>
                <Input value={target.service_name ?? ""} onChange={(e) => set("service_name", e.target.value)} placeholder="AppSvcLegacy" />
              </div>
              <div>
                <Label>Diretório de instalação</Label>
                <Input value={target.install_path ?? ""} onChange={(e) => set("install_path", e.target.value)} placeholder="C:\APP\servico\AppSvcLegacy" />
              </div>
            </>
          )}
          <div>
            <Label>Comando de build</Label>
            <Input value={target.build_command ?? ""} onChange={(e) => set("build_command", e.target.value)} placeholder="dotnet publish -c Release -o {publish_dir}" />
          </div>
          <div>
            <Label>Diretório de publicação (saída do build)</Label>
            <Input value={target.publish_dir ?? ""} onChange={(e) => set("publish_dir", e.target.value)} placeholder="C:\APP\BUILDS\KYC" />
          </div>
          <div>
            <Label>Diretório de backup de arquivos</Label>
            <Input value={target.file_backup_dir ?? ""} onChange={(e) => set("file_backup_dir", e.target.value)} placeholder="C:\APP\BKP" />
          </div>
        </div>
      )}

      {target.type === "database" && (
        <div className="space-y-3">
          <div>
            <div className="mb-1.5 flex items-center gap-2">
              <Label>Connection string</Label>
              <Badge tone={target.connection_string_configured ? "success" : "neutral"}>
                {target.connection_string_configured ? "Configurada" : "Não configurada"}
              </Badge>
            </div>
            <div className="flex gap-2">
              <Input
                type="password"
                value={target.connection_string ?? ""}
                onChange={(e) => {
                  set("connection_string", e.target.value)
                  testConnection.reset()
                }}
                placeholder={target.connection_string_configured ? "•••••••• (deixe vazio para manter a atual)" : "mssql+pyodbc://usuario:senha@servidor/banco?..."}
                className="flex-1"
              />
              <Button size="sm" variant="secondary" onClick={handleTestConnection} disabled={!canTest} isLoading={testConnection.isPending}>
                <Plug className="size-3.5" />
                Testar conexão
              </Button>
            </div>
            <p className="mt-1 text-xs text-[var(--color-text-faint)]">
              Nunca é exibida depois de salva. Deixe vazio para manter a atual. Ao salvar, uma connection string nova é
              testada automaticamente antes de ser gravada.
            </p>
            {testConnection.data && (
              <div
                className={`mt-2 flex items-start gap-2 rounded-md p-2.5 text-xs ${
                  testConnection.data.success
                    ? "bg-[var(--color-success)]/10 text-[var(--color-success)]"
                    : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]"
                }`}
              >
                {testConnection.data.success ? (
                  <CheckCircle2 className="size-3.5 shrink-0" />
                ) : (
                  <XCircle className="size-3.5 shrink-0" />
                )}
                <span>{testConnection.data.success ? testConnection.data.detail : testConnection.data.error}</span>
              </div>
            )}
            {testConnection.isError && (
              <div className="mt-2 flex items-start gap-2 rounded-md bg-[var(--color-danger)]/10 p-2.5 text-xs text-[var(--color-danger)]">
                <XCircle className="size-3.5 shrink-0" />
                <span>{(testConnection.error as Error).message}</span>
              </div>
            )}
          </div>
          <div>
            <Label>Diretório de backup do banco</Label>
            <Input value={target.backup_dir ?? ""} onChange={(e) => set("backup_dir", e.target.value)} placeholder="C:\APP\BKP" />
          </div>
          <div>
            <Label>Diretório de scripts de migração (recomendado)</Label>
            <Input
              value={target.migration_scripts_dir ?? ""}
              onChange={(e) => set("migration_scripts_dir", e.target.value)}
              placeholder="C:\APP\BUILDS\APP_LEGACY_PH"
            />
            <p className="mt-1 text-xs text-[var(--color-text-faint)]">
              Todo arquivo .sql nesta pasta é executado, em ordem alfabética, usando a connection string acima —
              nada é gerado a partir de diff, o(s) script(s) precisam já estar prontos e revisados aqui.
            </p>
          </div>
          <details>
            <summary className="cursor-pointer text-xs font-medium text-[var(--color-text-muted)]">
              Opção avançada: comando de migração (ferramenta externa)
            </summary>
            <div className="mt-2">
              <Input
                value={target.migration_command ?? ""}
                onChange={(e) => set("migration_command", e.target.value)}
                placeholder="dotnet ef database update"
              />
              <p className="mt-1 text-xs text-[var(--color-text-faint)]">
                Só é usado se o diretório de scripts acima estiver vazio. Este campo não é criptografado — evite
                colocar senhas aqui.
              </p>
            </div>
          </details>
        </div>
      )}
    </div>
  )
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between py-2 text-sm">
      <span className="text-[var(--color-text-muted)]">{label}</span>
      <span className="font-medium">{value}</span>
    </div>
  )
}

export function SettingsPage() {
  const { activeSlug, projects } = useProjectContext()
  const { data: settings, isLoading } = usePlatformSettings()
  const activeProject = projects.find((p) => p.slug === activeSlug)
  const updateProject = useUpdateProjectSettings(activeSlug)
  const testConnection = useTestRepositoryConnection(activeSlug)
  const testAzureDevOpsConnection = useTestAzureDevOpsConnection(activeSlug)
  const testDbConnectionBeforeSave = useTestDeploymentTargetConnection(activeSlug)

  const [mentorEnabled, setMentorEnabled] = useState(false)
  const [repositoryPath, setRepositoryPath] = useState("")
  const [githubRepo, setGithubRepo] = useState("")
  const [triggerMode, setTriggerMode] = useState<"manual" | "webhook">("manual")
  const [specialistConcurrency, setSpecialistConcurrency] = useState(2)

  const [targets, setTargets] = useState<DeploymentTarget[]>([])
  const [targetsError, setTargetsError] = useState<string | null>(null)
  const [testingBeforeSave, setTestingBeforeSave] = useState(false)

  useEffect(() => {
    if (!activeProject) return
    setMentorEnabled(activeProject.mentor_review_mode_enabled)
    setRepositoryPath(activeProject.repository_path ?? "")
    setGithubRepo(activeProject.github_repo ?? "")
    setTriggerMode(activeProject.git_diff_trigger_mode)
    setTargets(activeProject.deployment_profile?.targets ?? [])
    setSpecialistConcurrency(activeProject.specialist_concurrency)
  }, [activeProject])

  const addTarget = () => {
    setTargets((prev) => [...prev, { name: "", type: "iis", enabled: false }])
  }

  const updateTarget = (index: number, next: DeploymentTarget) => {
    setTargets((prev) => prev.map((t, i) => (i === index ? next : t)))
  }

  const removeTarget = (index: number) => {
    setTargets((prev) => prev.filter((_, i) => i !== index))
  }

  const handleSaveDeploymentProfile = async () => {
    const trimmed = targets.map((t) => ({ ...t, name: t.name.trim() }))
    if (trimmed.some((t) => !t.name)) {
      setTargetsError("Todo alvo precisa de um nome.")
      return
    }
    const names = trimmed.map((t) => t.name)
    if (new Set(names).size !== names.length) {
      setTargetsError("Os nomes dos alvos precisam ser únicos dentro do projeto.")
      return
    }
    setTargetsError(null)

    // ADR-0037: a freshly-typed connection string is tested for real before it's ever saved —
    // a typo, an unreachable server, or a connection string pointing at PsyCortex's own database
    // (see deployment_service._points_at_psycortex_own_database) is caught here, not the first
    // time someone tries to deploy against it.
    const newSecrets = trimmed.filter((t) => t.type === "database" && t.connection_string?.trim())
    if (newSecrets.length > 0) {
      setTestingBeforeSave(true)
      for (const t of newSecrets) {
        try {
          const result = await testDbConnectionBeforeSave.mutateAsync({ connection_string: t.connection_string!.trim() })
          if (!result.success) {
            setTargetsError(`Não foi possível salvar: teste de conexão do alvo "${t.name}" falhou — ${result.error ?? "erro desconhecido"}.`)
            setTestingBeforeSave(false)
            return
          }
        } catch (err) {
          setTargetsError(`Não foi possível salvar: teste de conexão do alvo "${t.name}" falhou — ${(err as Error).message}.`)
          setTestingBeforeSave(false)
          return
        }
      }
      setTestingBeforeSave(false)
    }

    // A database target's connection_string is only sent when the user actually typed a new
    // value; omitting it means "keep the real stored secret", never overwrite it with a blank.
    // See infrastructure/deploy/profile_redaction.py:merge_deployment_profile on the backend,
    // which matches this array back to the stored one by name (a target simply absent here is
    // how it gets deleted).
    const payloadTargets = trimmed.map((t) => {
      const { connection_string, connection_string_configured: _ignored, ...rest } = t
      return connection_string?.trim() ? { ...rest, connection_string: connection_string.trim() } : rest
    })
    updateProject.mutate({ deployment_profile: { targets: payloadTargets } })
  }

  const handleMentorToggle = (next: boolean) => {
    setMentorEnabled(next)
    updateProject.mutate({ mentor_review_mode_enabled: next })
  }

  const handleTriggerModeChange = (next: "manual" | "webhook") => {
    setTriggerMode(next)
    updateProject.mutate({ git_diff_trigger_mode: next })
  }

  const handleSaveContext = () => {
    updateProject.mutate({
      repository_path: repositoryPath.trim() === "" ? null : repositoryPath.trim(),
      github_repo: githubRepo.trim() === "" ? null : githubRepo.trim(),
    })
  }

  const handleSaveSpecialistConcurrency = () => {
    updateProject.mutate({ specialist_concurrency: specialistConcurrency })
  }

  if (isLoading || !settings) return <Spinner />

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader
          title="Modo Mentor"
          subtitle={`Configuração por projeto, afeta só "${activeProject?.name ?? activeSlug}".`}
          action={<Switch checked={mentorEnabled} onChange={handleMentorToggle} disabled={updateProject.isPending} />}
        />
        <CardBody>
          <p className="text-xs text-[var(--color-text-muted)]">
            Depois de cada demanda concluída neste projeto, gera uma explicação didática + quiz baseado na decisão real
            do Comitê. Nunca bloqueia a entrega, só sinaliza "precisa de reforço" quando a resposta erra.
          </p>
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Concorrência de especialistas"
          subtitle={`Configuração por projeto, afeta só "${activeProject?.name ?? activeSlug}".`}
          action={
            <Button size="sm" onClick={handleSaveSpecialistConcurrency} isLoading={updateProject.isPending}>
              Salvar
            </Button>
          }
        />
        <CardBody className="space-y-3">
          <div className="max-w-[160px]">
            <Label>Chamadas de IA simultâneas por rodada</Label>
            <Input
              type="number"
              min={1}
              max={8}
              value={specialistConcurrency}
              onChange={(e) => setSpecialistConcurrency(Math.max(1, Math.min(8, Number(e.target.value) || 1)))}
            />
          </div>
          <p className="text-xs text-[var(--color-text-faint)]">
            Quantos especialistas (rodada de implementadores) ou membros do comitê podem chamar a IA ao mesmo tempo,
            em vez de um por vez. Reduz o tempo total de uma revisão, mas cada chamada simultânea usa memória/CPU do
            servidor (o provedor <code>claude_bridge</code> sobe um processo novo por chamada) — padrão 2, pensado
            para um servidor com pouca memória livre. Aumente com cautela e observe o impacto antes de subir mais.
          </p>
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Contexto do repositório"
          subtitle="O que o Context Engine escaneia para dar contexto real aos especialistas neste projeto."
          action={
            <div className="flex items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => testConnection.mutate()} isLoading={testConnection.isPending}>
                Testar conexão
              </Button>
              <Button size="sm" onClick={handleSaveContext} isLoading={updateProject.isPending}>
                Salvar
              </Button>
            </div>
          }
        />
        <CardBody className="space-y-3">
          <div>
            <Label>Caminho local do repositório</Label>
            <Input
              value={repositoryPath}
              onChange={(e) => setRepositoryPath(e.target.value)}
              placeholder="C:\caminho\para\seu\repositorio (vazio = sem contexto de repositório)"
            />
          </div>
          <div>
            <Label>Repositório remoto (GitHub ou Azure DevOps)</Label>
            <Input
              value={githubRepo}
              onChange={(e) => setGithubRepo(e.target.value)}
              placeholder="owner/repo (GitHub) ou https://dev.azure.com/org/projeto/_git/repo (Azure DevOps)"
            />
          </div>
          {testConnection.isError && (
            <div className="flex items-start gap-2 rounded-md bg-[var(--color-danger)]/10 p-3 text-xs text-[var(--color-danger)]">
              <XCircle className="size-3.5 shrink-0" />
              <span>{testConnection.error?.message ?? "Falha ao testar a conexão."}</span>
            </div>
          )}
          {testConnection.data && (
            <div
              className={`flex items-start gap-2 rounded-md p-3 text-xs ${
                testConnection.data.connected
                  ? "bg-[var(--color-success)]/10 text-[var(--color-success)]"
                  : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]"
              }`}
            >
              {testConnection.data.connected ? (
                <CheckCircle2 className="size-3.5 shrink-0" />
              ) : (
                <XCircle className="size-3.5 shrink-0" />
              )}
              <span>
                {testConnection.data.connected
                  ? `Conectado: ${testConnection.data.path}`
                  : testConnection.data.error ?? "Falha ao conectar (sem detalhes)."}
              </span>
            </div>
          )}
          <p className="text-xs text-[var(--color-text-faint)]">
            "Testar conexão" usa o que já está salvo. Clique em Salvar antes de testar uma mudança. GitHub: use{" "}
            <code>owner/repo</code>, token opcional em <code>GITHUB_TOKEN</code>. Azure DevOps: cole a URL completa
            do repositório, token (PAT) opcional em <code>AZURE_DEVOPS_PAT</code>. Se o campo acima e o caminho
            local estiverem ambos preenchidos, o repositório remoto tem precedência. Deixe os dois vazios para os
            especialistas rodarem sem contexto de repositório.
          </p>
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Integração Azure DevOps (evidência e PR)"
          subtitle="Credencial separada da conexão de repositório acima — usada só para postar evidência de aprovação, comentar e concluir pull requests."
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => testAzureDevOpsConnection.mutate()}
              isLoading={testAzureDevOpsConnection.isPending}
            >
              <Plug className="size-3.5" />
              Testar conexão
            </Button>
          }
        />
        <CardBody className="space-y-3">
          <p className="text-xs text-[var(--color-text-muted)]">
            "Testar conexão" acima usa o <code>AZURE_DEVOPS_PAT</code> configurado para acessar o git do repositório
            (clone/fetch) — essa conexão aqui é diferente: é a chamada REST autenticada pelo mesmo PAT que
            efetivamente anexa o parecer ao requerimento, comenta e conclui a pull request quando uma demanda é
            aprovada. Um PAT inválido/expirado não afeta a revisão em si (o diff continua funcionando normalmente) —
            só a postagem da evidência, silenciosamente, até alguém notar que nada chegou no Azure DevOps. Use este
            botão para descobrir isso antes de uma aprovação real, não depois.
          </p>
          {testAzureDevOpsConnection.isError && (
            <div className="flex items-start gap-2 rounded-md bg-[var(--color-danger)]/10 p-3 text-xs text-[var(--color-danger)]">
              <XCircle className="size-3.5 shrink-0" />
              <span>{(testAzureDevOpsConnection.error as Error)?.message ?? "Falha ao testar a conexão."}</span>
            </div>
          )}
          {testAzureDevOpsConnection.data && (
            <div
              className={`flex items-start gap-2 rounded-md p-3 text-xs ${
                testAzureDevOpsConnection.data.connected
                  ? "bg-[var(--color-success)]/10 text-[var(--color-success)]"
                  : "bg-[var(--color-danger)]/10 text-[var(--color-danger)]"
              }`}
            >
              {testAzureDevOpsConnection.data.connected ? (
                <CheckCircle2 className="size-3.5 shrink-0" />
              ) : (
                <XCircle className="size-3.5 shrink-0" />
              )}
              <span>
                {testAzureDevOpsConnection.data.connected
                  ? "Conectado — o PAT configurado está válido."
                  : testAzureDevOpsConnection.data.error ?? "Falha ao conectar (sem detalhes)."}
              </span>
            </div>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Revisão de código (git diff)"
          subtitle="Como uma revisão de git diff chega ao sistema, neste projeto."
          action={<GitCompare className="size-4 text-[var(--color-text-faint)]" />}
        />
        <CardBody className="space-y-3">
          <div className="flex flex-col gap-2 sm:flex-row">
            <button
              type="button"
              onClick={() => handleTriggerModeChange("manual")}
              className={`flex-1 rounded-lg border px-3 py-2 text-left text-sm transition-colors ${
                triggerMode === "manual"
                  ? "border-[var(--color-accent)] bg-[var(--color-accent)]/10"
                  : "border-[var(--color-border)] hover:bg-[var(--color-border)]/30"
              }`}
            >
              <span className="font-medium">Manual</span>
              <p className="text-xs text-[var(--color-text-muted)]">
                Você (ou um script seu) dispara a revisão via API/painel, informando as branches a comparar.
              </p>
            </button>
            <button
              type="button"
              onClick={() => handleTriggerModeChange("webhook")}
              className={`flex-1 rounded-lg border px-3 py-2 text-left text-sm transition-colors ${
                triggerMode === "webhook"
                  ? "border-[var(--color-accent)] bg-[var(--color-accent)]/10"
                  : "border-[var(--color-border)] hover:bg-[var(--color-border)]/30"
              }`}
            >
              <span className="font-medium">Webhook (em breve)</span>
              <p className="text-xs text-[var(--color-text-muted)]">
                Push/PR no repositório dispara a revisão automaticamente. Ainda não implementado.
              </p>
            </button>
          </div>
          {triggerMode === "webhook" && (
            <p className="text-xs text-[var(--color-warning)]">
              A preferência fica salva, mas nenhum webhook é recebido nesta versão. Use a revisão manual (menu
              "Revisão de git diff") enquanto isso não é implementado.
            </p>
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Perfil de implantação"
          subtitle="Alvos reais que o botão “Implantar” pode tocar neste projeto — uma aplicação IIS, um serviço Windows ou um banco por alvo. Um ambiente com muitas aplicações/serviços (ex.: 18 apps IIS e 28 serviços) cadastra um alvo para cada um; uma implantação sempre escolhe explicitamente quais tocar."
          action={
            <div className="flex items-center gap-2">
              <Rocket className="size-4 text-[var(--color-text-faint)]" />
              <Button size="sm" onClick={handleSaveDeploymentProfile} isLoading={updateProject.isPending || testingBeforeSave}>
                Salvar
              </Button>
            </div>
          }
        />
        <CardBody className="space-y-3">
          {targets.length === 0 && (
            <p className="text-xs text-[var(--color-text-faint)]">Nenhum alvo cadastrado ainda — adicione um abaixo.</p>
          )}
          {targets.map((target, i) => (
            <DeploymentTargetEditor
              key={i}
              slug={activeSlug}
              target={target}
              onChange={(next) => updateTarget(i, next)}
              onRemove={() => removeTarget(i)}
            />
          ))}
          <Button size="sm" variant="secondary" onClick={addTarget}>
            <Plus className="size-3.5" />
            Adicionar alvo
          </Button>
          {targetsError && <p className="text-xs text-[var(--color-danger)]">{targetsError}</p>}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Provedor de IA"
          subtitle="Configuração global da plataforma. Para trocar, edite o .env e reinicie o backend."
          action={<Bot className="size-4 text-[var(--color-text-faint)]" />}
        />
        <CardBody className="divide-y divide-[var(--color-border)]">
          <Row label="Provedor ativo" value={<Badge tone="accent">{settings.ai.provider}</Badge>} />
          <Row label="Modelo Anthropic" value={settings.ai.anthropic_model} />
          <Row label="Modelo OpenAI" value={settings.ai.openai_model} />
          <Row label="Chave Anthropic" value={<ConfiguredBadge configured={settings.ai.anthropic_api_key_configured} />} />
          <Row label="Chave OpenAI" value={<ConfiguredBadge configured={settings.ai.openai_api_key_configured} />} />
        </CardBody>
        {Object.keys(settings.ai.model_tiers).length > 0 && (
          <CardBody className="border-t border-[var(--color-border)] pt-3">
            <p className="mb-2 text-xs font-medium text-[var(--color-text-muted)]">Tiers de modelo por provedor</p>
            <div className="space-y-1.5">
              {Object.entries(settings.ai.model_tiers).map(([provider, tiers]) => (
                <div key={provider} className="text-xs">
                  <span className="font-medium">{provider}</span>:{" "}
                  {Object.entries(tiers)
                    .map(([tier, model]) => `${tier} → ${model}`)
                    .join(" · ")}
                </div>
              ))}
            </div>
          </CardBody>
        )}
      </Card>

      <div className="grid gap-5 md:grid-cols-2">
        <Card>
          <CardHeader title="Comitê & Auditoria" action={<Sliders className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody className="divide-y divide-[var(--color-border)]">
            <Row label="Rodadas máximas do Comitê" value={settings.committee.round_cap} />
            <Row
              label="Triagem seletiva"
              value={<Badge tone={settings.committee.selective_triage_enabled ? "success" : "neutral"}>{settings.committee.selective_triage_enabled ? "Ativada" : "Desativada"}</Badge>}
            />
            <Row label="Timeout de polling do Batch" value={`${settings.audit.batch_poll_timeout_seconds}s`} />
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Modo Mentor (timeout global)" action={<GraduationCap className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody className="divide-y divide-[var(--color-border)]">
            <Row label="Timeout de geração do quiz" value={`${settings.mentor.review_timeout_seconds}s`} />
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Banco de dados" action={<Database className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody>
            <p className="font-mono text-xs break-all text-[var(--color-text-muted)]">{settings.database.url_redacted}</p>
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Grafo de conhecimento (Neo4j)" action={<Network className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody className="divide-y divide-[var(--color-border)]">
            <Row label="URI" value={<span className="font-mono text-xs">{settings.graph_memory.neo4j_uri}</span>} />
            <Row label="Usuário" value={settings.graph_memory.neo4j_user} />
            <Row label="Senha" value={<ConfiguredBadge configured={settings.graph_memory.neo4j_password_configured} />} />
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Integrações" action={<KeyRound className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody className="divide-y divide-[var(--color-border)]">
            <Row label="Token GitHub" value={<ConfiguredBadge configured={settings.integrations.github_token_configured} />} />
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Autenticação" action={<ShieldCheck className="size-4 text-[var(--color-text-faint)]" />} />
          <CardBody className="divide-y divide-[var(--color-border)]">
            <Row label="Status" value={<Badge tone={settings.auth.enabled ? "success" : "neutral"}>{settings.auth.enabled ? "Ativa" : "Desativada"}</Badge>} />
            <Row label="Usuário" value={settings.auth.username} />
          </CardBody>
        </Card>
      </div>
    </div>
  )
}
