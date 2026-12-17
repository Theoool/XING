<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowLeft,
  ArrowRight,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-vue-next'
import { NButton, NEmpty, NInput, NInputNumber, NModal, NSkeleton, NTag } from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { fetchLeads } from '@/api'
import { deleteTopic, getTopicDecision, getTopicReadiness, listTopics, recommendTopics, rejectTopic, type Topic, type TopicDecision, type TopicReadiness } from '@/api/topics'
import { createWorkflow } from '@/api/workflows'
import TopicEvidencePanel from '@/components/TopicEvidencePanel.vue'
import { cancelWork, createWorkFromSelectedTopic, fetchWorkList, startWorkFromTopic } from '@/api/work'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { isTopicCandidate, nextActionLabel, topicDisplayStatus, topicFacts, verdictLabel } from '@/lib/workflow'
import { useAppStore } from '@/stores/app'
import type { Lead } from '@/api/types'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

// 路由有两种入口：/topics?topic=xxx（列表里带选中）和 /topics/:id（详情）。
// 之前只读 query，于是发现页「查看已有选题」跳到 /topics/{id} 时选中态不生效，
// 永远回落到列表第一条。
const requestedId = computed(() => {
  const fromParam = route.params.id
  if (typeof fromParam === 'string' && fromParam) return fromParam
  const fromQuery = route.query.topic
  return typeof fromQuery === 'string' ? fromQuery : ''
})
const selectedId = ref(requestedId.value)
const selectedLeadId = ref(typeof route.query.lead === 'string' ? route.query.lead : '')
const wsId = computed(() => app.currentWorkspaceId)

