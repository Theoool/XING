<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { listAssets } from '@/api'
import { listTopics } from '@/api/topics'
import type { Asset } from '@/api/types'
import type { Topic } from '@/api/topics'
import { useAppStore } from '@/stores/app'

/** 命令面板：全站唯一全局入口。动词优先、双栏：左结果 / 右预览与键位。 */
const app = useAppStore()
const router = useRouter()

const query = ref('')
const cursor = ref(0)
const assets = ref<Asset[]>([])
const topics = ref<Topic[]>([])
const inputEl = ref<HTMLInputElement | null>(null)

interface Item {
  id: string
  group: string
  label: string
  desc: string
  kbd?: string
  run: () => void
}

function close() {
  app.paletteOpen = false
  query.value = ''
  cursor.value = 0
}

function go(path: string) {
  close()
  void router.push(path)
}

const allItems = computed<Item[]>(() => {
  const acts: Item[] = [
    { id: 'new-topic', group: '动作', label: '新建选题', desc: '打开浮弹：方向 / 角度 / 读者 / 来源证据。', run: () => go('/topics?new=1') },
    { id: 'new-publish', group: '动作', label: '新建发布', desc: '选择资产与平台，在排字房后台创建发布任务。', run: () => go('/publishing?new=1') },
    { id: 'import', group: '动作', label: '导入资产', desc: '把文档、链接或旧稿收进资产库。', run: () => go('/library?import=1') },
    { id: 'ask', group: '动作', label: '问资产', desc: '不离开当前页，对资产库提问并得到可回溯的引用。', kbd: app.modKey('/'), run: () => { close(); app.openDrawer('ask') } },
    { id: 'agent', group: '动作', label: '唤起助手', desc: '不离开当前页，让助手读写资产并执行。', kbd: app.modKey('J'), run: () => { close(); app.openDrawer('agent') } },
    { id: 'theme', group: '动作', label: app.theme === 'light' ? '切换到墨夜主题' : '切换到留白主题', desc: '外观改动即时生效，可在设置里恢复。', run: () => { app.toggleTheme(); close() } },
    { id: 'focus', group: '动作', label: '打开快捷键速查', desc: '全部键盘语法与记法说明。', kbd: '?', run: () => { close(); app.helpOpen = true } },
  ]

  const nav: Item[] = [
    { id: 'nav-home', group: '前往', label: '今天', desc: '唯一聚合页：现在做哪个、为什么、点哪里。', kbd: 'G T', run: () => go('/') },
    { id: 'nav-discover', group: '前往', label: '发现', desc: '信号：推荐 / 热榜 / 追爆款 / 作者。', kbd: 'G D', run: () => go('/discover') },
    { id: 'nav-topics', group: '前往', label: '选题', desc: '判断：证据 / 调研 / 判断。', kbd: 'G S', run: () => go('/topics') },
    { id: 'nav-works', group: '前往', label: '创作', desc: '落笔：进行中的作品与工作流。', kbd: 'G W', run: () => go('/work') },
    { id: 'nav-library', group: '前往', label: '资产', desc: '沉淀：成稿 / 素材 / 知识条目 / 集合 / 回收站。', kbd: 'G L', run: () => go('/library') },
    { id: 'nav-publishing', group: '前往', label: '发布', desc: '交付：队列 / 审批 / 平台与设备。', kbd: 'G P', run: () => go('/publishing') },
    { id: 'nav-insight', group: '前往', label: '洞察', desc: '复盘：热点 / 画像 / 观点。', kbd: 'G I', run: () => go('/insight') },
    { id: 'nav-operations', group: '前往', label: '运营', desc: '治理：战略 / 审核 / 订阅源 / 决策。', kbd: 'G O', run: () => go('/operations') },
    { id: 'nav-settings', group: '前往', label: '设置', desc: '外观 / 模型与连接 / 账号 / 成员 / 任务记录。', run: () => go('/settings') },
  ]

  const assetHits: Item[] = assets.value.slice(0, 5).map((a) => ({
    id: `asset-${a.id}`,
    group: '资产',
    label: a.title,
    desc: `资产 · ${a.status ?? '草稿'}`,
    run: () => go(`/library/${a.id}`),
  }))
  const topicHits: Item[] = topics.value.slice(0, 5).map((t) => ({
    id: `topic-${t.id}`,
    group: '选题',
    label: t.title,
    desc: `选题 · ${t.status}`,
    run: () => go(`/topics/${t.id}`),
  }))
  return [...acts, ...nav, ...assetHits, ...topicHits]
})

