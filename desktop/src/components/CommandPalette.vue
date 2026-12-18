<script setup lang="ts">
import {
  ArrowRight,
  FileText,
  BookOpen,
  Activity,
  MessageSquare,
  Lightbulb,
  Moon,
  PenLine,
  Plus,
  Radar,
  Search,
  Sparkles,
  Settings,
  Sun,
  Upload,
} from 'lucide-vue-next'
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { listAssets } from '@/api'
import { listTopics } from '@/api/topics'
import type { Asset } from '@/api/types'
import type { Topic } from '@/api/topics'
import { emit } from '@/lib/bus'
import { TYPE_LABEL } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()

const query = ref('')
const cursor = ref(0)
const assets = ref<Asset[]>([])
const topics = ref<Topic[]>([])
const inputEl = ref<HTMLInputElement | null>(null)

interface Cmd {
  id: string
  label: string
  hint?: string
  icon: unknown
  run: () => void
}

const baseCommands: Cmd[] = [
  { id: 'new', label: '新建选题调研', hint: '从方向生成候选选题', icon: Plus, run: () => go('/topics') },
  { id: 'import', label: '导入资产', hint: '粘贴文本或选择文件', icon: Upload, run: () => { close(); emit('asset:import') } },
  { id: 'library', label: '打开资产库', icon: FileText, run: () => go('/library') },
  { id: 'knowledge', label: '打开知识条目', icon: BookOpen, run: () => go('/library/knowledge') },
  { id: 'discover', label: '打开发现', hint: '线索与写作资格', icon: Radar, run: () => go('/discover') },
  { id: 'hotlist', label: '打开热榜', hint: '各平台实时热搜', icon: Sparkles, run: () => go('/hotlist') },
  { id: 'topics', label: '打开选题池', icon: Lightbulb, run: () => go('/topics') },
  { id: 'work', label: '打开创作', hint: '作品与终审', icon: PenLine, run: () => go('/work') },
  { id: 'asset-candidates', label: '打开资产派生', hint: '从原子、信号、创意找候选', icon: Sparkles, run: () => go('/discover?tab=asset') },
  { id: 'ask', label: '问资产', icon: MessageSquare, run: () => go('/ask') },
  { id: 'insight', label: '打开完整画像', icon: Radar, run: () => go('/insight?tab=profile') },
  { id: 'operations', label: '打开运营', icon: Activity, run: () => go('/operations') },
  { id: 'settings', label: '设置', icon: Settings, run: () => go('/settings') },
  {
    id: 'theme',
    label: app.theme === 'light' ? '切换到深色主题' : '切换到浅色主题',
    icon: app.theme === 'light' ? Moon : Sun,
    run: () => { app.toggleTheme(); close() },
  },
]

const results = computed(() => {
  const q = query.value.trim().toLowerCase()
  const cmds = baseCommands.filter((c) => !q || c.label.toLowerCase().includes(q))
  const assetHits = q
    ? assets.value
        .filter(
          (a) =>
            a.title.toLowerCase().includes(q) ||
            (a.tags ?? []).some((t) => t.toLowerCase().includes(q)),
        )
        .slice(0, 6)
    : []
  const topicHits = q
    ? topics.value.filter((t) => t.title.toLowerCase().includes(q)).slice(0, 5)
    : []
  return { cmds, assetHits, topicHits }
})

const flatCount = computed(() => results.value.cmds.length + results.value.assetHits.length + results.value.topicHits.length)

function close() {
  app.paletteOpen = false
  query.value = ''
  cursor.value = 0
}

function go(path: string) {
  close()
  void router.push(path)
}

function runAt(index: number) {
  const { cmds, assetHits, topicHits } = results.value
  if (index < cmds.length) return cmds[index].run()
  const asset = assetHits[index - cmds.length]
  if (asset) return go(`/library/${asset.id}`)
  const topic = topicHits[index - cmds.length - assetHits.length]
  if (topic) go(`/topics/${topic.id}`)
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') return close()
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    cursor.value = (cursor.value + 1) % Math.max(flatCount.value, 1)
  }
  if (e.key === 'ArrowUp') {
    e.preventDefault()
    cursor.value = (cursor.value - 1 + Math.max(flatCount.value, 1)) % Math.max(flatCount.value, 1)
  }
  if (e.key === 'Enter') {
    e.preventDefault()
    runAt(cursor.value)
  }
}

watch(
  () => app.paletteOpen,
  async (open) => {
    if (!open) return
    cursor.value = 0
    await nextTick()
    inputEl.value?.focus()
    const wsId = app.currentWorkspaceId
    if (wsId) {
      const [assetRows, topicRows] = await Promise.all([
        listAssets(wsId, { limit: 60 }).catch(() => []),
        listTopics(wsId, { limit: 100 }).catch(() => []),
      ])
      assets.value = assetRows
      topics.value = topicRows
    }
  },
)

watch(query, () => {
  cursor.value = 0
})
</script>