const topicsQuery = useQuery({
  queryKey: computed(() => ['topics', wsId.value, 'board']),
  queryFn: () => listTopics(wsId.value, { limit: 100 }),
  enabled: computed(() => !!wsId.value),
})
const worksQuery = useQuery({
  queryKey: computed(() => ['works', wsId.value]),
  queryFn: () => fetchWorkList(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const leadsQuery = useQuery({
  queryKey: computed(() => ['leads', wsId.value, 'topic-board']),
  queryFn: async () => {
    const [hot, match] = await Promise.all([
      fetchLeads(wsId.value, 'hot', 60, 168),
      fetchLeads(wsId.value, 'match', 60, 168),
    ])
    const seen = new Set<string>()
    return [...hot, ...match].filter((lead) => {
      if (seen.has(lead.event_id)) return false
      seen.add(lead.event_id)
      return true
    })
  },
  enabled: computed(() => !!wsId.value),
})

const topics = computed<Topic[]>(() => topicsQuery.data.value ?? [])
const works = computed(() => worksQuery.data.value ?? [])
const leads = computed<Lead[]>(() => leadsQuery.data.value ?? [])
const ledgerMode = ref<'researched' | 'unresearched' | 'all'>('researched')
const leadSearch = ref('')

const runFor = (topicId: string) => works.value.find((work) => work.run.topic_id === topicId)?.run ?? null
const runPassed = (topicId: string) => {
  const run = runFor(topicId)
  return !!run && (run.status === 'PASSED' || run.stage === 'done')
}
const runActive = (topicId: string) => {
  const run = runFor(topicId)
  return !!run && (run.status === 'RUNNING' || run.status === 'WAITING_HUMAN' || run.status === 'FAILED')
}

function rawLeadForTopic(topic: Topic | null | undefined): Lead | null {
  if (!topic) return null
  return (
    leads.value.find(
      (lead) =>
        lead.event_id === topic.primary_event_id ||
        lead.event_id === topic.seed_event_id ||
        lead.researching_topic_id === topic.id,
    ) ?? null
  )
}

function leadForTopic(topic: Topic | null | undefined): Lead | null {
  if (!topic) return null
  return (
    rawLeadForTopic(topic) ??
    syntheticLeads.value.find((lead) => lead.researching_topic_id === topic.id) ??
    null
  )
}

function topicsForLead(lead: Lead): Topic[] {
  return topics.value.filter(
    (topic) =>
      isTopicCandidate(topic) &&
      (topic.primary_event_id === lead.event_id ||
        topic.seed_event_id === lead.event_id ||
        lead.researching_topic_id === topic.id),
  )
}

// 线索接口只回最近 7 天；更早的调研、以及演示数据，靠选题自身的事件 id
// 合成一条“来源已知但原文不在窗口内”的台账行，避免台账空白。
const syntheticLeads = computed<Lead[]>(() =>
  topics.value
    .filter((topic) => isTopicCandidate(topic) && !rawLeadForTopic(topic))
    .map((topic) => ({
      event_id: topic.primary_event_id ?? topic.seed_event_id ?? `topic:${topic.id}`,
      title: topic.title,
      url: null,
      summary: topic.description,
      source_names: [],
      source_count: 0,
      published_at: topic.discovered_at,
      heat: 0,
      social: 0,
      verdict: null,
      researching_topic_id: topic.id,
    })),
)

const researchedLeads = computed(() => [
  ...leads.value.filter((lead) => topicsForLead(lead).length > 0),
  ...syntheticLeads.value,
])
const unresearchedLeads = computed(() =>
  leads.value.filter((lead) => topicsForLead(lead).length === 0),
)
const ledgerLeads = computed(() => {
  const base =
    ledgerMode.value === 'researched'
      ? researchedLeads.value
      : ledgerMode.value === 'unresearched'
        ? unresearchedLeads.value
        : leads.value
  const q = leadSearch.value.trim().toLowerCase()
  return base.filter(
    (lead) =>
      !q ||
      lead.title.toLowerCase().includes(q) ||
      topicsForLead(lead).some((topic) => topic.title.toLowerCase().includes(q)),
  )
})
const currentLead = computed<Lead | null>(() => {
  const explicit = selectedLeadId.value
    ? leads.value.find((lead) => lead.event_id === selectedLeadId.value)
    : null
  return explicit ?? leadForTopic(selected.value)
})
const currentLeadTopics = computed(() => (currentLead.value ? topicsForLead(currentLead.value) : []))

const buckets = computed(() => {
  // 旧 recommend 建的“事件占位行”不是选题：没有 brief/thesis/seed_task，
  // 它们只应出现在发现页。这里过滤掉，保证线索与选题各归其位。
  const filtered = topics.value.filter((topic) => isTopicCandidate(topic))
  return {
    inbox: filtered.filter((topic) => ['CANDIDATE', 'RECOMMENDED'].includes(topic.status) && !runFor(topic.id)),
    active: filtered.filter((topic) => topic.status === 'SELECTED' || runActive(topic.id)),
    done: filtered.filter((topic) => topic.status === 'USED' || runPassed(topic.id)),
    archived: filtered.filter((topic) => ['REJECTED', 'EXPIRED'].includes(topic.status)),
  }
})

// 显式请求的那条优先；列表页没有请求时，落到第一组可判断的选题。
const selected = computed(() => {
  const requested = selectedId.value
    ? topics.value.find((topic) => topic.id === selectedId.value)
    : undefined
  if (requestedId.value) return requested ?? null
  return (
    requested ??
    buckets.value.inbox[0] ??
    buckets.value.active[0] ??
    buckets.value.done[0] ??
    buckets.value.archived[0] ??
    null
  )
})
// 首屏默认落到“最近一条已调研线索派生的第一个选题”，让来源上下文一进来就成立。
watch(
  [researchedLeads, topics],
  () => {
    if (requestedId.value || selectedLeadId.value) return
    const lead = researchedLeads.value[0]
    if (!lead) return
    const topic = topicsForLead(lead)[0]
    if (!topic) return
    selectedLeadId.value = lead.event_id
    selectedId.value = topic.id
  },
  { immediate: true },
)

const selectedRun = computed(() => (selected.value ? runFor(selected.value.id) : null))
const facts = computed(() => topicFacts(selected.value))
const status = computed(() => (selected.value ? topicDisplayStatus(selected.value, selectedRun.value) : null))
const isSelectable = computed(() => !!selected.value && ['CANDIDATE', 'RECOMMENDED'].includes(selected.value.status) && !selectedRun.value)
const isSelectedWaiting = computed(() => selected.value?.status === 'SELECTED' && !selectedRun.value)

const readinessQuery = useQuery({
  queryKey: computed(() => ['topic-readiness', wsId.value, selectedId.value]),
  queryFn: () => getTopicReadiness(wsId.value, selectedId.value),
  enabled: computed(() => !!wsId.value && !!selectedId.value && isSelectable.value),
})
const readiness = computed<TopicReadiness | null>(() => readinessQuery.data.value ?? null)
const decisionQuery = useQuery({
  queryKey: computed(() => ['topic-decision', wsId.value, selectedId.value]),
  queryFn: () => getTopicDecision(wsId.value, selectedId.value),
  enabled: computed(() => !!wsId.value && !!selectedId.value),
})
const decision = computed<TopicDecision | null>(() => decisionQuery.data.value ?? null)
const recommendBusy = ref(false)
const deleteBusy = ref(false)

watch(requestedId, (id) => {
  if (id) selectedId.value = id
})

watch(selected, (topic) => {
  if (!topic) return
  selectedLeadId.value = leadForTopic(topic)?.event_id ?? ''
})

function openLeadCase(lead: Lead) {
  const topic = topicsForLead(lead)[0]
  if (!topic) {
    app.toast('这条线索还没有派生选题，先去发现页发起调研')
    void router.push('/discover?tab=match')
    return
  }
  void router.push({ name: 'topic', params: { id: topic.id }, query: { lead: lead.event_id } })
}

function goLedger() {
  void router.push('/topics')
}

function toneClass(topic: Topic): string {
  return `tone-${topicDisplayStatus(topic, runFor(topic.id)).tone}`
}

const ledgerStats = computed(() => ({
  researched: researchedLeads.value.length,
  unresearched: unresearchedLeads.value.length,
  inbox: buckets.value.inbox.length,
  active: buckets.value.active.length,
  done: buckets.value.done.length,
}))

function pickTopic(id: string, leadId?: string) {
  selectedId.value = id
  const topic = topics.value.find((item) => item.id === id)
  const lead = leadId ? leads.value.find((item) => item.event_id === leadId) : leadForTopic(topic)
  if (lead) selectedLeadId.value = lead.event_id
  if (route.params.id !== id) {
    void router.replace({
      name: 'topic',
      params: { id },
      query: { ...route.query, lead: lead?.event_id || undefined },
    })
  } else if (lead) {
    void router.replace({ query: { ...route.query, lead: lead.event_id } })
  }
}

const selectOpen = ref(false)
const selectForm = ref({ option: '', rationale: '' })
const maxChars = ref<number | null>(null)
const prepareOpen = ref(false)
const prepareBusy = ref(false)
const prepareStatus = ref('')
const rejectOpen = ref(false)
const rejectReason = ref('')
const researchOpen = ref(false)
const researchForm = ref('')
const researchBusy = ref(false)

function invalidate() {
  void queryClient.invalidateQueries({ queryKey: ['topics', wsId.value, 'board'] })
  void queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
  void queryClient.invalidateQueries({ queryKey: ['topic-decision', wsId.value] })
}

const selectMutation = useMutation({
  mutationFn: async () => {
    if (!selected.value) throw new Error('没有选中的选题')
    return startWorkFromTopic(wsId.value, selected.value.id, {
      selected_option: selectForm.value.option || selected.value.title,
      rationale: selectForm.value.rationale || '人工判断后选定',
      max_chars: maxChars.value,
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
    return createWorkFromSelectedTopic(wsId.value, selected.value.id, maxChars.value)
  },
  onSuccess: async (detail) => {
    invalidate()
    app.toast('作品已开始', 'ok')
    await router.push(`/workflows/work_${detail.run.id}`)
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '启动失败', 'bad'),
})

const cancelOpen = ref(false)
const cancelReason = ref('')
const cancelMutation = useMutation({
  mutationFn: async () => {
    if (!selectedRun.value) throw new Error('没有进行中的作品')
    return cancelWork(wsId.value, selectedRun.value.id, cancelReason.value || '用户中断创作')
  },
  onSuccess: () => {
    cancelOpen.value = false
    cancelReason.value = ''
    invalidate()
    app.toast('作品已中断，选题保留在“进行中”', 'plain')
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
    invalidate()
    app.toast('已放弃这条选题', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '操作失败', 'bad'),
})

async function openSelect() {
  if (!selected.value) return
  if (!readiness.value) {
    prepareOpen.value = true
    return
  }
  if (!readiness.value.can_select) {
    prepareOpen.value = true
    return
  }
  selectForm.value = { option: selected.value.title, rationale: '' }
  selectOpen.value = true
}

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
    const rows = await recommendTopics(wsId.value, { limit: 10, lookback_days: 14 })
    invalidate()
    app.toast(rows.length ? `已推荐 ${rows.length} 条候选` : '没有找到新的可推荐事件', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '推荐失败', 'bad')
  } finally {
    recommendBusy.value = false
  }
}

async function removeSelected() {
  if (!selected.value || deleteBusy.value) return
  if (!window.confirm(`删除选题「${selected.value.title}」？已选定或写作中的选题不能删除。`)) return
  deleteBusy.value = true
  try {
    await deleteTopic(wsId.value, selected.value.id)
    selectedId.value = ''
    invalidate()
    app.toast('选题已删除', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '删除失败', 'bad')
  } finally {
    deleteBusy.value = false
  }
}

function statusType(topic: Topic) {
  const state = topicDisplayStatus(topic, runFor(topic.id))
  if (state.tone === 'ok') return 'success'
  if (state.tone === 'warn') return 'warning'
  if (state.tone === 'bad') return 'error'
  if (state.tone === 'info') return 'info'
  return 'default'
}

</script>

<template>
  <div class="page">
    <div class="page-inner page-inner--wide">
      <PageHead
        eyebrow="选题判断台"
        title="先看调研台账，再判断选题"
        sub="台账按线索组织：每条线索调研到哪、派生了什么选题、下一步做什么。点开案卷看来源、证据、判断条件和作品去向。"
      >
        <template #actions>
          <NButton secondary :loading="topicsQuery.isFetching.value" @click="topicsQuery.refetch(); worksQuery.refetch(); leadsQuery.refetch()">
            <template #icon><RefreshCw :size="14" /></template>
            刷新
          </NButton>
          <NButton secondary :loading="recommendBusy" @click="recommendNow">
            <template #icon><Sparkles :size="14" /></template>
            推荐选题
          </NButton>
          <NButton type="primary" @click="researchOpen = true">
            <template #icon><Plus :size="14" /></template>
            新建调研
          </NButton>
        </template>
      </PageHead>

     

      <template v-if="!route.params.id">
        <section class="ledger-strip">
          <div class="ledger-stat">
            <span class="eyebrow">已调研线索</span>
            <strong>{{ ledgerStats.researched }}</strong>
            <small>有派生选题</small>
          </div>
          <div class="ledger-stat">
            <span class="eyebrow">待判断</span>
            <strong>{{ ledgerStats.inbox }}</strong>
            <small>可选定 / 可放弃</small>
          </div>
          <div class="ledger-stat">
            <span class="eyebrow">进行中</span>
            <strong>{{ ledgerStats.active }}</strong>
            <small>已进入作品</small>
          </div>
          <div class="ledger-stat ledger-stat--muted">
            <span class="eyebrow">未调研线索</span>
            <strong>{{ ledgerStats.unresearched }}</strong>
            <small>最近 7 天</small>
          </div>
        </section>

        <section class="ledger-toolbar card">
          <label class="ledger-search">
            <Search :size="14" />
            <input v-model="leadSearch" placeholder="搜索线索标题，或它派生的选题…" />
          </label>
          <div class="ledger-segments">
            <button :class="{ 'is-on': ledgerMode === 'researched' }" @click="ledgerMode = 'researched'">
              已调研 <span class="mono">{{ ledgerStats.researched }}</span>
            </button>
            <button :class="{ 'is-on': ledgerMode === 'unresearched' }" @click="ledgerMode = 'unresearched'">
              未调研 <span class="mono">{{ ledgerStats.unresearched }}</span>
            </button>
            <button :class="{ 'is-on': ledgerMode === 'all' }" @click="ledgerMode = 'all'">
              全部 <span class="mono">{{ ledgerStats.researched + ledgerStats.unresearched }}</span>
            </button>
          </div>
        </section>

        <section class="ledger-table card">
          <div class="ledger-head">
            <span>线索</span>
            <span>调研</span>
            <span>派生选题</span>
            <span>下一步</span>
            <span />
          </div>

          <div v-if="leadsQuery.isLoading.value || topicsQuery.isLoading.value" class="ledger-loading">
            <NSkeleton v-for="i in 5" :key="i" height="86px" />
          </div>
          <NEmpty v-else-if="!ledgerLeads.length" description="没有符合条件的线索" style="padding: 56px 12px">
            <template #extra>
              <button class="btn btn--sm btn--primary" @click="router.push('/discover?tab=match')">去发现页找线索</button>
            </template>
          </NEmpty>
          <button
            v-for="lead in ledgerLeads"
            :key="lead.event_id"
            class="ledger-row"
            @click="openLeadCase(lead)"
          >
            <div class="ledger-cell ledger-main">
              <div class="row gap-2" style="align-items: flex-start">
                <span class="source-dot" :class="topicsForLead(lead).length ? 'is-done' : 'is-idle'" />
                <div style="min-width: 0">
                  <strong>{{ lead.title }}</strong>
                  <p>{{ lead.summary || '没有摘要；打开案卷看原始线索。' }}</p>
                </div>
              </div>
              <div class="ledger-meta">
                <span v-if="lead.source_count">{{ lead.source_count }} 家来源</span>
                <span>{{ relativeTime(lead.published_at ?? new Date().toISOString()) }}</span>
                <span v-if="lead.heat">热度 {{ lead.heat.toFixed(2) }}</span>
              </div>
            </div>

            <div class="ledger-cell">
              <span class="ledger-badge" :class="topicsForLead(lead).length ? 'is-done' : 'is-idle'">
                {{ topicsForLead(lead).length ? '已调研' : '未调研' }}
              </span>
              <span v-if="lead.verdict" class="ledger-sub">{{ lead.verdict.tier }}</span>
            </div>

            <div class="ledger-cell ledger-topics">
              <span
                v-for="topic in topicsForLead(lead).slice(0, 3)"
                :key="topic.id"
                class="ledger-topic-pill"
                :class="toneClass(topic)"
              >
                {{ topic.title }}
              </span>
              <span v-if="topicsForLead(lead).length > 3" class="ledger-topic-pill is-more">
                +{{ topicsForLead(lead).length - 3 }}
              </span>
              <span v-if="!topicsForLead(lead).length" class="muted" style="font-size: var(--text-xs)">还没有派生选题</span>
            </div>

            <div class="ledger-cell ledger-next">
              <template v-if="topicsForLead(lead)[0]">
                <span>{{ nextActionLabel(topicsForLead(lead)[0], runFor(topicsForLead(lead)[0].id)) }}</span>
                <ArrowRight :size="13" />
              </template>
              <template v-else>
                <span>去发现页调研</span>
                <ArrowRight :size="13" />
              </template> 
            </div>
            <ArrowRight class="ledger-row__arrow" :size="15" />
          </button>
        </section>
      </template>

      <template v-else>
        <div class="case-nav">
          <button class="back-link" @click="goLedger"><ArrowLeft :size="13" />调研台账</button>
          <span class="mono muted">选题案卷</span>
        </div>

        <section v-if="currentLead" class="case-source card">
          <div class="case-source__main">
            <span class="eyebrow">来源线索</span>
            <h2>{{ currentLead.title }}</h2>
            <p v-if="currentLead.summary">{{ currentLead.summary }}</p>
            <div class="case-source__meta">
              <span v-if="currentLead.source_count">{{ currentLead.source_count }} 家来源</span>
              <span>{{ relativeTime(currentLead.published_at ?? new Date().toISOString()) }}</span>
              <span v-if="currentLead.heat">热度 {{ currentLead.heat.toFixed(2) }}</span>
              <a v-if="currentLead.url" :href="currentLead.url" target="_blank" rel="noreferrer">查看原文</a>
            </div>
          </div>
          <div class="case-source__topics">
            <span class="eyebrow">这条线索派生的选题 · {{ currentLeadTopics.length }}</span>
            <button
              v-for="topic in currentLeadTopics"
              :key="topic.id"
              class="case-topic"
              :class="{ 'is-on': selected?.id === topic.id }"
              @click="pickTopic(topic.id, currentLead.event_id)"
            >
              <span class="case-topic__dot" :class="toneClass(topic)" />
              <span class="case-topic__title">{{ topic.title }}</span>
              <small>{{ topicDisplayStatus(topic, runFor(topic.id)).label }}</small>
            </button>
          </div>
        </section>
        <section v-else class="case-source case-source--empty card">
          <div>
            <span class="eyebrow">来源</span>
            <h2>方向型调研</h2>
            <p>这条选题不是从外部线索来的，依据是方向、画像与工作区判据。</p>
          </div>
        </section>

        <div class="case-layout">
          <main v-if="selected" class="case-main card">
            <header class="case-head">
              <div style="min-width: 0">
                <div class="row gap-2">
                  <span class="eyebrow">选题判断</span>
                  <NTag v-if="status" :type="statusType(selected)" size="small">{{ status.label }}</NTag>
                </div>
                <h1 class="case-title">{{ selected.title }}</h1>
                <p class="case-sub">{{ facts.angle || selected.description || '还没有形成角度。' }}</p>
              </div>
              <div class="case-actions">
                <NInputNumber
                  v-if="!selectedRun"
                  v-model:value="maxChars"
                  :min="200"
                  :max="50000"
                  :step="100"
                  size="small"
                  placeholder="上限字数"
                  style="width: 112px"
                />
                <NButton
                  type="primary"
                  :loading="selectMutation.isPending.value || startMutation.isPending.value"
                  :disabled="!!selectedRun && selectedRun.status === 'FAILED'"
                  @click="primary"
                >
                  {{ primaryText }}
                  <template #icon><ArrowRight :size="14" /></template>
                </NButton>
                <NButton v-if="!isSelectedWaiting && !selectedRun" secondary @click="rejectOpen = true">
                  <template #icon><X :size="14" /></template>放弃
                </NButton>
                <NButton v-if="!selectedRun" secondary :loading="deleteBusy" @click="removeSelected">
                  <template #icon><Trash2 :size="14" /></template>删除
                </NButton>
              </div>
            </header>

            <div class="thesis-block">
              <span class="eyebrow">一句话命题</span>
              <p>{{ facts.thesis ?? '这条候选还没有一句可被反驳的判断。先做一次调研，或换一条候选。' }}</p>
            </div>

            <div class="detail-grid">
              <div class="detail-card"><span>写给谁</span><p>{{ facts.audience ?? '还没有明确受众' }}</p></div>
              <div class="detail-card"><span>为什么是现在</span><p>{{ facts.whyNow ?? '材料里还没有时间线索' }}</p></div>
              <div class="detail-card"><span>舆论检测</span><p>{{ verdictLabel(facts.verdict) }}</p></div>
              <div class="detail-card"><span>依据</span><p>{{ facts.stanceCount }} 条立场 · {{ facts.evidenceCount }} 条证据</p></div>
            </div>

            <div v-if="readiness && !readiness.can_select" class="readiness-warn">
              <TriangleAlert :size="15" />
              <div>
                <strong>{{ readiness.reason_detail ?? '这条还不能选定' }}</strong>
                <span v-for="gap in readiness.missing_details" :key="gap">{{ gap }}</span>
              </div>
            </div>

            <div v-if="selectedRun" class="run-box">
              <div>
                <span class="eyebrow">作品状态</span>
                <strong>{{ selectedRun.status === 'CANCELLED' ? '已中断' : selectedRun.stage_label }} · {{ selectedRun.reason }}</strong>
              </div>
              <div class="row gap-2">
                <NButton
                  v-if="['RUNNING', 'WAITING_HUMAN', 'FAILED'].includes(selectedRun.status)"
                  secondary
                  size="small"
                  @click="cancelOpen = true"
                >中断创作</NButton>
                <NButton size="small" @click="router.push(`/workflows/work_${selectedRun.id}`)">打开作品</NButton>
              </div>
            </div>

            <div class="case-inspectors">
              <TopicEvidencePanel :workspace-id="wsId" :topic-id="selected.id" />
              <section class="card" style="padding: 14px; display: grid; gap: 8px">
                <span class="eyebrow">完整工作流</span>
                <p class="muted" style="margin: 0; font-size: var(--text-xs); line-height: 1.7">
                  查看每一步做了什么、为什么停、接下来做什么。
                </p>
                <div>
                  <NButton size="small" @click="openWorkflow">查看工作流</NButton>
                </div>
              </section>
            </div>

            <div class="detail-foot">
              <span class="mono muted">发现于 {{ relativeTime(selected.discovered_at) }}</span>
              <button v-if="selected.seed_task_id" class="link" @click="prepareOpen = true">查看取证 / 补调研</button>
            </div>
          </main>

          <section v-else class="case-main card">
            <NEmpty description="选一个选题">
              <template #extra>
                <span class="muted" style="font-size: var(--text-xs)">回到台账，点一条线索查看它派生的选题。</span>
              </template>
            </NEmpty>
          </section>

          <aside v-if="selected" class="case-rail">
            <section class="rail-card">
              <span class="eyebrow">判断结果</span>
              <strong class="rail-title">{{ status?.label ?? '待判断' }}</strong>
              <p class="rail-copy">{{ status?.detail ?? '还没有足够信息做判断。' }}</p>
            </section>

            <section v-if="decision" class="rail-card" :class="decision.status === 'REJECTED' ? 'rail-card--bad' : 'rail-card--ok'">
              <span class="eyebrow">判断记录</span>
              <strong class="rail-title">{{ decision.status === 'REJECTED' ? '已放弃' : '已通过' }}</strong>
              <p class="rail-copy">{{ decision.rationale || (decision.status === 'REJECTED' ? '当时没有填写放弃原因。' : '当时没有填写选择理由。') }}</p>
              <div class="decision-facts">
                <span>{{ decision.decided_at ? relativeTime(decision.decided_at) : relativeTime(decision.created_at) }}</span>
                <span>{{ decision.traces.length }} 条轨迹</span>
                <span v-if="decision.score != null">评分 {{ Math.round(decision.score * 100) }}</span>
              </div>
            </section>

            <section class="rail-card">
              <span class="eyebrow">判断条件</span>
              <strong class="rail-title">
                {{ ['SELECTED', 'USED'].includes(selected.status) ? '已进入作品流程' : readiness?.can_select ? '可以选定' : '还不能选定' }}
              </strong>
              <p class="rail-copy">
                {{ ['SELECTED', 'USED'].includes(selected.status)
                  ? '这条选题已经完成判断，不需要再次选定。'
                  : readiness?.reason_detail ?? '调研完成后会给出缺什么。' }}
              </p>
              <div v-if="!['SELECTED', 'USED'].includes(selected.status) && readiness?.missing_details?.length" class="rail-gaps">
                <span v-for="gap in readiness.missing_details" :key="gap">{{ gap }}</span>
              </div>
            </section>

            <section class="rail-card">
              <span class="eyebrow">评分</span>
              <div class="score-row"><span>趋势</span><b>{{ Math.round((selected.trend_score ?? 0) * 100) }}</b></div>
              <div class="score-row"><span>相关</span><b>{{ Math.round((selected.relevance_score ?? 0) * 100) }}</b></div>
              <div class="score-row"><span>潜力</span><b>{{ Math.round((selected.potential_score ?? 0) * 100) }}</b></div>
              <div class="score-row"><span>风险</span><b>{{ Math.round((selected.risk_score ?? 0) * 100) }}</b></div>
            </section>

            <section class="rail-card rail-card--muted">
              <span class="eyebrow">提示</span>
              <p class="rail-copy">创意是“可以怎么写”；选题是“决定写什么”。判断完成后，右侧作品会承接研究与写作。</p>
            </section>
          </aside>
        </div>
      </template>
    </div>

    <NModal v-model:show="selectOpen" preset="card" style="width: 540px" title="选定并开始创作">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">
          选定会写一条决策记录，并立即创建作品。之后这条选题从“待判断”移动到“进行中”。
        </p>
        <div class="field" style="display: flex; flex-direction: column; gap: 6px">
          <label class="eyebrow">选定选项</label>
          <NInput v-model:value="selectForm.option" />
        </div>
        <div class="field" style="display: flex; flex-direction: column; gap: 6px">
          <label class="eyebrow">理由</label>
          <NInput v-model:value="selectForm.rationale" type="textarea" :autosize="{ minRows: 3, maxRows: 5 }" placeholder="为什么这条值得写？" />
        </div>
        <div class="field" style="display: flex; flex-direction: column; gap: 6px">
          <label class="eyebrow">文章最长字数（可选）</label>
          <NInputNumber v-model:value="maxChars" :min="200" :max="50000" :step="100" placeholder="例如 3000；留空按内容类型默认" />
          <span class="muted" style="font-size: var(--text-xs)">这是上限，不是硬性目标；正文超过它会在评审时提示。</span>
        </div>
        <div v-if="readiness?.missing_details?.length" class="readiness-gaps">
          <strong>选了会虚的地方</strong>
          <span v-for="gap in readiness.missing_details" :key="gap">{{ gap }}</span>
        </div>
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="selectOpen = false">取消</NButton>
          <NButton type="primary" :loading="selectMutation.isPending.value" @click="selectMutation.mutate()">确认选定</NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="prepareOpen" preset="card" style="width: 560px" title="这条选题还缺调研">
      <div class="col gap-4">
        <div v-if="prepareBusy" class="preparing">
          <Loader2 :size="16" class="spin" />
          <span>{{ prepareStatus }}</span>
        </div>
        <template v-else>
          <p class="muted" style="line-height: 1.7">
            这条候选现在只有标题和摘要，或者舆论检测还没完成。补一次调研会走完检索、抽立场和检测；完成后就能判断。
          </p>
          <div v-if="readiness" class="readiness-gaps">
            <strong>{{ readiness.reason_detail ?? '还差这些' }}</strong>
            <span v-for="gap in readiness.missing_details" :key="gap">{{ gap }}</span>
          </div>
        </template>
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary :disabled="prepareBusy" @click="prepareOpen = false">取消</NButton>
          <NButton type="primary" :loading="prepareBusy" @click="prepareTopic">
            {{ prepareBusy ? '调研中…' : '补做调研' }}
          </NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="rejectOpen" preset="card" style="width: 500px" title="放弃这条选题">
      <NInput v-model:value="rejectReason" type="textarea" :autosize="{ minRows: 4, maxRows: 7 }" placeholder="例如：材料不够、角度太泛、不是我想写的。" />
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="rejectOpen = false">取消</NButton>
          <NButton type="error" :loading="rejectMutation.isPending.value" @click="rejectMutation.mutate()">确认放弃</NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="researchOpen" preset="card" style="width: 560px" title="新建选题调研">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">输入一个方向，系统会先搜索公开材料与社媒讨论，再生成带来源的候选选题。</p>
        <NInput v-model:value="researchForm" type="textarea" :autosize="{ minRows: 4, maxRows: 7 }" placeholder="例如：AI 功能采用率低，团队为什么还在优化准确率" />
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="researchOpen = false">取消</NButton>
          <NButton type="primary" :loading="researchBusy" :disabled="!researchForm.trim()" @click="startResearch">开始调研</NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="cancelOpen" preset="card" style="width: 520px" title="中断这条作品的创作链">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">
          中断会取消当前研究/写作/评审任务，已生成的正文保留。选题不会退回候选池，仍然留在“进行中”，之后可以重新开始。
        </p>
        <NInput
          v-model:value="cancelReason"
          type="textarea"
          :autosize="{ minRows: 3, maxRows: 6 }"
          placeholder="可选：为什么停下？"
        />
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="cancelOpen = false">取消</NButton>
          <NButton type="error" :loading="cancelMutation.isPending.value" @click="cancelMutation.mutate()">确认中断</NButton>
        </div>
      </template>
    </NModal>
  </div>
</template>

<style scoped>
.topic-board {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr);
  gap: var(--s4);
  align-items: start;
}

.lead-ledger { padding: 12px 12px 0; display: grid; gap: 9px; }
.lead-ledger__head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
.lead-ledger__head strong { display: block; margin-top: 3px; font-family: var(--font-display); font-size: var(--text-sm); }
.ledger-switch { display: flex; padding: 2px; border: 1px solid var(--line); background: var(--surface-2); }
.ledger-switch button { border: 0; background: transparent; padding: 4px 8px; font-size: 10px; color: var(--muted); }
.ledger-switch button.is-on { background: var(--surface); color: var(--ink); box-shadow: var(--shadow-1); }
.lead-ledger__list { display: grid; gap: 6px; max-height: 280px; overflow: auto; padding-right: 2px; }
.lead-ledger__row { text-align: left; padding: 9px 10px; border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); display: grid; gap: 6px; }
.lead-ledger__row.is-on { border-color: var(--accent); background: var(--accent-soft); }
.lead-ledger__row strong { font-size: var(--text-xs); line-height: 1.5; }
.lead-ledger__topics { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.ledger-label { color: var(--muted); font-size: 9px; letter-spacing: 0.04em; }
.ledger-topic { display: inline-block; padding: 3px 7px; border: 1px solid var(--line); border-radius: var(--r-full); color: var(--ink-2); font-size: 10px; background: var(--surface); }
button.ledger-topic { cursor: pointer; }
.ledger-topic.is-on { border-color: var(--accent); background: var(--accent-soft); color: var(--accent); }
.ledger-topic--more { color: var(--muted); }
.lead-ledger__hint { color: var(--muted); font-size: 10px; }
.lead-ledger__empty { margin: 6px 0 2px; font-size: var(--text-xs); line-height: 1.6; display: grid; gap: 8px; justify-items: start; }
.lead-ledger__empty p { margin: 0; }
.ledger-divider { display: flex; align-items: center; gap: 8px; padding: 10px 12px 0; color: var(--muted); font-size: 10px; }
.ledger-divider::after { content: ''; flex: 1; height: 1px; background: var(--line); }
.lead-context { display: grid; gap: 8px; margin-bottom: 16px; padding: 12px 14px; border: 1px solid var(--accent-line); border-radius: var(--r-md); background: var(--accent-soft); }
.lead-context__crumb { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; }
.lead-context__crumb strong { font-family: var(--font-display); font-size: var(--text-sm); }
.lead-context__crumb a { color: var(--accent); font-size: var(--text-xs); }
.lead-context__summary { margin: 0; color: var(--ink-2); font-size: var(--text-xs); line-height: 1.7; }
.lead-context__topics { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.lead-context__topics .muted { font-size: 10px; }
.lead-context--empty { border-color: var(--line); background: var(--surface-2); }
.lead-context--empty strong { font-family: var(--font-display); font-size: var(--text-sm); }
.lead-context--empty span.muted { font-size: var(--text-xs); }
.topic-list {
  overflow: hidden;
  position: sticky;
  top: var(--s4);
}

.topic-list__tabs {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  border-bottom: 1px solid var(--line);
}

.topic-tab {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 10px 4px;
  font-size: var(--text-xs);
  color: var(--muted);
  border-bottom: 2px solid transparent;
}

.topic-tab.is-on {
  color: var(--ink);
  border-bottom-color: var(--accent);
  background: var(--accent-soft);
}

.topic-tab .mono {
  font-size: 9.5px;
  opacity: 0.7;
}

.topic-search {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 10px;
  padding: 7px 9px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  color: var(--muted);
  background: var(--surface-2);
}

.topic-search input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-size: var(--text-xs);
}

.topic-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
  padding: 12px 14px;
  text-align: left;
  border-top: 1px solid var(--line);
  transition: background var(--t-fast);
}

.topic-row:hover,
.topic-row.is-on {
  background: var(--surface-2);
}

.topic-row.is-on {
  box-shadow: inset 2px 0 0 var(--accent);
}

.topic-row__top,
.topic-row__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.topic-row strong {
  font-size: var(--text-sm);
  line-height: 1.45;
}

.topic-row__thesis {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.55;
}

.topic-row__foot {
  font-size: 10px;
  color: var(--muted);
}

.topic-row__next {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--accent);
  flex: none;
}

.topic-detail {
  min-height: 520px;
  padding: 24px 26px;
}

.topic-detail__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s4);
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}

