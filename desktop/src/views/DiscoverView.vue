<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowRight,
  ArrowUpRight,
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
import { NButton, NEmpty, NProgress, NSelect, NSkeleton, NTag } from 'naive-ui'
import { computed, ref, watch } from 'vue'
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
import { createTopicResearch } from '@/api/topics'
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
const tab = ref<Tab>(route.query.tab === 'match' ? 'match' : route.query.tab === 'asset' ? 'asset' : 'hot')
/* 只看「与我有关」：素材（material）也算有关，因为它能当引文用。 */
const onlyRelevant = ref(true)
const onlyUnresearched = ref(true)
/* 状态只看「新 / 已保存 / 调研中」；已忽略默认从推荐与列表里拿掉。 */
type StatusFilter = 'ALL' | 'NEW' | 'SAVED' | 'RESEARCHING'
const statusFilter = ref<StatusFilter>('ALL')
const hideIgnored = ref(true)
const statusOptions = [
  { label: '全部状态', value: 'ALL' },
  { label: '新线索', value: 'NEW' },
  { label: '已保存', value: 'SAVED' },
  { label: '调研中', value: 'RESEARCHING' },
]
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
  queryFn: () => fetchLeads(wsId.value, 'hot', 40, 48),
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

function passStatus(status?: string | null) {
  if (hideIgnored.value && status === 'IGNORED') return false
  if (statusFilter.value === 'ALL') return true
  return (status ?? 'NEW') === statusFilter.value
}

/* 已保存的线索固定到最前：用户已经明确说过「这条有用」，不该被新内容挤下去。 */
function pinSaved<T>(items: T[], statusOf: (item: T) => string | null | undefined) {
  return [...items].sort(
    (a, b) => Number(statusOf(b) === 'SAVED') - Number(statusOf(a) === 'SAVED'),
  )
}

const visibleHot = computed(() =>
  pinSaved(
    (onlyRelevant.value ? hot.value.filter((item) => isRelevant(item)) : hot.value).filter((item) =>
      passStatus(leadStatus(item)),
    ),
    leadStatus,
  ),
)
const visibleMatch = computed(() =>
  pinSaved(
    (onlyUnresearched.value
      ? matchLeads.value.filter((item) => !item.researching_topic_id)
      : matchLeads.value
    ).filter((item) => passStatus(leadStatus(item))),
    leadStatus,
  ),
)
const visibleRecommendations = computed(() =>
  pinSaved(
    recommendations.value.filter((item) => passStatus(item.verdict_status ?? 'NEW')),
    (item) => item.verdict_status,
  ),
)

function isRelevant(item: Lead) {
  // 未判定不等于无关；保留给用户看。已判 none 的默认隐藏。
  return item.verdict?.tier !== 'none'
}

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

