import { fileURLToPath, URL } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')

  return {
    base: '/',
    plugins: [vue()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      host: '127.0.0.1',
      port: 5173,
      watch: {
        // 原子写/补丁工具会在 src 下生成 .*.tmpdir 临时目录与 *.tmp 文件；
        // Windows 上 chokidar 监听被占用的临时文件会抛 EBUSY 导致 Vite 进程退出，这里统一忽略。
        ignored: [
          '**/.*.tmpdir/**',
          '**/*.tmpdir/**',
          '**/*.tmp',
          '**/*.swp',
          '**/logs/**',
          '**/dist/**',
        ],
      },
      proxy: {
        '/api/v1': {
          target: env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8081',
          changeOrigin: true,
        },
        '/tiles': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
        '/ogc': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
        '/terrain': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
        '/3dtiles': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
        '/models': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
        '/gravity': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
        '/geology': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
        '/styles': {
          target: env.VITE_MAP_PROXY_TARGET || 'http://127.0.0.1:8082',
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: 'dist',
      rollupOptions: {
        output: {
          manualChunks: {
            'naive-ui': ['naive-ui'],
          },
        },
      },
    },
  }
})
