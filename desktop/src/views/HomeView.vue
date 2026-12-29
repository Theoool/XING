<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { ChevronDown, ChevronRight } from 'lucide-vue-next'
import { AnimatePresence, Motion } from 'motion-v'
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import type { Lead } from '@/api/types'
import { fetchToday, type TodayWork } from '@/api/today'
import { queryKeys } from '@/api/queryKeys'
import BaseTabs from '@/components/BaseTabs.vue'
import PageHead from '@/components/PageHead.vue'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
import { clearDeskHandlers, setDeskHandlers } from '@/composables/useDesk'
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

/** 等你的：待终审作品 + 待判断选题（焦点池与「待你处理」共用这一批，不混入线索）。 */
const waitingWorks = computed(() =>
  works.value
    .filter((work) => work.status === 'WAITING_HUMAN')
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)),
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
const runningWorks = computed(() =>
  activeWorks.value.filter((work) => work.status !== 'WAITING_HUMAN'),
)
const doneWorks = computed(() =>
  works.value
    .filter((work) => work.status === 'PASSED' || work.stage === 'done')
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at)),
)
const waitingCount = computed(() => waitingWorks.value.length)
const topicsWithWorks = computed(() => new Set(works.value.map((work) => work.topic_id).filter(Boolean)))
const pendingTopicAll = computed(() =>
  topics.value.filter(
    (topic) =>
      isTopicCandidate(topic) &&
      ['CANDIDATE', 'RECOMMENDED'].includes(topic.status) &&
      !topicsWithWorks.value.has(topic.id),
  ),
)

/* 全页唯一总数：待终审 + 待判断选题 + 新线索；侧栏徽标、刊头、页签都读它。 */
const todoTotal = computed(
  () => waitingCount.value + pendingTopicAll.value.length + newLeads.value.length,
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
  if (waitingCount.value) parts.push(`${waitingCount.value} 篇等你终审`)
  if (pendingTopicAll.value.length) parts.push(`${pendingTopicAll.value.length} 个选题等你判断`)
  if (newLeads.value.length) parts.push(`${newLeads.value.length} 条新线索`)
  return parts.length ? parts.join('，') : '桌面是空的：从发现或选题开始。'
})

/* 侧栏「今天」徽标 = 同一个总数。 */
watch(
  todoTotal,
  (n) => {
    app.todayCount = n
  },
  { immediate: true },
)

/* ── 焦点纸页：只从「等你的」里轮转（待终审 → 待判断选题），不再混入线索 ── */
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

/** 把后端 reason 里的内部代号（G1…G9）去掉，只留人话。 */
function humanReason(raw: string | null | undefined, fallback: string): string {
  const text = (raw ?? '').replace(/\bG\d+\b\s*/g, '').trim()
  return text || fallback
}

const focusItems = computed<FocusItem[]>(() => {
  const items: FocusItem[] = []
  for (const w of waitingWorks.value) {
    items.push({
      key: `w-${w.id}`,
      statusWord: '待你终审',
      statusCls: 'todo',
      title: `《${w.title}》等你终审`,
      reason: humanReason(w.reason || w.next_label, '终审检查已跑完，剩下的是由你决定去留。'),
      actionLabel: '进入终审',
      side: ['来自 · 创作', `更新 · ${relativeTime(w.updated_at)}`],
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
      side: ['来自 · 选题池', `最新 · ${relativeTime(first.discovered_at)}`],
      run: () => void router.push('/topics'),
    })
  }
  return items
})

const focusIdx = ref(0)
const focus = computed<FocusItem | null>(
  () => focusItems.value[focusIdx.value % Math.max(1, focusItems.value.length)] ?? null,
)
function swapFocus() {
  if (focusItems.value.length < 2) return
  focusIdx.value = (focusIdx.value + 1) % focusItems.value.length
}

/* ── 待你处理：全页唯一列表，四个分组页签 ─────────────────────────
   分组：全部 / 终审 / 选题 / 线索。每行 = 类型 | 标题 | 时间 | 唯一动作。 */
type PendingGroup = 'all' | 'review' | 'topics' | 'leads'
const pendingGroup = ref<PendingGroup>('all')

const pendingGroupItems = computed(() => [
  { value: 'all', label: `全部 ${todoTotal.value}` },
  { value: 'review', label: `终审 ${waitingCount.value}` },
  { value: 'topics', label: `选题 ${pendingTopicAll.value.length}` },
  { value: 'leads', label: `线索 ${newLeads.value.length}` },
])

type PendingRow = {
  /** 桌面键盘（J/K/Enter）用的行 id，与 data-row-id 对应；等于 key。 */
  id: string
  key: string
  group: Exclude<PendingGroup, 'all'>
  kind: string
  title: string
  time: string
  action: string
  run: () => void
}

