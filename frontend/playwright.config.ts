import { defineConfig, devices } from '@playwright/test'

// End-to-end tests for docs/BUILD_PLAN.md's Phase 1 acceptance criterion:
// "Playwright passes against the local stack." They drive the real Vite
// dev server against a real backend (Postgres included) -- nothing here is
// mocked except GET /geocode, since this sandbox's own network policy
// denies nominatim.openstreetmap.org outright (see backend/app/geocoding.py's
// own docstring); every other call is the real HTTP round trip.
//
// Unlike npm run test (Vitest), this suite does not start the backend for
// you -- there's no portable way to start this project's Postgres-backed
// API here that doesn't also need a database to already exist. Start it the
// same way the root README's "Running locally" section does, pointed at a
// database you don't mind these tests writing throwaway rows into, then run
// `npm run e2e` (or `npm run e2e:headed`) from this directory. The default
// baseURL/backend below match that README's own example host and port.
const PORT = Number(process.env.PLAYWRIGHT_PORT ?? 5173)
const BASE_URL = process.env.PLAYWRIGHT_BASE_URL ?? `http://127.0.0.1:${PORT}`

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list']],
  use: {
    baseURL: BASE_URL,
    trace: 'retain-on-failure',
  },
  // Per docs/BUILD_PLAN.md's Phase 1 UX requirements: "works at 360px wide"
  // (most users arrive from a phone, via WhatsApp) and a desktop viewport,
  // run as two full projects rather than one, so every spec runs at both.
  projects: [
    {
      name: 'mobile-360',
      use: { ...devices['Pixel 5'], viewport: { width: 360, height: 740 } },
    },
    {
      name: 'desktop-1280',
      use: { viewport: { width: 1280, height: 800 } },
    },
  ],
  webServer: {
    command: `npm run dev -- --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
})
