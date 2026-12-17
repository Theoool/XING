<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  CircleSlash,
  Flame,
  GitBranch,
  Layers,
  Loader2,
  Quote,
  Radar,
  RefreshCw,
  Target,
  UserRound,
} from 'lucide-vue-next'
import { NButton, NEmpty, NProgress, NSkeleton, NTag } from 'naive-ui'
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  createCreativeSession,
  extractAtoms,
  fetchAssetCandidates,
  fetchAssetPipeline,
  fetchLeadBrief,
  fetchLeads,
  fetchProfile,
  fetchRecommendations,
  generateIdeas,
  judgeLeads,
  mineSession,
  promoteIdeaToTopic,
  recordRecommendationClick,
  updateLeadVerdictStatus,
  waitForTask,
} from '@/api'
import type {
  AssetCandidate,
  AssetPipeline,
  Lead,
  LeadBrief,
  Profile,
  Recommendation,
} from '@/api/types'
import { createWorkflow } from '@/api/workflows'
import MeterBar from '@/components/MeterBar.vue'
import PageHead from '@/components/PageHead.vue'
import CreativeBriefDrawer from '@/components/CreativeBriefDrawer.vue'
import CreativeSessionPanel from '@/components/CreativeSessionPanel.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

type Tab = 'hot' | 'match' | 'asset'
type StatusFilter = 'ALL' | 'NEW' | 'SAVED' | 'RESEARCHING'
const STATUS_CHIPS: Array<{ label: string; value: StatusFilter }> = [
  { label: '全部', value: 'ALL' },
  { label: '新', value: 'NEW' },
  { label: '已保存', value: 'SAVED' },
  { label: '调研中', value: 'RESEARCHING' },
]

function readTab(value: unknown): Tab {
  return value === 'match' ? 'match' : value === 'asset' ? 'asset' : 'hot'
}

function readStatus(value: unknown): StatusFilter {
  if (value === 'new') return 'NEW'
  if (value === 'saved') return 'SAVED'
  if (value === 'researching') return 'RESEARCHING'
  return 'ALL'
}

const tab = ref<Tab>(readTab(route.query.tab))
const initialLeadFocus = typeof route.query.lead === 'string' && !!route.query.lead
/* 只看「与我有关」：素材（material）也算有关，因为它能当引文用。 */
const onlyRelevant = ref(initialLeadFocus ? false : route.query.relevant !== '0')
const onlyUnresearched = ref(initialLeadFocus ? false : route.query.unresearched !== '0')
const statusFilter = ref<StatusFilter>(initialLeadFocus ? 'ALL' : readStatus(route.query.status))
const targetLeadId = computed(() => (typeof route.query.lead === 'string' ? route.query.lead : ''))
const targetIdeaId = computed(() => (typeof route.query.idea === 'string' ? route.query.idea : ''))
const expandedLeadId = ref('')
const highlightedLeadId = ref('')
const highlightedIdeaId = ref('')
let highlightTimer: number | undefined
let lastFocusToken = ''
const researchingKey = ref('')
const researchStatus = ref('')
const researchError = ref('')
const pipelineBusy = ref(false)
const pipelineStep = ref('')
const pipelineProgress = ref(0)

const wsId = computed(() => app.currentWorkspaceId)

/*
 * 两条线各查各的，查询键不共用。
 * 热点线判过的不影响匹配线 —— 它们对「值不值得写」的取法不同：
 * 热点看外面在发生什么，匹配只看判据给出的 topic。
 */
