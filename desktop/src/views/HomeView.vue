<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { ChevronDown, ChevronRight, MoreHorizontal } from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import type { Lead } from '@/api/types'
import { fetchToday, type TodayWork } from '@/api/today'
import { queryKeys } from '@/api/queryKeys'
import PageHead from '@/components/PageHead.vue'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
import { relativeTime } from '@/lib/format'
import { isTopicCandidate, topicFacts } from '@/lib/workflow'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()
const wsId = computed(() => app.currentWorkspaceId)

const todayQuery = useQuery({
  queryKey: computed(() => queryKeys.today(wsId.value)),
  queryFn: () => fetchToday(wsId.value),
  enabled: computed(() => !!wsId.value),
  staleTime: 0,
})

// 页面被缓存：回到「今天」时重新拉一次，避免停在离开那一刻的快照。
useActivateRefresh(() => todayQuery.refetch())

const WORK_PRIORITY: Record<string, number> = { WAITING_HUMAN: 0, FAILED: 1, RUNNING: 2 }

const works = computed<TodayWork[]>(() => todayQuery.data.value?.works ?? [])
const topics = computed(() => todayQuery.data.value?.topics ?? [])
const newLeads = computed<Lead[]>(() =>
  (todayQuery.data.value?.leads ?? []).filter((item) => {
    const status = item.verdict?.status ?? 'NEW'
    return status === 'NEW' && !item.researching_topic_id
  }),
)
const activeWorks = computed(() =>
  works.value
    .filter(
      (work) =>
        work.status === 'RUNNING' || work.status === 'WAITING_HUMAN' || work.status === 'FAILED',
    )
    .sort(
      (a, b) =>
        (WORK_PRIORITY[a.status] ?? 9) - (WORK_PRIORITY[b.status] ?? 9) ||
        Date.parse(b.updated_at) - Date.parse(a.updated_at),
    ),
)
const doneWorks = computed(() =>
  works.value
    .filter((work) => work.status === 'PASSED' || work.stage === 'done')
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)),
)
const waitingCount = computed(() => works.value.filter((work) => work.status === 'WAITING_HUMAN').length)
const topicsWithWorks = computed(() => new Set(works.value.map((work) => work.topic_id).filter(Boolean)))
const pendingTopicAll = computed(() =>
  topics.value.filter(
    (topic) =>
      isTopicCandidate(topic) &&
      ['CANDIDATE', 'RECOMMENDED'].includes(topic.status) &&
      !topicsWithWorks.value.has(topic.id),
  ),
)

const loading = computed(() => todayQuery.isLoading.value)
const failed = computed(() => todayQuery.isError.value)

/* ── 刊头：周次 · 日期 ─────────────────────────────────────────── */
const today = computed(() => {
  const d = new Date()
  const week = weekOfYear(d)
  const md = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric' }).format(d)
  const wd = new Intl.DateTimeFormat('zh-CN', { weekday: 'short' }).format(d)
  return `第 ${week} 周 · ${md} ${wd}`
})
function weekOfYear(d: Date): number {
  const start = new Date(d.getFullYear(), 0, 1)
  return Math.ceil(((d.getTime() - start.getTime()) / 86400000 + start.getDay() + 1) / 7)
}

const deckText = computed(() => {
  if (loading.value) return '正在整理今天的桌面…'
  const parts: string[] = []
  if (pendingTopicAll.value.length) parts.push(`${pendingTopicAll.value.length} 个选题等你判断`)
  if (waitingCount.value) parts.push(`${waitingCount.value} 篇等你终审`)
  if (activeWorks.value.length && !waitingCount.value) parts.push(`${activeWorks.value.length} 篇正在推进`)
  if (newLeads.value.length) parts.push(`${newLeads.value.length} 条新线索`)
  return parts.length ? `${parts.join('，')}。` : '桌面是空的：从发现或选题开始。'
})

