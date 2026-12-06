import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react"
import { ApiError, api } from "../api/client"
import { clearCredentials, getAuthHeader, setCredentials } from "./authStorage"

type AuthStatus = "checking" | "authenticated" | "unauthenticated"

interface AuthContextValue {
  status: AuthStatus
  error: string | null
  login: (username: string, password: string) => Promise<void>
  logout: () => void
}

const AuthContext = createContext<AuthContextValue | null>(null)

/** Cheap, side-effect-free probe: any known GET route works, /api/projects always exists. */
async function probeAuth(): Promise<boolean> {
  try {
    await api.get("/projects")
    return true
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return false
    // A non-auth failure (backend down, network error) shouldn't be misreported as "needs login";
    // treat it as authenticated and let the page-level query surface the real error instead.
    return true
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("checking")
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    probeAuth().then((ok) => setStatus(ok ? "authenticated" : "unauthenticated"))
  }, [])

  const login = useCallback(async (username: string, password: string) => {
    setError(null)
    setCredentials(username, password)
    const ok = await probeAuth()
    if (ok) {
      setStatus("authenticated")
    } else {
      clearCredentials()
      setError("Usuário ou senha inválidos.")
    }
  }, [])

  const logout = useCallback(() => {
    clearCredentials()
    setStatus("unauthenticated")
  }, [])

  return <AuthContext.Provider value={{ status, error, login, logout }}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error("useAuth must be used within AuthProvider")
  return ctx
}

export function hasStoredCredentials(): boolean {
  return getAuthHeader() !== null
}
