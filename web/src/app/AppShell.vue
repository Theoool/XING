<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { AudioLines, BarChart3, Command, FileStack, FolderKanban, ListChecks, Plus, Search, Settings2, Sparkles } from 'lucide-vue-next'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import { listAssets } from '@/entities/api/repository'
import { useAuthStore } from '@/stores/auth'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const palette = ref(false)
const paletteQ = ref('')
const paletteAssetsQuery = useQuery({
  queryKey: computed(() => ['palette-assets', ws.currentId, paletteQ.value]),
  queryFn: () => listAssets(ws.currentId ?? '', { q: paletteQ.value }),
  enabled: computed(() => Boolean(palette.value && ws.currentId && paletteQ.value.trim())),
})
const paletteAssets = computed(() => (paletteAssetsQuery.data.value ?? []).slice(0, 6) as Array<Record<string, unknown>>)

const base = computed(() => (ws.currentId ? `/w/${ws.currentId}` : ''))
const nav = computed(() => [
  { key: 'create', to: `${base.value}/create`, label: '创作', icon: Sparkles },
  { key: 'assets', to: `${base.value}/assets`, label: '资产', icon: FolderKanban },
  { key: 'insights', to: `${base.value}/insights`, label: '洞察', icon: BarChart3 },
  { key: 'voice', to: `${base.value}/voice`, label: '风格', icon: AudioLines },
  { key: 'tasks', to: `${base.value}/tasks`, label: '任务', icon: ListChecks },
  { key: 'settings', to: '/settings', label: '设置', icon: Settings2, absolute: true },
])

const userInitial = computed(() =>
  (auth.user?.display_name ?? auth.user?.email ?? '?').slice(0, 1).toUpperCase(),
)

function isActive(key: string): boolean {
  if (key === 'create') return route.path.includes('/create')
  if (key === 'assets') return route.path.includes('/assets')
  if (key === 'insights') return route.path.includes('/insights')
  if (key === 'voice') return route.path.includes('/voice')
  if (key === 'tasks') return route.path.includes('/tasks')
  return route.path === '/settings'
}

function go(to: string): void {
  palette.value = false
  void router.push(to)
}

function onKeydown(event: KeyboardEvent): void {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    palette.value = !palette.value
  }
  if (event.key === 'Escape') palette.value = false
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div class="flex h-full bg-[var(--xing-canvas)] text-[var(--xing-ink)]">
    <aside class="flex w-[232px] shrink-0 flex-col border-r border-[var(--xing-line)] bg-[#171717] text-[#f3f1eb]">
      <div class="px-5 pt-6 pb-8">
        <div class="flex items-baseline gap-2">
          <span class="font-[var(--xing-display)] text-[24px] tracking-[0.16em]">XING</span>
          <span class="h-1.5 w-1.5 rounded-full bg-[var(--xing-accent)]" />
        </div>
        <p class="mt-2 text-[10px] tracking-[0.18em] text-[#8d8b84] uppercase">Creator Studio</p>
      </div>

      <nav class="grid gap-1 px-3">
        <RouterLink
          v-for="item in nav"
          :key="item.key"
          :to="item.to"
          class="flex items-center gap-3 rounded-lg px-3 py-2.5 text-[13px] transition"
          :class="isActive(item.key) ? 'bg-white/[0.09] text-white' : 'text-[#aaa79f] hover:bg-white/[0.05] hover:text-white'"
        >
          <component :is="item.icon" :size="15" />
          {{ item.label }}
        </RouterLink>
      </nav>

      <div class="mt-auto p-3">
        <button class="mb-2 flex w-full items-center gap-2 rounded-lg border border-white/10 px-3 py-2 text-left text-[12px] text-[#d8d4ca] transition hover:border-white/20" @click="palette = true">
          <Command :size="14" />
          <span class="flex-1">命令面板</span>
          <kbd class="rounded border border-white/15 px-1.5 py-0.5 text-[10px] text-[#8d8b84]">⌘K</kbd>
        </button>
        <div class="flex items-center gap-2 border-t border-white/10 pt-3">
          <span class="grid h-7 w-7 place-items-center rounded-full bg-white/10 text-[11px]">{{ userInitial }}</span>
          <div class="min-w-0 flex-1">
            <p class="truncate text-[12px] text-[#e8e4da]">{{ ws.current?.name ?? '未选择工作区' }}</p>
            <p class="truncate text-[10px] text-[#7e7a72]">{{ auth.user?.email }}</p>
          </div>
        </div>
      </div>
    </aside>

    <main class="min-w-0 flex-1 overflow-y-auto">
      <header class="sticky top-0 z-20 flex h-[58px] items-center justify-between border-b border-[var(--xing-line)] bg-[color:var(--xing-canvas)]/90 px-7 backdrop-blur">
        <div class="flex items-center gap-2 text-[12px] text-[var(--xing-muted)]">
          <FileStack :size="14" />
          <span>{{ ws.current?.name ?? '工作区' }}</span>
        </div>
        <button class="inline-flex items-center gap-1.5 rounded-lg bg-[var(--xing-accent)] px-3 py-2 text-[12px] font-medium text-white" @click="go(`${base}/create`)">
          <Plus :size="14" /> 新建创作
        </button>
      </header>
      <slot />
    </main>

    <div v-if="palette" class="fixed inset-0 z-50 grid place-items-start bg-black/25 px-4 pt-[18vh]" @click.self="palette = false">
      <div class="w-full max-w-[560px] overflow-hidden rounded-xl border border-[var(--xing-line)] bg-white shadow-2xl">
        <div class="flex items-center gap-2 border-b border-[var(--xing-line)] px-4 py-3 text-[12px] text-[var(--xing-muted)]">
          <Search :size="14" /><input v-model="paletteQ" class="min-w-0 flex-1 bg-transparent outline-none" placeholder="搜索资产，或输入命令" />
          <kbd class="rounded border border-[var(--xing-line)] px-1.5 py-0.5 text-[10px]">ESC</kbd>
        </div>
        <div v-if="paletteAssets.length" class="border-b border-[var(--xing-line)] p-2">
          <p class="px-2 pb-1 text-[10px] uppercase tracking-[0.12em] text-[var(--xing-muted)]">资产</p>
          <button v-for="asset in paletteAssets" :key="String(asset.id)" class="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-[13px] hover:bg-[#f5f3ee]" @click="go(`${base}/assets/${String(asset.id)}`)"><FolderKanban :size="14" /> <span class="flex-1 truncate">{{ asset.title }}</span><span class="text-[10px] text-[var(--xing-muted)]">{{ asset.asset_type }}</span></button>
        </div>
        <div class="p-2">
          <button class="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-[13px] hover:bg-[#f5f3ee]" @click="go(`${base}/create`)"><Sparkles :size="15" /> 新建创作</button>
          <button class="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-[13px] hover:bg-[#f5f3ee]" @click="go(`${base}/assets`)"><FolderKanban :size="15" /> 打开资产</button>
          <button class="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left text-[13px] hover:bg-[#f5f3ee]" @click="go(`${base}/tasks`)"><ListChecks :size="15" /> 打开任务</button>
        </div>
      </div>
    </div>
  </div>
</template>