/* 侧栏「今天」计数 = 真正等你的东西 */
watch(
  () => [pendingTopicAll.value.length, waitingCount.value] as const,
  ([t, w]) => {
    app.todayCount = t + w
  },
  { immediate: true },
)

/* ── 焦点纸页：进行中的作品 > 待判断选题 > 未读线索 ─────────────── */
interface FocusItem {
  key: string
  statusWord: string
  statusCls: 'todo' | 'wait' | 'ok' | 'bad' | 'neutral'
  title: string
  reason: string
  actionLabel: string
  side: string[]
  run: () => void
}

const focusItems = computed<FocusItem[]>(() => {
  const items: FocusItem[] = []
  const waiting = activeWorks.value.filter((w) => w.status === 'WAITING_HUMAN')
  for (const w of waiting) {
    items.push({
      key: `w-${w.id}`,
      statusWord: '待你终审',
      statusCls: 'todo',
      title: `《${w.title}》等你终审`,
      reason: w.reason || w.next_label || '终审检查已跑完，剩下的是由你决定去留。',
      actionLabel: '进入终审',
      side: ['来自 · 创作', `更新 · ${relativeTime(w.updated_at)}`, '预计 · 8 分钟'],
      run: () => void router.push(`/workflows/work_${w.id}`),
    })
  }
  for (const w of activeWorks.value.filter((x) => x.status !== 'WAITING_HUMAN')) {
    items.push({
      key: `w-${w.id}`,
      statusWord: w.status === 'FAILED' ? '需要处理' : '进行中',
      statusCls: w.status === 'FAILED' ? 'bad' : 'neutral',
      title: `继续《${w.title}》`,
      reason: w.reason || w.next_label || '工作流停在下一步，继续即可。',
      actionLabel: '继续创作',
      side: ['来自 · 创作', `更新 · ${relativeTime(w.updated_at)}`, `阶段 · ${w.stage_label}`],
      run: () => void router.push(`/workflows/work_${w.id}`),
    })
  }
  if (pendingTopicAll.value.length) {
    const first = pendingTopicAll.value[0]
    const facts = topicFacts(first)
    items.push({
      key: 'topics',
      statusWord: '待你判断',
      statusCls: 'todo',
      title: `有 ${pendingTopicAll.value.length} 个选题等你判断`,
      reason:
        facts.thesis ||
        first.description ||
        `《${first.title}》证据最全，先定它，另外几条就不会一直悬着。`,
      actionLabel: '去判断',
      side: ['来自 · 选题池', `最新 · ${relativeTime(first.discovered_at)}`, '预计 · 6 分钟'],
      run: () => void router.push('/topics'),
    })
  }
  if (newLeads.value.length) {
    const first = newLeads.value[0]
    items.push({
      key: 'leads',
      statusWord: '新线索',
      statusCls: 'wait',
      title: `有 ${newLeads.value.length} 条新线索待看`,
      reason: `最新一条：${first.title}`,
      actionLabel: '去发现',
      side: ['来自 · 发现', `最新 · ${relativeTime(first.published_at)}`, '预计 · 4 分钟'],
      run: () => void router.push({ path: '/discover', query: { tab: 'hot' } }),
    })
  }
  return items
})

const focusIdx = ref(0)
const focus = computed<FocusItem | null>(() => focusItems.value[focusIdx.value % Math.max(1, focusItems.value.length)] ?? null)
function swapFocus() {
  if (focusItems.value.length < 2) return
  focusIdx.value = (focusIdx.value + 1) % focusItems.value.length
}

/* ── 进行中（最多 2 条紧凑条目） ─────────────────────────────── */
const inProgress = computed(() => activeWorks.value.slice(0, 2))