const pendingRowsAll = computed<PendingRow[]>(() => {
  const rows: PendingRow[] = []
  for (const w of waitingWorks.value) {
    rows.push({
      id: `w-${w.id}`,
      key: `w-${w.id}`,
      group: 'review',
      kind: '终审',
      title: w.title,
      time: relativeTime(w.updated_at),
      action: '进入终审',
      run: () => void router.push(`/workflows/work_${w.id}`),
    })
  }
  for (const t of pendingTopicAll.value) {
    const f = topicFacts(t)
    rows.push({
      id: `t-${t.id}`,
      key: `t-${t.id}`,
      group: 'topics',
      kind: '选题',
      title: t.title,
      time: `${f.evidenceCount} 条证据 · ${relativeTime(t.discovered_at)}`,
      action: '去判断',
      run: () => void router.push('/topics'),
    })
  }
  for (const l of newLeads.value) {
    rows.push({
      id: `l-${l.event_id}`,
      key: `l-${l.event_id}`,
      group: 'leads',
      kind: '线索',
      title: l.title,
      time: `${l.source_names?.[0] ?? '热榜'} · ${relativeTime(l.published_at)}`,
      action: '查看',
      run: () => void router.push({ path: '/discover', query: { tab: 'hot', lead: l.event_id } }),
    })
  }
  return rows
})

const pendingRows = computed<PendingRow[]>(() => {
  const rows =
    pendingGroup.value === 'all'
      ? pendingRowsAll.value
      : pendingRowsAll.value.filter((row) => row.group === pendingGroup.value)
  return rows.slice(0, 8)
})

/* ── 折叠行：后台在跑 / 今天完成 ──────────────────────────────── */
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
const runningOpen = ref(false)
const runningRows = computed(() =>
  runningWorks.value.slice(0, 6).map((w) => ({
    key: w.id,
    title: w.title,
    word: w.status === 'FAILED' ? '需要处理' : w.status === 'RUNNING' ? '进行中' : '排队中',
    cls: w.status === 'FAILED' ? ('bad' as const) : ('neutral' as const),
    meta: `${w.stage_label} · ${Math.round(w.progress * 100)}%`,
    time: relativeTime(w.updated_at),
    action: w.status === 'FAILED' ? '处理问题' : '继续',
    run: () => openWork(w),
  })),
)

function openWork(work: TodayWork) {
  void router.push(`/workflows/work_${work.id}`)
}

function retryAll() {
  void todayQuery.refetch()
}

/* ── 桌面键盘：J/K 选行、Enter 打开、Esc 清选 —— 与选题 / 资产 / 创作同一套 useDesk 语法 ── */
function registerDesk() {
  setDeskHandlers({
    open: (id) => pendingRowsAll.value.find((row) => row.id === id)?.run(),
    // 今天页没有批量动作（待办行各走各的），X 键不产生勾选。
    noBatch: true,
  })
}

function releaseDesk() {
  clearDeskHandlers()
}

