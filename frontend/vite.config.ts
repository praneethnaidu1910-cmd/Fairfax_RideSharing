/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
// Backend API host for `npm run dev` only -- a built app is served by nginx
// in front of the backend from Phase 2 onward, with no dev server involved.
const BACKEND_URL = process.env.VITE_BACKEND_URL ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/geocode': BACKEND_URL,
      '/requests': BACKEND_URL,
      '/matches': { target: BACKEND_URL, ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    globals: true,
  },
})
