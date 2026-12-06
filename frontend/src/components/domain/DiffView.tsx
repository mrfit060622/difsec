import { useMemo } from "react"
import { Diff, Decoration, Hunk, parseDiff, tokenize, type FileData } from "react-diff-view"
import { createLowlight, common } from "lowlight"
import powershell from "highlight.js/lib/languages/powershell"
import { languageFromPath } from "../../lib/diff/languageFromPath"
import "react-diff-view/style/index.css"
import "../../lib/diff/diffView.css"

const lowlight = createLowlight(common)
lowlight.register({ powershell })

// react-diff-view's own tokenizer expects a `{highlight(text, language)}` object returning a
// bare array of hast child nodes: the shape refractor's `.highlight()` returned up through v3.
// Pinning that old a refractor pulls in a prismjs version with real published CVEs (XSS/ReDoS,
// e.g. GHSA-wvhm-4hhf-97x9). This adapts lowlight (highlight.js's grammars, no such history) to
// the same shape instead. Unrecognized/unregistered languages degrade to plain, unhighlighted
// text, never an error.
const highlighter = {
  highlight(text: string, language: string) {
    if (!language || !lowlight.registered(language)) {
      return [{ type: "text" as const, value: text }]
    }
    return lowlight.highlight(language, text).children
  },
}

function DiffFile({ file }: { file: FileData }) {
  const language = languageFromPath(file.newPath) ?? languageFromPath(file.oldPath)
  const tokens = useMemo(() => {
    try {
      return language
        ? tokenize(file.hunks, { refractor: highlighter, highlight: true, language })
        : undefined
    } catch {
      // Never let a highlighting edge case (a grammar quirk on real-world messy code) break the
      // diff view itself; falls back to unhighlighted rendering for just this file.
      return undefined
    }
  }, [file.hunks, language])

  const displayPath = file.newPath && file.newPath !== "/dev/null" ? file.newPath : file.oldPath
  const fileTypeLabel = { add: "novo", delete: "removido", modify: "modificado", rename: "renomeado", copy: "copiado" }[file.type]

  return (
    <div className="overflow-hidden rounded-lg border border-[var(--color-border)] shadow-sm">
      <div className="flex items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2">
        <span className="font-mono text-xs font-medium text-[var(--color-text)]">{displayPath || "(diff)"}</span>
        <span className="rounded-full bg-[var(--color-surface-raised)] px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide text-[var(--color-text-faint)]">
          {fileTypeLabel}
        </span>
      </div>
      <Diff viewType="unified" diffType={file.type} hunks={file.hunks} tokens={tokens} className="diff-view">
        {(hunks) =>
          hunks.flatMap((hunk, index) => {
            const nodes = []
            // Only between hunks, never before the first one: that gap is exactly what a
            // reader needs marked (lines omitted between two changed regions); a marker before
            // the file's very first hunk would just be noise repeating what the header above
            // already says. Shows the plain starting line number, not the raw
            // "@@ -a,b +c,d @@ <nearest enclosing function>" git syntax, which reads as
            // unrelated clutter to anyone not fluent in unified-diff notation.
            if (index > 0) {
              nodes.push(
                <Decoration key={`d-${hunk.content}`}>
                  <div className="diff-hunk-divider">⋯ linha {hunk.newStart} ⋯</div>
                </Decoration>,
              )
            }
            nodes.push(<Hunk key={`h-${hunk.content}`} hunk={hunk} />)
            return nodes
          })
        }
      </Diff>
    </div>
  )
}

export function DiffView({ diffText }: { diffText: string }) {
  const files = useMemo(() => {
    try {
      return parseDiff(diffText)
    } catch {
      return []
    }
  }, [diffText])

  if (files.length === 0) {
    // Malformed/unparseable diff text (should be rare, this is our own backend's output),
    // degrade to plain preformatted text rather than showing nothing.
    return <pre className="whitespace-pre-wrap break-words font-mono text-xs text-[var(--color-text-muted)]">{diffText}</pre>
  }

  return (
    <div className="space-y-5">
      {files.map((file) => (
        <DiffFile key={`${file.oldPath}-${file.newPath}`} file={file} />
      ))}
    </div>
  )
}