function workStatusText(work: TodayWork) {
  if (work.status === 'WAITING_HUMAN') return { word: '待你终审', cls: 'todo' as const }
  if (work.status === 'FAILED') return { word: '需要处理', cls: 'bad' as const }
  if (work.status === 'PASSED' || work.stage === 'done') return { word: '已完稿', cls: 'ok' as const }
  return { word: '进行中', cls: 'neutral' as const }
}
function workAction(work: TodayWork) {
  if (work.status === 'WAITING_HUMAN') return '进入终审'
  if (work.status === 'FAILED') return '处理问题'
  return '继续'
}
function openWork(work: TodayWork) {
  void router.push(`/workflows/work_${work.id}`)
}

/* ── 待你处理 Ledger（最多 5 行）：选题 / 线索 ─────────────────── */
type PendingRow = {
  key: string
  kind: string
  title: string
  meta: string
  action: string
  run: () => void
}
const pendingRows = computed<PendingRow[]>(() => {
  const rows: PendingRow[] = []
  for (const t of pendingTopicAll.value.slice(0, 3)) {
    const f = topicFacts(t)
    rows.push({
      key: `t-${t.id}`,
      kind: '选题',
      title: t.title,
      meta: `${f.evidenceCount} 条证据 · ${relativeTime(t.discovered_at)}`,
      action: '去判断',
      run: () => void router.push('/topics'),
    })
  }
  for (const l of newLeads.value.slice(0, 3)) {
    rows.push({
      key: `l-${l.event_id}`,
      kind: '线索',
      title: l.title,
      meta: `${l.source_names?.[0] ?? '热榜'} · ${relativeTime(l.published_at)}`,
      action: '查看',
      run: () => void router.push({ path: '/discover', query: { tab: 'hot', lead: l.event_id } }),
    })
  }
  return rows.slice(0, 5)
})

const doneOpen = ref(false)
const doneRows = computed(() =>
  doneWorks.value.slice(0, 6).map((w) => ({
    key: w.id,
    kind: '完稿',
    title: `《${w.title}》`,
    meta: relativeTime(w.updated_at),
    run: () => openWork(w),
  })),
)