<template>
  <Teleport to="body">
    <Transition name="palette">
      <div v-if="app.paletteOpen" class="palette-overlay" @mousedown.self="close">
      <div class="palette" role="dialog" aria-label="命令面板">
        <div class="palette__input">
          <Search :size="15" :stroke-width="1.7" style="color: var(--muted)" />
          <input
            ref="inputEl"
            v-model="query"
            placeholder="搜索资产，或输入命令…"
            spellcheck="false"
            @keydown="onKey"
          />
          <kbd class="kbd">ESC</kbd>
        </div>

        <div class="palette__list">
          <template v-if="results.cmds.length">
            <div class="palette__label">命令</div>
            <button
              v-for="(cmd, i) in results.cmds"
              :key="cmd.id"
              class="palette__item"
              :class="{ 'is-on': cursor === i }"
              @mouseenter="cursor = i"
              @click="cmd.run()"
            >
              <component :is="cmd.icon" :size="14" :stroke-width="1.7" style="color: var(--muted)" />
              <span class="grow" style="text-align: left">{{ cmd.label }}</span>
              <span v-if="cmd.hint" class="muted" style="font-size: var(--text-2xs)">{{ cmd.hint }}</span>
              <ArrowRight v-if="cursor === i" :size="12" style="color: var(--accent)" />
            </button>
          </template>

          <template v-if="results.assetHits.length">
            <div class="palette__label">资产</div>
            <button
              v-for="(a, j) in results.assetHits"
              :key="a.id"
              class="palette__item"
              :class="{ 'is-on': cursor === results.cmds.length + j }"
              @mouseenter="cursor = results.cmds.length + j"
              @click="go(`/library/${a.id}`)"
            >
              <FileText :size="14" :stroke-width="1.7" style="color: var(--muted)" />
              <span class="grow truncate" style="text-align: left">{{ a.title }}</span>
              <span class="mono" style="color: var(--muted)">{{ TYPE_LABEL[a.asset_type] ?? a.asset_type }}</span>
            </button>
          </template>

          <div v-if="!flatCount" class="palette__empty">没有匹配的命令或资产</div>
        </div>

        <div class="palette__foot">
          <span><kbd class="kbd">↑</kbd><kbd class="kbd">↓</kbd> 选择</span>
          <span><kbd class="kbd">↵</kbd> 打开</span>
        </div>
      </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.palette-overlay {
  position: fixed;
  inset: 0;
  z-index: 90;
  background: rgb(18 14 10 / 0.32);
  backdrop-filter: blur(2px);
  display: flex;
  justify-content: center;
  padding-top: 12vh;
}

.palette {
  width: min(600px, calc(100vw - 120px));
  height: fit-content;
  max-height: 70vh;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-lg);
  box-shadow: var(--shadow-3);
  overflow: hidden;
}

.palette-enter-active,
.palette-leave-active {
  transition: opacity 140ms var(--ease);
}

.palette-enter-active .palette,
.palette-leave-active .palette {
  transition: opacity 140ms var(--ease), transform 160ms var(--ease-out);
}

.palette-enter-from,
.palette-leave-to {
  opacity: 0;
}

.palette-enter-from .palette,
.palette-leave-to .palette {
  opacity: 0;
  transform: translateY(-6px);
}

.palette__input {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
}

.palette__input input {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  font-size: var(--text-md);
  user-select: text;
}

.palette__input input::placeholder {
  color: var(--muted);
}

.palette__list {
  overflow-y: auto;
  padding: 6px;
}

.palette__label {
  padding: 8px 10px 4px;
  font-size: var(--text-2xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
}

.palette__item {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 8px 10px;
  border-radius: var(--r-sm);
  font-size: var(--text-sm);
  color: var(--ink-2);
}

.palette__item.is-on {
  background: var(--surface-2);
  color: var(--ink);
}

.palette__empty {
  padding: 24px;
  text-align: center;
  color: var(--muted);
  font-size: var(--text-sm);
}

.palette__foot {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 14px;
  border-top: 1px solid var(--line);
  background: var(--surface-2);
  font-size: var(--text-2xs);
  color: var(--muted);
}

.palette__foot .kbd {
  margin-right: 3px;
}

/* ── v2 视觉升级 ───────────────────────────────────────────────── */
.palette-overlay {
  padding-top: 13vh;
  background: rgb(14 11 8 / 0.44);
  backdrop-filter: blur(6px);
}

.palette {
  width: min(640px, calc(100vw - 120px));
  border-radius: var(--r-xl);
  border-color: var(--line-strong);
  box-shadow: var(--shadow-3);
  animation: rise 200ms var(--ease-out) both;
}

.palette__input {
  gap: 10px;
  padding: 15px 18px;
}

.palette__input svg {
  color: var(--muted);
  flex: none;
}

.palette__input input {
  font-size: var(--text-md);
  font-weight: 450;
  letter-spacing: -0.005em;
}

.palette__list {
  padding: 8px;
}

.palette__label {
  padding: 8px 10px 5px;
  letter-spacing: 0.14em;
  color: var(--muted);
}

.palette__item {
  gap: 10px;
  padding: 9px 10px;
  border-radius: var(--r-sm);
  font-size: var(--text-sm);
  transition: background var(--t-fast), color var(--t-fast), box-shadow var(--t-fast);
}

.palette__item.is-on {
  background: var(--surface-2);
  color: var(--ink);
  box-shadow: inset 2px 0 0 var(--accent);
}

.palette__foot {
  padding: 9px 16px;
  gap: 14px;
  font-size: 10.5px;
}
</style>
