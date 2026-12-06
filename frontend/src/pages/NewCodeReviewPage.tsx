import { useState, type FormEvent } from "react"
import { useNavigate } from "react-router-dom"
import { GitCompare } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { type ReviewCandidate, useSearchGitBranches, useSubmitGitDiffReview } from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { Input, Label } from "../components/ui/Field"
import { Button } from "../components/ui/Button"

// Convenção de nomes do repositório: "...-on-<alvo>" no final do nome já diz contra o que a
// branch deve ser comparada. Comparar direto com "main" quando a branch foi cortada de
// "develop"/uma hotfix produz um diff gigante (histórico inteiro divergente), não a alteração
// real — por isso nunca chutamos "main" como padrão.
//
// Dois alvos têm convenções diferentes, confirmado direto no repositório real (C:\GIT):
// - "-on-develop" -> a base é literalmente a branch "develop" (existe uma única, sem prefixo).
// - "-on-hotfix" -> "hotfix" é só um marcador genérico, NUNCA o nome de uma branch real; a base
//   real é "Hotfix/<versão>", onde <versão> é outro segmento do próprio nome da branch revisada
//   (ex.: "Feature/dev9/APP_V009.5.1.8.19/R37978-on-hotfix" -> base "Hotfix/APP_V009.5.1.8.19").
//   Usar "hotfix" como base, sem mais nada, não existe no repositório e a revisão falha dizendo
//   que não encontrou a referência.
// - Se o próprio sufixo já for uma versão (ex.: "-on-APP_V009.5.2.12"), a base é "Hotfix/" + essa
//   versão (o prefixo "Hotfix/" sozinho nunca aparece sem versão).
//
// O sufixo "-on-<alvo>" nem sempre está no finalzinho do nome inteiro — já apareceu no meio de um
// segmento, seguido de mais segmentos depois (ex.: "Hotfix/dev8/LogCadastralOrdenacaoData-on-
// APP_V009.5.2.12/38055", onde "38055" vem DEPOIS do sufixo). Por isso a busca é por segmento
// (dividido por "/"), nunca pelo nome inteiro de uma vez — senão o "alvo" capturado inclui lixo de
// segmentos seguintes que nada tem a ver com a base.
const SEGMENT_SUFFIX_PATTERN = /-on-(.+)$/i
const VERSION_SEGMENT_PATTERN = /^[a-zA-Z0-9_]*V\d+(\.[a-zA-Z0-9]+)+$/i

export function resolveBaseRefFromBranchName(branch: string): string | null {
  const segments = branch.split("/")
  let target: string | null = null
  for (const segment of segments) {
    const match = segment.match(SEGMENT_SUFFIX_PATTERN)
    if (match) {
      target = match[1]
      break
    }
  }
  if (!target) return null

  if (target.toLowerCase() === "develop") return "develop"

  if (target.toLowerCase() === "hotfix") {
    for (let i = segments.length - 1; i >= 0; i--) {
      if (VERSION_SEGMENT_PATTERN.test(segments[i])) {
        return `Hotfix/${segments[i]}`
      }
    }
    return null // nenhum segmento de versão encontrado — não chuta, deixa em branco
  }

  if (VERSION_SEGMENT_PATTERN.test(target)) return `Hotfix/${target}`

  return target
}

const PULL_REQUEST_STATUS: Record<string, string> = { active: "aberta", completed: "concluída", abandoned: "abandonada" }

