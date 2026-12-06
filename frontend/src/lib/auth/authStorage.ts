// psycortex/interface/auth.py:BasicAuthMiddleware gates the whole backend (API + dashboard) with
// one shared username/password, a no-op unless AUTH_PASSWORD is set (see docs/decisions/
// 0015-shared-credential-http-basic-auth.md). A SPA can't rely on the browser's native Basic Auth
// prompt (it has no per-request control and persists awkwardly across origins/tabs), so instead
// we hold the "Basic <base64>" header value in sessionStorage (cleared when the tab closes)
// and attach it ourselves on every request. Wrapped in try/catch throughout: sessionStorage can
// throw in a locked-down preview/private context, and auth must degrade to "not authenticated"
// rather than crash the app in that case.

const STORAGE_KEY = "psycortex.authHeader"

export function getAuthHeader(): string | null {
  try {
    return sessionStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

export function setCredentials(username: string, password: string): void {
  const header = `Basic ${btoa(`${username}:${password}`)}`
  try {
    sessionStorage.setItem(STORAGE_KEY, header)
  } catch {
    // Best-effort: the in-memory AuthContext state still carries the session for this tab.
  }
}

export function clearCredentials(): void {
  try {
    sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // Nothing to clean up if storage isn't available in the first place.
  }
}