.topic-detail__title {
  font-size: var(--text-2xl);
  margin-top: 8px;
  max-width: 760px;
}

.topic-detail__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
}

.thesis-block {
  margin: 20px 0;
  padding: 18px 20px;
  border-left: 3px solid var(--accent);
  background: var(--accent-soft);
  border-radius: 0 var(--r-md) var(--r-md) 0;
}

.thesis-block p {
  font-family: var(--font-display);
  font-size: var(--text-lg);
  line-height: 1.7;
  margin-top: 5px;
}

.detail-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1px;
  background: var(--line);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}

.detail-card {
  background: var(--surface);
  padding: 14px 16px;
}

.detail-card span {
  font-size: var(--text-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}

.detail-card p {
  font-size: var(--text-sm);
  line-height: 1.6;
  margin-top: 4px;
}

.readiness-warn,
.run-box {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-top: 16px;
  padding: 12px 14px;
  border-radius: var(--r-md);
  font-size: var(--text-sm);
}

.readiness-warn {
  background: var(--warn-soft);
  color: var(--warn);
}

.readiness-warn div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.run-box {
  align-items: center;
  justify-content: space-between;
  background: var(--info-soft);
  color: var(--info);
}

.run-box div {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.detail-note {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px dashed var(--line);
  color: var(--muted);
  font-size: var(--text-xs);
}

.detail-foot {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: auto;
  padding-top: 24px;
}

.readiness-gaps {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 12px 14px;
  border: 1px solid var(--warn);
  border-radius: var(--r-md);
  background: var(--warn-soft);
  color: var(--warn);
  font-size: var(--text-xs);
}

.readiness-gaps strong {
  font-size: var(--text-sm);
}

.preparing {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 18px;
  border-radius: var(--r-md);
  background: var(--info-soft);
  color: var(--info);
  font-size: var(--text-sm);
}

@media (max-width: 1100px) {
  .topic-board {
    grid-template-columns: 300px minmax(0, 1fr);
  }
  .topic-detail__head {
    flex-direction: column;
  }
}
.topic-inspectors { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--line); }
@media (max-width: 1180px) { .topic-inspectors { grid-template-columns: 1fr; } }

/* ── 调研台账 ────────────────────────────────────────────── */
.ledger-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 1px;
  margin-bottom: var(--s4);
  border: 1px solid var(--line);
  background: var(--line);
}
.ledger-stat {
  display: grid;
  gap: 3px;
  padding: 14px 16px;
  background: var(--surface);
}
.ledger-stat strong {
  font-family: var(--font-display);
  font-size: var(--text-2xl);
  line-height: 1;
  font-weight: 500;
}
.ledger-stat small { color: var(--muted); font-size: var(--text-2xs); }
.ledger-stat--muted { background: var(--surface-2); }