function retryAll() {
  void todayQuery.refetch()
}
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead :eyebrow="today" title="今天" :sub="deckText" display>
          <template #actions>
            <button class="btn btn--text btn--sm" @click="router.push('/topics')">
              全部待办 {{ pendingTopicAll.length + waitingCount }}
            </button>
            <button class="icon-btn" aria-label="更多" @click="app.helpOpen = true">
              <MoreHorizontal :size="16" :stroke-width="1.5" />
            </button>
          </template>
        </PageHead>

        <!-- 排版骨架（首屏加载） -->
        <div v-if="loading" class="focus-wrap">
          <div class="focus-paper">
            <div class="skeleton" style="width: 120px; height: 12px; margin-bottom: 18px" />
            <div class="skeleton" style="width: 62%; height: 30px; margin-bottom: 14px" />
            <div class="skeleton" style="width: 88%; height: 14px; margin-bottom: 8px" />
            <div class="skeleton" style="width: 54%; height: 14px" />
          </div>
          <aside class="focus-side">
            <div class="skeleton" style="height: 12px" />
            <div class="skeleton" style="height: 12px" />
            <div class="skeleton" style="height: 12px" />
          </aside>
        </div>

        <div v-else-if="failed && !focusItems.length" class="state-fail" role="alert">
          <p>没能载入今天的工作台：服务暂时不可用。</p>
          <button class="btn btn--text btn--sm" @click="retryAll">重试</button>
        </div>

        <!-- 空账户：稿纸式起步页 -->
        <div v-else-if="!focusItems.length" class="empty-manuscript">
          <h3>这里还没有今天要做的事</h3>
          <p>导入一批旧稿，或去发现里添加来源，选题与创作就会出现在这张桌面上。</p>
          <div style="margin-top: 16px; display: flex; gap: 10px">
            <button class="btn btn--primary" @click="router.push('/library?import=1')">导入资产</button>
            <button class="btn btn--text" @click="router.push('/discover')">去发现</button>
          </div>
        </div>

        <template v-else>
          <!-- 焦点纸页 -->
          <div v-if="focus" class="focus-wrap">
            <article class="focus-paper">
              <div class="focus-top">
                <span class="sm" :class="`sm--${focus.statusCls}`"><i />{{ focus.statusWord }}</span>
                <span class="mono">01 / {{ String(focusItems.length).padStart(2, '0') }}</span>
              </div>
              <h2 class="focus-title">{{ focus.title }}</h2>
              <p class="focus-reason">{{ focus.reason }}</p>
              <div class="focus-actions">
                <button class="btn btn--primary" @click="focus.run()">{{ focus.actionLabel }}</button>
                <button v-if="focusItems.length > 1" class="btn btn--text" @click="swapFocus">换一个</button>
              </div>
            </article>
            <aside class="focus-side mono">
              <div v-for="s in focus.side" :key="s">{{ s }}</div>
            </aside>
          </div>

          <!-- 进行中 -->
          <section v-if="inProgress.length" class="section" style="margin-top: 40px">
            <div class="sec-head">
              <h2 class="sec-title">进行中</h2>
              <span class="sec-meta">{{ activeWorks.length }} 篇</span>
            </div>
            <div class="sheet-block">
              <div v-for="w in inProgress" :key="w.id" class="row-simple" tabindex="0" @click="openWork(w)" @keydown.enter="openWork(w)">
                <div class="row-main">
                  <div class="entry-title">{{ w.title }}</div>
                  <div class="row-sub">
                    <span class="sm" :class="`sm--${workStatusText(w).cls}`"><i />{{ workStatusText(w).word }}</span>
                    <span class="mono">{{ w.stage_label }} · {{ Math.round(w.progress * 100) }}%</span>
                  </div>
                </div>
                <span class="cell-time">{{ relativeTime(w.updated_at) }}</span>
                <div class="row-action">
                  <button class="btn btn--inline" @click.stop="openWork(w)">{{ workAction(w) }}</button>
                </div>
              </div>
            </div>
          </section>

          <!-- 待你处理 -->
          <section v-if="pendingRows.length" class="section" style="margin-top: 36px">
            <div class="sec-head">
              <h2 class="sec-title">待你处理</h2>
              <button class="btn btn--text btn--sm" style="margin-left: auto" @click="router.push('/topics')">查看全部</button>
            </div>
            <div class="sheet-block">
              <div class="ledger">
                <div class="ledger-head lg-home-pending">
                  <span>类型</span><span>事项</span><span>来源 · 时间</span><span />
                </div>
                <div
                  v-for="row in pendingRows"
                  :key="row.key"
                  class="ledger-row lg-home-pending"
                  tabindex="0"
                  @click="row.run()"
                  @keydown.enter="row.run()"
                >
                  <span class="mono">{{ row.kind }}</span>
                  <div class="row-main"><div class="entry-title">{{ row.title }}</div></div>
                  <span class="cell-time">{{ row.meta }}</span>
                  <div class="row-action">
                    <button class="btn btn--inline" @click.stop="row.run()">{{ row.action }}</button>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <!-- 今日已完成（折叠成一行） -->
          <section v-if="doneRows.length" class="section" style="margin-top: 28px">
            <button class="done-toggle" :aria-expanded="doneOpen" @click="doneOpen = !doneOpen">
              <component :is="doneOpen ? ChevronDown : ChevronRight" :size="14" :stroke-width="1.5" />
              <span>今天完成 {{ doneWorks.length }} 件</span>
            </button>
            <div v-if="doneOpen" class="done-panel" style="margin-top: 8px">
              <div class="sheet-block">
                <div class="ledger">
                  <div v-for="row in doneRows" :key="row.key" class="ledger-row lg-home-pending" @click="row.run()">
                    <span class="mono">{{ row.kind }}</span>
                    <div class="row-main"><div class="entry-title">{{ row.title }}</div></div>
                    <span class="cell-time">{{ row.meta }}</span>
                    <div class="row-action"><span class="sm sm--ok"><i />已完成</span></div>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </template>
      </div>
    </div>
  </section>
</template>
