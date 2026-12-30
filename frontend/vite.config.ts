import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'

const proxy = { '/api': { target: process.env.CSM_API_TARGET || 'http://127.0.0.1:8000', changeOrigin: true } }
export default defineConfig({
  plugins: [react()],
  server: {
    proxy,
    fs: { allow: [fileURLToPath(new URL('.', import.meta.url)), fileURLToPath(new URL('../data', import.meta.url))] },
  },
  preview: { proxy },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          'react-vendor': ['react', 'react-dom', 'react-router-dom', '@tanstack/react-query', 'zustand'],
          math: ['remark-math', 'rehype-katex'],
          flow: ['@xyflow/react'],
          markdown: ['react-markdown', 'remark-gfm', 'rehype-highlight'],
        },
      },
    },
  },
})
