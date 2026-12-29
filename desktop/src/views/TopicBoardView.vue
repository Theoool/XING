<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { Ban, MoreHorizontal, Search, Trash2 } from 'lucide-vue-next'
import { AnimatePresence, Motion } from 'motion-v'
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import type { EditorialContentType } from '@/api/editorial'
import { deleteTopic, getTopicDecision, getTopicReadiness, listTopics, recommendTopics, rejectTopic, type Topic, type TopicDecision, type TopicReadiness } from '@/api/topics'
import { cancelWork, createWorkFromSelectedTopic, fetchWorkList, startWorkFromTopic } from '@/api/work'
import { queryKeys } from '@/api/queryKeys'
import { createWorkflow } from '@/api/workflows'
import BatchActionBar from '@/components/BatchActionBar.vue'
import BatchCheckBox from '@/components/BatchCheckBox.vue'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import PageHead from '@/components/PageHead.vue'
import { useBatchSelection } from '@/composables/useBatchSelection'
import { setDeskHandlers, clearDeskHandlers } from '@/composables/useDesk'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
import { closeInspector, inspector, openInspector } from '@/composables/useInspector'
import type { BatchActionItem } from '@/lib/batch'
import { runBatchItems } from '@/lib/batch'
import { relativeTime } from '@/lib/format'
import { isTopicCandidate, nextActionLabel, topicDisplayStatus, topicFacts } from '@/lib/workflow'
import { useAppStore } from '@/stores/app'

type Tab = 'todo' | 'active' | 'done' | 'vetoed'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const wsId = computed(() => app.currentWorkspaceId)

const tab = ref<Tab>('todo')
const q = ref('')
const selectedId = ref('')

const topicsQuery = useQuery({
  queryKey: computed(() => queryKeys.topics.board(wsId.value)),
  queryFn: () => listTopics(wsId.value, { limit: 100 }),
  enabled: computed(() => !!wsId.value),
})
const worksQuery = useQuery({
  queryKey: computed(() => queryKeys.works.list(wsId.value)),
  queryFn: () => fetchWorkList(wsId.value),
  enabled: computed(() => !!wsId.value),
})

const topics = computed<Topic[]>(() => topicsQuery.data.value ?? [])
const works = computed(() => worksQuery.data.value ?? [])
const loading = computed(() => topicsQuery.isLoading.value || worksQuery.isLoading.value)

const runFor = (topicId: string) => works.value.find((work) => work.run.topic_id === topicId)?.run ?? null
const runPassed = (topicId: string) => {
  const run = runFor(topicId)
  return !!run && (run.status === 'PASSED' || run.stage === 'done')
}
const runActive = (topicId: string) => {
  const run = runFor(topicId)
  return !!run && (run.status === 'RUNNING' || run.status === 'WAITING_HUMAN' || run.status === 'FAILED')
}

const buckets = computed(() => {
  const filtered = topics.value.filter((topic) => isTopicCandidate(topic))
  return {
    todo: filtered.filter((topic) => ['CANDIDATE', 'RECOMMENDED'].includes(topic.status) && !runFor(topic.id)),
    active: filtered.filter((topic) => topic.status === 'SELECTED' || runActive(topic.id)),
    done: filtered.filter((topic) => topic.status === 'USED' || runPassed(topic.id)),
    vetoed: filtered.filter((topic) => ['REJECTED', 'EXPIRED'].includes(topic.status)),
  }
})

const rows = computed<Topic[]>(() => {
  const base = buckets.value[tab.value]
  const needle = q.value.trim().toLowerCase()
  return needle ? base.filter((t) => `${t.title} ${t.description ?? ''}`.toLowerCase().includes(needle)) : base
})

const selected = computed<Topic | null>(() => topics.value.find((t) => t.id === selectedId.value) ?? null)
const selectedRun = computed(() => (selected.value ? runFor(selected.value.id) : null))
const isSelectable = computed(
  () => !!selected.value && ['CANDIDATE', 'RECOMMENDED'].includes(selected.value.status) && !selectedRun.value,
)
const isSelectedWaiting = computed(() => selected.value?.status === 'SELECTED' && !selectedRun.value)