const hotQuery = useQuery({
  queryKey: computed(() => ['leads', 'hot', wsId.value]),
  queryFn: () => fetchLeads(wsId.value, 'hot', 60, 48),
  enabled: computed(() => !!wsId.value),
})
const matchQuery = useQuery({
  queryKey: computed(() => ['leads', 'match', wsId.value]),
  // 匹配线首次要现判一批（约 8 秒），所以只在切到这个 tab 时才发请求。
  queryFn: () => fetchLeads(wsId.value, 'match', 12, 48),
  enabled: computed(() => !!wsId.value && tab.value === 'match'),
})
const assetQuery = useQuery({
  queryKey: computed(() => ['asset-candidates', wsId.value]),
  queryFn: () => fetchAssetCandidates(wsId.value, 20),
  enabled: computed(() => !!wsId.value && tab.value === 'asset'),
})
const pipelineQuery = useQuery({
  queryKey: computed(() => ['asset-pipeline', wsId.value]),
  queryFn: () => fetchAssetPipeline(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const recommendationQuery = useQuery({
  queryKey: computed(() => ['recommendations', wsId.value]),
  queryFn: () => fetchRecommendations(wsId.value, 10),
  enabled: computed(() => !!wsId.value),
})
const briefQuery = useQuery({
  queryKey: computed(() => ['lead-brief', wsId.value]),
  queryFn: () => fetchLeadBrief(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const profileQuery = useQuery({
  queryKey: computed(() => ['profile', wsId.value]),
  queryFn: () => fetchProfile(wsId.value),
  enabled: computed(() => !!wsId.value),
})

const hot = computed<Lead[]>(() => hotQuery.data.value ?? [])
const matchLeads = computed<Lead[]>(() => matchQuery.data.value ?? [])
const assetCandidates = computed<AssetCandidate[]>(() => assetQuery.data.value ?? [])
const briefOpen = ref(false)
const briefIdea = ref<AssetCandidate | null>(null)
const pipeline = computed<AssetPipeline | null>(() => pipelineQuery.data.value ?? null)
const recommendations = computed<Recommendation[]>(() => recommendationQuery.data.value ?? [])
const brief = computed<LeadBrief | null>(() => briefQuery.data.value ?? null)
const profile = computed<Profile | null>(() => profileQuery.data.value ?? null)

function leadStatus(item: Lead) {
  return item.verdict?.status ?? 'NEW'
}

function passStatus(status?: string | null, keepIgnored = false) {
  if (status === 'IGNORED' && !keepIgnored) return false
  if (statusFilter.value === 'ALL') return true
  return (status ?? 'NEW') === statusFilter.value
}

/* 已保存的线索固定到最前：用户已经明确说过「这条有用」，不该被新内容挤下去。 */
function pinSaved<T>(items: T[], statusOf: (item: T) => string | null | undefined) {
  return [...items].sort(
    (a, b) => Number(statusOf(b) === 'SAVED') - Number(statusOf(a) === 'SAVED'),
  )
}

function keepLead(item: Lead) {
  return !!targetLeadId.value && item.event_id === targetLeadId.value
}

const visibleHot = computed(() =>
  pinSaved(
    (onlyRelevant.value ? hot.value.filter((item) => isRelevant(item) || keepLead(item)) : hot.value).filter(
      (item) => passStatus(leadStatus(item), keepLead(item)),
    ),
    leadStatus,
  ),
)
const visibleMatch = computed(() =>
  pinSaved(
    (onlyUnresearched.value
      ? matchLeads.value.filter((item) => !item.researching_topic_id || keepLead(item))
      : matchLeads.value
    ).filter((item) => passStatus(leadStatus(item), keepLead(item))),
    leadStatus,
  ),
)

function isRelevant(item: Lead) {
  // 未判定不等于无关；保留给用户看。已判 none 的默认隐藏。
  return item.verdict?.tier !== 'none'
}

const topRecommendation = computed(
  () => recommendations.value.find((item) => item.verdict_status !== 'IGNORED') ?? null,
)

const STATUS_LABEL: Record<string, string> = {
  NEW: '新线索',
  SAVED: '已保存',
  RESEARCHING: '调研中',
  TOPIC: '已出题',
  IGNORED: '已忽略',
}

function statusLabel(status?: string | null) {
  return STATUS_LABEL[status ?? 'NEW'] ?? status ?? '新线索'
}

function headline(item: Lead) {
  // 判据给的标题是按 strategy.titles 改过的；没有就退回原文标题。
  return item.verdict?.headline || item.title
}

function angleLine(item: Lead) {
  return item.verdict?.angle || item.summary || '来源没有提供摘要，打开原文核对。'
}

function sourceSummary(item: Lead) {
  if (item.source_count > 1) return `${item.source_count} 家报道`
  return item.source_names?.[0] ?? '单一来源'
}

const TIER_LABEL: Record<string, string> = {
  topic: '能写',
  material: '可当素材',
  none: '与你无关',
}

function tierLabel(item: Lead) {
  const tier = item.verdict?.tier
  return tier ? (TIER_LABEL[tier] ?? tier) : '未判定'
}

function pillarShare(item: Lead) {
  const id = item.verdict?.pillar_id
  if (!id || !brief.value) return 0
  return (brief.value.pillars.find((p) => p.id === id)?.share ?? 0) * 100
}

const REC_SOURCE_LABEL: Record<string, string> = {
  ASSET: '资产派生',
  MATCH: '外部匹配',
  HOT: '热点',
}

function recSourceLabel(item: Recommendation) {
  return REC_SOURCE_LABEL[item.source] ?? item.source
}

function recReason(item: Recommendation) {
  return item.reasons[0] || item.summary || `${recSourceLabel(item)}候选`
}

const judgeMutation = useMutation({
  mutationFn: (kind: 'hot' | 'match') => judgeLeads(wsId.value, kind, kind === 'hot' ? 30 : 40, 48),
  onSuccess: async (result) => {
    await queryClient.invalidateQueries({ queryKey: ['leads'] })
    app.toast(`已判 ${result.judged} 条：能写 ${result.topic} / 素材 ${result.material}`, 'ok')
  },
  onError: (error) => {
    app.toast(error instanceof Error ? error.message : '判定失败', 'bad')
  },
})

function openBrief(item: AssetCandidate) {
  briefIdea.value = item
  briefOpen.value = true
}

const promoteMutation = useMutation({
  mutationFn: (candidate: { id: string }) => promoteIdeaToTopic(wsId.value, candidate.id),
  onSuccess: async (topic) => {
    await queryClient.invalidateQueries({ queryKey: ['asset-candidates', wsId.value] })
    app.toast('已提升为选题，进入选题池', 'ok')
    void router.push(`/topics/${topic.id}`)
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '提升失败', 'bad'),
})

const researchMutation = useMutation({
  mutationFn: async (input: {
    key: string
    eventId: string
    title: string
    verdictId?: string
  }) => {
    researchingKey.value = input.key
    researchStatus.value = '正在创建调研任务…'
    researchError.value = ''
    if (input.verdictId) {
      void updateLeadVerdictStatus(wsId.value, input.verdictId, 'RESEARCHING').catch(() => undefined)
    }
    const queue = await import('@/api/skills-tasks')
      .then((api) => api.getQueueStatus(wsId.value))
      .catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    // 线索是事件粒度，直接拿 event_id 当种子；之后工作流页面实时展示展开与检测。
    const result = await createWorkflow(wsId.value, {
      seed_type: 'event',
      event_id: input.eventId,
    })
    researchStatus.value = '已进入工作流，正在打开…'
    await queryClient.invalidateQueries({ queryKey: ['leads'] })
    return result.workflow_id
  },
  onSuccess: (workflowId, variables) => {
    researchingKey.value = ''
    researchStatus.value = ''
    if (variables.verdictId) {
      void updateLeadVerdictStatus(wsId.value, variables.verdictId, 'TOPIC').catch(() => undefined)
    }
    app.toast('调研工作流已开始', 'ok')
    void router.push(`/workflows/${workflowId}`)
  },
  onError: (error, variables) => {
    researchingKey.value = ''
    researchStatus.value = ''
    researchError.value = error instanceof Error ? error.message : '调研失败'
    if (variables.verdictId) {
      void updateLeadVerdictStatus(wsId.value, variables.verdictId, 'NEW').catch(() => undefined)
    }
    app.toast(researchError.value, 'bad')
  },
})

/**
 * 资产派生的一键链路：补原子 → 建 ASSET 会话 → 挖信号 → 生成创意。
 * 之前这条链路只存在于 Studio，Studio 下线后就没有入口了。
 */
async function runAssetPipeline() {
  const workspaceId = wsId.value
  const stats = pipeline.value
  if (!workspaceId || !stats || pipelineBusy.value) return
  const audience = stats.default_audience || profile.value?.target_audience || ''
  if (!audience) {
    app.toast('战略/画像里还没有目标受众，先在运营里补上', 'bad')
    return
  }

  pipelineBusy.value = true
  pipelineStep.value = '准备资产…'
  pipelineProgress.value = 5
  let failed = 0
  try {
    const queue = [...stats.missing_atom_asset_ids]
    const total = queue.length
    let done = 0
    const lanes = Array.from({ length: Math.min(4, Math.max(1, total)) }, async () => {
      for (;;) {
        const assetId = queue.shift()
        if (!assetId) return
        try {
          const ref = await extractAtoms(workspaceId, assetId)
          const task = await waitForTask(
            workspaceId,
            ref.task_id,
            () => undefined,
            1200,
            180_000,
          )
          if (task.status === 'FAILED') failed += 1
        } catch {
          failed += 1
        } finally {
          done += 1
          pipelineProgress.value = 5 + Math.round((done / Math.max(1, total)) * 55)
          pipelineStep.value = `提取原子 ${done}/${total}${failed ? `，${failed} 篇失败` : ''}`
        }
      }
    })
    await Promise.all(lanes)

    pipelineStep.value = '正在挖掘信号…'
    pipelineProgress.value = 68
    const session = await createCreativeSession(workspaceId, {
      goal:
        stats.default_goal ||
        profile.value?.positioning ||
        '从已有资产里找到能继续写、且有原文证据支撑的选题',
      audience,
      format: '长文',
      source_scope: { mode: 'ALL', ids: [] },
      research_mode: 'ASSET',
    })
    const mining = await mineSession(workspaceId, session.id)
    const mined = await waitForTask(
      workspaceId,
      mining.task_id,
      () => undefined,
      1500,
      180_000,
    )
    if (mined.status === 'FAILED') {
      throw new Error(mined.error?.message ?? '信号挖掘失败')
    }

    pipelineStep.value = '正在生成创意…'
    pipelineProgress.value = 88
    const generation = await generateIdeas(workspaceId, session.id)
    const generated = await waitForTask(
      workspaceId,
      generation.task_id,
      () => undefined,
      1500,
      180_000,
    )
    if (generated.status === 'FAILED') {
      throw new Error(generated.error?.message ?? '创意生成失败')
    }

    pipelineProgress.value = 100
    pipelineStep.value = '完成'
    await Promise.all([pipelineQuery.refetch(), assetQuery.refetch()])
    app.toast(
      failed ? `资产派生完成；${failed} 篇资产没能提取出原子` : '资产派生完成，候选已刷新',
      failed ? 'plain' : 'ok',
    )
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '资产派生失败', 'bad')
  } finally {
    pipelineBusy.value = false
  }
}

function research(item: Lead) {
  researchMutation.mutate({
    key: `${tab.value}:${item.event_id}`,
    eventId: item.event_id,
    title: item.title,
    verdictId: item.verdict?.id,
  })
}

function openResearched(topicId: string | null) {
  if (topicId) void router.push(`/topics/${topicId}`)
}

async function refresh() {
  await Promise.all([
    hotQuery.refetch(),
    briefQuery.refetch(),
    profileQuery.refetch(),
    recommendationQuery.refetch(),
    tab.value === 'match' ? matchQuery.refetch() : tab.value === 'asset' ? assetQuery.refetch() : Promise.resolve(),
  ])
  app.toast('线索已刷新', 'ok')
}

function currentQuery(): Record<string, string> {
  const query: Record<string, string> = {}
  for (const [key, value] of Object.entries(route.query)) {
    if (typeof value === 'string' && value) query[key] = value
  }
  return query
}

function replaceQuery(patch: Record<string, string | undefined>) {
  const next = currentQuery()
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || value === '') delete next[key]
    else next[key] = value
  }
  void router.replace({ query: next })
}

function switchTab(next: Tab) {
  if (tab.value === next && !targetLeadId.value && !targetIdeaId.value) return
  replaceQuery({ tab: next, lead: undefined, idea: undefined })
}

function setStatusFilter(next: StatusFilter) {
  if (statusFilter.value === next && !targetLeadId.value && !targetIdeaId.value) return
  replaceQuery({
    status: next === 'ALL' ? undefined : next.toLowerCase(),
    lead: undefined,
    idea: undefined,
  })
}

function toggleRelevant() {
  replaceQuery({ relevant: onlyRelevant.value ? '0' : undefined, lead: undefined, idea: undefined })
}

function toggleUnresearched() {
  replaceQuery({ unresearched: onlyUnresearched.value ? '0' : undefined, lead: undefined, idea: undefined })
}

function focusLead(eventId: string, targetTab: 'hot' | 'match' = 'hot') {
  replaceQuery({
    tab: targetTab,
    lead: eventId,
    idea: undefined,
    status: undefined,
    relevant: undefined,
    unresearched: undefined,
  })
}

function focusIdea(ideaId: string) {
  replaceQuery({
    tab: 'asset',
    idea: ideaId,
    lead: undefined,
    status: undefined,
    relevant: undefined,
    unresearched: undefined,
  })
}

function openRecommendation(item: Recommendation) {
  void recordRecommendationClick(wsId.value, {
    source: item.source,
    item_id: item.id,
    event_id: item.event_id,
  })
  if (item.promoted_topic_id) {
    void router.push(`/topics/${item.promoted_topic_id}`)
    return
  }
  if (item.source === 'ASSET') {
    focusIdea(item.id)
    return
  }
  if (item.event_id) {
    focusLead(item.event_id, item.source === 'HOT' ? 'hot' : 'match')
  }
}

function syncStateFromRoute() {
  tab.value = readTab(route.query.tab)
  const hasLead = typeof route.query.lead === 'string' && !!route.query.lead
  statusFilter.value = hasLead ? 'ALL' : readStatus(route.query.status)
  onlyRelevant.value = hasLead ? false : route.query.relevant !== '0'
  onlyUnresearched.value = hasLead ? false : route.query.unresearched !== '0'
}

function cueElement(kind: 'lead' | 'idea', id: string) {
  const attr = kind === 'lead' ? 'leadId' : 'ideaId'
  const selector = kind === 'lead' ? '[data-lead-id]' : '[data-idea-id]'
  return (
    Array.from(document.querySelectorAll<HTMLElement>(selector)).find(
      (element) => element.dataset[attr] === id,
    ) ?? null
  )
}

function flashTarget(kind: 'lead' | 'idea', id: string) {
  if (highlightTimer) window.clearTimeout(highlightTimer)
  if (kind === 'lead') {
    highlightedLeadId.value = id
    highlightedIdeaId.value = ''
  } else {
    highlightedIdeaId.value = id
    highlightedLeadId.value = ''
  }
  highlightTimer = window.setTimeout(() => {
    highlightedLeadId.value = ''
    highlightedIdeaId.value = ''
  }, 2000)
}

function scrollBehavior(): ScrollBehavior {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
}

async function applyFocus(force = false) {
  const leadId = targetLeadId.value
  const ideaId = targetIdeaId.value
  if (!leadId && !ideaId) {
    lastFocusToken = ''
    return
  }

  if (leadId && tab.value !== 'asset') {
    if ((tab.value === 'hot' && hotQuery.isLoading.value) || (tab.value === 'match' && matchQuery.isLoading.value)) {
      return
    }
    const items = tab.value === 'hot' ? hot.value : matchLeads.value
    if (!items.some((item) => item.event_id === leadId)) return
    const token = `lead:${tab.value}:${leadId}`
    if (!force && lastFocusToken === token) return
    lastFocusToken = token
    expandedLeadId.value = leadId
    await nextTick()
    const element = cueElement('lead', leadId)
    if (!element) return
    element.scrollIntoView({ behavior: scrollBehavior(), block: 'center' })
    flashTarget('lead', leadId)
    return
  }

  if (ideaId && tab.value === 'asset') {
    if (assetQuery.isLoading.value) return
    if (!assetCandidates.value.some((item) => item.id === ideaId)) return
    const token = `idea:${ideaId}`
    if (!force && lastFocusToken === token) return
    lastFocusToken = token
    await nextTick()
    const element = cueElement('idea', ideaId)
    if (!element) return
    element.scrollIntoView({ behavior: scrollBehavior(), block: 'center' })
    flashTarget('idea', ideaId)
  }
}

watch(
  () => [
    route.query.tab,
    route.query.status,
    route.query.relevant,
    route.query.unresearched,
    route.query.lead,
    route.query.idea,
  ],
  () => {
    syncStateFromRoute()
    expandedLeadId.value = targetLeadId.value
    lastFocusToken = ''
    void applyFocus()
  },
  { immediate: true },
)

watch(
  () => [
    hot.value,
    matchLeads.value,
    assetCandidates.value,
    hotQuery.isLoading.value,
    matchQuery.isLoading.value,
    assetQuery.isLoading.value,
  ],
  () => {
    void applyFocus()
  },
)

const currentLeads = computed(() => (tab.value === 'match' ? visibleMatch.value : visibleHot.value))
const leadLoading = computed(() =>
  tab.value === 'match' ? matchQuery.isLoading.value : hotQuery.isLoading.value,
)

function tabCount(kind: Tab) {
  if (kind === 'hot') return hotQuery.isLoading.value ? '—' : hot.value.length
  if (kind === 'match') {
    if (matchQuery.data.value) return matchLeads.value.length
    return recommendationQuery.isLoading.value
      ? '—'
      : recommendations.value.filter((item) => item.source === 'MATCH').length
  }
  if (assetQuery.data.value) return assetCandidates.value.length
  return recommendationQuery.isLoading.value
    ? '—'
    : recommendations.value.filter((item) => item.source === 'ASSET').length
}

function isLeadExpanded(item: Lead) {
  return expandedLeadId.value === item.event_id
}

function toggleLeadRow(item: Lead) {
  expandedLeadId.value = isLeadExpanded(item) ? '' : item.event_id
}

function leadScoreValue(item: Lead) {
  const raw = tab.value === 'match' ? item.verdict?.confidence ?? 0 : item.heat
  return Math.round(raw * 100)
}

function leadPrimaryMeta(item: Lead) {
  if (tab.value === 'match' && item.verdict?.pillar_name) {
    return `${item.verdict.pillar_name} · ${sourceSummary(item)}`
  }
  return sourceSummary(item)
}

function leadStateLabel(item: Lead) {
  if (item.researching_topic_id) return '已出题'
  const status = item.verdict?.status
  if (status && status !== 'NEW') return statusLabel(status)
  return tierLabel(item)
}

function leadStateTone(item: Lead) {
  if (item.researching_topic_id || item.verdict?.status === 'TOPIC') return 'info'
  if (item.verdict?.status === 'SAVED' || item.verdict?.tier === 'topic') return 'ok'
  if (item.verdict?.status === 'RESEARCHING' || item.verdict?.tier === 'material') return 'warn'
  return 'muted'
}

type LeadMetric = {
  label: string
  value: number
  display: string
  tone: 'accent' | 'ok' | 'info' | 'warn'
}

function leadMetrics(item: Lead): LeadMetric[] {
  if (tab.value === 'match') {
    return [
      {
        label: '置信',
        value: (item.verdict?.confidence ?? 0) * 100,
        display: String(Math.round((item.verdict?.confidence ?? 0) * 100)),
        tone: 'ok',
      },
      {
        label: '栏目份额',
        value: pillarShare(item),
        display: String(Math.round(pillarShare(item))),
        tone: 'accent',
      },
      {
        label: '热度',
        value: item.heat * 100,
        display: String(Math.round(item.heat * 100)),
        tone: 'info',
      },
    ]
  }
  return [
    {
      label: '热度',
      value: item.heat * 100,
      display: String(Math.round(item.heat * 100)),
      tone: 'accent',
    },
    {
      label: '社媒',
      value: item.social * 100,
      display: String(Math.round(item.social * 100)),
      tone: 'info',
    },
    {
      label: '信源',
      value: Math.min(100, item.source_count * 20),
      display: String(item.source_count),
      tone: 'ok',
    },
  ]
}

function hasRelevance(item: Lead) {
  return (
    item.profile_match_score !== undefined ||
    item.strategy_match_score !== undefined ||
    item.asset_match_score !== undefined ||
    item.style_match_score !== undefined ||
    !!item.match_reasons?.length ||
    !!item.context_missing
  )
}

const emptyLeadDescription = computed(() => {
  if (tab.value === 'match') return '这一批里没有判成「能写」的'
  if (onlyRelevant.value) return '当前只看「与我有关」；先判定前 30 条，或关闭这个筛选'
  return '还没有热点线索'
})

const profileFields = computed(() => {
  const p = profile.value
  if (!p) return []
  return [
    { label: '定位', value: p.positioning },
    { label: '差异化', value: p.differentiation },
    { label: '目标读者', value: p.target_audience },
    { label: '读者卡点', value: p.audience_pain },
  ].filter((item) => item.value)
})

const matchError = computed(() => {
  const error = matchQuery.error.value
  if (!error) return ''
  const message = error instanceof Error ? error.message : ''
  if (/战略|strategy/i.test(message)) return '需要先创建并激活战略，判据才有输入。'
  return message || '匹配线索读取失败'
})
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead
        eyebrow="发现"
        title="外面在发生什么，什么与你有关"
        sub="线索不是选题；调研确认后才会进入选题池。"
      >
        <template #actions>
          <NButton secondary @click="router.push('/discover/all')">
            <template #icon><Layers :size="14" /></template>
            阅览全部
          </NButton>
          <NButton secondary :loading="hotQuery.isFetching.value" @click="refresh">
            <template #icon><RefreshCw :size="14" /></template>
            刷新线索
          </NButton>
          <NButton type="primary" @click="router.push('/topics')">
            去选题池 <ArrowRight :size="14" />
          </NButton>
        </template>
      </PageHead>

      <div class="discover-toolbar">
        <div class="seg-tabs" role="tablist" aria-label="线索类型">
          <button
            class="seg-tab"
            :class="{ 'is-on': tab === 'hot' }"
            role="tab"
            :aria-selected="tab === 'hot'"
            @click="switchTab('hot')"
          >
            <Flame :size="14" />
            热点
            <span class="mono">{{ tabCount('hot') }}</span>
          </button>
          <button
            class="seg-tab"
            :class="{ 'is-on': tab === 'match' }"
            role="tab"
            :aria-selected="tab === 'match'"
            @click="switchTab('match')"
          >
            <Target :size="14" />
            匹配
            <span class="mono">{{ tabCount('match') }}</span>
          </button>
          <button
            class="seg-tab"
            :class="{ 'is-on': tab === 'asset' }"
            role="tab"
            :aria-selected="tab === 'asset'"
            @click="switchTab('asset')"
          >
            <Layers :size="14" />
            资产派生
            <span class="mono">{{ tabCount('asset') }}</span>
          </button>
        </div>

        <div v-if="tab !== 'asset'" class="filter-bar">
          <div class="filter-chips" role="group" aria-label="线索筛选">
            <button
              v-for="chip in STATUS_CHIPS"
              :key="chip.value"
              class="filter-chip"
              :class="{ 'is-on': statusFilter === chip.value }"
              @click="setStatusFilter(chip.value)"
            >
              {{ chip.label }}
            </button>
            <button
              v-if="tab === 'hot'"
              class="filter-chip"
              :class="{ 'is-on': onlyRelevant }"
              @click="toggleRelevant"
            >
              与我有关
            </button>
            <button
              v-else
              class="filter-chip"
              :class="{ 'is-on': onlyUnresearched }"
              @click="toggleUnresearched"
            >
              只看未调研
            </button>
          </div>
          <button
            class="text-action"
            :disabled="judgeMutation.isPending.value"
            @click="judgeMutation.mutate(tab === 'match' ? 'match' : 'hot')"
          >
            <Loader2 v-if="judgeMutation.isPending.value" :size="12" class="spin" />
            {{ tab === 'hot' ? '判定前 30 条' : '再判一批' }}
          </button>
        </div>

        <div v-else class="filter-bar">
          <span class="toolbar-note">
            来自 {{ pipeline?.assets_with_atoms ?? '—' }} 篇有原子资产 /
            {{ pipeline?.asset_signals ?? '—' }} 条资产信号 /
            {{ pipeline?.asset_ideas ?? '—' }} 条创意
          </span>
          <button class="text-action" @click="router.push('/library')">补资产</button>
        </div>
      </div>

      <div class="discover-layout">
        <main class="discover-main">
          <div v-if="recommendationQuery.isLoading.value" class="priority-banner priority-banner--skeleton" aria-hidden="true" />
          <button v-else-if="topRecommendation" class="priority-banner" @click="openRecommendation(topRecommendation)">
            <span class="priority-banner__eyebrow">今日优先</span>
            <span class="priority-banner__copy">
              <strong>{{ topRecommendation.title }}</strong>
              <small>{{ recReason(topRecommendation) }}</small>
            </span>
            <span class="priority-banner__source">{{ recSourceLabel(topRecommendation) }}</span>
            <ArrowRight :size="14" />
          </button>

          <div v-if="researchingKey" class="research-bar">
            <div class="research-bar__head">
              <Loader2 :size="14" class="spin" />
              <strong>{{ researchStatus }}</strong>
              <span class="mono muted">{{ researchingKey.startsWith('hot:') ? '热点线索' : '匹配线索' }}</span>
            </div>
            <NProgress type="line" :percentage="60" :show-indicator="false" :height="4" processing />
            <span class="research-bar__hint">调研完成后会自动跳到选题池；这段时间不需要守着页面。</span>
          </div>

          <div v-if="researchError" class="research-error">
            <CircleSlash :size="14" />
            <span>{{ researchError }}</span>
          </div>

          <template v-if="tab !== 'asset'">
            <div v-if="tab === 'match' && matchError" class="empty card">
              <NEmpty :description="matchError">
                <template #extra>
                  <NButton size="small" type="primary" @click="router.push('/operations?tab=strategy')">
                    先建战略
                  </NButton>
                </template>
              </NEmpty>
            </div>

            <div v-else-if="leadLoading" class="col gap-3">
              <NSkeleton v-for="i in 6" :key="i" height="58px" />
              <span v-if="tab === 'match'" class="muted loading-note">
                首次进入要现判一批（约 8 秒），之后走缓存。
              </span>
            </div>

            <div v-else-if="!currentLeads.length" class="empty card">
              <NEmpty :description="emptyLeadDescription">
                <template #extra>
                  <span v-if="tab === 'match'" class="muted empty-note">
                    这是供给问题，不是排序问题：48 小时内真正能写成一篇的通常只有个位数。点「再判一批」扩大范围。
                  </span>
                  <span v-else class="muted empty-note">
                    需要 RSS 采集器持续入库；同一件事的多家报道会自动并成一条。
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="lead-list">
              <article
                v-for="item in currentLeads"
                :key="item.event_id"
                class="lead-row"
                :class="{
                  'is-expanded': isLeadExpanded(item),
                  'is-target': highlightedLeadId === item.event_id,
                  'is-dim': item.verdict?.tier === 'none',
                }"
                :data-lead-id="item.event_id"
                @click="toggleLeadRow(item)"
              >
                <div class="lead-row__summary">
                  <div class="lead-row__score">
                    <strong class="mono">{{ leadScoreValue(item) }}</strong>
                    <small>{{ tab === 'match' ? '置信' : '热度' }}</small>
                  </div>

                  <div class="lead-row__main">
                    <h3>{{ headline(item) }}</h3>
                    <div class="lead-row__meta">
                      <span class="truncate">{{ leadPrimaryMeta(item) }}</span>
                      <i>·</i>
                      <span class="nowrap">{{ relativeTime(item.published_at) }}</span>
                      <i>·</i>
                      <span class="lead-row__state" :class="`is-${leadStateTone(item)}`">{{ leadStateLabel(item) }}</span>
                    </div>
                  </div>

                  <div class="lead-row__actions">
                    <template v-if="!isLeadExpanded(item)">
                      <NButton
                        v-if="item.researching_topic_id"
                        size="small"
                        type="primary"
                        @click.stop="openResearched(item.researching_topic_id)"
                      >
                        查看选题
                      </NButton>
                      <NButton
                        v-else
                        size="small"
                        type="primary"
                        :disabled="!!researchingKey"
                        @click.stop="research(item)"
                      >
                        调研
                      </NButton>
                    </template>
                    <button
                      class="row-expander"
                      :aria-label="isLeadExpanded(item) ? '收起详情' : '展开详情'"
                      :aria-expanded="isLeadExpanded(item)"
                      @click.stop="toggleLeadRow(item)"
                    >
                      <ChevronDown :size="16" :class="{ 'is-open': isLeadExpanded(item) }" />
                    </button>
                  </div>
                </div>

                <div v-if="isLeadExpanded(item)" class="lead-row__details" @click.stop>
                  <div class="lead-row__story">
                    <p class="lead-row__angle">{{ angleLine(item) }}</p>
                    <p v-if="headline(item) !== item.title" class="lead-row__original">原文：{{ item.title }}</p>
                    <div v-if="item.verdict?.evidence" class="lead-row__evidence">
                      <Quote :size="12" />
                      <span>{{ item.verdict.evidence }}</span>
                    </div>
                    <div v-if="hasRelevance(item)" class="lead-row__relevance">
                      <span v-if="item.profile_match_score !== undefined">IP {{ Math.round(item.profile_match_score * 100) }}</span>
                      <span v-if="item.strategy_match_score !== undefined">战略 {{ Math.round(item.strategy_match_score * 100) }}</span>
                      <span v-if="item.asset_match_score !== undefined">资产 {{ Math.round(item.asset_match_score * 100) }}</span>
                      <span v-if="tab === 'match' && item.style_match_score !== undefined">
                        风格 {{ Math.round(item.style_match_score * 100) }}
                      </span>
                      <em v-if="item.match_reasons?.length">{{ item.match_reasons.join('；') }}</em>
                      <em v-else-if="item.context_missing" class="is-warn">还没有画像/战略，当前只按热度排序</em>
                    </div>
                  </div>

                  <div class="lead-row__metrics">
                    <div v-for="metric in leadMetrics(item)" :key="metric.label" class="lead-metric">
                      <span>{{ metric.label }}</span>
                      <MeterBar :value="metric.value" :tone="metric.tone" :height="3" />
                      <em class="mono">{{ metric.display }}</em>
                    </div>
                    <div class="lead-row__detail-actions">
                      <NButton
                        v-if="item.researching_topic_id"
                        size="small"
                        type="primary"
                        @click="openResearched(item.researching_topic_id)"
                      >
                        查看已有选题 <ArrowUpRight :size="12" />
                      </NButton>
                      <NButton v-else size="small" type="primary" :disabled="!!researchingKey" @click="research(item)">
                        <template #icon><Radar :size="13" /></template>
                        {{ tab === 'match' ? '调研成选题' : '调研这条线索' }}
                      </NButton>
                    </div>
                  </div>
                </div>
              </article>
            </div>
          </template>

          <template v-else>
            <div v-if="pipeline" class="pipeline card">
              <div class="pipeline__head">
                <div>
                  <span class="eyebrow">资产派生链路</span>
                  <h3>旧文 → 原子 → 信号 → 创意</h3>
                </div>
                <span class="mono muted">
                  {{ pipeline.assets_total }} 篇资产 · {{ pipeline.assets_with_body }} 篇有正文
                </span>
              </div>

              <div class="pipeline__steps">
                <span class="pipeline__step">资产 {{ pipeline.assets_total }}</span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step" :class="{ 'is-warn': pipeline.assets_with_atoms < pipeline.assets_total }">
                  有原子 {{ pipeline.assets_with_atoms }}
                </span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step">{{ pipeline.atoms_total }} 条原子</span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step" :class="{ 'is-warn': pipeline.asset_signals === 0 }">
                  {{ pipeline.asset_signals }} 条资产信号
                </span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step" :class="{ 'is-warn': pipeline.asset_ideas === 0 }">
                  {{ pipeline.asset_ideas }} 条创意
                </span>
              </div>

              <p v-if="!pipeline.assets_with_atoms" class="pipeline__hint">
                当前资产库还没有提取过原子。已有的信号/创意来自选题调研，不计入资产派生。
              </p>
              <p v-else-if="!pipeline.asset_ideas" class="pipeline__hint">
                原子已就绪，但还没有跑过资产会话；点下面生成第一批候选。
              </p>

              <div class="pipeline__actions">
                <NButton
                  type="primary"
                  :loading="pipelineBusy"
                  :disabled="pipelineBusy || pipeline.assets_with_body === 0"
                  @click="runAssetPipeline"
                >
                  {{
                    pipeline.missing_atom_count
                      ? `补 ${pipeline.missing_atom_count} 篇原子并生成候选`
                      : pipeline.asset_ideas
                        ? '再生成一批候选'
                        : '生成资产派生候选'
                  }}
                </NButton>
                <span v-if="pipelineStep" class="muted">{{ pipelineStep }}</span>
                <span v-else class="muted pipeline__note">
                  原子提取 + 信号挖掘 + 创意生成，{{ pipeline.assets_total }} 篇大约 3–6 分钟
                </span>
                <span class="grow" />
                <CreativeSessionPanel :workspace-id="wsId" />
              </div>
              <NProgress
                v-if="pipelineBusy"
                type="line"
                :percentage="pipelineProgress"
                :show-indicator="false"
                :height="4"
                processing
              />
            </div>

            <div v-if="assetQuery.isLoading.value" class="col gap-3">
              <NSkeleton v-for="i in 3" :key="i" height="110px" />
            </div>
            <div v-else-if="!assetCandidates.length" class="empty card">
              <NEmpty description="还没有资产派生候选">
                <template #extra>
                  <span class="muted empty-note">
                    点上方「补原子并生成候选」，系统会先提取原子，再挖信号、生成创意。
                  </span>
                </template>
              </NEmpty>
            </div>
            <div v-else class="asset-list">
              <article
                v-for="item in assetCandidates"
                :key="item.id"
                class="asset-lead"
                :class="{ 'is-target': highlightedIdeaId === item.id }"
                :data-idea-id="item.id"
              >
                <div class="asset-lead__score">
                  <span class="display">{{ Math.round(item.score) }}</span>
                  <small>候选分</small>
                </div>
                <div class="grow" style="min-width: 0">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <NTag type="success" size="small">{{ item.signal_types.join(' / ') || '信号' }}</NTag>
                    <NTag size="small">来源 {{ item.source_assets.length }} 篇</NTag>
                    <NTag size="small">引文 {{ item.evidence_count }}</NTag>
                    <NTag v-if="item.promoted_topic_id" type="info" size="small">已进入选题池</NTag>
                  </div>
                  <h3>{{ item.title }}</h3>
                  <p>{{ item.one_liner }}</p>
                  <div class="asset-lead__thesis">{{ item.thesis }}</div>
                  <div class="asset-lead__scores">
                    <span>拟合 {{ item.fit_score }}</span>
                    <span>新颖 {{ item.novelty_score }}</span>
                    <span>风险 {{ item.risk_score }}</span>
                    <span>成本 {{ item.effort_score }}</span>
                  </div>
                </div>
                <div class="asset-lead__actions">
                  <NButton
                    v-if="item.promoted_topic_id"
                    size="small"
                    type="primary"
                    @click="router.push(`/topics/${item.promoted_topic_id}`)"
                  >
                    查看选题
                  </NButton>
                  <NButton v-if="!item.promoted_topic_id" size="small" secondary @click="openBrief(item)">
                    写简报
                  </NButton>
                  <NButton
                    v-if="!item.promoted_topic_id"
                    size="small"
                    :loading="promoteMutation.isPending.value"
                    @click="promoteMutation.mutate({ id: item.id })"
                  >
                    <template #icon><ArrowUpRight :size="13" /></template>
                    提升为选题
                  </NButton>
                </div>
              </article>
            </div>
          </template>
        </main>

        <aside class="discover-aside">
          <section class="aside-card">
            <div class="aside-card__head">
              <span class="eyebrow">判据（写作资格怎么用）</span>
              <UserRound :size="15" style="color: var(--muted)" />
            </div>
            <p class="aside-card__headline">
              {{ brief?.identity ?? '还没有判据：先建战略与画像，机器才知道你的尺子。' }}
            </p>
            <div v-if="brief" class="profile-fields">
              <div v-for="pillar in brief.pillars.slice(0, 6)" :key="pillar.id">
                <span>{{ pillar.name }} · {{ Math.round(pillar.share * 100) }}%</span>
                <p>{{ pillar.must_have[0] ?? '—' }}</p>
              </div>
            </div>
            <p v-if="brief?.guards.length" class="aside-note">
              红线：{{ brief.guards.slice(0, 2).join('；') }}
            </p>
          </section>

          <section class="aside-card">
            <div class="aside-card__head">
              <span class="eyebrow">画像</span>
              <UserRound :size="15" style="color: var(--muted)" />
            </div>
            <h3 class="display">{{ profile?.display_name ?? '还没有画像' }}</h3>
            <p class="aside-card__headline">{{ profile?.headline ?? '先反推一次画像，判据才有风格依据。' }}</p>
            <div v-if="profileFields.length" class="profile-fields">
              <div v-for="field in profileFields.slice(0, 2)" :key="field.label">
                <span>{{ field.label }}</span>
                <p>{{ field.value }}</p>
              </div>
            </div>
            <NButton size="small" secondary block @click="router.push('/insight?tab=profile')">
              查看完整画像 <ArrowUpRight :size="12" />
            </NButton>
          </section>

          <section class="aside-card aside-card--guide">
            <span class="eyebrow">这条路径怎么走</span>
            <div class="guide-step"><b>01</b><span>热点或匹配线索</span></div>
            <div class="guide-step"><b>02</b><span>调研：检索 + 抽立场 + 检测</span></div>
            <div class="guide-step"><b>03</b><span>候选选题进入选题池</span></div>
            <div class="guide-step"><b>04</b><span>你判断，选定后进入作品</span></div>
            <p class="aside-note">线索不能直接写。没有调研的线索，选定了也只会写出材料平均值。</p>
          </section>

          <section class="aside-card aside-card--muted">
            <div class="aside-card__head">
              <span class="eyebrow">观点地图</span>
              <GitBranch :size="15" style="color: var(--muted)" />
            </div>
            <p class="aside-note">你的立场变化会决定什么线索值得追。打开观点地图，看你最近在反复讲什么。</p>
            <NButton size="small" secondary block @click="router.push('/insight?tab=opinion')">
              打开观点地图
            </NButton>
          </section>
        </aside>
      </div>
    </div>

    <CreativeBriefDrawer
      :workspace-id="wsId"
      :idea-id="briefIdea?.id ?? ''"
      :idea-title="briefIdea?.title ?? ''"
      :open="briefOpen && !!briefIdea"
      @close="briefOpen = false"
      @changed="assetQuery.refetch(); pipelineQuery.refetch()"
    />
  </div>
</template>

<style scoped>
.discover-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.seg-tabs {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}

.seg-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--ink-3);
  white-space: nowrap;
  transition: background var(--t-fast), color var(--t-fast), box-shadow var(--t-fast);
}

