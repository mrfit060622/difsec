import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Plano de Saneamento M11 (2026-10-10): separate from vite.config.ts on purpose — that one owns
// the dev-server proxy to the real backend, which has nothing to do with running tests, and
// Vitest's own `test` block doesn't belong mixed into a config file whose primary job is "how
// does `vite dev`/`vite build` behave".
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
  },
})