const items = computed<Item[]>(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) {
    const quick = allItems.value.filter((i) => i.group === '动作').slice(0, 4)
    const navHome = allItems.value.filter((i) => i.group === '前往').slice(0, 5)
    return [...quick, ...navHome]
  }
  return allItems.value
    .filter((i) => `${i.label} ${i.desc} ${i.group}`.toLowerCase().includes(q))
    .slice(0, 22)
})

const active = computed<Item | undefined>(() => items.value[cursor.value])

function grouped() {
  const out: { label: string; items: { item: Item; index: number }[] }[] = []
  items.value.forEach((item, index) => {
    const last = out[out.length - 1]
    if (last && last.label === item.group) last.items.push({ item, index })
    else out.push({ label: item.group, items: [{ item, index }] })
  })
  return out
}

function runAt(index: number) {
  const it = items.value[index]
  if (!it) return
  close()
  it.run()
}

function askInstead() {
  const q = query.value.trim()
  close()
  app.openDrawer('ask')
  if (q) setTimeout(() => window.dispatchEvent(new CustomEvent('desk:ask-prefill', { detail: q })), 60)
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    cursor.value = (cursor.value + 1) % Math.max(items.value.length, 1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    cursor.value = (cursor.value - 1 + Math.max(items.value.length, 1)) % Math.max(items.value.length, 1)
  } else if (e.key === 'Enter') {
    e.preventDefault()
    runAt(cursor.value)
  } else if (e.key === 'Escape') {
    e.preventDefault()
    close()
  }
}

watch(query, () => {
  cursor.value = 0
})

let previousFocus: HTMLElement | null = null

watch(
  () => app.paletteOpen,
  async (open) => {
    if (!open) {
      previousFocus?.focus?.()
      previousFocus = null
      return
    }
    previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    cursor.value = 0
    query.value = ''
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
</script>

<template>
  <template v-if="app.paletteOpen">
    <div class="palette-scrim" @click="close" />
    <div class="palette" role="dialog" aria-modal="true" aria-label="命令面板">
      <div class="palette-input">
        <input
          ref="inputEl"
          v-model="query"
          placeholder="要做什么？"
          autocomplete="off"
          spellcheck="false"
          @keydown="onKey"
        />
        <span class="kbd">Esc</span>
      </div>
      <div class="palette-body">
        <div class="pal-results">
          <template v-if="items.length">
            <template v-for="g in grouped()" :key="g.label">
              <div class="pal-group-label">{{ g.label === '最近' ? '继续上次' : g.label }}</div>
              <button
                v-for="row in g.items"
                :key="row.item.id"
                class="pal-item"
                :class="{ active: row.index === cursor }"
                @mouseenter="cursor = row.index"
                @click="runAt(row.index)"
              >
                <span class="pal-label">{{ row.item.label }}</span>
                <span v-if="row.item.kbd" class="kbd">{{ row.item.kbd }}</span>
              </button>
            </template>
          </template>
          <div v-else class="pal-empty">
            没有找到「{{ query }}」<br />
            <button @click="askInstead">问资产：{{ query }} →</button>
          </div>
        </div>
        <aside class="pal-preview">
          <template v-if="active">
            <div class="pal-kicker">{{ active.group }}</div>
            <div class="pal-title">{{ active.label }}</div>
            <div class="pal-desc">{{ active.desc }}</div>
          </template>
          <template v-else>
            <div class="pal-kicker">没有匹配的命令</div>
            <div class="pal-desc">直接问资产：它会在你的资产库里检索并给出引用。</div>
          </template>
          <div class="pal-keys">
            <div class="pal-keyrow"><span>选择</span><span><span class="kbd">↑</span> <span class="kbd">↓</span></span></div>
            <div class="pal-keyrow"><span>执行</span><span><span class="kbd">Enter</span></span></div>
            <div class="pal-keyrow"><span>关闭</span><span><span class="kbd">Esc</span></span></div>
          </div>
        </aside>
      </div>
    </div>
  </template>
</template>
