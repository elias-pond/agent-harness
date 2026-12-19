import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  const target = new URL(loadEnv(mode, '.', 'HARNESS_').HARNESS_DEV_API || 'http://127.0.0.1:8765')
  if (target.protocol !== 'http:' || target.hostname !== '127.0.0.1') {
    throw new Error('HARNESS_DEV_API must use http://127.0.0.1.')
  }
  return {
    base: mode === 'development' ? '/' : '/desktop/',
    plugins: [react(), tailwindcss()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      cors: false,
      proxy: {
        '/api/': {
          target: target.origin,
          rewrite: path => path.slice(4),
        },
      },
    },
  }
})