.ledger-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.ledger-search {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 220px;
  padding: 7px 10px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--muted);
}
.ledger-search input { flex: 1; border: 0; outline: 0; background: transparent; color: var(--ink); font: inherit; }
.ledger-segments { display: flex; border: 1px solid var(--line); padding: 2px; background: var(--surface-2); }
.ledger-segments button {
  border: 0;
  background: transparent;
  padding: 5px 10px;
  color: var(--muted);
  font-size: var(--text-xs);
  cursor: pointer;
}
.ledger-segments button.is-on { background: var(--surface); color: var(--ink); box-shadow: var(--shadow-1); }
.ledger-segments .mono { margin-left: 4px; font-size: 10px; opacity: 0.7; }

.ledger-table { overflow: hidden; }
.ledger-head, .ledger-row {
  display: grid;
  grid-template-columns: minmax(0, 2.2fr) 110px minmax(0, 1.55fr) 130px 24px;
  gap: 14px;
  align-items: center;
}
.ledger-head {
  padding: 9px 16px;
  border-bottom: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--muted);
  font-size: var(--text-2xs);
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.ledger-row {
  width: 100%;
  padding: 14px 16px;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  transition: background var(--t-fast);
}
.ledger-row:last-child { border-bottom: 0; }
.ledger-row:hover { background: var(--surface-2); }
.ledger-cell { min-width: 0; }
.ledger-main strong { display: block; font-family: var(--font-display); font-size: var(--text-md); line-height: 1.35; }
.ledger-main p {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: var(--text-xs);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.ledger-meta { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 7px; color: var(--muted); font-size: 10px; }
.source-dot { width: 7px; height: 7px; margin-top: 6px; border-radius: 50%; flex: none; background: var(--line-strong); }
.source-dot.is-done { background: var(--ok); }
.ledger-badge {
  display: inline-flex;
  padding: 3px 7px;
  border: 1px solid var(--line);
  font-size: 10px;
  color: var(--muted);
}
.ledger-badge.is-done { color: var(--ok); border-color: var(--ok); background: var(--ok-soft); }
.ledger-sub { display: block; margin-top: 5px; color: var(--muted); font-size: 10px; }
.ledger-topics { display: flex; flex-wrap: wrap; gap: 5px; }
.ledger-topic-pill {
  display: inline-block;
  max-width: 100%;
  padding: 3px 7px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 10px;
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ledger-topic-pill.tone-ok { border-color: var(--ok); color: var(--ok); background: var(--ok-soft); }
.ledger-topic-pill.tone-warn { border-color: var(--warn); color: var(--warn); background: var(--warn-soft); }
.ledger-topic-pill.tone-bad { border-color: var(--bad); color: var(--bad); background: var(--bad-soft); }
.ledger-topic-pill.tone-info { border-color: var(--info); color: var(--info); background: var(--info-soft); }
.ledger-topic-pill.is-more { color: var(--muted); }
.ledger-next { display: flex; align-items: center; gap: 5px; color: var(--accent); font-size: var(--text-xs); }
.ledger-row__arrow { color: var(--muted); }
.ledger-loading { display: grid; gap: 8px; padding: 12px; }

/* ── 选题案卷 ────────────────────────────────────────────── */
.case-nav { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.back-link {
  display: inline-flex; align-items: center; gap: 5px;
  border: 0; background: transparent; color: var(--ink-2);
  font-size: var(--text-xs); cursor: pointer; padding: 4px 0;
}
.back-link:hover { color: var(--accent); }
.case-source {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(280px, 0.75fr);
  gap: 24px;
  padding: 18px 20px;
  margin-bottom: var(--s4);
  border-left: 3px solid var(--accent);
}
.case-source__main h2 {
  margin: 5px 0 0;
  font-family: var(--font-display);
  font-size: var(--text-lg);
  line-height: 1.35;
  font-weight: 600;
}
.case-source__main p { margin: 7px 0 0; color: var(--ink-2); font-size: var(--text-sm); line-height: 1.7; }
.case-source__meta { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 10px; color: var(--muted); font-size: var(--text-2xs); }
.case-source__meta a { color: var(--accent); }
.case-source__topics { display: grid; align-content: start; gap: 6px; padding-left: 18px; border-left: 1px solid var(--line); }
.case-topic {
  display: grid;
  grid-template-columns: 8px minmax(0, 1fr) auto;
  align-items: center;
  gap: 7px;
  padding: 7px 9px;
  border: 1px solid var(--line);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
}
.case-topic:hover, .case-topic.is-on { border-color: var(--accent); background: var(--accent-soft); }
.case-topic__dot { width: 6px; height: 6px; border-radius: 50%; background: var(--line-strong); }
.case-topic__dot.tone-ok { background: var(--ok); }
.case-topic__dot.tone-warn { background: var(--warn); }
.case-topic__dot.tone-bad { background: var(--bad); }
.case-topic__dot.tone-info { background: var(--info); }
.case-topic__title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--text-xs); }
.case-topic small { color: var(--muted); font-size: 9px; }
.case-source--empty { display: block; border-left-color: var(--line-strong); background: var(--surface-2); }
.case-source--empty h2 { margin: 4px 0 0; font-family: var(--font-display); font-size: var(--text-md); }
.case-source--empty p { margin: 5px 0 0; color: var(--muted); font-size: var(--text-xs); }

.case-layout { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: var(--s4); align-items: start; }
.case-main { padding: 22px 24px; min-height: 460px; }
.case-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 18px; padding-bottom: 16px; border-bottom: 1px solid var(--line); }
.case-title { margin: 7px 0 0; font-family: var(--font-display); font-size: var(--text-2xl); line-height: 1.25; font-weight: 600; max-width: 720px; }
.case-sub { margin: 7px 0 0; color: var(--muted); font-size: var(--text-sm); line-height: 1.6; }
.case-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 7px; flex: none; max-width: 360px; }
.case-inspectors { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; margin-top: 18px; padding-top: 16px; border-top: 1px solid var(--line); }
.case-rail { display: grid; gap: 10px; position: sticky; top: var(--s4); }
.rail-card { display: grid; gap: 6px; padding: 14px 16px; border: 1px solid var(--line); background: var(--surface); }
.rail-card--muted { background: var(--surface-2); }
.rail-card--bad { border-color: var(--bad); background: var(--bad-soft); }
.rail-card--ok { border-color: var(--ok); background: var(--ok-soft); }
.decision-facts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 2px; color: var(--muted); font-size: 10px; }
.rail-title { font-family: var(--font-display); font-size: var(--text-md); }
.rail-copy { margin: 0; color: var(--muted); font-size: var(--text-xs); line-height: 1.7; }
.rail-gaps { display: grid; gap: 5px; margin-top: 4px; }
.rail-gaps span { padding: 5px 7px; background: var(--warn-soft); color: var(--warn); font-size: 10px; line-height: 1.5; }
.score-row { display: flex; justify-content: space-between; align-items: baseline; padding: 5px 0; border-bottom: 1px solid var(--line); }
.score-row:last-child { border-bottom: 0; }
.score-row span { color: var(--muted); font-size: var(--text-xs); }
.score-row b { font-family: var(--font-mono); font-size: var(--text-sm); font-weight: 500; }