.seg-tab:hover {
  color: var(--ink);
}

.seg-tab.is-on {
  background: var(--surface);
  color: var(--ink);
  box-shadow: var(--shadow-1);
}

.seg-tab.is-on svg {
  color: var(--accent);
}

.seg-tab span {
  color: var(--muted);
  font-size: 10px;
  font-weight: 500;
}

.filter-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.filter-chips {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
}

.filter-chip {
  padding: 4px 9px;
  border: 1px solid transparent;
  border-radius: var(--r-full);
  font-size: var(--text-xs);
  color: var(--ink-3);
  transition: background var(--t-fast), border-color var(--t-fast), color var(--t-fast);
}

.filter-chip:hover {
  background: var(--surface-2);
  color: var(--ink);
}

.filter-chip.is-on {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent);
}

.text-action {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 7px;
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
  color: var(--ink-3);
  white-space: nowrap;
  transition: background var(--t-fast), color var(--t-fast);
}

.text-action:hover:not(:disabled) {
  background: var(--surface-2);
  color: var(--accent);
}

.text-action:disabled {
  opacity: 0.5;
  cursor: default;
}

.toolbar-note {
  min-width: 0;
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.5;
}

.discover-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 20px;
  align-items: start;
}

.discover-main {
  min-width: 0;
}

