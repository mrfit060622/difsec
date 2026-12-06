import { useMemo, useRef } from "react"
import ForceGraph2D, { type ForceGraphMethods } from "react-force-graph-2d"
import type { GraphFact } from "../../lib/api/types"

interface GraphNode {
  id: string
}
interface GraphLink {
  source: string
  target: string
  label: string
}

export function KnowledgeGraphView({ facts }: { facts: GraphFact[] }) {
  // react-force-graph-2d's TS generics don't reduce cleanly for a plain {id}/{source,target}
  // shape once ref typing is involved; untyped ref (matches the library's own JS-first usage)
  // avoids fighting variance errors that have no runtime effect.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const graphRef = useRef<ForceGraphMethods<any, any> | undefined>(undefined)

  const { nodes, links } = useMemo(() => {
    const nodeIds = new Set<string>()
    for (const fact of facts) {
      nodeIds.add(fact.source_name)
      nodeIds.add(fact.target_name)
    }
    const nodes: GraphNode[] = Array.from(nodeIds, (id) => ({ id }))
    const links: GraphLink[] = facts.map((fact) => ({
      source: fact.source_name,
      target: fact.target_name,
      label: fact.relation,
    }))
    return { nodes, links }
  }, [facts])

  return (
    <div className="h-[520px] w-full overflow-hidden rounded-lg border border-[var(--color-border)]">
      <ForceGraph2D
        ref={graphRef}
        graphData={{ nodes, links }}
        nodeLabel="id"
        linkLabel="label"
        // Canvas fill styles can't read CSS custom properties; hardcoded to match --color-accent.
        nodeColor={() => "#6366f1"}
        linkColor={() => "#8a90a077"}
        linkDirectionalArrowLength={4}
        linkDirectionalArrowRelPos={1}
        nodeRelSize={5}
        backgroundColor="rgba(0,0,0,0)"
        cooldownTicks={80}
        onEngineStop={() => graphRef.current?.zoomToFit(400, 40)}
      />
    </div>
  )
}