const readinessQuery = useQuery({
  queryKey: computed(() => queryKeys.topics.readiness(wsId.value, selectedId.value)),
  queryFn: () => getTopicReadiness(wsId.value, selectedId.value),
  enabled: computed(() => !!wsId.value && !!selectedId.value && isSelectable.value),
})
const readiness = computed<TopicReadiness | null>(() => readinessQuery.data.value ?? null)
const decisionQuery = useQuery({
  queryKey: computed(() => queryKeys.topics.decision(wsId.value, selectedId.value)),
  queryFn: () => getTopicDecision(wsId.value, selectedId.value),
  enabled: computed(() => !!wsId.value && !!selectedId.value),
})
const decision = computed<TopicDecision | null>(() => decisionQuery.data.value ?? null)

/* ── 状态词 → 墨点 ────────────────────────────────────────────── */
function smCls(tone: string): 'todo' | 'wait' | 'ok' | 'bad' | 'neutral' {
  if (tone === 'ok') return 'ok'
  if (tone === 'warn') return 'wait'
  if (tone === 'bad') return 'bad'
  if (tone === 'accent') return 'todo'
  return 'neutral'
}
function statusOf(topic: Topic) {
  const st = topicDisplayStatus(topic, runFor(topic.id))
  return { word: st.label, cls: smCls(st.tone), detail: st.detail }
}
function actionOf(topic: Topic) {
  return nextActionLabel(topic, runFor(topic.id))
}

/* ── 动作 ─────────────────────────────────────────────────────── */
const recommendBusy = ref(false)
const deleteBusy = ref(false)
const researchOpen = ref(false)
const researchForm = ref('')
const researchBusy = ref(false)
const selectOpen = ref(false)
const selectForm = ref({ option: '', rationale: '' })
const maxChars = ref<number | null>(null)
const contentType = ref<EditorialContentType>('ARTICLE')
const CONTENT_TYPES: { value: EditorialContentType; label: string }[] = [
  { value: 'ARTICLE', label: '公众号文章（ARTICLE）' },
  { value: 'VIDEO_SCRIPT', label: '口播稿（VIDEO_SCRIPT）' },
  { value: 'POST', label: '短帖（POST）' },
  { value: 'AUDIO', label: '音频稿（AUDIO）' },
  { value: 'DIALOGUE', label: '对话稿（DIALOGUE）' },
  { value: 'OTHER', label: '其他（OTHER）' },
]
const prepareOpen = ref(false)
const prepareBusy = ref(false)
const prepareStatus = ref('')
const rejectOpen = ref(false)
const rejectReason = ref('')
const cancelOpen = ref(false)
const cancelReason = ref('')
const deleteOpen = ref(false)

function invalidate() {
  void queryClient.invalidateQueries({ queryKey: queryKeys.topics.all(wsId.value) })
  void queryClient.invalidateQueries({ queryKey: queryKeys.works.all(wsId.value) })
  void queryClient.invalidateQueries({ queryKey: queryKeys.today(wsId.value) })
}

const selectMutation = useMutation({
  mutationFn: async () => {
    if (!selected.value) throw new Error('没有选中的选题')
    return startWorkFromTopic(wsId.value, selected.value.id, {
      selected_option: selectForm.value.option || selected.value.title,
      rationale: selectForm.value.rationale || '人工判断后选定',
      max_chars: maxChars.value,
      content_type: contentType.value,
    })
  },
  onSuccess: async (detail) => {
    selectOpen.value = false
    invalidate()
    app.toast('已选定，作品进入研究阶段', 'ok')
    await router.push(`/workflows/work_${detail.run.id}`)
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '选定失败', 'bad'),
})

const startMutation = useMutation({
  mutationFn: async () => {
    if (!selected.value) throw new Error('没有选中的选题')
    return createWorkFromSelectedTopic(wsId.value, selected.value.id, maxChars.value, contentType.value)
  },
  onSuccess: async (detail) => {
    invalidate()
    app.toast('作品已开始', 'ok')
    await router.push(`/workflows/work_${detail.run.id}`)
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '启动失败', 'bad'),
})

