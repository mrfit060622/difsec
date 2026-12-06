import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// Plano de Saneamento M11 (2026-10-10): without this, a component rendered in one test stays
// mounted into jsdom's shared document for every test after it in the same file — the classic
// "why is the previous test's text still on the page" flake.
afterEach(() => {
  cleanup()
})
