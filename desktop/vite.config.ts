import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

/** 渲染进程构建。
 *
 * `base: './'` 是为了打包后从自定义协议加载时不依赖站点根路径；
 * 开发期的 `/api` 走 Vite 代理，桌面端由主进程内置服务器代理，
 * 两条路径对渲染层是同一个相对地址 —— 界面代码不需要知道自己在哪跑。
 */
export default defineConfig({
  base: './',
  plugins: [vue()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  server: {
    port: 5174,
    strictPort: true,
    proxy: {
      '/api': {
        target: process.env.XING_API_TARGET ?? 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    target: 'chrome128',
  },
})