const cancelMutation = useMutation({
  mutationFn: async () => {
    if (!selectedRun.value) throw new Error('没有进行中的作品')
    return cancelWork(wsId.value, selectedRun.value.id, cancelReason.value || '用户中断创作')
  },
  onSuccess: () => {
    cancelOpen.value = false
    cancelReason.value = ''
    invalidate()
    app.toast('作品已中断，选题保留在「进行中」')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '中断失败', 'bad'),
})

const rejectMutation = useMutation({
  mutationFn: async () => {
    if (!selected.value) throw new Error('没有选中的选题')
    return rejectTopic(wsId.value, selected.value.id, { reason: rejectReason.value || undefined })
  },
  onSuccess: () => {
    rejectOpen.value = false
    rejectReason.value = ''
    closeInspector()
    invalidate()
    app.toast('已否决这条选题', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '操作失败', 'bad'),
})

function primary() {
  if (!selected.value) return
  if (selectedRun.value) return void router.push(`/workflows/work_${selectedRun.value.id}`)
  if (isSelectedWaiting.value) return startMutation.mutate()
  if (isSelectable.value) return openSelect()
}

const primaryText = computed(() => {
  if (!selected.value) return ''
  if (selectedRun.value) {
    if (selectedRun.value.status === 'PASSED') return '查看成稿'
    if (selectedRun.value.status === 'CANCELLED') return '处理中断'
    return '继续创作'
  }
  if (isSelectedWaiting.value) return '开始创作'
  return readiness.value?.can_select ? '选定并开始创作' : '先补调研'
})

function openSelect() {
  if (!selected.value) return
  if (!readiness.value || !readiness.value.can_select) {
    prepareOpen.value = true
    return
  }
  selectForm.value = { option: selected.value.title, rationale: '' }
  const briefType = (selected.value.brief ?? {}).content_type
  contentType.value =
    typeof briefType === 'string' && CONTENT_TYPES.some((item) => item.value === briefType)
      ? (briefType as EditorialContentType)
      : 'ARTICLE'
  selectOpen.value = true
}

function openWorkflow() {
  if (!selected.value) return
  if (selectedRun.value) return void router.push(`/workflows/work_${selectedRun.value.id}`)
  if (selected.value.seed_task_id) return void router.push(`/workflows/seed_${selected.value.seed_task_id}`)
  void router.push(`/workflows/topic_${selected.value.id}`)
}

async function prepareTopic() {
  if (!selected.value || prepareBusy.value) return
  prepareBusy.value = true
  prepareStatus.value = '正在创建调研工作流…'
  try {
    const queue = await import('@/api/recipes-tasks').then((api) => api.getQueueStatus(wsId.value)).catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    const result = await createWorkflow(wsId.value, {
      seed_type: selected.value.primary_event_id ? 'event' : 'direction',
      ...(selected.value.primary_event_id ? { event_id: selected.value.primary_event_id } : { direction: selected.value.title }),
    } as { seed_type: 'event'; event_id: string } | { seed_type: 'direction'; direction: string })
    prepareOpen.value = false
    invalidate()
    app.toast('调研工作流已开始', 'ok')
    await router.push(`/workflows/${result.workflow_id}`)
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '调研失败', 'bad')
  } finally {
    prepareBusy.value = false
    prepareStatus.value = ''
  }
}

async function startResearch() {
  if (!researchForm.value.trim() || researchBusy.value) return
  researchBusy.value = true
  try {
    const queue = await import('@/api/recipes-tasks').then((api) => api.getQueueStatus(wsId.value)).catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    const result = await createWorkflow(wsId.value, { seed_type: 'direction', direction: researchForm.value.trim() })
    researchOpen.value = false
    researchForm.value = ''
    invalidate()
    app.toast('调研工作流已开始', 'ok')
    await router.push(`/workflows/${result.workflow_id}`)
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '调研失败', 'bad')
  } finally {
    researchBusy.value = false
  }
}

