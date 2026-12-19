import react from '@vitejs/plugin-react'
import { configDefaults, defineConfig } from 'vitest/config'

// https://vite.dev/config/
// Backend API host for `npm run dev`/`npm run preview` only -- a built app
// is served by nginx in front of the backend from Phase 2 onward, with no
// dev/preview server involved.
const BACKEND_URL = process.env.VITE_BACKEND_URL ?? 'http://localhost:8000'

const BACKEND_PROXY = {
  '/geocode': BACKEND_URL,
  '/requests': BACKEND_URL,
  '/matches': { target: BACKEND_URL, ws: true },
}

export default defineConfig({
  plugins: [react()],
  server: { proxy: BACKEND_PROXY },
  // Same proxy as `server` above -- `vite preview` serves the production
  // build (what Lighthouse actually measures), and without this it 404s on
  // every API call instead of showing Browse/Post a ride as they really
  // render.
  preview: { proxy: BACKEND_PROXY },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    globals: true,
    // e2e/ is Playwright's own suite (playwright.config.ts), not Vitest's --
    // without this, Vitest's default *.spec.ts glob picks those files up
    // too and fails them, since they call Playwright's `test`, not Vitest's.
    exclude: [...configDefaults.exclude, 'e2e/**'],
  },
})