function statusTagType(status?: string | null): 'success' | 'info' | 'warning' | 'default' {
  if (status === 'SAVED') return 'success'
  if (status === 'RESEARCHING') return 'warning'
  if (status === 'TOPIC') return 'info'
  return 'default'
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

function tierTagType(item: Lead): 'success' | 'info' | 'default' {
  const tier = item.verdict?.tier
  if (tier === 'topic') return 'success'
  if (tier === 'material') return 'info'
  return 'default'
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

function recActionLabel(item: Recommendation) {
  if (item.promoted_topic_id) return '查看选题'
  if (item.source === 'ASSET') return '提升为选题'
  if (item.action === 'RESEARCH') return '调研'
  if (item.action === 'SAVE') return '查看素材'
  return '查看'
}

function recTagType(item: Recommendation): 'success' | 'info' | 'warning' | 'default' {
  if (item.source === 'ASSET') return 'success'
  if (item.source === 'MATCH') return 'info'
  if (item.tier === 'HOT' || item.tier === 'HOT_MATERIAL') return 'warning'
  return 'default'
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
    // 线索是事件粒度，直接拿 event_id 当种子；没有事件才退化成方向。
    const ref = await createTopicResearch(wsId.value, {
      seed_type: 'event',
      event_id: input.eventId,
    })
    researchStatus.value = '正在检索材料、抽取立场…'
    const task = await waitForTask(
      wsId.value,
      ref.task_id,
      (current) => {
        researchStatus.value =
          current.status === 'RETRYING'
            ? '模型调用失败，正在自动重试…'
            : current.status === 'RUNNING'
              ? '正在检索材料、抽取立场…'
              : '正在收尾…'
      },
      1500,
      240_000,
    )
    if (task.status === 'FAILED') throw new Error(task.error?.message ?? '调研任务失败')
    const ids = Array.isArray(task.output?.topic_ids) ? (task.output.topic_ids as string[]) : []
    await queryClient.invalidateQueries({ queryKey: ['leads'] })
    return ids
  },
  onSuccess: (ids, variables) => {
    researchingKey.value = ''
    researchStatus.value = ''
    if (variables.verdictId) {
      void updateLeadVerdictStatus(wsId.value, variables.verdictId, 'TOPIC').catch(() => undefined)
    }
    if (ids[0]) {
      app.toast('调研完成，候选已进入选题池', 'ok')
      void router.push({ path: '/topics', query: { topic: ids[0] } })
    } else {
      app.toast('调研完成，但没有生成可用的候选选题', 'plain')
    }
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

function researchRecommendation(item: Recommendation) {
  if (!item.event_id) return
  researchMutation.mutate({
    key: `rec:${item.id}`,
    eventId: item.event_id,
    title: item.title,
    verdictId: item.verdict_id ?? undefined,
  })
}

function openRecommendation(item: Recommendation) {
  if (item.promoted_topic_id) {
    void router.push(`/topics/${item.promoted_topic_id}`)
    return
  }
  if (item.source === 'ASSET') {
    promoteMutation.mutate({ id: item.id })
    return
  }
  if (item.action === 'RESEARCH' && item.event_id) {
    researchRecommendation(item)
    return
  }
  switchTab(item.source === 'HOT' ? 'hot' : 'match')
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

watch(
  () => route.query.tab,
  (value) => {
    const next: Tab = value === 'match' ? 'match' : value === 'asset' ? 'asset' : 'hot'
    if (next !== tab.value) tab.value = next
  },
)

function switchTab(next: Tab) {
  tab.value = next
  void router.replace({ query: { ...route.query, tab: next } })
}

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
        sub="这里只有线索，没有选题。热点线索按报道广度与社媒热度排，匹配线索只列判据判成「能写」的；调研完成后才进入选题池。"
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

      <section v-if="recommendationQuery.isLoading.value" class="for-you card">
        <div class="for-you__head">
          <div>
            <span class="eyebrow">为你推荐</span>
            <h2>正在整理今天的 10 条…</h2>
          </div>
          <span class="muted" style="font-size: var(--text-xs)">资产派生 → 外部匹配 → 热点</span>
        </div>
        <div class="for-you__grid">
          <NSkeleton v-for="i in 4" :key="i" height="68px" />
        </div>
      </section>

      <section v-else-if="visibleRecommendations.length" class="for-you card">
        <div class="for-you__head">
          <div>
            <span class="eyebrow">为你推荐</span>
            <h2>今天最值得看的 {{ visibleRecommendations.length }} 条</h2>
          </div>
          <span class="muted" style="font-size: var(--text-xs)">资产派生 → 外部匹配 → 热点</span>
        </div>
        <div class="for-you__grid">
          <article v-for="item in visibleRecommendations" :key="`${item.source}:${item.id}`" class="rec-row">
            <span class="rec-row__score mono">{{ Math.round(item.score * 100) }}</span>
            <div class="grow" style="min-width: 0">
              <div class="row gap-2" style="flex-wrap: wrap">
                <NTag :type="recTagType(item)" size="small">{{ recSourceLabel(item) }}</NTag>
                <span class="mono muted">{{ item.tier }}</span>
                <NTag
                  v-if="item.verdict_status && item.verdict_status !== 'NEW'"
                  :type="statusTagType(item.verdict_status)"
                  size="small"
                  :bordered="false"
                >
                  {{ statusLabel(item.verdict_status) }}
                </NTag>
              </div>
              <strong>{{ item.title }}</strong>
              <span class="rec-row__reason">{{ item.reasons.slice(0, 2).join('；') }}</span>
            </div>
            <NButton size="tiny" secondary @click="openRecommendation(item)">{{ recActionLabel(item) }}</NButton>
          </article>
        </div>
      </section>

      <div class="lead-summary">
        <button class="summary-card" :class="{ 'is-on': tab === 'hot' }" @click="switchTab('hot')">
          <span class="summary-card__icon"><Flame :size="16" /></span>
          <span class="summary-card__copy">
            <b>热点线索</b>
            <small>同一件事的多家报道会并成一条；社媒只放大覆盖度，单源热搜压不过多源报道</small>
          </span>
          <span class="summary-card__count mono">{{ hotQuery.isLoading.value ? '—' : hot.length }}</span>
        </button>
        <button class="summary-card" :class="{ 'is-on': tab === 'match' }" @click="switchTab('match')">
          <span class="summary-card__icon"><Target :size="16" /></span>
          <span class="summary-card__copy">
            <b>匹配线索</b>
            <small>只有判据判成「能写」的才在这里；每条都带栏目、角度和一句原文证据</small>
          </span>
          <span class="summary-card__count mono">
            {{
              matchQuery.isLoading.value || recommendationQuery.isLoading.value
                ? '—'
                : matchQuery.data.value
                  ? matchLeads.length
                  : recommendations.filter((r) => r.source === 'MATCH').length
            }}
          </span>
        </button>
        <button class="summary-card" :class="{ 'is-on': tab === 'asset' }" @click="switchTab('asset')">
          <span class="summary-card__icon"><Layers :size="16" /></span>
          <span class="summary-card__copy">
            <b>资产派生</b>
            <small>从你的原子、信号和创意里长出来的候选，天然最像你</small>
          </span>
          <span class="summary-card__count mono">
            {{
              assetQuery.isLoading.value || recommendationQuery.isLoading.value
                ? '—'
                : assetQuery.data.value
                  ? assetCandidates.length
                  : recommendations.filter((r) => r.source === 'ASSET').length
            }}
          </span>
        </button>
        <div class="summary-card summary-card--static">
          <span class="summary-card__icon"><UserRound :size="16" /></span>
          <span class="summary-card__copy">
            <b>写作资格</b>
            <small>{{ profile?.display_name ?? '还没有画像' }} · {{ profile?.headline ?? '先反推一次画像' }}</small>
          </span>
          <button class="link" @click="router.push('/insight?tab=profile')">查看</button>
        </div>
      </div>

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

      <div class="discover-layout">
        <main class="discover-main">
          <div class="list-head">
            <div>
              <span class="eyebrow">{{ tab === 'hot' ? '热点线索' : tab === 'match' ? '匹配线索' : '资产派生' }}</span>
              <h2>{{ tab === 'hot' ? '正在扩散的事件' : tab === 'match' ? '判据认为你能写的' : '你自己的原子与创意' }}</h2>
            </div>
            <div v-if="tab === 'hot'" class="row gap-3" style="align-items: center">
              <NSelect v-model:value="statusFilter" :options="statusOptions" size="small" style="width: 112px" />
              <label class="check-label">
                <input v-model="onlyRelevant" type="checkbox" />
                只看与我有关
              </label>
              <label class="check-label">
                <input v-model="hideIgnored" type="checkbox" />
                隐藏已忽略
              </label>
              <NButton size="tiny" secondary :loading="judgeMutation.isPending.value"
                @click="judgeMutation.mutate('hot')">
                判定前 30 条
              </NButton>
            </div>
            <div v-else-if="tab === 'match'" class="row gap-3" style="align-items: center">
              <NSelect v-model:value="statusFilter" :options="statusOptions" size="small" style="width: 112px" />
              <label class="check-label">
                <input v-model="onlyUnresearched" type="checkbox" />
                只看未调研
              </label>
              <label class="check-label">
                <input v-model="hideIgnored" type="checkbox" />
                隐藏已忽略
              </label>
              <NButton size="tiny" secondary :loading="judgeMutation.isPending.value"
                @click="judgeMutation.mutate('match')">
                再判一批
              </NButton>
            </div>
            <div v-else class="row gap-3" style="align-items: center">
              <span class="muted" style="font-size: var(--text-xs)">
                来自 {{ pipeline?.assets_with_atoms ?? '—' }} 篇有原子资产 /
                {{ pipeline?.asset_signals ?? '—' }} 条资产信号 /
                {{ pipeline?.asset_ideas ?? '—' }} 条创意
              </span>
              <NButton size="tiny" secondary @click="router.push('/library')">补资产</NButton>
            </div>
          </div>

          <template v-if="tab === 'hot'">
            <div v-if="hotQuery.isLoading.value" class="col gap-3">
              <NSkeleton v-for="i in 4" :key="i" height="126px" />
            </div>

            <div v-else-if="!visibleHot.length" class="empty card">
              <NEmpty :description="onlyRelevant ? '这一屏还没有判定过，打开「只看与我有关」前先点「判定前 30 条」' : '还没有热点线索'">
                <template #extra>
                  <span class="muted" style="font-size: var(--text-xs)">
                    需要 RSS 采集器持续入库；同一件事的多家报道会自动并成一条。
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="lead-list">
              <article
                v-for="(item, index) in visibleHot"
                :key="item.event_id"
                class="hot-lead"
                :class="{ 'is-dim': item.verdict?.tier === 'none' }"
                :style="{ animationDelay: `${index * 25}ms` }"
              >
                <div class="hot-lead__score">
                  <span class="display">{{ Math.round(item.heat * 100) }}</span>
                  <small>热度</small>
                </div>

                <div class="hot-lead__body">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <NTag :type="tierTagType(item)" size="small">{{ tierLabel(item) }}</NTag>
                    <NTag v-if="item.verdict?.pillar_name" size="small">
                      {{ item.verdict.pillar_name }}
                    </NTag>
                    <NTag v-if="item.researching_topic_id" type="info" size="small">已出题</NTag>
                    <NTag
                      v-if="item.verdict?.status && item.verdict.status !== 'NEW'"
                      :type="statusTagType(item.verdict?.status)"
                      size="small"
                    >
                      {{ statusLabel(item.verdict?.status) }}
                    </NTag>
                    <NTag type="warning" size="small">{{ sourceSummary(item) }}</NTag>
                    <span class="mono muted">{{ relativeTime(item.published_at) }}</span>
                  </div>

                  <h3>{{ headline(item) }}</h3>
                  <p v-if="headline(item) !== item.title" class="mono muted" style="font-size: var(--text-xs)">
                    原文：{{ item.title }}
                  </p>
                  <p class="hot-lead__summary">{{ angleLine(item) }}</p>

                  <div v-if="item.verdict?.evidence" class="hot-lead__fit">
                    <Quote :size="11" />
                    <span>{{ item.verdict.evidence }}</span>
                  </div>

                  <div class="hot-lead__bars">
                    <div>
                      <span>热度</span>
                      <MeterBar :value="item.heat * 100" :height="3" />
                      <em class="mono">{{ Math.round(item.heat * 100) }}</em>
                    </div>
                    <div>
                      <span>社媒</span>
                      <MeterBar :value="item.social * 100" tone="info" :height="3" />
                      <em class="mono">{{ Math.round(item.social * 100) }}</em>
                    </div>
                    <div>
                      <span>信源</span>
                      <MeterBar :value="Math.min(100, item.source_count * 20)" tone="ok" :height="3" />
                      <em class="mono">{{ item.source_count }}</em>
                    </div>
                  </div>

                  <div v-if="item.match_reasons?.length || item.context_missing || item.profile_match_score !== undefined" class="lead-relevance">
                    <span>IP {{ Math.round((item.profile_match_score ?? 0) * 100) }}</span>
                    <span>战略 {{ Math.round((item.strategy_match_score ?? 0) * 100) }}</span>
                    <span>资产 {{ Math.round((item.asset_match_score ?? 0) * 100) }}</span>
                    <em v-if="item.match_reasons?.length">{{ item.match_reasons.join('；') }}</em>
                    <em v-else-if="item.context_missing" class="is-warn">还没有画像/战略，当前只按热度排序</em>
                  </div>
                </div>

                <div class="hot-lead__actions">
                  <NButton
                    v-if="item.researching_topic_id"
                    size="small"
                    type="primary"
                    @click="openResearched(item.researching_topic_id)"
                  >
                    查看已有选题 <ArrowUpRight :size="12" />
                  </NButton>
                  <NButton v-else size="small" :disabled="!!researchingKey" @click="research(item)">
                    <template #icon><Radar :size="13" /></template>
                    调研这条线索
                  </NButton>
                </div>
              </article>
            </div>
          </template>

          <template v-else-if="tab === 'match'">
            <div v-if="matchQuery.isLoading.value" class="col gap-3">
              <NSkeleton v-for="i in 4" :key="i" height="140px" />
              <span class="muted" style="font-size: var(--text-xs)">
                首次进入要现判一批（约 8 秒），之后走缓存。
              </span>
            </div>

            <div v-else-if="matchError" class="empty card">
              <NEmpty :description="matchError">
                <template #extra>
                  <NButton size="small" type="primary" @click="router.push('/operations?tab=strategy')">
                    先建战略
                  </NButton>
                </template>
              </NEmpty>
            </div>

            <div v-else-if="!visibleMatch.length" class="empty card">
              <NEmpty description="这一批里没有判成「能写」的">
                <template #extra>
                  <span class="muted" style="font-size: var(--text-xs)">
                    这是供给问题，不是排序问题：48 小时内真正能写成一篇的通常只有个位数。
                    点「再判一批」扩大范围。
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="match-list">
              <article v-for="item in visibleMatch" :key="item.event_id" class="match-lead">
                <div class="match-lead__head">
                  <div class="match-lead__score">
                    <span class="display">{{ Math.round((item.verdict?.confidence ?? 0) * 100) }}</span>
                    <small>置信</small>
                  </div>
                  <div class="grow" style="min-width: 0">
                    <div class="row gap-2" style="flex-wrap: wrap">
                      <NTag type="success" size="small">{{ item.verdict?.pillar_name ?? '未定栏目' }}</NTag>
                      <NTag
                        v-if="item.verdict?.status && item.verdict.status !== 'NEW'"
                        :type="statusTagType(item.verdict?.status)"
                        size="small"
                      >
                        {{ statusLabel(item.verdict?.status) }}
                      </NTag>
                      <NTag type="warning" size="small">{{ sourceSummary(item) }}</NTag>
                      <span class="mono muted">{{ relativeTime(item.published_at) }}</span>
                    </div>
                    <h3>{{ headline(item) }}</h3>
                    <p>{{ angleLine(item) }}</p>
                  </div>
                  <NButton
                    v-if="item.researching_topic_id"
                    size="small"
                    type="primary"
                    @click="openResearched(item.researching_topic_id)"
                  >
                    查看已有选题
                  </NButton>
                  <NButton v-else size="small" :disabled="!!researchingKey" @click="research(item)">
                    <template #icon><Radar :size="13" /></template>
                    调研成选题
                  </NButton>
                </div>

                <div class="match-lead__scores">
                  <div>
                    <span>置信</span>
                    <MeterBar :value="(item.verdict?.confidence ?? 0) * 100" tone="ok" :height="3" />
                    <em class="mono">{{ Math.round((item.verdict?.confidence ?? 0) * 100) }}</em>
                  </div>
                  <div>
                    <span>栏目份额</span>
                    <MeterBar :value="pillarShare(item)" :height="3" />
                    <em class="mono">{{ Math.round(pillarShare(item)) }}</em>
                  </div>
                  <div>
                    <span>热度</span>
                    <MeterBar :value="item.heat * 100" tone="info" :height="3" />
                    <em class="mono">{{ Math.round(item.heat * 100) }}</em>
                  </div>
                </div>

                <div v-if="item.match_reasons?.length || item.context_missing || item.profile_match_score !== undefined" class="lead-relevance">
                  <span>IP {{ Math.round((item.profile_match_score ?? 0) * 100) }}</span>
                  <span>战略 {{ Math.round((item.strategy_match_score ?? 0) * 100) }}</span>
                  <span>资产 {{ Math.round((item.asset_match_score ?? 0) * 100) }}</span>
                  <span>风格 {{ Math.round((item.style_match_score ?? 0) * 100) }}</span>
                  <em v-if="item.match_reasons?.length">{{ item.match_reasons.join('；') }}</em>
                </div>

                <div v-if="item.verdict?.evidence" class="match-lead__why">
                  <Quote :size="11" />
                  <span>{{ item.verdict.evidence }}</span>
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
                <span v-else class="muted" style="font-size: var(--text-xs)">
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
              <NSkeleton v-for="i in 3" :key="i" height="120px" />
            </div>
            <div v-else-if="!assetCandidates.length" class="empty card">
              <NEmpty description="还没有资产派生候选">
                <template #extra>
                  <span class="muted" style="font-size: var(--text-xs)">
                    点上方「补原子并生成候选」，系统会先提取原子，再挖信号、生成创意。
                  </span>
                </template>
              </NEmpty>
            </div>
            <div v-else class="asset-list">
              <article v-for="item in assetCandidates" :key="item.id" class="asset-lead">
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
                <NButton
                  v-if="item.promoted_topic_id"
                  size="small"
                  type="primary"
                  @click="router.push(`/topics/${item.promoted_topic_id}`)"
                >
                  查看选题
                </NButton>
                <NButton v-if="!item.promoted_topic_id" size="small" secondary @click="openBrief(item)">写简报</NButton>
                <NButton
                  v-if="!item.promoted_topic_id"
                  size="small"
                  :loading="promoteMutation.isPending.value"
                  @click="promoteMutation.mutate({ id: item.id })"
                >
                  <template #icon><ArrowUpRight :size="13" /></template>
                  提升为选题
                </NButton>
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
.for-you {
  padding: 16px;
  margin-bottom: var(--s5);
}

.for-you__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--s4);
  margin-bottom: 10px;
}

.for-you__head h2 {
  font-size: var(--text-lg);
  margin-top: 3px;
}

.for-you__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1px;
  background: var(--line);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  overflow: hidden;
}

.rec-row {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 10px 12px;
  background: var(--surface);
}

.rec-row__score {
  width: 26px;
  height: 26px;
  display: grid;
  place-items: center;
  flex: none;
  border-radius: var(--r-sm);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 10px;
}

.rec-row strong {
  display: block;
  margin-top: 4px;
  font-size: var(--text-sm);
  line-height: 1.4;
}

.rec-row__reason {
  display: block;
  margin-top: 3px;
  color: var(--muted);
  font-size: var(--text-2xs);
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.lead-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--s3);
  margin-bottom: var(--s5);
}

