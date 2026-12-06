import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import "./index.css"
import { App } from "./App"
import { AuthProvider } from "./lib/auth/AuthContext"

// A lazy-loaded route chunk (see routes.tsx's code-split pages) is fetched by the exact
// filename Vite baked into the already-running bundle at build time. If the app gets rebuilt
// and redeployed while a tab is still open (routine during active development), that filename
// no longer exists on the server, and the dynamic import() throws. Vite fires this event
// specifically for that case; reloading gets the tab back onto the current build. Guarded by
// sessionStorage so a genuinely broken deploy fails loudly on the second attempt instead of
// reload-looping forever.
const RELOAD_GUARD_KEY = "psycortex:reloaded-after-preload-error"
window.addEventListener("vite:preloadError", () => {
  if (sessionStorage.getItem(RELOAD_GUARD_KEY)) return
  sessionStorage.setItem(RELOAD_GUARD_KEY, "1")
  window.location.reload()
})
// The guard above only needs to survive long enough to prevent a reload loop within one failed
// attempt; clear it once this bundle has been running stably for a bit, so a later, unrelated
// deploy during the same long-lived tab can still trigger a fresh auto-recovery.
window.setTimeout(() => sessionStorage.removeItem(RELOAD_GUARD_KEY), 10_000)

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, staleTime: 5000 } },
})

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </QueryClientProvider>
  </StrictMode>,
)