onMounted(registerDesk)
// 页面被缓存：离开时交还桌面处理器，回到本页时重新登记。
onActivated(registerDesk)
onDeactivated(releaseDesk)
onBeforeUnmount(releaseDesk)
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead :eyebrow="today" title="今天" :sub="deckText" display>
          <template #actions>
            <button
              class="btn btn--text btn--sm"
              :disabled="!todoTotal"
              @click="router.push('/topics')"
            >
              全部待办
            </button>
          </template>
        </PageHead>

        <!-- 排版骨架（首屏加载） -->
        <div v-if="loading" class="focus-wrap">
          <div class="focus-paper">
            <div class="skeleton" style="width: 120px; height: 12px; margin-bottom: var(--s4-5)" />
            <div class="skeleton" style="width: 62%; height: 30px; margin-bottom: var(--s3-5)" />
            <div class="skeleton" style="width: 88%; height: 14px; margin-bottom: var(--s2)" />
            <div class="skeleton" style="width: 54%; height: 14px" />
          </div>
          <aside class="focus-side">
            <div class="skeleton" style="height: 12px" />
            <div class="skeleton" style="height: 12px" />
          </aside>
        </div>

        <div v-else-if="failed && !focusItems.length" class="state-fail" role="alert">
          <p>没能载入今天的工作台：服务暂时不可用。</p>
          <button class="btn btn--text btn--sm" @click="retryAll">重试</button>
        </div>

        <!-- 空账户：稿纸式起步页 -->
        <div v-else-if="!todoTotal" class="empty-manuscript">
          <h3>这里还没有今天要做的事</h3>
          <p>导入一批旧稿，或去发现里添加来源，选题与创作就会出现在这张桌面上。</p>
          <div style="margin-top: var(--s4); display: flex; gap: var(--s2-5)">
            <button class="btn btn--primary" @click="router.push('/library?import=1')">导入资产</button>
            <button class="btn btn--text" @click="router.push('/discover')">去发现</button>
          </div>
        </div>

        <template v-else>
          <!-- 焦点纸页：只从「等你的」里轮转 -->
          <div v-if="focus" class="focus-wrap">
            <article class="focus-paper">
              <div class="focus-top">
                <span class="sm" :class="`sm--${focus.statusCls}`"><i />{{ focus.statusWord }}</span>
                <span class="mono">
                  {{ String(focusIdx + 1).padStart(2, '0') }} / {{ String(focusItems.length).padStart(2, '0') }}
                </span>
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

          <!-- 待你处理：全页唯一列表 -->
          <section v-if="pendingRowsAll.length" class="section" style="margin-top: var(--s9)">
            <div class="sec-head">
              <h2 class="sec-title">待你处理</h2>
              <span class="sec-meta">{{ todoTotal }}</span>
              <button
                class="btn btn--text btn--sm"
                style="margin-left: auto"
                @click="router.push('/topics')"
              >
                查看全部
              </button>
            </div>
            <BaseTabs
              v-model="pendingGroup"
              :items="pendingGroupItems"
              aria-label="待你处理分组"
              variant="seg"
            />
            <div class="sheet-block">
              <div class="ledger">
                <div class="ledger-head lg-home-pending">
                  <span>类型</span><span>事项</span><span>时间</span><span />
                </div>
                <!-- 待办列表：做完一件事就从这一栏消失，所以让进出的行淡入淡出，
                     其余行由 motion-v 的 layout 顺滑补位（行数很少，逐行动画没有性能顾虑）。 -->
                <AnimatePresence>
                  <Motion
                    v-for="row in pendingRows"
                    :key="row.key"
                    as="div"
                    layout
                    class="ledger-row lg-home-pending"
                    :data-row-id="row.id"
                    tabindex="0"
                    :initial="{ opacity: 0, y: 4 }"
                    :animate="{ opacity: 1, y: 0, transition: { duration: 0.2, ease: [0.2, 0.8, 0.2, 1] } }"
                    :exit="{ opacity: 0, y: -4, transition: { duration: 0.16, ease: [0.4, 0, 1, 1] } }"
                    @click="row.run()"
                    @keydown.enter="row.run()"
                  >
                    <span class="mono">{{ row.kind }}</span>
                    <div class="row-main"><div class="entry-title">{{ row.title }}</div></div>
                    <span class="cell-time">{{ row.time }}</span>
                    <div class="row-action">
                      <button class="btn btn--inline" @click.stop="row.run()">{{ row.action }}</button>
                    </div>
                  </Motion>
                </AnimatePresence>
                <p v-if="!pendingRows.length" class="mono" style="padding: var(--s5) 0">
                  这一组暂时是空的。
                </p>
              </div>
            </div>
          </section>

          <!-- 折叠行：后台在跑 / 今天完成 -->
          <section v-if="runningRows.length || doneRows.length" class="section" style="margin-top: var(--s7)">
            <template v-if="runningRows.length">
              <button class="done-toggle" :aria-expanded="runningOpen" @click="runningOpen = !runningOpen">
                <component :is="runningOpen ? ChevronDown : ChevronRight" :size="14" :stroke-width="1.5" />
                <span>后台在跑 {{ runningWorks.length }} 篇</span>
              </button>
              <div v-if="runningOpen" class="done-panel" style="margin-top: var(--s2)">
                <div class="sheet-block">
                  <div class="ledger">
                    <div v-for="row in runningRows" :key="row.key" class="ledger-row lg-home-pending" @click="row.run()">
                      <span class="sm" :class="`sm--${row.cls}`"><i />{{ row.word }}</span>
                      <div class="row-main"><div class="entry-title">{{ row.title }}</div></div>
                      <span class="cell-time">{{ row.time }}</span>
                      <div class="row-action"><button class="btn btn--inline" @click.stop="row.run()">{{ row.action }}</button></div>
                    </div>
                  </div>
                </div>
              </div>
            </template>

            <template v-if="doneRows.length">
              <button class="done-toggle" :aria-expanded="doneOpen" @click="doneOpen = !doneOpen">
                <component :is="doneOpen ? ChevronDown : ChevronRight" :size="14" :stroke-width="1.5" />
                <span>今天完成 {{ doneWorks.length }} 件</span>
              </button>
              <div v-if="doneOpen" class="done-panel" style="margin-top: var(--s2)">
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
            </template>
          </section>
        </template>
      </div>
    </div>
  </section>
</template>
