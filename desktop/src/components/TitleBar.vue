<script setup lang="ts">
import { Copy, Minus, Square, X } from 'lucide-vue-next'
import { computed } from 'vue'
import { useRoute } from 'vue-router'

import { useTaskCenter } from '@/composables/useTaskCenter'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const emit = defineEmits<{ 'toggle-rail': [] }>()
const { activeCount, failed, running } = useTaskCenter()

const title = computed(() => (route.meta.title as string) ?? 'XING')
const platform = computed(
  () => app.appInfo?.platform ?? (navigator.platform.toLowerCase().includes('mac') ? 'darwin' : 'win32'),
)
const isMac = computed(() => platform.value === 'darwin')

/** 顶条上的排字状态：运行中优先，其次失败。 */
const taskText = computed(() => {
  if (running.value.length > 0) return `排字 ${activeCount.value}`
  if (failed.value.length > 0) return `排字 · ${failed.value.length} 失败`
  return '排字 · 空闲'
})

async function minimize() {
  await window.xing?.window.minimize()
}
async function toggleMax() {
  if (!window.xing) return
  app.maximized = await window.xing.window.toggleMaximize()
}
async function close() {
  await window.xing?.window.close()
}
</script>

<template>
  <header class="topbar" :style="isMac ? 'padding-left:86px' : undefined">
    <div class="top-left">
      <button
        v-if="app.authed"
        class="btn btn--text btn--sm top-dir"
        :title="`展开目录（${app.modKey('B')}）`"
        @click="emit('toggle-rail')"
      >
        目录 <span class="mono">{{ app.modKey('B') }}</span>
      </button>
      <span v-if="app.authed" class="crumb">
        {{ app.currentWorkspace?.name ?? '未连接工作区' }} / {{ title }}
      </span>
      <span v-else class="crumb">XING · 内容资产与创作工作台</span>
      <button
        v-if="app.authed"
        class="pal-trigger"
        :title="`命令面板（${app.modKey('K')}）`"
        @click="app.paletteOpen = true"
      >
        <span class="kbd">{{ app.modKey('K') }}</span>
        <span>搜索或执行</span>
      </button>
    </div>
    <div class="top-right">
      <button
        v-if="app.authed"
        class="top-task"
        :title="`排字房（${app.altKey('T')}）`"
        @click="app.taskSlipOpen = !app.taskSlipOpen"
      >
        <i v-if="running.length" class="ring" />
        <i v-else-if="failed.length" class="dot dot--claret" />
        <span>{{ taskText }}</span>
      </button>
      <div v-if="!isMac && app.isDesktop" class="win-ctrl">
        <button type="button" class="win-btn" aria-label="最小化" title="最小化" @click="minimize">
          <Minus :size="14" :stroke-width="1.5" />
        </button>
        <button
          type="button"
          class="win-btn"
          :aria-label="app.maximized ? '还原窗口' : '最大化'"
          :title="app.maximized ? '还原窗口' : '最大化'"
          @click="toggleMax"
        >
          <Copy v-if="app.maximized" :size="12" :stroke-width="1.5" />
          <Square v-else :size="12" :stroke-width="1.5" />
        </button>
        <button type="button" class="win-btn win-btn--close" aria-label="关闭" title="关闭" @click="close">
          <X :size="14" :stroke-width="1.5" />
        </button>
      </div>
    </div>
  </header>
</template>

<style scoped>
.win-btn--close:hover {
  background: var(--claret);
  color: #fff;
}
</style>