export function NewCodeReviewPage() {
  const { activeSlug, projects } = useProjectContext()
  const activeProject = projects.find((p) => p.slug === activeSlug)
  const navigate = useNavigate()
  const submitReview = useSubmitGitDiffReview(activeSlug)

  const [baseRef, setBaseRef] = useState("")
  const [headRef, setHeadRef] = useState("")
  const [workItemIdsText, setWorkItemIdsText] = useState("")
  const [branchQuery, setBranchQuery] = useState("")

  const repositoryConfigured = !!activeProject?.repository_path
  const branchSearch = useSearchGitBranches(activeSlug, branchQuery)

  const applyHeadRef = (branch: string) => {
    setHeadRef(branch)
    if (baseRef.trim()) return
    const resolved = resolveBaseRefFromBranchName(branch)
    if (resolved) setBaseRef(resolved)
  }

  // A pull request knows its own target branch: that is the base, no guessing from the name.
  const pickCandidate = (candidate: ReviewCandidate) => {
    setHeadRef(candidate.head_ref)
    if (candidate.base_ref) {
      setBaseRef(candidate.base_ref)
    } else if (!baseRef.trim()) {
      const resolved = resolveBaseRefFromBranchName(candidate.branch)
      if (resolved) setBaseRef(resolved)
    }
    if (!workItemIdsText.trim() && candidate.work_item_id) setWorkItemIdsText(String(candidate.work_item_id))
    setBranchQuery("")
  }

  const parseWorkItemIds = (text: string): number[] =>
    text
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean)
      .map((part) => Number(part))
      .filter((n) => Number.isInteger(n) && n > 0)

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault()
    const workItemIds = parseWorkItemIds(workItemIdsText)
    const result = await submitReview.mutateAsync({
      base_ref: baseRef,
      head_ref: headRef,
      work_item_ids: workItemIds.length > 0 ? workItemIds : undefined,
    })
    navigate(`/p/${activeSlug}/demands/${result.demand_id}`)
  }

  return (
    <Card>
      <CardHeader
        title="Nova revisão de código"
        subtitle="Compara duas branches do repositório configurado e roda o diff pelo Comitê Técnico. O parecer consolidado aparece na demanda gerada."
        action={<GitCompare className="size-4 text-[var(--color-text-faint)]" />}
      />
      <CardBody>
        {!repositoryConfigured ? (
          <p className="text-sm text-[var(--color-text-muted)]">
            Este projeto ainda não tem um caminho de repositório configurado. Defina-o em{" "}
            <span className="font-medium">Configurações</span> antes de rodar uma revisão de git diff.
          </p>
        ) : (
          <form onSubmit={handleSubmit} className="max-w-md space-y-4">
            <div>
              <Label>Branch base (de onde a branch revisada foi cortada)</Label>
              <Input
                value={baseRef}
                onChange={(e) => setBaseRef(e.target.value)}
                placeholder="ex.: develop"
                required
              />
              <p className="mt-1 text-xs text-[var(--color-text-faint)]">
                Preenchido automaticamente quando a branch revisada termina em "-on-&lt;alvo&gt;": "-on-develop"
                vira a base "develop"; "-on-hotfix" (ou "-on-&lt;versão&gt;") vira "Hotfix/&lt;versão&gt;",
                lendo a versão de outro trecho do próprio nome da branch — "hotfix" sozinho nunca é uma branch
                real. Use sempre a branch de origem real, nunca "main" por padrão — comparar contra a branch
                errada faz o diff incluir todo o histórico divergente, não só a alteração.
              </p>
            </div>
            <div>
              <Label>Buscar pelo número do requerimento ou da pull request</Label>
              <Input
                value={branchQuery}
                onChange={(e) => setBranchQuery(e.target.value)}
                placeholder="Ex.: 38465 ou PR 10604"
              />
              {branchQuery.trim().length >= 2 && (
                <div className="mt-1 max-h-40 overflow-y-auto rounded-md border border-[var(--color-border)]">
                  {branchSearch.isLoading ? (
                    <p className="px-2 py-1.5 text-xs text-[var(--color-text-faint)]">Buscando...</p>
                  ) : branchSearch.data && branchSearch.data.length > 0 ? (
                    <ul>
                      {branchSearch.data.map((candidate) => (
                        <li key={`${candidate.pull_request_id || ""}:${candidate.branch}`}>
                          <button
                            type="button"
                            onClick={() => pickCandidate(candidate)}
                            className="w-full px-2 py-1.5 text-left text-xs hover:bg-[var(--color-border)]/30"
                            title={
                              candidate.pull_request_id
                                ? `PR #${candidate.pull_request_id}: ${candidate.pull_request_title}`
                                : candidate.branch
                            }
                          >
                            <span className="block truncate">{candidate.branch}</span>
                            {candidate.pull_request_id ? (
                              <span className="block truncate text-[var(--color-text-faint)]">
                                <span className="font-semibold text-[var(--color-text)]">PR #{candidate.pull_request_id}</span>
                                {` · ${PULL_REQUEST_STATUS[candidate.pull_request_status ?? ""] || candidate.pull_request_status}`}
                                {` · → ${candidate.target_branch}`}
                                {candidate.created_by ? ` · ${candidate.created_by}` : ""}
                                {candidate.created_at ? ` · ${new Date(candidate.created_at).toLocaleDateString("pt-BR")}` : ""}
                                {` · ${candidate.pull_request_title}`}
                              </span>
                            ) : (
                              <span className="block truncate text-[var(--color-text-faint)]">sem pull request</span>
                            )}
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="px-2 py-1.5 text-xs text-[var(--color-text-faint)]">Nenhuma branch ou pull request encontrada.</p>
                  )}
                </div>
              )}
            </div>
            <div>
              <Label>Branch a revisar</Label>
              <Input
                value={headRef}
                onChange={(e) => applyHeadRef(e.target.value)}
                placeholder="feature/minha-branch"
                required
              />
            </div>
            <p className="text-xs text-[var(--color-text-faint)]">
              Roda o equivalente a <code>git diff {baseRef || "base"}...{headRef || "head"}</code> no repositório
              configurado, o mesmo diff que uma pull request mostraria. Arquivos com nome sensível (.env, chaves,
              certificados) nunca entram no diff analisado.
            </p>
            <div>
              <Label>Work item(s) do Azure DevOps vinculado(s) (opcional)</Label>
              <Input
                value={workItemIdsText}
                onChange={(e) => setWorkItemIdsText(e.target.value)}
                placeholder="Ex.: 456, 789"
              />
              <p className="mt-1 text-xs text-[var(--color-text-faint)]">
                Use quando esta revisão não veio do webhook de PR do Azure DevOps mas você ainda quer o mesmo
                comportamento: a demanda sempre vai exigir aprovação humana (mesmo com parecer limpo) e, ao
                aprovar, o parecer completo (especialistas + sua justificativa) é registrado automaticamente como
                evidência nesse(s) work item(s). Sem PR vinculada, nada é postado ou concluído na PR. Se deixar em
                branco, o sistema tenta extrair o número do requerimento do próprio nome da branch revisada (ex.:
                "R35896") — preencha aqui só se o nome da branch não tiver esse número ou se for outro diferente.
              </p>
            </div>
            {submitReview.isError && (
              <p className="text-xs text-[var(--color-danger)]">{(submitReview.error as Error).message}</p>
            )}
            <Button type="submit" isLoading={submitReview.isPending}>
              Rodar revisão
            </Button>
          </form>
        )}
      </CardBody>
    </Card>
  )
}
