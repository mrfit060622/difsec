const EXTENSION_TO_LANGUAGE: Record<string, string> = {
  sql: "sql",
  cs: "csharp",
  vb: "vbnet",
  ts: "typescript",
  tsx: "typescript",
  js: "javascript",
  jsx: "javascript",
  py: "python",
  java: "java",
  kt: "kotlin",
  go: "go",
  rs: "rust",
  rb: "ruby",
  php: "php",
  c: "c",
  h: "c",
  cpp: "cpp",
  hpp: "cpp",
  xml: "xml",
  config: "xml",
  csproj: "xml",
  vbproj: "xml",
  resx: "xml",
  cshtml: "xml",
  wsdl: "xml",
  xsd: "xml",
  svg: "xml",
  html: "xml",
  htm: "xml",
  json: "json",
  yaml: "yaml",
  yml: "yaml",
  css: "css",
  scss: "scss",
  less: "less",
  sh: "bash",
  bash: "bash",
  ps1: "powershell",
  psm1: "powershell",
  md: "markdown",
  ini: "ini",
  graphql: "graphql",
}

/** Best-effort language guess for the syntax highlighter, from a diff hunk's file path: never
 * throws, just returns undefined (renders as plain text) for anything unrecognized. */
export function languageFromPath(path: string | undefined): string | undefined {
  if (!path) return undefined
  const match = /\.([a-zA-Z0-9]+)$/.exec(path)
  if (!match) return undefined
  return EXTENSION_TO_LANGUAGE[match[1].toLowerCase()]
}