async function recommendNow() {
  if (recommendBusy.value) return
  recommendBusy.value = true
  try {
    const result = await recommendTopics(wsId.value, { limit: 10, lookback_days: 14 })
    invalidate()
    app.toast(result.length ? `已推荐 ${result.length} 条候选` : '没有找到新的可推荐事件', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '推荐失败', 'bad')
  } finally {
    recommendBusy.value = false
  }
}

async function removeSelected() {
  if (!selected.value || deleteBusy.value) return
  deleteBusy.value = true
  try {
    await deleteTopic(wsId.value, selected.value.id)
    selectedId.value = ''
    closeInspector()
    invalidate()
    app.toast('选题已删除', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '删除失败', 'bad')
  } finally {
    deleteBusy.value = false
    deleteOpen.value = false
  }
}

/* ── 旁批检查器：点行打开，不离开列表 ─────────────────────────── */
function buildInspector(topic: Topic) {
  const facts = topicFacts(topic)
  const st = statusOf(topic)
  const run = runFor(topic.id)
  const sections: { label: string; text?: string }[] = []
  sections.push({ label: '摘要', text: facts.thesis || topic.description || '还没有形成一句判断。' })
  if (facts.angle) sections.push({ label: '角度', text: facts.angle })
  if (facts.audience) sections.push({ label: '目标读者', text: facts.audience })
  if (facts.whyNow) sections.push({ label: '为什么是现在', text: facts.whyNow })
  sections.push({
    label: `依据 · 证据 ${facts.evidenceCount} 条 · 立场 ${facts.stanceCount} 个`,
    text: facts.evidenceCount ? `调研已汇总 ${facts.evidenceCount} 条证据，覆盖 ${facts.stanceCount} 个立场。` : '还没有证据：先用调研工作流补齐。',
  })
  if (decision.value?.rationale) sections.push({ label: '判断记录', text: decision.value.rationale })
  sections.push({ label: '状态', text: `${st.word} · ${st.detail}` })

  openInspector({
    id: topic.id,
    kicker: '选题 · 检查器',
    title: topic.title,
    statusWord: st.word,
    statusCls: st.cls,
    meta: `更新 ${relativeTime(topic.discovered_at)} · ${run ? run.stage_label : '未开始创作'}`,
    sections,
    actions: [
      { label: primaryText.value || actionOf(topic), kind: 'inline', kbd: '1', run: () => primary() },
      ...(topic.status === 'REJECTED' || topic.status === 'EXPIRED'
        ? []
        : [{ label: '否决', kind: 'text' as const, kbd: '2', run: () => (rejectOpen.value = true) }]),
      { label: '调研工作流', kind: 'text', run: () => openWorkflow() },
      ...(run && runActive(topic.id) ? [{ label: '中断作品', kind: 'text' as const, run: () => (cancelOpen.value = true) }] : []),
    ],
  })
}

let urlSyncing = false

/** 检查器的选中态写进 URL（?item=），刷新 / 深链 / 浏览器后退都能还原同一个视图。 */
function setItemQuery(id: string | null) {
  const cur = typeof route.query.item === 'string' ? route.query.item : ''
  if ((id ?? '') === cur && !route.params.id) return
  urlSyncing = true
  const q: Record<string, string> = {}
  for (const [k, v] of Object.entries(route.query)) if (typeof v === 'string') q[k] = v
  if (id) q.item = id
  else delete q.item
  void router.replace({ path: '/topics', query: q }).finally(() => {
    urlSyncing = false
  })
}

function pick(topic: Topic, syncUrl = true) {
  selectedId.value = topic.id
  buildInspector(topic)
  if (syncUrl) setItemQuery(topic.id)
}

function openFromUrl() {
  const fromParam = typeof route.params.id === 'string' ? route.params.id : ''
  const fromQuery = typeof route.query.item === 'string' ? route.query.item : ''
  const id = fromParam || fromQuery
  if (!id) return
  const t = topics.value.find((x) => x.id === id)
  if (t && inspector.value?.id !== t.id) pick(t, fromParam !== '')
}

