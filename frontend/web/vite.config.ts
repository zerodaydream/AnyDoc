/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  envDir: '../../env/dev', // env/dev/.env; Vite exposes only VITE_* keys to the browser (VITE_SENTRY_DSN)
  server: { proxy: { '/api': { target: process.env.API_URL ?? 'http://localhost:8000', ws: true } } }, // ws: dictation
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'], css: false },
})