@media (max-width: 1180px) {
  .ledger-head, .ledger-row { grid-template-columns: minmax(0, 1.8fr) 90px minmax(0, 1.2fr) 24px; }
  .ledger-head span:nth-child(4), .ledger-row .ledger-next { display: none; }
  .case-layout { grid-template-columns: 1fr; }
  .case-rail { position: static; grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 900px) {
  .ledger-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .ledger-head { display: none; }
  .ledger-row { grid-template-columns: 1fr; gap: 8px; }
  .case-source { grid-template-columns: 1fr; }
  .case-source__topics { padding-left: 0; border-left: 0; border-top: 1px solid var(--line); padding-top: 12px; }
  .case-inspectors, .case-rail { grid-template-columns: 1fr; }
  .case-head { flex-direction: column; }
  .case-actions { justify-content: flex-start; max-width: none; }
}

/* ── v2 视觉升级 ─────────────────────────────────────────────── */
.ledger-strip {
  gap: 10px;
  margin-bottom: 14px;
  border: 0;
  background: transparent;
}

.ledger-stat {
  padding: 16px 18px;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-1);
}

.ledger-stat--muted { background: var(--surface-2); }
.ledger-stat .eyebrow { font-size: 10px; color: var(--muted); letter-spacing: 0.16em; }