.priority-banner {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 46px;
  padding: 7px 12px;
  margin-bottom: 12px;
  border: 1px solid var(--accent-line);
  border-radius: var(--r-md);
  background: linear-gradient(90deg, var(--accent-soft), color-mix(in srgb, var(--surface) 78%, var(--accent-soft)));
  text-align: left;
  transition: border-color var(--t-fast), transform var(--t-fast), box-shadow var(--t-fast);
}

.priority-banner--skeleton {
  border-style: dashed;
  background: var(--surface-2);
  pointer-events: none;
}

.priority-banner:hover {
  border-color: var(--accent);
  transform: translateY(-1px);
  box-shadow: var(--shadow-1);
}

.priority-banner__eyebrow {
  flex: none;
  padding: 2px 7px;
  border-radius: var(--r-full);
  background: var(--accent);
  color: var(--accent-ink);
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.06em;
}

.priority-banner__copy {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.priority-banner__copy strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink);
}

.priority-banner__copy small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-2xs);
  color: var(--ink-3);
}

.priority-banner__source {
  flex: none;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.priority-banner > svg {
  flex: none;
  color: var(--accent);
}

.research-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 11px 13px;
  margin-bottom: 12px;
  border: 1px solid var(--info);
  border-radius: var(--r-md);
  background: var(--info-soft);
}

