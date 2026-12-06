import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Dev-only proxy: lets the Vite dev server (5173) talk to the FastAPI backend (8000) as if same
// origin, so the app never needs CORS and never hardcodes a backend host. In production the built
// assets are served by FastAPI itself (see psycortex/main.py's StaticFiles mount), so /api is
// already same-origin there too — this proxy block simply becomes inert.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      // Document download links point straight at the backend's non-JSON file route
      // (GET /projects/{slug}/documents/{id}/download) — proxied too so the app can link to it
      // with a plain relative href instead of hardcoding a backend origin.
      '/projects': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
})