.summary-card {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 13px 14px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  transition: background var(--t-fast), border-color var(--t-fast);
}

.summary-card:hover,
.summary-card.is-on {
  background: var(--surface-2);
  border-color: var(--line-strong);
}

.summary-card.is-on {
  box-shadow: inset 0 -2px 0 var(--accent);
}

.summary-card--static {
  cursor: default;
}

.summary-card__icon {
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  border-radius: var(--r-sm);
  background: var(--accent-soft);
  color: var(--accent);
  flex: none;
}

.summary-card__copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.summary-card__copy b {
  font-size: var(--text-sm);
}

.summary-card__copy small {
  font-size: var(--text-2xs);
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.summary-card__count {
  font-size: var(--text-lg);
  color: var(--ink-2);
}

.research-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  margin-bottom: var(--s4);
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
  padding: 10px 14px;
  margin-bottom: var(--s4);
  border: 1px solid var(--bad);
  border-radius: var(--r-md);
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-sm);
}


.asset-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.asset-lead {
  display: flex;
  align-items: flex-start;
  gap: var(--s4);
  padding: 17px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}

.pipeline {
  margin-bottom: var(--s4);
  padding: var(--s4) var(--s5);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pipeline__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s3);
}

.pipeline__head h3 {
  margin: 2px 0 0;
  font-size: var(--text-md);
}

