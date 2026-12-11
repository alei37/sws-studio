import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 产物直接落到后端包内，`swsstudio web` 即可服务
export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: '../swsstudio/web/static',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8765',
      '/ws': { target: 'ws://127.0.0.1:8765', ws: true },
    },
  },
})
