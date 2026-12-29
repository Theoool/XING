<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowUpRight,
  Plus,
  ArrowDown,
  Quote,
  Radar,
  RefreshCw,
  Sparkles,
} from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  analyzeOpinionMap,
  deriveProfileEvidence,
  fetchHotTopics,
  fetchOpinionAnalysis,
  fetchOpinionMap,
  fetchProfile,
  fetchStyleProfile,
  waitForTask,
} from '@/api'
import type { HotTopic, OpinionAnalysis, OpinionPoint, Profile } from '@/api/types'
import type { StyleProfile } from '@/api'
import { queryKeys } from '@/api/queryKeys'
import {
  archivePillar,
  createPillar,
  createProfile,
  listPillars,
  listProfileVersions,
  patchProfile,
  type Pillar,
  type ProfileVersion,
} from '@/api/profile-advanced'
import BaseModal from '@/components/BaseModal.vue'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import IpNarrativePanel from '@/components/IpNarrativePanel.vue'
import VoiceGovernanceModal from '@/components/VoiceGovernanceModal.vue'
import MeterBar from '@/components/MeterBar.vue'
import PageHead from '@/components/PageHead.vue'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
import { fullDate, relativeTime, shortDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const wsId = computed(() => app.currentWorkspaceId)

type Tab = 'hot' | 'profile' | 'opinion'

const tab = ref<Tab>((route.query.tab as Tab) || 'hot')
/* 标签：BaseTabs 吃字符串，tab 保持原来的窄联合类型。 */
const INSIGHT_TABS: { value: Tab; label: string }[] = [
  { value: 'hot', label: '热点' },
  { value: 'profile', label: '画像' },
  { value: 'opinion', label: '观点' },
]
const tabValue = computed({
  get: () => tab.value,
  set: (value: string) => {
    const hit = INSIGHT_TABS.find((item) => item.value === value)
    if (hit) tab.value = hit.value
  },
})
const refreshing = ref(false)
const onlySuitable = ref(true)
const profileEditOpen = ref(false)
const voiceOpen = ref(false)
const pillarsOpen = ref(false)
const versionsOpen = ref(false)
const profileProgress = ref('')
const opinionProgress = ref('')
const profileForm = ref({
  display_name: '',
  headline: '',
  bio: '',
  domain: '',
  positioning: '',
  differentiation: '',
  target_audience: '',
  audience_pain: '',
  business_goal: '',
  change_summary: '',
})
const pillarForm = ref({ name: '', description: '', weight: 0.25 })

watch(tab, (t) => router.replace({ query: { ...route.query, tab: t } }))
watch(
  () => route.query.tab,
  (t) => {
    if (typeof t === 'string' && ['hot', 'profile', 'opinion'].includes(t)) tab.value = t as Tab
  },
)

const hotQuery = useQuery({
  queryKey: computed(() => queryKeys.insight.hot(wsId.value, 20)),
  queryFn: () => fetchHotTopics(wsId.value, 20),
  enabled: computed(() => !!wsId.value),
})
const profileQuery = useQuery({
  queryKey: computed(() => queryKeys.insight.profile(wsId.value)),
  queryFn: () => fetchProfile(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const opinionMapQuery = useQuery({
  queryKey: computed(() => queryKeys.insight.opinionMap(wsId.value)),
  queryFn: () => fetchOpinionMap(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const styleQuery = useQuery({
  queryKey: computed(() => queryKeys.insight.style(wsId.value)),
  queryFn: () => fetchStyleProfile(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const opinionAnalysisQuery = useQuery({
  queryKey: computed(() => queryKeys.insight.opinionAnalysis(wsId.value)),
  queryFn: () => fetchOpinionAnalysis(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const profileId = computed(() => profileQuery.data.value?.id ?? '')
const pillarsQuery = useQuery({
  queryKey: computed(() => queryKeys.insight.pillars(wsId.value, profileId.value)),
  queryFn: () => listPillars(wsId.value, profileId.value),
  enabled: computed(() => !!wsId.value && !!profileId.value),
})
const versionsQuery = useQuery({
  queryKey: computed(() => queryKeys.insight.versions(wsId.value, profileId.value)),
  queryFn: () => listProfileVersions(wsId.value, profileId.value),
  enabled: computed(() => !!wsId.value && !!profileId.value && versionsOpen.value),
})

const hot = computed<HotTopic[]>(() => hotQuery.data.value ?? [])
const profile = computed<Profile | null>(() => profileQuery.data.value ?? null)
const styleProfile = computed<StyleProfile | null>(() => styleQuery.data.value ?? null)
const opinionAnalysis = computed<OpinionAnalysis | null>(() => opinionAnalysisQuery.data.value ?? null)
const points = computed<OpinionPoint[]>(() => {
  const analysisPoints = opinionAnalysis.value?.points
  const source = analysisPoints?.length ? analysisPoints : (opinionMapQuery.data.value ?? [])
  return [...source].sort((a, b) => a.observed_at.localeCompare(b.observed_at))
})
const pillars = computed<Pillar[]>(() => pillarsQuery.data.value ?? [])
const profileVersions = computed<ProfileVersion[]>(() => versionsQuery.data.value ?? [])

const mainQueries = [hotQuery, profileQuery, opinionMapQuery, styleQuery, opinionAnalysisQuery]
const loading = computed(() => mainQueries.some((query) => query.isLoading.value))
const errorText = computed(() => {
  const failed = mainQueries.find((query) => query.isError.value)
  const error = failed?.error.value
  if (!error) return ''
  return error instanceof Error ? error.message : '服务暂时不可用'
})

async function reloadInsight() {
  if (!wsId.value) return
  await queryClient.invalidateQueries({ queryKey: queryKeys.insight.all(wsId.value) })
}

// 页面被缓存：回到「洞察」时让各面板的数据过期重取，切换过的标签保留。
useActivateRefresh(reloadInsight)

async function refreshHot() {
  refreshing.value = true
  await reloadInsight()
  setTimeout(() => (refreshing.value = false), 600)
  app.toast('已按匹配度重新排序', 'ok')
}

function taskLabel(status: string) {
  return (
    {
      PENDING: '排队中',
      READY: '等待执行',
      RUNNING: '正在读取资产并生成证据',
      WAITING: '等待依赖',
      RETRYING: '重试中',
      SUCCEEDED: '已完成',
      FAILED: '失败',
      CANCELLED: '已取消',
    }[status] ?? status
  )
}

const deriveProfileMutation = useMutation({
  mutationFn: async () => {
    const id = wsId.value
    if (!id) throw new Error('当前没有工作区')
    const ref = await deriveProfileEvidence(id, [], {
      changeSummary: '从资产反推带字段证据的画像草案',
    })
    const task = await waitForTask(
      id,
      ref.task_id,
      (t) => (profileProgress.value = taskLabel(t.status)),
      1500,
      300_000,
    )
    if (task.status !== 'SUCCEEDED') {
      throw new Error(task.error?.message ?? '画像反推失败')
    }
    return task
  },
})
const profileDeriving = computed(() => deriveProfileMutation.isPending.value)

async function rerunProfile() {
  if (!wsId.value || profileDeriving.value) return
  profileProgress.value = '正在排队…'
  try {
    const task = await deriveProfileMutation.mutateAsync()
    await reloadInsight()
    const gaps = Array.isArray(task.output?.evidence_gaps)
      ? (task.output?.evidence_gaps as string[])
      : []
    const preserved = task.output?.identity_preserved === true
    const suffix = preserved ? '；已保留现有账号名，避免把研究样本作者当成自己' : ''
    app.toast(
      gaps.length
        ? `画像已更新；${gaps.length} 个字段证据不足，已在画像中标注${suffix}`
        : `画像已更新：每个字段都有至少 2 条可回指原文的证据${suffix}`,
      preserved ? 'plain' : gaps.length ? 'plain' : 'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '画像反推失败', 'bad')
  } finally {
    profileProgress.value = ''
  }
}

const opinionMutation = useMutation({
  mutationFn: async () => {
    const id = wsId.value
    if (!id) throw new Error('当前没有工作区')
    const ref = await analyzeOpinionMap(id, [])
    const task = await waitForTask(
      id,
      ref.task_id,
      (t) => (opinionProgress.value = taskLabel(t.status)),
      1500,
      300_000,
    )
    if (task.status !== 'SUCCEEDED') {
      throw new Error(task.error?.message ?? '观点分析失败')
    }
    return task
  },
})
const opinionBusy = computed(() => opinionMutation.isPending.value)

async function rerunOpinion() {
  if (!wsId.value || opinionBusy.value) return
  opinionProgress.value = '正在聚类观点…'
  try {
    await opinionMutation.mutateAsync()
    if (!wsId.value) return
    await queryClient.invalidateQueries({ queryKey: queryKeys.insight.opinionAnalysis(wsId.value) })
    await queryClient.invalidateQueries({ queryKey: queryKeys.insight.opinionMap(wsId.value) })
    const result = await opinionAnalysisQuery.refetch()
    const analysis = result.data ?? null
    app.toast(
      `观点分析完成：${analysis?.clusters.length ?? 0} 个主题，${analysis?.changes.length ?? 0} 处变化`,
      'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '观点分析失败', 'bad')
  } finally {
    opinionProgress.value = ''
  }
}

const saveProfileMutation = useMutation({
  mutationFn: async (input: { profileId: string | null; payload: Record<string, unknown> }) => {
    const id = wsId.value
    if (!id) throw new Error('当前没有工作区')
    if (input.profileId) {
      return patchProfile(id, input.profileId, input.payload as { change_summary: string } & Record<string, unknown>)
    }
    return createProfile(id, input.payload as { display_name: string; change_summary?: string } & Record<string, unknown>)
  },
})
const profileBusy = computed(() => (saveProfileMutation.isPending.value ? 'profile' : ''))

function openProfileEdit() {
  const p = profile.value
  profileForm.value = {
    display_name: p?.display_name ?? app.currentWorkspace?.name ?? '',
    headline: p?.headline ?? '',
    bio: p?.bio ?? '',
    domain: p?.domain ?? '',
    positioning: p?.positioning ?? '',
    differentiation: p?.differentiation ?? '',
    target_audience: p?.target_audience ?? '',
    audience_pain: p?.audience_pain ?? '',
    business_goal: p?.business_goal ?? '',
    change_summary: '',
  }
  profileEditOpen.value = true
}

async function saveProfileEdit() {
  try {
    const payload: Record<string, unknown> = {
      change_summary: profileForm.value.change_summary || '人工修改画像',
    }
    const current = profile.value as (Profile & Record<string, unknown>) | null
    if (current) {
      const fields = [
        'display_name',
        'headline',
        'bio',
        'domain',
        'positioning',
        'differentiation',
        'target_audience',
        'audience_pain',
        'business_goal',
      ] as const
      for (const key of fields) {
        const next = profileForm.value[key] ?? ''
        const prev = current[key] ?? ''
        if (next !== prev) payload[key] = next
      }
      if (Object.keys(payload).length === 1) {
        app.toast('没有修改任何字段')
        return
      }
    } else {
      Object.assign(payload, profileForm.value)
      payload.change_summary = profileForm.value.change_summary || '人工修改画像'
    }
    await saveProfileMutation.mutateAsync({ profileId: profile.value?.id ?? null, payload })
    profileEditOpen.value = false
    await reloadInsight()
    app.toast('画像已保存为新版本', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '保存失败', 'bad')
  }
}

async function openVersions() {
  if (!profile.value) return
  await versionsQuery.refetch()
  versionsOpen.value = true
}

function openPillars() {
  if (!profile.value) return
  pillarsOpen.value = true
}

const createPillarMutation = useMutation({
  mutationFn: async (input: { profileId: string; name: string; description?: string; weight: number }) => {
    const id = wsId.value
    if (!id) throw new Error('当前没有工作区')
    return createPillar(id, input.profileId, {
      name: input.name,
      description: input.description,
      weight: input.weight,
    })
  },
})
const archivePillarMutation = useMutation({
  mutationFn: async (input: { profileId: string; pillarId: string }) => {
    const id = wsId.value
    if (!id) throw new Error('当前没有工作区')
    await archivePillar(id, input.profileId, input.pillarId)
  },
})

async function addPillar() {
  if (!profile.value || !pillarForm.value.name.trim()) return
  try {
    await createPillarMutation.mutateAsync({
      profileId: profile.value.id,
      name: pillarForm.value.name.trim(),
      description: pillarForm.value.description || undefined,
      weight: Number(pillarForm.value.weight),
    })
    pillarForm.value = { name: '', description: '', weight: 0.25 }
    await queryClient.invalidateQueries({
      queryKey: queryKeys.insight.pillars(wsId.value, profile.value.id),
    })
    app.toast('内容支柱已新增', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '新增失败', 'bad')
  }
}

async function removePillar(pillar: Pillar) {
  if (!profile.value) return
  try {
    await archivePillarMutation.mutateAsync({ profileId: profile.value.id, pillarId: pillar.id })
    await queryClient.invalidateQueries({
      queryKey: queryKeys.insight.pillars(wsId.value, profile.value.id),
    })
    app.toast('支柱已归档', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '归档失败', 'bad')
  }
}

const visibleHot = computed(() =>
  onlySuitable.value ? hot.value.filter((h) => h.suitable) : hot.value,
)

const groupedPoints = computed(() => {
  const map = new Map<string, OpinionPoint[]>()
  for (const p of points.value) {
    const y = String(new Date(p.observed_at).getFullYear())
    if (!map.has(y)) map.set(y, [])
    map.get(y)!.push(p)
  }
  return [...map.entries()]
})

const profileFields = computed(() => {
  const p = profile.value
  if (!p) return []
  return [
    { key: 'headline', label: '一句话头衔', value: p.headline },
    { key: 'domain', label: '领域', value: p.domain },
    { key: 'bio', label: '简介', value: p.bio },
    { key: 'positioning', label: '定位', value: p.positioning },
    { key: 'differentiation', label: '差异化', value: p.differentiation },
    { key: 'target_audience', label: '目标读者', value: p.target_audience },
    { key: 'audience_pain', label: '读者卡点', value: p.audience_pain },
    { key: 'business_goal', label: '商业目标', value: p.business_goal },
  ]
})

const evidenceFor = (field: string) => {
  const evidence = profile.value?.evidence
  if (!evidence) return []
  if (Array.isArray(evidence)) return evidence.filter((e) => e.field === field)
  return evidence[field] ?? []
}

const fieldLabels: Record<string, string> = {
  headline: '一句话头衔',
  bio: '简介',
  domain: '领域',
  positioning: '定位',
  differentiation: '差异化',
  target_audience: '目标读者',
  audience_pain: '读者卡点',
  business_goal: '商业目标',
  voice: '语气与禁忌',
}

const evidenceFieldKeys = [
  'headline',
  'bio',
  'domain',
  'positioning',
  'differentiation',
  'target_audience',
  'audience_pain',
  'business_goal',
  'voice',
]
const evidenceGapFields = computed(() => {
  const gaps = new Set(profile.value?.evidence_gaps ?? [])
  if (profile.value) {
    for (const key of evidenceFieldKeys) {
      if (evidenceFor(key).length < 2) gaps.add(key)
    }
  }
  return [...gaps]
})
const profileSampleCount = computed(() => {
  const raw = profile.value?.voice?.sample_count ?? styleProfile.value?.sample_count ?? 0
  return Number(raw) || 0
})
const profileConfidence = computed(() => {
  const raw = profile.value?.voice?.confidence ?? styleProfile.value?.confidence ?? 0
  return Math.max(0, Math.min(1, Number(raw) || 0))
})
const profileEvidenceCount = computed(() => {
  const evidence = profile.value?.evidence
  if (!evidence) return 0
  if (Array.isArray(evidence)) return evidence.length
  return Object.values(evidence).reduce(
    (sum, list) => sum + (Array.isArray(list) ? list.length : 0),
    0,
  )
})
const profileNextSteps = computed(() => {
  const steps: string[] = []
  if (!profile.value) steps.push('先点右上角「反推画像」生成第一版')
  for (const field of evidenceGapFields.value) {
    steps.push(`补足「${fieldLabels[field] ?? field}」的第二条原文证据`)
  }
  if (profileSampleCount.value < 10) steps.push('导入到 10 篇以上，让画像进入可信区间')
  if (!steps.length) steps.push('逐项核对画像，确认后保存为新版本')
  return steps.slice(0, 4)
})
const opinionClusters = computed(() => opinionAnalysis.value?.clusters ?? [])
const opinionChanges = computed(() => opinionAnalysis.value?.changes ?? [])

const currentPointIdx = ref(0)
const currentPoint = computed<OpinionPoint | null>(() => points.value[currentPointIdx.value] ?? null)
watch(points, () => {
  if (currentPointIdx.value >= points.value.length) currentPointIdx.value = 0
})
const styleMetric = (key: string) => styleProfile.value?.metrics?.[key]
const percent = (v: number | undefined) => (v === undefined ? '—' : `${Math.round(v * 100)}%`)
const formatVoice = (value: unknown) => {
  if (Array.isArray(value)) return value.join(' · ')
  if (value && typeof value === 'object') return JSON.stringify(value)
  return String(value ?? '')
}
const trendLabel: Record<string, string> = {
  STABLE: '稳定',
  SHIFT: '转向',
  REVERSAL: '反转',
  REFINEMENT: '收窄',
}
const changeLabel: Record<string, string> = {
  SHIFT: '转向',
  REVERSAL: '反转',
  REFINEMENT: '收窄',
}
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead eyebrow="栏目 / 复盘" title="洞察" sub="看表现与画像：接下来写什么、少写什么。">
        <template #actions>
          <button class="btn" :disabled="refreshing" @click="refreshHot">
            <RefreshCw :size="14" :class="{ spin: refreshing }" />刷新热点
          </button>
          <button class="btn btn--primary" :disabled="profileDeriving" @click="rerunProfile">
            <RefreshCw v-if="profileDeriving" :size="14" class="spin" />
            <Sparkles v-else :size="14" />
            {{ profileDeriving ? profileProgress || '反推中…' : '反推画像' }}
          </button>
        </template>
      </PageHead>

      <BaseTabs v-model="tabValue" :items="INSIGHT_TABS" aria-label="洞察视图">
        <template #right>
          <div class="tabs-right">
            <label v-if="tab === 'hot'" class="row gap-2" style="font-size: var(--text-sub); color: var(--ink-3); cursor: pointer">
              <BaseCheckbox v-model="onlySuitable" aria-label="只看我能写" />
              只看「我能写」
            </label>
          </div>
        </template>
      </BaseTabs>

      <div v-if="errorText" class="state-fail" role="alert" style="margin-bottom: var(--s3-5)">
        <p>洞察数据没有完整载入：{{ errorText }}</p>
        <button class="btn btn--text btn--sm" @click="reloadInsight">重试</button>
      </div>

      <!-- 热点 -->
      <div v-if="tab === 'hot'" class="col gap-3">
        <div v-if="loading" class="col gap-3">
          <div v-for="i in 4" :key="i" class="skeleton" style="height: 108px" />
        </div>

        <template v-else>
          <article
            v-for="h in visibleHot"
            :key="h.event_id"
            class="hot"
            :class="{ 'is-unsuitable': !h.suitable }"
          >
            <div class="hot__score">
              <span class="hot__score-num display">{{ Math.round(h.final_score * 100) }}</span>
              <span class="hot__score-label">综合</span>
            </div>

            <div class="hot__main">
              <div class="row gap-2" style="margin-bottom: var(--s1-5)">
                <span v-if="h.suitable" class="sm sm--todo"><i />我能写</span>
                <span v-else class="sm sm--neutral"><i />不适合</span>
                <span class="mono muted">{{ relativeTime(h.discovered_at) }}发现</span>
                <span v-if="h.source_published_at" class="mono muted">· 发布于 {{ shortDate(h.source_published_at) }}</span>
              </div>

              <h3 class="hot__title">{{ h.title }}</h3>
              <p class="hot__summary">{{ h.summary }}</p>

              <div class="hot__fit">
                <Quote :size="11" :stroke-width="2" />
                <span>{{ h.fit_reason }}</span>
              </div>

              <div class="hot__bars">
                <div class="bar-item">
                  <span>资产匹配</span>
                  <MeterBar :value="h.asset_match_score * 100" :height="3" />
                  <em class="mono">{{ Math.round(h.asset_match_score * 100) }}</em>
                </div>
                <div class="bar-item">
                  <span>时效热度</span>
                  <MeterBar :value="h.freshness_score * 100" tone="info" :height="3" />
                  <em class="mono">{{ Math.round(h.freshness_score * 100) }}</em>
                </div>
              </div>

              <div class="row gap-2" style="flex-wrap: wrap; margin-top: var(--s2-5)">
                <span v-for="t in h.matched_terms" :key="t" class="tag">{{ t }}</span>
                <span class="spacer" />
                <button
                  class="btn btn--sm"
                  :disabled="!h.suitable"
                  @click="router.push('/discover')"
                >
                  去发现页调研 <ArrowUpRight :size="12" />
                </button>
                <button v-if="h.url" class="btn btn--sm btn--ghost" @click="app.toast('已在系统浏览器打开来源')">
                  来源
                </button>
              </div>
            </div>
          </article>

          <div v-if="!visibleHot.length" class="empty card" style="padding: var(--s10)">
            <Radar :size="20" />
            <span class="empty__title">没有匹配的热点</span>
            <span class="empty__body">
              暂时没有匹配的热点。
            </span>
          </div>
        </template>
      </div>

      <!-- 画像（A 型阅读纸页：左旁批 96px + 正文 680px） -->
      <div v-else-if="tab === 'profile'" class="a-layout">
        <aside class="a-notes mono">
          <div>§ 01</div>
          <div>版本 v{{ profile?.current_version_number ?? '—' }}</div>
          <div>更新 · {{ profile ? relativeTime(profile.updated_at) : '—' }}</div>
          <div>证据 · {{ profileEvidenceCount }} 条</div>
          <div>{{ profileSampleCount }} 篇资产</div>
        </aside>

        <div class="a-body">
          <div class="sub-toolbar">
            <span class="kicker">画像 · 版本 v{{ profile?.current_version_number ?? '—' }}</span>
            <span class="spacer" />
            <button class="btn btn--text btn--sm" :disabled="!profile" @click="openVersions">版本历史</button>
            <button class="btn btn--text btn--sm" :disabled="!profile" @click="openPillars">
              内容支柱 {{ pillars.filter((p) => p.status === 'ACTIVE').length }}
            </button>
            <button class="btn btn--text btn--sm" @click="voiceOpen = true">作者声音</button>
            <button class="btn btn--primary btn--sm" @click="openProfileEdit">{{ profile ? '编辑画像' : '新建画像' }}</button>
          </div>

          <h2 class="a-title">{{ profile?.display_name || '还没有画像' }}</h2>
          <p class="deck">{{ profile?.headline || '画像由你的内容资产反推而来；先写几篇，或者手动新建一版。' }}</p>

          <template v-if="profile">
            <section v-for="f in profileFields" :key="f.key" class="profile-sec">
              <div class="profile-sec__head">
                <h3>{{ f.label }}</h3>
                <span class="mono">证据 {{ evidenceFor(f.key).length }}</span>
                <span v-if="evidenceGapFields.includes(f.key)" class="sm sm--wait"><i />证据不足</span>
              </div>
              <p>{{ f.value || '尚未生成' }}</p>
              <div v-for="e in evidenceFor(f.key)" :key="`${e.asset_id}-${e.quote}`" class="insp-quote">
                <div class="q">「{{ e.quote }}」</div>
                <div class="src">{{ e.asset_title }}</div>
              </div>
            </section>

            <section class="profile-sec">
              <div class="profile-sec__head">
                <h3>语气与禁忌</h3>
                <span v-if="evidenceGapFields.includes('voice')" class="sm sm--wait"><i />证据不足</span>
              </div>
              <div class="row gap-2" style="flex-wrap: wrap">
                <span v-for="(v, k) in profile?.voice" :key="k" class="chip">{{ k }}：{{ formatVoice(v) }}</span>
              </div>
            </section>
          </template>

          <section class="section">
            <div class="sec-head">
              <h2 class="sec-title">可信度与风格</h2>
              <span class="sec-meta">{{ Math.round(profileConfidence * 100) }}% 可信度</span>
            </div>
            <div class="stat-row">
              <div class="stat"><span class="stat__num mono">{{ profileSampleCount }}</span><span class="stat__label">篇资产参与</span></div>
              <div class="stat"><span class="stat__num mono">{{ profileEvidenceCount }}</span><span class="stat__label">条证据</span></div>
              <div class="stat"><span class="stat__num mono">{{ evidenceGapFields.length }}</span><span class="stat__label">个字段待补证</span></div>
              <div class="stat"><span class="stat__num mono">{{ styleProfile?.sample_count ?? '—' }}</span><span class="stat__label">风格样本</span></div>
            </div>
            <p class="mono" style="margin-top: var(--s2-5)">画像来自你的内容资产；低于 10 篇时画像仅供参考。</p>
            <dl class="metrics-grid">
              <div><dt>平均句长</dt><dd class="mono">{{ styleMetric('avg_sentence_chars') ?? '—' }} 字</dd></div>
              <div><dt>段落平均</dt><dd class="mono">{{ styleMetric('avg_paragraph_chars') ?? '—' }} 字</dd></div>
              <div><dt>第一人称</dt><dd class="mono">{{ percent(styleProfile?.metrics.first_person_rate) }}</dd></div>
              <div><dt>常用词</dt><dd>{{ (styleProfile?.top_terms ?? []).slice(0, 5).map((t) => t.term).join(' / ') || '—' }}</dd></div>
              <div><dt>风格特征</dt><dd>{{ (styleProfile?.traits ?? []).join(' · ') || '—' }}</dd></div>
            </dl>
          </section>

          <IpNarrativePanel :workspace-id="app.currentWorkspaceId ?? ''" />

          <section v-if="profileNextSteps.length" class="section">
            <div class="sec-head"><h2 class="sec-title">下一步</h2></div>
            <ol class="todo">
              <li v-for="(step, i) in profileNextSteps" :key="step">
                <span class="mono">{{ String(i + 1).padStart(2, '0') }}</span>{{ step }}
              </li>
            </ol>
          </section>
        </div>
      </div>
      <!-- 观点地图：左 300px 时间线 + 右详情（脚注式原文） -->
      <div v-else class="opinion-layout">
        <aside class="opinion-list">
          <div class="sec-head">
            <span class="sec-kicker">时间线</span>
            <span class="sec-meta">{{ points.length }} 条立场</span>
          </div>
          <div class="row gap-2" style="margin-bottom: var(--s2-5); flex-wrap: wrap">
            <span class="mono">{{ opinionClusters.length }} 个主题 · {{ opinionChanges.length }} 处变化</span>
            <span class="spacer" />
            <button class="btn btn--text btn--sm" :disabled="opinionBusy" @click="rerunOpinion">
              {{ opinionBusy ? (opinionProgress || '分析中…') : '分析观点' }}
            </button>
          </div>

          <template v-if="points.length">
            <div v-for="[year, list] in groupedPoints" :key="year" class="opinion-year">
              <div class="year">{{ year }}</div>
              <button
                v-for="(p, i) in [...list].reverse()"
                :key="p.content_id + i"
                class="opinion-item"
                :class="{ active: currentPoint === p }"
                @click="currentPointIdx = points.indexOf(p)"
              >
                <span class="mono">{{ shortDate(p.observed_at) }}</span>
                <span class="opinion-item__statement">{{ p.statement }}</span>
              </button>
            </div>
          </template>
          <div v-else-if="!loading" class="empty-manuscript" style="min-height: 200px">
            <h3>还没有可用的观点</h3>
            <p>导入资产后，点「分析观点」从已有资产里聚类反复出现的判断。</p>
          </div>
        </aside>

        <div class="opinion-detail">
          <template v-if="currentPoint">
            <div class="kicker">观点 · {{ fullDate(currentPoint.observed_at) }}</div>
            <h2 class="opinion-statement">{{ currentPoint.statement }}</h2>
            <blockquote class="insp-quote">
              <div class="q">「{{ currentPoint.quote }}」</div>
              <div class="src">{{ currentPoint.title }}</div>
            </blockquote>
            <div class="row gap-3" style="margin-top: var(--s3)">
              <button class="btn btn--text btn--sm" @click="router.push(`/library/${currentPoint.content_id}`)">打开原文</button>
              <span class="mono">左侧按年份倒序；点一条切换到它的原文与判断</span>
            </div>
          </template>

          <section class="section" style="margin-top: var(--s9)">
            <div class="sec-head">
              <h2 class="sec-title">观点主题</h2>
              <span class="sec-meta">{{ opinionClusters.length }} 个</span>
            </div>
            <div v-if="opinionClusters.length" class="cluster-list">
              <div v-for="c in opinionClusters" :key="c.cluster_key" class="cluster-row">
                <div class="cluster-row__top">
                  <strong>{{ c.label }}</strong>
                  <span class="mono">{{ c.point_count }} 条 · {{ trendLabel[c.trend] }}</span>
                </div>
                <p>{{ c.summary }}</p>
                <p class="mono">当前：{{ c.current_statement }}</p>
                <span class="mono">{{ shortDate(c.first_seen_at) }} → {{ shortDate(c.last_seen_at) }}</span>
              </div>
            </div>
            <div v-else class="empty-manuscript" style="min-height: 160px">
              <h3>还没有观点聚类</h3>
              <p>点「分析观点」，从已有资产里聚类反复出现的判断。</p>
            </div>
          </section>

          <section v-if="opinionChanges.length" class="section">
            <div class="sec-head">
              <h2 class="sec-title">检测到的变化</h2>
              <span class="sec-meta">{{ opinionChanges.length }} 处</span>
            </div>
            <div v-for="c in opinionChanges" :key="c.cluster_key + c.change_type" class="change">
              <div class="row gap-2" style="margin-bottom: var(--s1-5)">
                <span class="chip">{{ changeLabel[c.change_type] }}</span>
                <span class="mono">{{ c.cluster_key }}</span>
              </div>
              <div class="change__row"><span class="change__tag">过去</span><p>{{ c.before.statement }}</p></div>
              <div class="change__arrow"><ArrowDown :size="12" :stroke-width="1.6" /></div>
              <div class="change__row change__row--now"><span class="change__tag">现在</span><p>{{ c.after.statement }}</p></div>
              <p class="change__note">{{ c.reason }}</p>
              <div class="row gap-2">
                <button class="btn btn--text btn--sm" @click="router.push(`/library/${c.before.content_id}`)">过去原文</button>
                <button class="btn btn--text btn--sm" @click="router.push(`/library/${c.after.content_id}`)">现在原文</button>
              </div>
            </div>
          </section>

          <div v-if="opinionAnalysis?.warnings?.length" class="state-fail" style="margin-top: var(--s5)">
            <p>已丢弃 {{ opinionAnalysis.warnings.length }} 条无法回指原文的引文：{{ opinionAnalysis.warnings.slice(0, 3).join('；') }}</p>
          </div>
        </div>
      </div>    </div>
  </div>
  <VoiceGovernanceModal :open="voiceOpen" :workspace-id="app.currentWorkspaceId ?? ''" @close="voiceOpen = false" @updated="reloadInsight" />

  <BaseModal :open="profileEditOpen" :title="profile ? '编辑画像' : '新建画像'" subtitle="保存会生成一个新版本，旧版保留。" :width="680" @close="profileEditOpen = false">
    <div class="col gap-4">
      <p class="muted" style="font-size: var(--text-caption); line-height: 1.6">
        只有改动过的字段会进入新版本；该字段旧证据会失效并标记为待补证，未改字段的证据保留。
      </p>
      <div class="grid-2"><div class="field"><label class="field__label">显示名</label><input v-model="profileForm.display_name" class="input" /></div><div class="field"><label class="field__label">一句话头衔</label><input v-model="profileForm.headline" class="input" /></div></div>
      <div class="grid-2"><div class="field"><label class="field__label">领域</label><input v-model="profileForm.domain" class="input" /></div><div class="field"><label class="field__label">简介</label><input v-model="profileForm.bio" class="input" /></div></div>
      <div class="field"><label class="field__label">定位</label><textarea v-model="profileForm.positioning" class="textarea" rows="3" /></div>
      <div class="field"><label class="field__label">差异化</label><textarea v-model="profileForm.differentiation" class="textarea" rows="3" /></div>
      <div class="grid-2"><div class="field"><label class="field__label">目标读者</label><textarea v-model="profileForm.target_audience" class="textarea" rows="3" /></div><div class="field"><label class="field__label">读者卡点</label><textarea v-model="profileForm.audience_pain" class="textarea" rows="3" /></div></div>
      <div class="field"><label class="field__label">商业目标</label><textarea v-model="profileForm.business_goal" class="textarea" rows="3" /></div>
      <div class="field"><label class="field__label">变更说明</label><input v-model="profileForm.change_summary" class="input" placeholder="为什么改？" /></div>
    </div>
    <template #footer><button class="btn" @click="profileEditOpen = false">取消</button><button class="btn btn--primary" :disabled="profileBusy === 'profile' || !profileForm.display_name.trim()" @click="saveProfileEdit">保存</button></template>
  </BaseModal>

  <BaseModal :open="versionsOpen" title="画像版本" :width="620" @close="versionsOpen = false">
    <div class="col gap-2">
      <div v-for="v in profileVersions" :key="v.id" class="version-item">
        <span class="mono">v{{ v.version_number }}</span>
        <span class="grow">{{ v.change_summary || '无变更说明' }}</span>
        <span v-if="v.evidence_gaps?.length" class="chip chip--warn">{{ v.evidence_gaps.length }} 缺口</span>
        <span v-else-if="v.evidence_gaps" class="chip chip--ok">证据完整</span>
        <span v-if="v.is_current" class="chip chip--ok">当前</span>
        <span class="mono muted">{{ fullDate(v.created_at) }}</span>
      </div>
      <div v-if="!profileVersions.length" class="muted" style="font-size: var(--text-caption)">还没有版本记录</div>
    </div>
  </BaseModal>

  <BaseModal :open="pillarsOpen" title="内容支柱" subtitle="支柱会影响选题推荐与内容方向。" :width="620" @close="pillarsOpen = false">
    <div class="col gap-3">
      <div class="row gap-2"><input v-model="pillarForm.name" class="input grow" placeholder="支柱名称" /><input v-model.number="pillarForm.weight" class="input" style="width: 90px" type="number" min="0" max="1" step="0.05" /><button class="btn btn--sm btn--primary" :disabled="!pillarForm.name.trim()" @click="addPillar"><Plus :size="13" />新增</button></div>
      <input v-model="pillarForm.description" class="input" placeholder="描述（可选）" />
      <div v-for="p in pillars" :key="p.id" class="pillar-row" :class="{ 'is-archived': p.status === 'ARCHIVED' }">
        <div class="grow"><strong>{{ p.name }}</strong><span class="mono muted">{{ p.description || '无描述' }}</span></div>
        <span class="mono">{{ p.weight }}</span>
        <button v-if="p.status === 'ACTIVE'" class="link link--danger" @click="removePillar(p)">归档</button>
        <span v-else class="chip chip--warn">已归档</span>
      </div>
    </div>
  </BaseModal>
</template>



<style scoped>
/* 热点：无卡片、发丝线分行；分数用墨色等宽，不用朱砂写数字 */
.hot { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: var(--s5); padding: var(--s4-5) 0; border-bottom: 1px solid var(--rule); }
.hot:hover { background: var(--sheet-2); }
.hot.is-unsuitable { opacity: 0.62; }
.hot__score { display: flex; flex-direction: column; gap: var(--s-half); }
.hot__score-num { font-family: var(--font-mono); font-size: var(--text-title); font-weight: var(--fw-medium); line-height: 1.1; color: var(--ink); }
.hot__score-label { font-family: var(--font-mono); font-size: var(--text-label); letter-spacing: 0.08em; color: var(--ink-3); }
.hot__main { min-width: 0; }
.hot__title { font-family: var(--font-serif); font-size: var(--text-title-sm); line-height: 1.4; font-weight: var(--fw-semibold); color: var(--ink); margin: var(--s1) 0 var(--s1-5); }
.hot__summary { font-size: var(--text-body); line-height: 1.65; color: var(--ink-3); max-width: 52em; }
.hot__fit { display: flex; gap: var(--s2); align-items: flex-start; margin-top: var(--s2-5); padding-left: var(--s3); border-left: 2px solid var(--rule-strong); font-size: var(--text-body-sm); line-height: 1.6; color: var(--ink-2); }
.hot__bars { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr)); gap: var(--s2-5) var(--s7); margin-top: var(--s3); }
.bar-item { display: grid; grid-template-columns: 64px minmax(0, 1fr) 32px; align-items: center; gap: var(--s2-5); }
.bar-item span { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.bar-item em { text-align: right; }

.evi-inline { margin-top: var(--s2-5); padding-left: var(--s3); border-left: 2px solid var(--rule); }
.evi-inline__quote { font-family: var(--font-serif); font-size: var(--text-body-lg); line-height: 1.7; color: var(--ink-2); }
.evi-inline__asset { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }

/* 画像 */
.profile-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--s7); }
.profile-card { border: 0; border-top: 2px solid var(--ink); padding: var(--s4-5) 0 0; background: none; }
.profile-card__head { display: flex; align-items: center; gap: var(--s3-5); margin-bottom: var(--s3-5); }
.profile-card__head .avatar { width: 40px; height: 40px; border-radius: 0; display: grid; place-items: center; background: var(--ink); color: var(--paper); font-family: var(--font-serif); font-size: var(--text-lead); font-weight: var(--fw-black); }
.pillar-row { display: flex; align-items: center; gap: var(--s3); padding: var(--s2-5) 0; border-top: 1px solid var(--rule); font-size: var(--text-body-sm); }
.metrics { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 0 var(--s6); }
.change { border-top: 1px solid var(--rule); padding: var(--s2-5) 0; }
.change__row { display: flex; align-items: center; gap: var(--s2-5); font-size: var(--text-body-sm); }
.change__tag { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.change__note { font-size: var(--text-sub); color: var(--ink-3); line-height: 1.6; margin-top: var(--s1); }
.version-item { padding: var(--s2) 0; border-top: 1px solid var(--rule); font-size: var(--text-body-sm); }
.version-item .mono, .version-item .muted { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.year-block { margin-top: var(--s4-5); }
.year { font-family: var(--font-mono); font-size: var(--text-label); letter-spacing: 0.16em; color: var(--ink-3); padding-bottom: var(--s1-5); border-bottom: 1px solid var(--rule); }
.timeline { border-left: 0; padding-left: 0; }
.recur { display: flex; gap: var(--s3); align-items: baseline; padding: var(--s1-5) 0; font-size: var(--text-body-sm); }
.recur__count { font-family: var(--font-mono); font-size: var(--text-caption); color: var(--ink); min-width: 20px; }
.recur__text { flex: 1; min-width: 0; color: var(--ink-2); }
.recur__span { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }

/* 观点地图 */
.opinion-grid { display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: var(--s8); align-items: start; }
.opinion-head { font-family: var(--font-mono); font-size: var(--text-label); letter-spacing: 0.14em; text-transform: uppercase; color: var(--ink-3); padding-bottom: var(--s2); border-bottom: 1px solid var(--rule); margin-bottom: var(--s1); }
.point { display: flex; gap: var(--s2-5); padding: var(--s3) 0; border-bottom: 1px solid var(--rule); cursor: pointer; }
.point:hover { background: var(--sheet-2); }
.point__dot { width: 6px; height: 6px; border-radius: 50%; background: var(--ink-3); margin-top: var(--s2); flex: none; }
.point__statement { font-family: var(--font-serif); font-size: var(--text-lead); line-height: 1.45; font-weight: var(--fw-medium); color: var(--ink); }
.point__body { font-size: var(--text-body-sm); line-height: 1.65; color: var(--ink-3); margin-top: var(--s1); }
.point__quote { margin-top: var(--s2); padding-left: var(--s3); border-left: 2px solid var(--rule-strong); font-family: var(--font-serif); font-size: var(--text-body-lg); line-height: 1.7; color: var(--ink-2); }
.point__src { margin-top: var(--s1); font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.field-block { padding: var(--s2-5) 0; border-top: 1px solid var(--rule); }
.field-block__label { font-family: var(--font-mono); font-size: var(--text-label); letter-spacing: 0.1em; color: var(--ink-3); }
.field-block__value { margin-top: var(--s1); font-size: var(--text-body); line-height: 1.7; color: var(--ink-2); }
@container viewport (width < 960px) { .opinion-grid { grid-template-columns: 1fr; } }

/* ── 画像：A 型阅读纸页 ─────────────────────────────────────── */
.a-notes { gap: var(--s2); color: var(--ink-3); line-height: 1.6; }
.sub-toolbar { display: flex; align-items: center; gap: var(--s1-5); flex-wrap: wrap; margin-bottom: var(--s2-5); }
.a-title { margin-top: var(--s1); }
.profile-sec__head { display: flex; align-items: baseline; gap: var(--s3); flex-wrap: wrap; }
.profile-sec__head h3 { margin-bottom: var(--s2); }
.profile-sec .insp-quote { margin: var(--s1) 0 var(--s3-5); }
.stat-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 140px), 1fr)); gap: 0; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule); }
.stat-row .stat { padding: var(--s3-5) 0; }
.stat__num { display: block; font-family: var(--font-mono); font-size: var(--text-title); font-weight: var(--fw-medium); line-height: 1.1; color: var(--ink); }
.metrics-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 0 var(--s6); margin: var(--s4) 0 0; }
.metrics-grid div { display: flex; justify-content: space-between; gap: var(--s3); padding: var(--s2) 0; border-top: 1px solid var(--rule); font-size: var(--text-body-sm); }
.metrics-grid dt { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.metrics-grid dd { margin: 0; color: var(--ink-2); text-align: right; }
.todo { list-style: none; padding: 0; margin: 0; }
.todo li { display: flex; gap: var(--s3-5); padding: var(--s2-5) 0; border-top: 1px solid var(--rule); font-size: var(--text-body-lg); line-height: 1.65; color: var(--ink-2); }
.todo li .mono { flex: none; padding-top: var(--s-half); }

/* ── 观点地图：左 300px 时间线 + 右详情 ─────────────────────── */
.opinion-list { width: 300px; }
.opinion-year .year { font-family: var(--font-mono); font-size: var(--text-label); letter-spacing: 0.16em; color: var(--ink-3); padding: var(--s3) 0 var(--s1-5); }
.opinion-item .mono { display: block; font-size: var(--text-label); margin-bottom: var(--s1); }
.opinion-item__statement { display: block; font-family: var(--font-serif); font-size: var(--text-answer); line-height: 1.5; font-weight: var(--fw-medium); color: var(--ink-2); text-align: left; }
.opinion-item.active .opinion-item__statement { color: var(--paper); }
.opinion-item.active .mono { color: color-mix(in srgb, var(--paper) 60%, transparent); }
.opinion-detail { flex: 1; min-width: 0; max-width: 680px; background: transparent; padding: 0; }
.opinion-statement { font-family: var(--font-serif); font-stretch: 112%; font-size: var(--text-statement); line-height: 1.4; font-weight: var(--fw-black); letter-spacing: -0.015em; color: var(--ink); margin: var(--s2) 0 var(--s4); }
.opinion-detail .insp-quote { margin: 0 0 var(--s2); }
.cluster-list { border-top: 1px solid var(--rule); }
.cluster-row { padding: var(--s3-5) 0; border-bottom: 1px solid var(--rule); }
.cluster-row__top { display: flex; align-items: baseline; justify-content: space-between; gap: var(--s3); }
.cluster-row__top strong { font-family: var(--font-serif); font-size: var(--text-prose); font-weight: var(--fw-semibold); color: var(--ink); }
.cluster-row p { margin-top: var(--s1-5); font-size: var(--text-body); line-height: 1.65; color: var(--ink-2); }
.cluster-row p.mono { font-size: var(--text-caption); color: var(--ink-3); }
.change { padding: var(--s3-5) 0; border-bottom: 1px solid var(--rule); }
.change__row { display: flex; gap: var(--s2-5); align-items: baseline; font-size: var(--text-body); line-height: 1.65; color: var(--ink-2); }
.change__row--now p { color: var(--ink); font-weight: var(--fw-medium); }
.change__tag { flex: none; font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); width: 30px; }
.change__arrow { color: var(--ink-4); padding: var(--s-half) 0 var(--s-half) var(--s10); }
.change__note { margin: var(--s1-5) 0 var(--s2); font-size: var(--text-sub); line-height: 1.6; color: var(--ink-3); padding-left: var(--s10); }
@container viewport (width < 960px) {
  .a-layout, .opinion-layout { flex-direction: column; }
  .a-notes { flex-direction: row; flex-wrap: wrap; width: auto; gap: var(--s3-5); }
  .opinion-list { width: 100%; }
  .stat-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}</style>