.research-bar__head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-sm);
  color: var(--info);
}

.research-bar__hint {
  font-size: var(--text-2xs);
  color: var(--ink-3);
}

.research-error {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  margin-bottom: 12px;
  border: 1px solid var(--bad);
  border-radius: var(--r-md);
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-sm);
}

.loading-note,
.empty-note {
  font-size: var(--text-xs);
  line-height: 1.55;
}

.empty.card {
  padding: 30px 20px;
}

.lead-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.lead-row {
  position: relative;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  box-shadow: var(--shadow-1);
  overflow: hidden;
  cursor: pointer;
  transition: border-color var(--t-fast), background var(--t-fast), box-shadow var(--t-fast);
}

.lead-row:hover {
  border-color: var(--line-strong);
  box-shadow: var(--shadow-2);
}

.lead-row.is-dim {
  opacity: 0.66;
}

.lead-row.is-target {
  border-color: var(--accent-line);
  background: color-mix(in srgb, var(--accent-soft) 58%, var(--surface));
  box-shadow: inset 3px 0 0 var(--accent), var(--shadow-1);
}

.lead-row__summary {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 62px;
  padding: 8px 11px 8px 10px;
}

.lead-row__score {
  flex: none;
  width: 44px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  padding-right: 10px;
  border-right: 1px solid var(--line);
}