.pipeline__steps {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.pipeline__step {
  padding: 3px 8px;
  border-radius: 999px;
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
  padding: 8px 10px;
  border-left: 2px solid var(--accent);
  background: var(--accent-soft);
  color: var(--ink-2);
  font-size: var(--text-xs);
  line-height: 1.6;
}

.pipeline__actions {
  display: flex;
  align-items: center;
  gap: var(--s3);
  flex-wrap: wrap;
}

.asset-lead__score {
  width: 68px;
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding-right: 12px;
  border-right: 1px solid var(--line);
}

.asset-lead__score span {
  font-size: var(--text-2xl);
}

.asset-lead__score small {
  font-size: var(--text-2xs);
  color: var(--muted);
}

.asset-lead h3 {
  font-size: var(--text-md);
  margin: 7px 0 4px;
}

.asset-lead p {
  font-size: var(--text-sm);
  color: var(--ink-3);
  line-height: 1.65;
}

.asset-lead__thesis {
  margin-top: 8px;
  padding: 8px 10px;
  border-left: 2px solid var(--accent);
  background: var(--accent-soft);
  font-family: var(--font-display);
  font-size: var(--text-sm);
  line-height: 1.6;
}

.asset-lead__scores {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 9px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.discover-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: var(--s5);
  align-items: start;
}

.discover-main {
  min-width: 0;
}

.list-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--s4);
  margin-bottom: var(--s3);
}