/** 命令面板「新建选题」带来的 ?new=1：打开新建浮弹，清掉参数避免刷新重复弹。 */
function openNewFromQuery() {
  if (route.query.new !== '1') return
  researchOpen.value = true
  const { new: _n, ...rest } = route.query
  void router.replace({ query: rest })
}

// 选中项的数据变化（例如刚做完判断）时，刷新型检查器内容。
const status = computed(() => (selected.value ? statusOf(selected.value) : null))

watch(
  () => [selectedId.value, status.value?.word, primaryText.value] as const,
  () => {
    if (inspector.value && selected.value && inspector.value.id === selected.value.id) buildInspector(selected.value)
  },
)

// 数据到达后回填深链（刷新页面时 topics 是异步来的）
watch(topics, () => {
  if (!inspector.value) openFromUrl()
})

watch(
  () => [route.params.id, route.query.item] as const,
  () => {
    if (!urlSyncing) openFromUrl()
  },
)

watch(
  () => inspector.value,
  (v) => {
    if (!v) {
      selectedId.value = ''
      if (route.query.item) setItemQuery(null)
    }
  },
)

/* ── 批量动作：勾选当前可见选题后，由共用操作条发起 ─────────────── */
const batch = useBatchSelection(rows)
const {
  selectedIds,
  selectedRows,
  selectedCount,
  allSelected,
  someSelected,
  isSelected,
  toggle: toggleBatch,
  toggleAll: toggleBatchAll,
  clear: clearBatchSelection,
} = batch
const batchBusy = ref<'REJECT' | 'DELETE' | ''>('')
const batchActions = computed<BatchActionItem[]>(() => [
  { key: 'REJECT', label: '否决', icon: Ban, disabled: Boolean(batchBusy.value) },
  { key: 'DELETE', label: '删除', icon: Trash2, danger: true, disabled: Boolean(batchBusy.value) },
])

function onBatchAction(key: string) {
  if (key === 'REJECT') void batchReject()
  else if (key === 'DELETE') void batchDelete()
}

