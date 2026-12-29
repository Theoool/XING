import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'
import { createApp } from 'vue'

import '@fontsource-variable/archivo/wdth.css'
import '@fontsource-variable/noto-sans-sc/wght.css'
import '@fontsource-variable/jetbrains-mono/wght.css'
import 'vue-sonner/style.css'
import './styles/tokens.css'
import './styles/signal.css'
import './styles/app.css'

import App from './App.vue'
import { router } from './router'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      gcTime: 5 * 60_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

// 主题 / 密度 / 颗粒 在挂载前先落到 <html>，避免首帧闪一下默认主题。
const root = document.documentElement
root.dataset.theme = localStorage.getItem('xing.theme') === 'dark' ? 'dark' : 'light'
root.dataset.density = localStorage.getItem('xing.density') === 'compact' ? 'compact' : 'comfortable'
root.dataset.grain = localStorage.getItem('xing.grain') === 'on' ? 'on' : 'off'

createApp(App).use(createPinia()).use(router).use(VueQueryPlugin, { queryClient }).mount('#app')
