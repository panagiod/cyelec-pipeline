import path from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  base: '/',
  build: {
    outDir: path.resolve(import.meta.dirname, '../src/cyelec/api/static/spa'),
    assetsDir: 'app-assets',
    emptyOutDir: true,
    sourcemap: false,
    manifest: true,
  },
  server: {
    proxy: {
      '/v1': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
      '/guide': 'http://127.0.0.1:8000',
      '/el/guide': 'http://127.0.0.1:8000',
      '/logo.png': 'http://127.0.0.1:8000',
      '/favicon.svg': 'http://127.0.0.1:8000',
      '/favicon.ico': 'http://127.0.0.1:8000',
    },
  },
})