async function batchReject() {
  if (batchBusy.value) return
  const list = selectedRows.value.filter((topic) => topic.status !== 'REJECTED')
  if (!list.length) {
    app.toast('选中的选题已经否决', 'ok')
    return
  }
  const ok = await app.confirm({
    title: `否决 ${list.length} 条选题`,
    body: '它们会移到「已否决」，之后仍可以在那一栏恢复。',
    confirmText: '否决',
  })
  if (!ok) return
  batchBusy.value = 'REJECT'
  try {
    const out = await runBatchItems(list, (topic) =>
      rejectTopic(wsId.value, topic.id, { reason: '批量否决' }),
    )
    clearBatchSelection()
    invalidate()
    app.toast(
      out.failed
        ? `已否决 ${out.succeeded} 条，${out.failed} 条失败`
        : `已否决 ${out.succeeded} 条`,
      out.failed ? 'bad' : 'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '批量否决失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

async function batchDelete() {
  if (batchBusy.value) return
  const list = [...selectedRows.value]
  if (!list.length) return
  const ok = await app.confirm({
    title: `删除 ${list.length} 条选题`,
    body: '删除后不可恢复；已选定或写作中的选题会被跳过。',
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  batchBusy.value = 'DELETE'
  try {
    const out = await runBatchItems(list, (topic) => deleteTopic(wsId.value, topic.id))
    clearBatchSelection()
    invalidate()
    app.toast(
      out.failed
        ? `已删除 ${out.succeeded} 条，${out.failed} 条被跳过`
        : `已删除 ${out.succeeded} 条`,
      out.failed ? 'bad' : 'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '批量删除失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

function registerDesk() {
  setDeskHandlers({
    open: (id) => {
      const t = topics.value.find((x) => x.id === id)
      if (t) pick(t)
    },
    advance: (id) => {
      const t = topics.value.find((x) => x.id === id)
      if (t) {
        selectTopicOnly(t)
        primary()
      }
    },
    veto: (id) => {
      const t = topics.value.find((x) => x.id === id)
      if (t && t.status !== 'REJECTED') {
        selectTopicOnly(t)
        rejectOpen.value = true
      }
    },
    toggleCheck: (id) => toggleBatch(id),
    checkedCount: () => selectedCount.value,
    clearChecks: () => clearBatchSelection(),
  })
}

function releaseDesk() {
  clearDeskHandlers()
  clearBatchSelection()
}

onMounted(() => {
  openFromUrl()
  openNewFromQuery()
  registerDesk()
})
watch(() => route.query.new, openNewFromQuery)
// 页面被缓存：离开时交还桌面处理器与勾选，回到本页时重新登记并刷新数据。
onActivated(registerDesk)
onDeactivated(releaseDesk)
onBeforeUnmount(releaseDesk)
useActivateRefresh(() => {
  void topicsQuery.refetch()
  void worksQuery.refetch()
})

function selectTopicOnly(t: Topic) {
  selectedId.value = t.id
}
const TABS: { key: Tab; label: string }[] = [
  { key: 'todo', label: '待判断' },
  { key: 'active', label: '进行中' },
  { key: 'done', label: '已完稿' },
  { key: 'vetoed', label: '已否决' },
]
/* BaseTabs 的 items 带计数；tab 仍是窄类型，这里做一次转换。 */
const tabItems = computed(() =>
  TABS.map((t) => ({ value: t.key, label: t.label, count: buckets.value[t.key].length })),
)
const tabValue = computed({
  get: () => tab.value,
  set: (value: string) => {
    if (TABS.some((t) => t.key === value)) tab.value = value as Tab
  },
})
const contentTypeValue = computed({
  get: () => contentType.value,
  set: (value: string) => {
    const hit = CONTENT_TYPES.find((item) => item.value === value)
    if (hit) contentType.value = hit.value
  },
})
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead
          eyebrow="栏目 / 判断"
          title="选题"
          :sub="`${buckets.todo.length} 个等你判断，${buckets.active.length} 个正在推进，${buckets.done.length} 个已完稿。`"
        >
          <template #actions>
            <button class="btn btn--text btn--sm" @click="router.push('/topics/ledger')">选题账本</button>
            <button class="btn btn--text btn--sm" :disabled="recommendBusy" @click="recommendNow">推荐选题</button>
            <button class="btn btn--primary" @click="researchOpen = true">新建选题</button>
          </template>
        </PageHead>

        <BaseTabs v-model="tabValue" :items="tabItems" aria-label="选题分组">
          <template #right>
            <div class="tabs-right">
              <span class="keys-hint">J/K 选择 · Enter 打开 · 1 推进 · 2 否决</span>
            </div>
          </template>
        </BaseTabs>

        <div class="query">
          <label class="search">
            <Search :size="14" :stroke-width="1.5" style="color: var(--ink-3); flex: none" />
            <input v-model="q" data-search placeholder="搜索标题、线索或资产…" />
            <span class="kbd">/</span>
          </label>
          <div class="query-right">
            <button v-if="q" class="btn btn--text btn--sm" @click="q = ''">清除</button>
          </div>
        </div>

        <BatchActionBar
          class="topics-batch"
          :selected-count="selectedIds.length"
          :visible-count="rows.length"
          :all-selected="allSelected"
          :actions="batchActions"
          unit="条选题"
          label="选题批量操作"
          @action="onBatchAction"
          @toggle-all="toggleBatchAll"
          @clear="clearBatchSelection"
        />

        <div class="sheet-block">
          <div v-if="loading" class="state-stack">
            <div v-for="i in 5" :key="i" class="state-row">
              <span class="state-line" :style="{ width: `${70 - i * 5}%` }" />
              <span class="state-line state-line--sub" :style="{ width: `${30 + i * 4}%` }" />
            </div>
          </div>

          <div v-else-if="!rows.length" class="empty-manuscript">
            <h3>{{ q ? '没有符合条件的选题' : tab === 'todo' ? '还没有等你判断的选题' : '这一栏还是空的' }}</h3>
            <p v-if="q">换个关键词，或清除筛选看全部。</p>
            <p v-else-if="tab === 'todo'">从发现页把值得写的线索存成选题，或直接输入一个方向开始调研。</p>
            <p v-else>判断过的选题会留在这里，方便回头复盘。</p>
            <div style="margin-top: var(--s3-5)">
              <button v-if="q" class="btn btn--text" @click="q = ''">清除筛选</button>
              <button v-else class="btn btn--primary" @click="researchOpen = true">新建选题</button>
            </div>
          </div>

          <div v-else class="ledger">
            <div class="ledger-head lg-topics">
              <BatchCheckBox
                :checked="allSelected"
                :indeterminate="someSelected"
                label="全选当前选题"
                @toggle="toggleBatchAll"
              />
              <span>标题</span>
              <span>证据</span>
              <span>状态</span>
              <span>更新时间</span>
              <span />
            </div>
            <!-- 选题列表可能上百行：只给「退出」和补位加动效（不做逐行 initial 入场），
                 筛选/删掉一条时被移除的行淡出、其余行顺滑上移。 -->
            <AnimatePresence>
              <Motion
                v-for="topic in rows"
                :key="topic.id"
                as="div"
                layout
                class="ledger-row lg-topics"
                :class="{ selected: selectedId === topic.id, 'is-checked': isSelected(topic.id) }"
                :data-row-id="topic.id"
                tabindex="0"
                :exit="{ opacity: 0, transition: { duration: 0.16, ease: [0.4, 0, 1, 1] } }"
                @click="pick(topic)"
                @keydown.enter="pick(topic)"
              >
                <span class="row-chk" :class="{ 'is-on': isSelected(topic.id) }">
                  <BatchCheckBox
                    :checked="isSelected(topic.id)"
                    :label="`选择 ${topic.title}`"
                    @toggle="toggleBatch(topic.id)"
                  />
                </span>
                <div class="row-main">
                  <div class="entry-title clamp-2">{{ topic.title }}</div>
                  <div class="entry-sub clamp-2">
                    {{ topicFacts(topic).thesis || topic.description || '还没有形成一句判断' }}
                  </div>
                </div>
                <span class="cell-13">{{ topicFacts(topic).evidenceCount }} 条</span>
                <span class="sm" :class="`sm--${statusOf(topic).cls}`"><i />{{ statusOf(topic).word }}</span>
                <span class="cell-time">{{ relativeTime(topic.discovered_at) }}</span>
                <div class="row-action">
                  <button class="btn btn--inline" @click.stop="pick(topic)">{{ actionOf(topic) }}</button>
                  <button class="row-more" aria-label="更多" @click.stop="pick(topic)">
                    <MoreHorizontal :size="16" :stroke-width="1.5" />
                  </button>
                </div>
              </Motion>
            </AnimatePresence>
          </div>
        </div>
      </div>
    </div>

    <!-- 新建选题（方向） -->
    <BaseModal :open="researchOpen" title="新建选题" subtitle="输入一个方向，系统会先做调研再给出候选。" :width="620" @close="researchOpen = false">
      <div class="field">
        <label class="field__label">方向</label>
        <textarea
          v-model="researchForm"
          class="textarea"
          rows="4"
          placeholder="例如：AI 产品为什么用不起来——从采用成本切入"
          @keydown.meta.enter.prevent="startResearch"
          @keydown.ctrl.enter.prevent="startResearch"
        />
        <div class="field__hint">开始后会进入调研工作流；没有 worker 在线时会提示而不是静默排队。</div>
      </div>
      <template #footer>
        <button class="btn btn--text" @click="researchOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="researchBusy || !researchForm.trim()" @click="startResearch">
          {{ researchBusy ? '正在创建…' : '开始调研' }}
        </button>
      </template>
    </BaseModal>

    <!-- 选定并开始创作 -->
    <BaseModal :open="selectOpen" title="选定并开始创作" :subtitle="selected?.title" :width="620" @close="selectOpen = false">
      <div class="field">
        <label class="field__label">选定角度</label>
        <input v-model="selectForm.option" class="input" />
      </div>
      <div class="field" style="margin-top: var(--s4)">
        <label class="field__label">判断理由</label>
        <textarea v-model="selectForm.rationale" class="textarea" rows="3" placeholder="为什么写这条、给谁看、凭什么是你写" />
      </div>
      <div class="field" style="margin-top: var(--s4)">
        <label class="field__label">目标字数</label>
        <input v-model.number="maxChars" type="number" class="input" style="max-width: 180px" placeholder="例如 3000" />
      </div>
      <div class="field" style="margin-top: var(--s4)">
        <label class="field__label">体裁</label>
        <BaseSelect
          v-model="contentTypeValue"
          :options="CONTENT_TYPES"
          width="260px"
          aria-label="体裁"
        />
        <div class="field__hint">决定写作的篇幅档位：文章 1400–2600 字，口播稿 500–1000 字，短帖 200–500 字。</div>
      </div>
      <template #footer>
        <button class="btn btn--text" @click="selectOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="selectMutation.isPending.value" @click="selectMutation.mutate()">
          {{ selectMutation.isPending.value ? '正在开始…' : '选定并开始' }}
        </button>
      </template>
    </BaseModal>

    <!-- 先补调研 -->
    <BaseModal :open="prepareOpen" title="先补一次调研" subtitle="这条选题还缺证据，先跑调研工作流再判断。" :width="480" @close="prepareOpen = false">
      <p style="font-size: var(--text-body); line-height: 1.75; color: var(--ink-2)">
        {{ prepareStatus || '调研会重新检索线索与资产，完成后回到这里判断。' }}
      </p>
      <template #footer>
        <button class="btn btn--text" @click="prepareOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="prepareBusy" @click="prepareTopic">
          {{ prepareBusy ? '正在创建…' : '开始调研' }}
        </button>
      </template>
    </BaseModal>

    <!-- 否决（需要理由） -->
    <BaseModal :open="rejectOpen" title="否决这条选题" :subtitle="selected?.title" :width="480" @close="rejectOpen = false">
      <div class="field">
        <label class="field__label">理由 <span class="field__hint">（可选，用于以后复盘）</span></label>
        <textarea v-model="rejectReason" class="textarea" rows="3" placeholder="例如：与栏目定位重合度低" />
      </div>
      <template #footer>
        <button class="btn btn--text" @click="rejectOpen = false">取消</button>
        <button class="btn btn--danger-solid" :disabled="rejectMutation.isPending.value" @click="rejectMutation.mutate()">
          {{ rejectMutation.isPending.value ? '正在否决…' : '否决并说明' }}
        </button>
      </template>
    </BaseModal>

    <!-- 中断作品 -->
    <BaseModal :open="cancelOpen" title="中断这部作品" subtitle="选题会保留在「进行中」，可以重新开始。" :width="480" @close="cancelOpen = false">
      <div class="field">
        <label class="field__label">原因</label>
        <textarea v-model="cancelReason" class="textarea" rows="3" placeholder="例如：选题方向需要调整" />
      </div>
      <template #footer>
        <button class="btn btn--text" @click="cancelOpen = false">取消</button>
        <button class="btn btn--danger-solid" :disabled="cancelMutation.isPending.value" @click="cancelMutation.mutate()">
          {{ cancelMutation.isPending.value ? '正在中断…' : '中断作品' }}
        </button>
      </template>
    </BaseModal>

    <ConfirmDialog
      :open="deleteOpen"
      title="删除这条选题"
      :body="`删除「${selected?.title ?? ''}」后不可恢复；已选定或写作中的选题不能删除。`"
      confirm-text="删除"
      danger
      :on-confirm="removeSelected"
      @close="deleteOpen = false"
    />
  </section>
</template>

<style scoped>
.state-stack { display: grid; gap: 0; }
.state-row { padding: var(--s3-5) 0; border-top: 1px solid var(--rule); display: grid; gap: var(--s2); }
.state-line { display: block; height: 10px; background: var(--sheet-2); animation: breathe2 2.4s ease-in-out infinite; }
.state-line--sub { height: 8px; opacity: 0.7; }

.topics-batch { margin-bottom: var(--s3-5); }
</style>
