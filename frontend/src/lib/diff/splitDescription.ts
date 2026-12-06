export interface SplitDescription {
  prose: string
  diffText: string | null
}

const FENCE_PATTERN = /```diff\n([\s\S]*?)\n```/

/** Demand descriptions built by code_review_service.py embed the actual diff in a
 * ```diff fenced block (see _build_demand_text/_build_pasted_diff_demand_text); this pulls it
 * out so it can be rendered with real diff/syntax highlighting instead of as part of a plain
 * text blob. Demands with no diff block (the common free-text case) degrade to { prose:
 * description, diffText: null }, unchanged from before this split existed. */
export function splitDescription(description: string): SplitDescription {
  const match = FENCE_PATTERN.exec(description)
  if (!match) return { prose: description, diffText: null }
  return { prose: description.slice(0, match.index).trim(), diffText: match[1] }
}
