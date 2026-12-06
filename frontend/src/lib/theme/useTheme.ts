import { useEffect, useState } from "react"

type Theme = "light" | "dark" | "system"
const STORAGE_KEY = "psycortex.theme"

function apply(theme: Theme) {
  const root = document.documentElement
  if (theme === "system") root.removeAttribute("data-theme")
  else root.setAttribute("data-theme", theme)
}

export function useTheme() {
  const [theme, setThemeState] = useState<Theme>(() => {
    try {
      return (localStorage.getItem(STORAGE_KEY) as Theme | null) ?? "system"
    } catch {
      return "system"
    }
  })

  useEffect(() => apply(theme), [theme])

  const setTheme = (next: Theme) => {
    setThemeState(next)
    try {
      localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // Per-tab state still applies even if persistence fails.
    }
  }

  return { theme, setTheme }
}
