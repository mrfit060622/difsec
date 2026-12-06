import { useState, type FormEvent } from "react"
import { useNavigate } from "react-router-dom"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useAnalystProfile } from "../lib/analyst/AnalystProfileContext"
import { useSubmitDemand } from "../lib/api/queries"
import { Dialog } from "../components/ui/Dialog"
import { Input, Label, Textarea } from "../components/ui/Field"
import { Button } from "../components/ui/Button"
import { Switch } from "../components/ui/Switch"

export function NewDemandPage() {
  const { activeSlug, projects } = useProjectContext()
  const { profile } = useAnalystProfile()
  const activeProject = projects.find((p) => p.slug === activeSlug)
  const repositoryConfigured = !!(activeProject?.repository_path || activeProject?.github_repo)

  const navigate = useNavigate()
  const submitDemand = useSubmitDemand(activeSlug)
  const [title, setTitle] = useState("")
  const [description, setDescription] = useState("")
  const [consultRepository, setConsultRepository] = useState(repositoryConfigured)
  const [beforeCode, setBeforeCode] = useState("")
  const [afterCode, setAfterCode] = useState("")
  const [filePath, setFilePath] = useState("")

  const pastingDiff = !consultRepository && !!beforeCode && !!afterCode

  const close = () => navigate(`/p/${activeSlug}/demands`)

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    const result = await submitDemand.mutateAsync({
      title,
      description,
      submitted_by: profile.name || undefined,
      submitted_by_level: profile.name ? profile.level : undefined,
      consult_repository: consultRepository,
      before_code: pastingDiff ? beforeCode : undefined,
      after_code: pastingDiff ? afterCode : undefined,
      file_path: pastingDiff ? filePath.trim() : undefined,
    })
    navigate(`/p/${activeSlug}/demands/${result.demand_id}`)
  }

  return (
    <Dialog open onClose={close} title="Nova demanda">
      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <Label>Título</Label>
          <Input value={title} onChange={(e) => setTitle(e.target.value)} required autoFocus />
        </div>
        <div>
          <Label>Descrição</Label>
          <Textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            required
            placeholder="Descreva a tarefa técnica em texto livre. O roteamento decide os especialistas a partir daqui."
          />
        </div>

        <div className="flex items-center justify-between rounded-lg border border-[var(--color-border)] px-3 py-2.5">
          <div>
            <p className="text-sm font-medium">Consultar código-fonte do repositório</p>
            <p className="text-xs text-[var(--color-text-faint)]">
              {repositoryConfigured
                ? "Os especialistas leem o repositório configurado para este projeto ao analisar a demanda."
                : "Este projeto não tem repositório configurado, não há código para consultar."}
            </p>
          </div>
          <Switch checked={consultRepository} onChange={setConsultRepository} disabled={!repositoryConfigured} />
        </div>

        {!consultRepository && (
          <div className="space-y-3 rounded-lg border border-[var(--color-warning)]/40 bg-[var(--color-warning)]/10 p-3">
            <p className="text-xs text-[var(--color-warning)]">
              {repositoryConfigured
                ? "Consulta ao código desativada para esta demanda. A análise não vai ler o repositório."
                : "Nenhum código será consultado pois o git não foi informado."}
            </p>
            <p className="text-xs text-[var(--color-text-faint)]">
              Opcional: cole o código antes/depois abaixo para a análise se basear só nesse diff. Sempre o arquivo
              inteiro, nunca um trecho — é o que permite gerar o artefato de implantação depois de aprovado.
            </p>
            <div>
              <Label>Código antes</Label>
              <Textarea value={beforeCode} onChange={(e) => setBeforeCode(e.target.value)} placeholder="Cole o código original completo aqui (opcional)" />
            </div>
            <div>
              <Label>Código depois</Label>
              <Textarea value={afterCode} onChange={(e) => setAfterCode(e.target.value)} placeholder="Cole o código alterado completo aqui (opcional)" />
            </div>
            {pastingDiff && (
              <div>
                <Label>Caminho do arquivo (opcional)</Label>
                <Input
                  value={filePath}
                  onChange={(e) => setFilePath(e.target.value)}
                  placeholder="Ex.: dbo/MinhaProcedure.sql"
                />
                <p className="mt-1 text-xs text-[var(--color-text-faint)]">
                  É o nome/caminho que o arquivo vai ter quando gerado para implantação, depois que a demanda for
                  aprovada. Se deixar em branco, um nome é gerado automaticamente a partir do título da demanda.
                </p>
              </div>
            )}
          </div>
        )}

        {submitDemand.isError && <p className="text-xs text-[var(--color-danger)]">{(submitDemand.error as Error).message}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={close}>
            Cancelar
          </Button>
          <Button type="submit" isLoading={submitDemand.isPending}>
            Submeter
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