.list-head h2 {
  font-size: var(--text-lg);
  margin-top: 3px;
}

.check-label {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: var(--text-xs);
  color: var(--ink-3);
  cursor: pointer;
  flex: none;
}

.check-label input {
  accent-color: var(--accent);
}

.lead-list,
.match-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hot-lead {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr) 150px;
  gap: var(--s4);
  padding: 17px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  animation: rise 220ms both;
}

.hot-lead.is-dim {
  opacity: 0.62;
}

.hot-lead__score,
.match-lead__score {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  border-right: 1px solid var(--line);
  padding-right: 12px;
}

.hot-lead__score span,
.match-lead__score span {
  font-size: var(--text-2xl);
}

.hot-lead__score small,
.match-lead__score small {
  font-size: var(--text-2xs);
  color: var(--muted);
}

.hot-lead__body {
  min-width: 0;
}

.hot-lead__body h3,
.match-lead h3 {
  font-size: var(--text-md);
  margin: 7px 0 4px;
}

.hot-lead__summary,
.match-lead p {
  font-size: var(--text-sm);
  color: var(--ink-3);
  line-height: 1.65;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hot-lead__fit,
.match-lead__why {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 9px;
  padding: 8px 10px;
  border-radius: var(--r-sm);
  background: var(--surface-2);
  color: var(--ink-3);
  font-size: var(--text-xs);
  line-height: 1.55;
}

.hot-lead__bars,
.match-lead__scores {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-top: 9px;
}

.hot-lead__bars > div,
.match-lead__scores > div {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 7px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.hot-lead__bars em,
.match-lead__scores em {
  font-style: normal;
  color: var(--ink-3);
}

.lead-relevance {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 9px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
  font-size: var(--text-2xs);
  color: var(--muted);
}

.lead-relevance span {
  padding: 2px 5px;
  border-radius: var(--r-xs);
  background: var(--surface-2);
  color: var(--ink-3);
}

.lead-relevance em {
  flex-basis: 100%;
  font-style: normal;
  line-height: 1.55;
  color: var(--muted);
}

.lead-relevance em.is-warn {
  color: var(--warn);
}

.hot-lead__actions {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
}

.match-lead {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 17px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}

.match-lead__head {
  display: flex;
  align-items: flex-start;
  gap: var(--s3);
}

.match-lead__head > .n-button {
  flex: none;
}

.match-lead__scores {
  grid-template-columns: repeat(3, 1fr);
  padding-left: 88px;
}

.discover-aside {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  position: sticky;
  top: var(--s4);
}

.aside-card {
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}

.aside-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.aside-card h3 {
  font-size: var(--text-lg);
  margin: 10px 0 4px;
}

.aside-card__headline {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.55;
  margin-bottom: 12px;
}

.profile-fields {
  display: flex;
  flex-direction: column;
  gap: 9px;
  margin-bottom: 12px;
}

.profile-fields span {
  font-size: var(--text-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}

.profile-fields p {
  font-size: var(--text-xs);
  line-height: 1.55;
  margin-top: 2px;
}

.aside-card--guide {
  background: var(--surface-2);
}

.guide-step {
  display: grid;
  grid-template-columns: 28px 1fr;
  gap: 8px;
  align-items: baseline;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-xs);
}

.guide-step b {
  font-family: var(--font-mono);
  color: var(--accent);
  font-size: 10px;
}

.aside-note {
  margin-top: 10px;
  font-size: var(--text-2xs);
  line-height: 1.6;
  color: var(--muted);
}

.aside-card--muted {
  background: var(--surface-2);
}

.link {
  font-size: var(--text-xs);
  color: var(--accent);
}

@media (max-width: 1100px) {
  .lead-summary {
    grid-template-columns: 1fr 1fr;
  }
  .summary-card--static {
    grid-column: 1 / -1;
  }
  .discover-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .discover-aside {
    position: static;
  }
  .hot-lead {
    grid-template-columns: 64px minmax(0, 1fr);
  }
  .hot-lead__actions {
    grid-column: 1 / -1;
    flex-direction: row;
    justify-content: flex-end;
  }
  .match-lead__scores {
    padding-left: 0;
  }
}
</style>
