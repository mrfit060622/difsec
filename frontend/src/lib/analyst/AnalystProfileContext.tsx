import { createContext, useContext, useState, type ReactNode } from "react"

export type AnalystLevel = "iniciante" | "intermediario" | "avancado"

export interface AnalystProfile {
  name: string
  level: AnalystLevel
}

const STORAGE_KEY = "psycortex.analystProfile"
const DEFAULT_PROFILE: AnalystProfile = { name: "", level: "intermediario" }

interface AnalystProfileContextValue {
  profile: AnalystProfile
  setProfile: (profile: AnalystProfile) => void
}

const AnalystProfileContext = createContext<AnalystProfileContextValue | null>(null)

function readStoredProfile(): AnalystProfile {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return DEFAULT_PROFILE
    const parsed = JSON.parse(raw)
    if (typeof parsed?.name === "string" && typeof parsed?.level === "string") return parsed as AnalystProfile
    return DEFAULT_PROFILE
  } catch {
    return DEFAULT_PROFILE
  }
}

/** Lightweight, no-login "who's operating this" profile: a self-declared name + proficiency
 * level, persisted only in this browser (never sent as credentials, never gates anything). See
 * docs/decisions/0015-shared-credential-http-basic-auth.md: this app deliberately has no real
 * user accounts, so this is attribution only, in the same spirit as the free-text
 * Demand.submitted_by field that already existed, used to tailor Modo Mentor's difficulty and
 * to populate the Skills screen, never to gate access to anything. */
export function AnalystProfileProvider({ children }: { children: ReactNode }) {
  const [profile, setProfileState] = useState<AnalystProfile>(readStoredProfile)

  const setProfile = (next: AnalystProfile) => {
    setProfileState(next)
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
    } catch {
      // Per-tab state via useState still works even if persistence fails.
    }
  }

  return <AnalystProfileContext.Provider value={{ profile, setProfile }}>{children}</AnalystProfileContext.Provider>
}

export function useAnalystProfile(): AnalystProfileContextValue {
  const ctx = useContext(AnalystProfileContext)
  if (!ctx) throw new Error("useAnalystProfile must be used within AnalystProfileProvider")
  return ctx
}