.lead-row__score strong {
  font-size: 21px;
  font-weight: 600;
  line-height: 1.05;
  color: var(--ink);
}

.lead-row__score small {
  font-size: 10px;
  color: var(--muted);
}

.lead-row__main {
  flex: 1;
  min-width: 0;
}

.lead-row h3 {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-display);
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: -0.006em;
  color: var(--ink);
}

.lead-row__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  margin-top: 2px;
  overflow: hidden;
  white-space: nowrap;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.lead-row__meta > span:first-child {
  min-width: 0;
  max-width: 46%;
}

.lead-row__meta i {
  flex: none;
  font-style: normal;
  color: var(--line-strong);
}

.lead-row__state {
  flex: none;
  font-weight: 600;
}

.lead-row__state.is-ok {
  color: var(--ok);
}

.lead-row__state.is-info {
  color: var(--info);
}

.lead-row__state.is-warn {
  color: var(--warn);
}

.lead-row__state.is-muted {
  color: var(--muted);
}

.lead-row__actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: 5px;
}

.row-expander {
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border-radius: var(--r-sm);
  color: var(--muted);
  transition: background var(--t-fast), color var(--t-fast);
}

.row-expander:hover {
  background: var(--surface-2);
  color: var(--ink);
}

.row-expander svg {
  transition: transform var(--t-fast);
}

