<script setup lang="ts">
import { Command, Maximize2, Minus, Moon, Sun, X, Copy } from 'lucide-vue-next'
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()

const title = computed(() => (route.meta.title as string) ?? 'XING')
const platform = computed(() => app.appInfo?.platform ?? (navigator.platform.toLowerCase().includes('mac') ? 'darwin' : 'win32'))
const isMac = computed(() => platform.value === 'darwin')

async function minimize() {
  await window.xing?.window.minimize()
}
async function toggleMax() {
  if (window.xing) app.maximized = await window.xing.window.toggleMaximize()
}
async function close() {
  await window.xing?.window.close()
}
</script>

<template>
  <header class="titlebar" :class="{ 'titlebar--mac': isMac }">
    <div class="crumbs">
      <template v-if="app.authed">
        <span class="crumbs__ws">{{ app.currentWorkspace?.name ?? '未连接工作区' }}</span>
        <span class="crumbs__sep">/</span>
        <span class="crumbs__page">{{ title }}</span>
      </template>
      <template v-else>
        <span class="crumbs__page">XING</span>
        <span class="crumbs__sep">·</span>
        <span class="crumbs__ws">内容资产与创作工作台</span>
      </template>
    </div>

    <div class="titlebar__right no-drag">
      <button v-if="app.authed" class="cmd-hint" aria-label="打开命令面板" @click="app.paletteOpen = true">
        <Command :size="13" :stroke-width="1.8" />
        <span>搜索与命令</span>
        <kbd class="kbd">⌘K</kbd>
      </button>
      <span v-if="app.demoMode" class="chip chip--warn" title="后端不可达，正在使用内置样例">
        <i class="dot" />演示数据
      </span>
      <button class="icon-btn" :aria-label="app.theme === 'light' ? '切换到深色' : '切换到浅色'" @click="app.toggleTheme()">
        <Moon v-if="app.theme === 'light'" :size="15" :stroke-width="1.7" />
        <Sun v-else :size="15" :stroke-width="1.7" />
      </button>

      <div v-if="!isMac && app.isDesktop" class="win-controls no-drag">
        <button class="win-btn" aria-label="最小化" @click="minimize">
          <Minus :size="14" :stroke-width="1.6" />
        </button>
        <button class="win-btn" aria-label="最大化" @click="toggleMax">
          <Copy v-if="app.maximized" :size="12" :stroke-width="1.6" />
          <Maximize2 v-else :size="12" :stroke-width="1.6" />
        </button>
        <button class="win-btn win-btn--close" aria-label="关闭" @click="close">
          <X :size="14" :stroke-width="1.6" />
        </button>
      </div>
    </div>
  </header>
</template>

<style scoped>
.titlebar--mac {
  padding-left: 86px;
}

.win-controls {
  display: flex;
  align-items: center;
  gap: 1px;
  margin-left: 4px;
  padding-left: 8px;
  border-left: 1px solid var(--line);
}

.win-btn {
  width: 30px;
  height: 26px;
  display: grid;
  place-items: center;
  border-radius: 4px;
  color: var(--muted);
  transition: background var(--t-fast), color var(--t-fast);
}

.win-btn:hover {
  background: var(--surface-2);
  color: var(--ink);
}

.win-btn--close:hover {
  background: var(--bad);
  color: #fff;
}

.crumbs {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-xs);
  min-width: 0;
}

.crumbs__ws {
  color: var(--ink-2);
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.crumbs__sep {
  color: var(--line-strong);
}

.crumbs__page {
  color: var(--ink);
  font-family: var(--font-display);
  font-size: var(--text-sm);
  font-weight: 600;
  letter-spacing: 0.01em;
}

.titlebar__right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

.cmd-hint {
  display: flex;
  align-items: center;
  gap: 7px;
  height: 30px;
  padding: 0 8px 0 10px;
  border-radius: var(--r-sm);
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink-3);
  font-size: var(--text-xs);
  transition: border-color var(--t-fast), color var(--t-fast), background var(--t-fast);
}

.cmd-hint:hover {
  border-color: var(--line-strong);
  background: var(--surface);
  color: var(--ink);
}

.cmd-hint .kbd {
  height: 19px;
  padding: 0 5px;
  background: var(--surface);
  color: var(--ink-3);
  font-size: 10px;
  border-bottom-width: 1px;
}
</style>
