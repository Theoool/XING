<template>
  <NConfigProvider abstract :theme="naiveTheme" :theme-overrides="themeOverrides">
  <TitleBar />
  <div class="shell">
    <SideRail v-if="app.authed" />
    <main class="main">
      <div v-if="!app.authReady" class="boot">
        <div class="boot__mark">星</div>
        <span class="mono muted">正在连接工作区…</span>
      </div>
      <LoginView v-else-if="!app.authed" />
      <RouterView v-else v-slot="{ Component }">
        <Transition name="page" mode="out-in">
          <!-- 按工作区重挂载：各页面只在 onMounted 里取数，切换工作区
               若不重挂载，界面会继续显示上一个工作区的内容。 -->
          <component :is="Component" :key="app.currentWorkspaceId || 'no-workspace'" />
        </Transition>
      </RouterView>
    </main>
  </div>
  <ToastHost />
  <CommandPalette v-if="app.authed" />
  </NConfigProvider>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onErrorCaptured, onMounted, watch } from 'vue'
import { NConfigProvider, darkTheme, type GlobalThemeOverrides } from 'naive-ui'
import { useRoute, useRouter } from 'vue-router'

import CommandPalette from '@/components/CommandPalette.vue'
import SideRail from '@/components/SideRail.vue'
import TitleBar from '@/components/TitleBar.vue'
import ToastHost from '@/components/ToastHost.vue'
import LoginView from '@/views/LoginView.vue'
import { emit } from '@/lib/bus'
import { useAppStore } from '@/stores/app'

const app = useAppStore()

onErrorCaptured((error, _instance, info) => {
  console.error('page error', info, error)
  app.toast(error instanceof Error ? error.message : '页面发生异常，请刷新重试', 'bad')
  return false
})

const naiveTheme = computed(() => (app.theme === 'dark' ? darkTheme : null))
const themeOverrides = computed<GlobalThemeOverrides>(() => {
  const dark = app.theme === 'dark'
  return {
    common: {
      primaryColor: dark ? '#ea7a59' : '#b33f26',
      primaryColorHover: dark ? '#f38d6d' : '#97331f',
      primaryColorPressed: dark ? '#d96a49' : '#852c1a',
      primaryColorSuppl: dark ? '#ea7a59' : '#b33f26',
      bodyColor: dark ? '#161311' : '#fbf9f4',
      cardColor: dark ? '#161311' : '#fbf9f4',
      modalColor: dark ? '#161311' : '#fbf9f4',
      popoverColor: dark ? '#1f1b17' : '#fbf9f4',
      textColorBase: dark ? '#f5efe3' : '#171410',
      textColor1: dark ? '#f5efe3' : '#171410',
      textColor2: dark ? '#cfc5b6' : '#3f392f',
      textColor3: dark ? '#a3998a' : '#655d51',
      borderColor: dark ? '#2b251f' : '#e3ddd1',
      dividerColor: dark ? '#2b251f' : '#e3ddd1',
      borderRadius: '9px',
      borderRadiusSmall: '6px',
      fontFamily: "'Inter', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei', system-ui, sans-serif",
      fontSize: '14px',
    },
    Button: {
      fontWeight: '500',
      borderRadiusMedium: '7px',
      borderRadiusSmall: '6px',
      heightMedium: '34px',
      heightSmall: '28px',
    },
    Tag: {
      borderRadius: '999px',
      fontWeight: '500',
    },
    Card: {
      borderRadius: '12px',
    },
  }
})

const router = useRouter()
const route = useRoute()

const cleanups: Array<() => void> = []

function go(path: string) {
  if (route.path !== path) void router.push(path)
}

function onKey(e: KeyboardEvent) {
  const mod = e.metaKey || e.ctrlKey
  if (!mod) return
  const k = e.key.toLowerCase()
  if (k === 'k') {
    e.preventDefault()
    app.paletteOpen = !app.paletteOpen
  }
  if (k === 'i') {
    e.preventDefault()
    go('/library?import=1')
  }
  if (k === 'n') {
    e.preventDefault()
    go('/topics')
  }
  if (e.shiftKey && k === 'l') {
    e.preventDefault()
    app.toggleTheme()
  }
  if (['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'].includes(k)) {
    e.preventDefault()
    const paths = ['/', '/discover', '/topics', '/work', '/library', '/ask', '/agent', '/memory', '/operations', '/settings']
    go(paths[k === '0' ? 9 : Number(k) - 1])
  }
}

onMounted(async () => {
  await app.boot()
  window.addEventListener('keydown', onKey)
  cleanups.push(() => window.removeEventListener('keydown', onKey))

  const bridge = window.xing
  if (bridge) {
    cleanups.push(bridge.menu.onPalette(() => (app.paletteOpen = true)))
    cleanups.push(bridge.menu.onTheme(() => app.toggleTheme()))
    cleanups.push(bridge.menu.onImport(() => go('/library?import=1')))
    cleanups.push(bridge.menu.onNewSession(() => go('/topics')))
    cleanups.push(
      bridge.menu.onExport(async () => {
        await router.push('/library')
        setTimeout(() => emit('asset:export'), 120)
      }),
    )
  }
})

onBeforeUnmount(() => cleanups.forEach((fn) => fn()))

watch(
  () => route.fullPath,
  () => {
    app.paletteOpen = false
  },
)
</script>

<style>
.boot {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
}

.boot__mark {
  width: 44px;
  height: 44px;
  display: grid;
  place-items: center;
  border-radius: 11px;
  background: var(--accent);
  color: var(--accent-ink);
  font-family: var(--font-display);
  font-size: 21px;
  font-weight: 700;
  box-shadow: 0 12px 26px -14px color-mix(in srgb, var(--accent) 80%, transparent);
  animation: pulse 1.6s var(--ease) infinite;
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.55; }
}

.page-enter-active {
  transition: opacity 160ms var(--ease), transform 160ms var(--ease);
}
.page-leave-active {
  transition: opacity 120ms var(--ease), transform 120ms var(--ease);
}
.page-enter-from {
  opacity: 0;
  transform: translateY(4px);
}
.page-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