.row-expander svg.is-open {
  transform: rotate(180deg);
}

.lead-row__details {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 230px;
  gap: 18px;
  padding: 12px 14px 14px 66px;
  border-top: 1px solid var(--line);
  background: color-mix(in srgb, var(--surface-2) 58%, transparent);
  cursor: default;
}

.lead-row__story {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.lead-row__angle {
  font-size: var(--text-sm);
  line-height: 1.62;
  color: var(--ink-2);
}

.lead-row__original {
  font-family: var(--font-mono);
  font-size: var(--text-2xs);
  line-height: 1.5;
  color: var(--muted);
}

.lead-row__evidence {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 7px 9px;
  border-left: 2px solid var(--accent);
  border-radius: 0 var(--r-xs) var(--r-xs) 0;
  background: var(--surface);
  font-size: var(--text-xs);
  line-height: 1.55;
  color: var(--ink-3);
}

.lead-row__evidence svg {
  flex: none;
  margin-top: 2px;
  color: var(--accent);
}

.lead-row__relevance {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.lead-row__relevance span {
  padding: 1px 6px;
  border: 1px solid var(--line);
  border-radius: var(--r-full);
  background: var(--surface);
  color: var(--ink-3);
}

.lead-row__relevance em {
  flex-basis: 100%;
  font-style: normal;
  line-height: 1.5;
  color: var(--muted);
}

.lead-row__relevance em.is-warn {
  color: var(--warn);
}

.lead-row__metrics {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.lead-metric {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) 28px;
  align-items: center;
  gap: 7px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.lead-metric em {
  font-style: normal;
  text-align: right;
  color: var(--ink-3);
}

.lead-row__detail-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 4px;
}

.asset-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.asset-lead {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 15px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  box-shadow: var(--shadow-1);
  transition: border-color var(--t-fast), background var(--t-fast), box-shadow var(--t-fast);
}

.asset-lead.is-target {
  border-color: var(--accent-line);
  background: color-mix(in srgb, var(--accent-soft) 58%, var(--surface));
  box-shadow: inset 3px 0 0 var(--accent), var(--shadow-1);
}

.asset-lead__score {
  flex: none;
  width: 58px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding-right: 12px;
  border-right: 1px solid var(--line);
}

.asset-lead__score span {
  font-size: var(--text-2xl);
  line-height: 1.1;
}

.asset-lead__score small {
  font-size: var(--text-2xs);
  color: var(--muted);
}

.asset-lead h3 {
  margin: 7px 0 4px;
  font-family: var(--font-display);
  font-size: var(--text-md);
  line-height: 1.4;
}

.asset-lead p {
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--ink-3);
}

.asset-lead__thesis {
  margin-top: 7px;
  padding: 7px 9px;
  border-left: 2px solid var(--accent);
  background: var(--accent-soft);
  font-family: var(--font-display);
  font-size: var(--text-sm);
  line-height: 1.58;
}

.asset-lead__scores {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 8px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.asset-lead__actions {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pipeline {
  margin-bottom: 12px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.pipeline__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.pipeline__head h3 {
  margin: 2px 0 0;
  font-family: var(--font-display);
  font-size: var(--text-md);
}

.pipeline__steps {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.pipeline__step {
  padding: 2px 7px;
  border-radius: var(--r-full);
  background: var(--surface-2);
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.pipeline__step.is-warn {
  background: var(--accent-soft);
  color: var(--accent);
}

.pipeline__arrow {
  color: var(--muted);
  font-size: var(--text-xs);
}

.pipeline__hint {
  margin: 0;
  padding: 7px 9px;
  border-left: 2px solid var(--accent);
  background: var(--accent-soft);
  color: var(--ink-2);
  font-size: var(--text-xs);
  line-height: 1.55;
}

.pipeline__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.pipeline__note {
  font-size: var(--text-xs);
}

.discover-aside {
  position: sticky;
  top: var(--s4);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.aside-card {
  padding: 15px;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-1);
}

.aside-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.aside-card h3 {
  margin: 9px 0 4px;
  font-size: var(--text-lg);
}

.aside-card__headline {
  margin-bottom: 11px;
  font-size: var(--text-xs);
  line-height: 1.55;
  color: var(--muted);
}

.profile-fields {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 11px;
}

.profile-fields span {
  font-size: var(--text-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}

.profile-fields p {
  margin-top: 2px;
  font-size: var(--text-xs);
  line-height: 1.55;
}

.aside-card--guide,
.aside-card--muted {
  background: var(--surface-2);
}

.guide-step {
  display: grid;
  grid-template-columns: 26px 1fr;
  gap: 8px;
  align-items: baseline;
  padding: 7px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-xs);
}

.guide-step b {
  font-family: var(--font-mono);
  font-size: 10px;
  color: var(--accent);
}

.aside-note {
  margin-top: 9px;
  font-size: var(--text-2xs);
  line-height: 1.58;
  color: var(--muted);
}

.spin {
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 1100px) {
  .discover-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .discover-aside {
    position: static;
    display: grid;
    grid-template-columns: 1fr 1fr;
  }

  .lead-row__details {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 760px) {
  .discover-toolbar,
  .filter-bar {
    align-items: flex-start;
  }

  .filter-bar {
    justify-content: flex-start;
  }

  .seg-tabs {
    width: 100%;
    overflow-x: auto;
  }

  .seg-tab {
    flex: 1;
    justify-content: center;
  }

  .priority-banner__source {
    display: none;
  }

  .lead-row__summary {
    align-items: flex-start;
    gap: 9px;
  }

  .lead-row__meta {
    flex-wrap: wrap;
    white-space: normal;
  }

  .lead-row__meta > span:first-child {
    max-width: 100%;
  }

  .lead-row__actions {
    align-self: center;
  }

  .lead-row__details {
    padding: 12px;
  }

  .asset-lead {
    flex-wrap: wrap;
  }

  .asset-lead__actions {
    width: 100%;
    flex-direction: row;
    justify-content: flex-end;
  }

  .discover-aside {
    grid-template-columns: 1fr;
  }
}
</style>
