import { GitBranch } from "lucide-react"
import { useProjectContext } from "../lib/project/ProjectContext"
import { useKnowledgeGraph } from "../lib/api/queries"
import { Card, CardBody, CardHeader } from "../components/ui/Card"
import { Spinner } from "../components/ui/Spinner"
import { EmptyState } from "../components/ui/EmptyState"
import { KnowledgeGraphView } from "../components/domain/KnowledgeGraphView"

export function KnowledgeGraphPage() {
  const { activeSlug } = useProjectContext()
  const { data: facts, isLoading } = useKnowledgeGraph(activeSlug)

  return (
    <Card>
      <CardHeader
        title="Grafo de conhecimento"
        subtitle="Memória unificada Graphiti/Neo4j: estrutura do projeto e histórico de aprendizado num único grafo."
      />
      <CardBody>
        {isLoading ? (
          <Spinner />
        ) : !facts || facts.length === 0 ? (
          <EmptyState icon={GitBranch} title="Nenhum fato registrado ainda" description="Arraste, dê zoom e passe o mouse sobre os nós para explorar assim que houver dados." />
        ) : (
          <KnowledgeGraphView facts={facts} />
        )}
      </CardBody>
    </Card>
  )
}
