import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

// base: './' —— 产物可在任意子路径下被 Python 静态托管
export default defineConfig({
  base: './',
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      // 开发期：/api → 127.0.0.1:8765（scripts/dev_server.py）
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
})
