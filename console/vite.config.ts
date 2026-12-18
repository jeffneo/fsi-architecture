import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// Dev server (make console-dev): the console on 127.0.0.1:5173, everything else through the presenter service
// (make console), which proxies /api to the gateway. Nothing listens beyond loopback.
const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {}
const presenter = `http://127.0.0.1:${env.PRESENTER_PORT ?? '8089'}`

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: presenter, headers: { Host: '127.0.0.1' } },
      '/presenter': { target: presenter, headers: { Host: '127.0.0.1' } },
    },
  },
  build: { outDir: 'dist', sourcemap: true, chunkSizeWarningLimit: 4000 },
  test: { environment: 'node', include: ['src/**/*.test.ts'] },
})
