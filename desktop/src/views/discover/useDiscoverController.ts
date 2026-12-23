import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { createCreativeSession, extractAtoms, fetchAssetCandidates, fetchAssetPipeline, fetchLeadBrief, fetchLeads, fetchProfile, fetchRecommendations, generateIdeas, judgeLeads, mineSession, promoteIdeaToTopic, recordRecommendationClick, updateLeadVerdictStatus, waitForTask } from '@/api'
import { queryKeys } from '@/api/queryKeys'
import type { AssetCandidate, AssetPipeline, Lead, LeadBrief, Profile, Recommendation } from '@/api/types'
import { createWorkflow } from '@/api/workflows'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

export function useDiscoverController() {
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
  queryKey: computed(() => queryKeys.leads.list(wsId.value, 'hot', 60, 48)),
  queryFn: () => fetchLeads(wsId.value, 'hot', 60, 48),
  enabled: computed(() => !!wsId.value),
})
const matchQuery = useQuery({
  queryKey: computed(() => queryKeys.leads.list(wsId.value, 'match', 12, 168)),
  // 匹配线首次要现判一批（约 8 秒），所以只在切到这个 tab 时才发请求。
  queryFn: () => fetchLeads(wsId.value, 'match', 12, 168),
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
  mutationFn: (kind: 'hot' | 'match') =>
    judgeLeads(wsId.value, kind, kind === 'hot' ? 30 : 40, kind === 'hot' ? 48 : 168),
  onSuccess: async (result) => {
    await queryClient.invalidateQueries({ queryKey: queryKeys.leads.all(wsId.value) })
    await queryClient.invalidateQueries({ queryKey: queryKeys.today(wsId.value) })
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
    const queue = await import('@/api/recipes-tasks')
      .then((api) => api.getQueueStatus(wsId.value))
      .catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    // 线索是事件粒度，直接拿 event_id 当种子；之后工作流页面实时展示展开与检测。
    const result = await createWorkflow(wsId.value, {
      seed_type: 'event',
      event_id: input.eventId,
    })
    researchStatus.value = '已进入工作流，正在打开…'
    await queryClient.invalidateQueries({ queryKey: queryKeys.leads.all(wsId.value) })
    await queryClient.invalidateQueries({ queryKey: queryKeys.today(wsId.value) })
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

  return { STATUS_CHIPS, angleLine, assetCandidates, assetQuery, brief, briefIdea, briefOpen, currentLeads, emptyLeadDescription, hasRelevance, headline, highlightedIdeaId, highlightedLeadId, hotQuery, isLeadExpanded, judgeMutation, leadLoading, leadMetrics, leadPrimaryMeta, leadScoreValue, leadStateLabel, leadStateTone, matchError, onlyRelevant, onlyUnresearched, openBrief, openRecommendation, openResearched, pipeline, pipelineBusy, pipelineProgress, pipelineQuery, pipelineStep, profile, profileFields, promoteMutation, recReason, recSourceLabel, recommendationQuery, refresh, relativeTime, research, researchError, researchStatus, researchingKey, router, runAssetPipeline, setStatusFilter, statusFilter, switchTab, tab, tabCount, toggleLeadRow, toggleRelevant, toggleUnresearched, topRecommendation, wsId }
}