.ledger-stat strong {
  font-size: var(--text-2xl);
  font-weight: 600;
  letter-spacing: -0.02em;
}

.ledger-toolbar {
  border-radius: var(--r-lg);
  padding: 11px 12px;
  margin-bottom: 10px;
  box-shadow: var(--shadow-1);
}

.ledger-search {
  height: 34px;
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.ledger-search:focus-within {
  border-color: var(--accent);
  background: var(--surface);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

.ledger-segments {
  padding: 3px;
  gap: 2px;
  border-radius: var(--r-full);
}

.ledger-segments button {
  padding: 5px 11px;
  border-radius: var(--r-full);
  transition: background var(--t-fast), color var(--t-fast), box-shadow var(--t-fast);
}

.ledger-segments button:hover { color: var(--ink); }

.ledger-segments button.is-on {
  background: var(--surface);
  border-radius: var(--r-full);
  box-shadow: var(--shadow-1);
  font-weight: 500;
}

.ledger-table {
  border-radius: var(--r-lg);
  box-shadow: var(--shadow-1);
}

.ledger-head {
  padding: 11px 16px;
  letter-spacing: 0.1em;
  background: var(--surface-2);
}

.ledger-row {
  padding: 15px 16px;
  transition: background var(--t-fast), box-shadow var(--t-fast);
}

.ledger-row:hover {
  background: var(--surface-2);
  box-shadow: inset 3px 0 0 var(--accent);
}

.ledger-main strong { font-weight: 600; letter-spacing: -0.008em; }

.topic-list { border-radius: var(--r-lg); box-shadow: var(--shadow-1); }
.topic-detail { border-radius: var(--r-lg); box-shadow: var(--shadow-1); }

</style>
