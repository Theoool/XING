<script setup lang="ts">
import {
  ArrowUpRight,
  BadgeCheck,
  History,
  Plus,
  ArrowDown,
  CircleSlash,
  Flame,
  GitBranch,
  Layers,
  Quote,
  Radar,
  RefreshCw,
  Sparkles,
  UserRound,
} from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'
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
import { archivePillar, createPillar, createProfile, listPillars, listProfileVersions, patchProfile, type Pillar, type ProfileVersion } from '@/api/profile-advanced'
import BaseModal from '@/components/BaseModal.vue'
import VoiceGovernanceModal from '@/components/VoiceGovernanceModal.vue'
import MeterBar from '@/components/MeterBar.vue'
import PageHead from '@/components/PageHead.vue'
import { fullDate, relativeTime, shortDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

type Tab = 'hot' | 'profile' | 'opinion'

const tab = ref<Tab>((route.query.tab as Tab) || 'hot')
const hot = ref<HotTopic[]>([])
const profile = ref<Profile | null>(null)
const points = ref<OpinionPoint[]>([])
const styleProfile = ref<StyleProfile | null>(null)
const loading = ref(true)
const refreshing = ref(false)
const onlySuitable = ref(true)
const profileEditOpen = ref(false)
const voiceOpen = ref(false)
const pillarsOpen = ref(false)
const versionsOpen = ref(false)
const profileBusy = ref('')
const profileDeriving = ref(false)
const profileProgress = ref('')
const opinionBusy = ref(false)
const opinionProgress = ref('')
const opinionAnalysis = ref<OpinionAnalysis | null>(null)
const pillars = ref<Pillar[]>([])
const profileVersions = ref<ProfileVersion[]>([])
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

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) {
    loading.value = false
    return
  }
  loading.value = true
  const [h, p, o, sp, oa] = await Promise.all([
    fetchHotTopics(wsId, 20).catch(() => []),
    fetchProfile(wsId).catch(() => null),
    fetchOpinionMap(wsId).catch(() => []),
    fetchStyleProfile(wsId).catch(() => null),
    fetchOpinionAnalysis(wsId).catch(() => null),
  ])
  hot.value = h
  profile.value = p
  opinionAnalysis.value = oa
  points.value = [...(oa?.points?.length ? oa.points : o)].sort((a, b) =>
    a.observed_at.localeCompare(b.observed_at),
  )
  styleProfile.value = sp
  if (p) pillars.value = await listPillars(wsId, p.id).catch(() => [])
  loading.value = false
}

onMounted(load)

async function refreshHot() {
  refreshing.value = true
  await load()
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

async function rerunProfile() {
  const wsId = app.currentWorkspaceId
  if (!wsId || profileDeriving.value) return
  profileDeriving.value = true
  profileProgress.value = '正在排队…'
  try {
    const ref = await deriveProfileEvidence(wsId, [], {
      changeSummary: '从资产反推带字段证据的画像草案',
    })
    const task = await waitForTask(
      wsId,
      ref.task_id,
      (t) => (profileProgress.value = taskLabel(t.status)),
      1500,
      300_000,
    )
    if (task.status !== 'SUCCEEDED') {
      throw new Error(task.error?.message ?? '画像反推失败')
    }
    await load()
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
    profileDeriving.value = false
    profileProgress.value = ''
  }
}

async function rerunOpinion() {
  const wsId = app.currentWorkspaceId
  if (!wsId || opinionBusy.value) return
  opinionBusy.value = true
  opinionProgress.value = '正在聚类观点…'
  try {
    const ref = await analyzeOpinionMap(wsId, [])
    const task = await waitForTask(
      wsId,
      ref.task_id,
      (t) => (opinionProgress.value = taskLabel(t.status)),
      1500,
      300_000,
    )
    if (task.status !== 'SUCCEEDED') {
      throw new Error(task.error?.message ?? '观点分析失败')
    }
    opinionAnalysis.value = await fetchOpinionAnalysis(wsId)
    points.value = [...(opinionAnalysis.value?.points ?? [])].sort((a, b) =>
      a.observed_at.localeCompare(b.observed_at),
    )
    app.toast(
      `观点分析完成：${opinionAnalysis.value?.clusters.length ?? 0} 个主题，${opinionAnalysis.value?.changes.length ?? 0} 处变化`,
      'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '观点分析失败', 'bad')
  } finally {
    opinionBusy.value = false
    opinionProgress.value = ''
  }
}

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
  profileBusy.value = 'profile'
  try {
    const payload: Record<string, unknown> = {
      change_summary: profileForm.value.change_summary || '人工修改画像',
    }
    if (profile.value) {
      const current = profile.value as unknown as Record<string, unknown>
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
    profile.value = profile.value
      ? await patchProfile(app.currentWorkspaceId, profile.value.id, payload as { change_summary: string } & Record<string, unknown>)
      : await createProfile(app.currentWorkspaceId, payload as { display_name: string; change_summary?: string } & Record<string, unknown>)
    profileEditOpen.value = false
    await load()
    app.toast('画像已保存为新版本', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { profileBusy.value = '' }
}

async function openVersions() {
  if (!profile.value) return
  profileVersions.value = await listProfileVersions(app.currentWorkspaceId, profile.value.id).catch(() => [])
  versionsOpen.value = true
}

async function openPillars() {
  if (!profile.value) return
  pillars.value = await listPillars(app.currentWorkspaceId, profile.value.id).catch(() => [])
  pillarsOpen.value = true
}

async function addPillar() {
  if (!profile.value || !pillarForm.value.name.trim()) return
  try {
    const created = await createPillar(app.currentWorkspaceId, profile.value.id, {
      name: pillarForm.value.name.trim(),
      description: pillarForm.value.description || undefined,
      weight: Number(pillarForm.value.weight),
    })
    pillars.value.push(created)
    pillarForm.value = { name: '', description: '', weight: 0.25 }
    app.toast('内容支柱已新增', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '新增失败', 'bad') }
}

async function removePillar(pillar: Pillar) {
  if (!profile.value) return
  try {
    await archivePillar(app.currentWorkspaceId, profile.value.id, pillar.id)
    pillar.status = 'ARCHIVED'
    app.toast('支柱已归档', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '归档失败', 'bad') }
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
      <PageHead title="洞察">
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

      <div class="row gap-3" style="margin-bottom: var(--s5)">
        <div class="segmented">
          <button class="segmented__item" :class="{ 'is-active': tab === 'hot' }" @click="tab = 'hot'">
            <Flame :size="12" />热点候选
          </button>
          <button class="segmented__item" :class="{ 'is-active': tab === 'profile' }" @click="tab = 'profile'">
            <UserRound :size="12" />IP 画像
          </button>
          <button class="segmented__item" :class="{ 'is-active': tab === 'opinion' }" @click="tab = 'opinion'">
            <GitBranch :size="12" />观点地图
          </button>
        </div>
        <span class="spacer" />
        <template v-if="tab === 'hot'">
          <label class="row gap-2" style="font-size: var(--text-xs); color: var(--ink-3); cursor: pointer">
            <input v-model="onlySuitable" type="checkbox" style="accent-color: var(--accent)" />
            只看「我能写」
          </label>
        </template>
      </div>

      <!-- 热点 -->
      <div v-if="tab === 'hot'" class="col gap-3">
        <div v-if="loading" class="col gap-3">
          <div v-for="i in 4" :key="i" class="skeleton" style="height: 108px" />
        </div>

        <template v-else>
          <article
            v-for="(h, i) in visibleHot"
            :key="h.event_id"
            class="hot rise"
            :class="{ 'is-unsuitable': !h.suitable }"
            :style="{ animationDelay: `${i * 30}ms` }"
          >
            <div class="hot__score">
              <span class="hot__score-num display">{{ Math.round(h.final_score * 100) }}</span>
              <span class="hot__score-label">综合</span>
            </div>

            <div class="hot__main">
              <div class="row gap-2" style="margin-bottom: 5px">
                <span v-if="h.suitable" class="chip chip--accent"><i class="dot" />我能写</span>
                <span v-else class="chip"><CircleSlash :size="10" />不适合</span>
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

              <div class="row gap-2" style="flex-wrap: wrap; margin-top: 9px">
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

      <!-- 画像 -->
      <div v-else-if="tab === 'profile'" class="profile-grid">
        <div class="col gap-4">
          <div class="profile-card card">
            <div class="profile-card__head">
              <div class="avatar" style="width: 40px; height: 40px; font-size: var(--text-md)">
                {{ (profile?.display_name ?? '未').slice(0, 1) }}
              </div>
              <div class="grow">
                <h2 class="display" style="font-size: var(--text-lg)">{{ profile?.display_name ?? '未命名' }}</h2>
                <span class="muted" style="font-size: var(--text-xs)">{{ profile?.headline }}</span>
              </div>
              <span class="chip chip--warn"><i class="dot" />v{{ profile?.current_version_number }} · 证据 {{ profileEvidenceCount }}</span>
            </div>

            <div class="col gap-4" style="margin-top: var(--s5)">
              <div v-for="f in profileFields" :key="f.key" class="field-block">
                <div class="field-block__label">
                  {{ f.label }}
                  <span class="chip chip--plain" style="height: 17px; font-size: 9.5px">
                    证据 {{ evidenceFor(f.key).length }}
                  </span>
                  <span
                    v-if="evidenceGapFields.includes(f.key)"
                    class="chip chip--warn"
                    style="height: 17px; font-size: 9.5px"
                  >
                    证据不足
                  </span>
                </div>
                <p class="field-block__value">{{ f.value || '尚未生成' }}</p>
                <div v-for="e in evidenceFor(f.key)" :key="`${e.asset_id}-${e.quote}`" class="evi-inline">
                  <span class="evi-inline__asset">{{ e.asset_title }}</span>
                  <span class="evi-inline__quote">「{{ e.quote }}」</span>
                </div>
              </div>

              <div class="field-block">
                <div class="field-block__label">
                  语气与禁忌
                  <span
                    v-if="evidenceGapFields.includes('voice')"
                    class="chip chip--warn"
                    style="height: 17px; font-size: 9.5px"
                  >
                    证据不足
                  </span>
                </div>
                <div class="row gap-2" style="flex-wrap: wrap; margin-top: 6px">
                  <span v-for="(v, k) in profile?.voice" :key="k" class="tag">{{ k }}：{{ formatVoice(v) }}</span>
                </div>
              </div>
            </div>

            <div class="row gap-2" style="margin-top: var(--s5); padding-top: var(--s4); border-top: 1px solid var(--line)">
              <button class="btn btn--primary btn--sm" @click="openProfileEdit"><BadgeCheck :size="13" />{{ profile ? '编辑画像' : '新建画像' }}</button>
              <button class="btn btn--sm" :disabled="!profile" @click="openVersions"><History :size="13" />版本历史</button>
              <button class="btn btn--sm" :disabled="!profile" @click="openPillars"><Layers :size="13" />内容支柱 {{ pillars.filter((p) => p.status === 'ACTIVE').length }}</button>
              <button class="btn btn--sm" @click="voiceOpen = true">作者声音</button>
              <span class="spacer" />
              <span class="mono muted">更新于 {{ relativeTime(profile?.updated_at) }}</span>
            </div>
          </div>
        </div>

        <aside class="col gap-4">
          <div class="card card--pad">
            <div class="section__head" style="margin-bottom: 10px">
              <span class="section__title">可信度</span>
            </div>
            <div class="row" style="justify-content: space-between; align-items: baseline">
              <span class="display" style="font-size: var(--text-2xl)">{{ profileSampleCount }}</span>
              <span class="muted" style="font-size: var(--text-xs)">篇资产参与</span>
            </div>
            <div style="margin: 10px 0 8px"><MeterBar :value="profileConfidence * 100" tone="warn" /></div>
            <p class="muted" style="font-size: var(--text-xs); line-height: 1.6">
              画像来自你的内容资产。
              低于 10 篇时画像仅供参考。
            </p>
            <div class="row gap-2" style="margin-top: 10px; flex-wrap: wrap">
              <span class="chip chip--plain">证据 {{ profileEvidenceCount }} 条</span>
              <span v-if="evidenceGapFields.length" class="chip chip--warn">
                {{ evidenceGapFields.length }} 个字段待补证
              </span>
              <span v-else-if="profile" class="chip chip--ok">证据完整</span>
            </div>
          </div>

          <div class="card card--pad">
            <div class="section__head" style="margin-bottom: 10px">
              <span class="section__title">风格指标</span>
            </div>
            <dl class="metrics">
              <div><dt>样本</dt><dd class="mono">{{ styleProfile?.sample_count ?? '—' }} 篇</dd></div>
              <div><dt>平均句长</dt><dd class="mono">{{ styleMetric('avg_sentence_chars') ?? '—' }} 字</dd></div>
              <div><dt>段落平均</dt><dd class="mono">{{ styleMetric('avg_paragraph_chars') ?? '—' }} 字</dd></div>
              <div><dt>第一人称</dt><dd class="mono">{{ percent(styleProfile?.metrics.first_person_rate) }}</dd></div>
              <div><dt>常用词</dt><dd>{{ (styleProfile?.top_terms ?? []).slice(0, 5).map((t) => t.term).join(' / ') || '—' }}</dd></div>
              <div><dt>风格特征</dt><dd>{{ (styleProfile?.traits ?? []).join(' · ') || '—' }}</dd></div>
            </dl>
          </div>

          <div class="card card--pad">
            <div class="section__head" style="margin-bottom: 8px">
              <span class="section__title">下一步</span>
            </div>
            <ul class="todo">
              <li v-for="(step, i) in profileNextSteps" :key="step">
                <span class="mono">{{ i + 1 }}</span>{{ step }}
              </li>
            </ul>
          </div>
        </aside>
      </div>

      <!-- 观点地图 -->
      <div v-else class="opinion-grid">
        <div class="col gap-4">
          <div class="opinion-head">
            <span class="eyebrow">时间线 · 由早到晚</span>
            <div class="row gap-2">
              <span class="mono muted">
                {{ points.length }} 条立场 · {{ opinionClusters.length }} 个主题 · {{ opinionChanges.length }} 处变化
              </span>
              <button class="btn btn--sm" :disabled="opinionBusy" @click="rerunOpinion">
                <RefreshCw :size="12" :class="{ spin: opinionBusy }" />
                {{ opinionBusy ? opinionProgress || '分析中…' : '分析观点' }}
              </button>
            </div>
          </div>

          <div v-for="[year, list] in groupedPoints" :key="year" class="year-block">
            <div class="year">{{ year }}</div>
            <div class="timeline">
              <div v-for="(p, i) in list" :key="p.content_id + i" class="point">
                <span class="point__dot" :class="{ 'is-last': i === list.length - 1 }" />
                <div class="point__body">
                  <div class="row gap-2">
                    <span class="mono muted">{{ fullDate(p.observed_at) }}</span>
                    <span class="spacer" />
                    <button class="link" @click="router.push(`/library/${p.content_id}`)">原文</button>
                  </div>
                  <h3 class="point__statement">{{ p.statement }}</h3>
                  <p class="point__quote selectable">「{{ p.quote }}」</p>
                  <span class="point__src">{{ p.title }}</span>
                </div>
              </div>
            </div>
          </div>

          <div v-if="!points.length && !loading" class="empty">
            <GitBranch :size="18" />
            <span>还没有可用的观点</span>
            <span class="empty__body">导入资产后，点「分析观点」生成观点。</span>
          </div>
        </div>

        <aside class="col gap-4">
          <div class="card card--pad">
            <div class="section__head" style="margin-bottom: 10px">
              <span class="section__title">观点主题</span>
              <span class="chip chip--plain">{{ opinionClusters.length }}</span>
            </div>
            <div v-if="opinionClusters.length" class="col gap-3">
              <div v-for="c in opinionClusters" :key="c.cluster_key" class="recur">
                <div class="row gap-2">
                  <span class="recur__count mono">{{ c.point_count }} 条</span>
                  <span class="chip chip--plain">{{ trendLabel[c.trend] }}</span>
                </div>
                <p class="recur__text"><strong>{{ c.label }}</strong> · {{ c.summary }}</p>
                <p class="recur__text" style="color: var(--ink-3)">当前：{{ c.current_statement }}</p>
                <span class="recur__span mono">{{ shortDate(c.first_seen_at) }} → {{ shortDate(c.last_seen_at) }}</span>
              </div>
            </div>
            <div v-else class="empty" style="padding: var(--s6) var(--s3)">
              <GitBranch :size="18" />
              <span style="font-size: var(--text-sm)">还没有观点聚类</span>
              <span class="empty__body">点时间线上方的「分析观点」，从已有资产里聚类反复出现的判断。</span>
            </div>
          </div>

          <div class="card card--pad">
            <div class="section__head" style="margin-bottom: 10px">
              <span class="section__title">检测到的变化</span>
              <span class="chip chip--warn">{{ opinionChanges.length }} 处</span>
            </div>
            <div v-if="opinionChanges.length" class="col gap-4">
              <div v-for="c in opinionChanges" :key="c.cluster_key + c.change_type" class="change">
                <div class="row gap-2" style="margin-bottom: 6px">
                  <span class="chip chip--accent">{{ changeLabel[c.change_type] }}</span>
                  <span class="mono muted">{{ c.cluster_key }}</span>
                </div>
                <div class="change__row">
                  <span class="change__tag">过去</span>
                  <p>{{ c.before.statement }}</p>
                </div>
                <div class="change__arrow"><ArrowDown :size="12" :stroke-width="1.6" /></div>
                <div class="change__row change__row--now">
                  <span class="change__tag">现在</span>
                  <p>{{ c.after.statement }}</p>
                </div>
                <p class="change__note">{{ c.reason }}</p>
                <div class="row gap-2">
                  <button class="link" @click="router.push(`/library/${c.before.content_id}`)">过去原文</button>
                  <button class="link" @click="router.push(`/library/${c.after.content_id}`)">现在原文</button>
                </div>
              </div>
            </div>
            <p v-else class="muted" style="font-size: var(--text-xs); line-height: 1.6">
              还没有可对照的观点变化。
            </p>
          </div>

          <div
            v-if="opinionAnalysis?.warnings?.length"
            class="card card--pad"
            style="background: var(--surface-2)"
          >
            <div class="row gap-2" style="align-items: flex-start">
              <Layers :size="13" style="color: var(--muted); margin-top: 2px" />
              <p class="muted" style="font-size: var(--text-2xs); line-height: 1.6">
                已丢弃 {{ opinionAnalysis.warnings.length }} 条无法回指原文的引文：
                {{ opinionAnalysis.warnings.slice(0, 3).join('；') }}
              </p>
            </div>
          </div>
        </aside>
      </div>
    </div>
  </div>
  <VoiceGovernanceModal :open="voiceOpen" :workspace-id="app.currentWorkspaceId ?? ''" @close="voiceOpen = false" @updated="load" />

  <BaseModal :open="profileEditOpen" :title="profile ? '编辑画像' : '新建画像'" subtitle="保存会生成一个新版本，旧版保留。" :width="680" @close="profileEditOpen = false">
    <div class="col gap-4">
      <p class="muted" style="font-size: var(--text-xs); line-height: 1.6">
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
      <div v-if="!profileVersions.length" class="muted" style="font-size: var(--text-xs)">还没有版本记录</div>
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
.spin {
  animation: spin 900ms linear infinite;
}
@keyframes spin {
  to { transform: rotate(360deg); }
}

/* 热点 */
.hot {
  display: flex;
  gap: var(--s5);
  padding: var(--s5);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  transition: border-color var(--t-fast);
}

.hot:hover {
  border-color: var(--line-strong);
}

.hot.is-unsuitable {
  opacity: 0.62;
  background: var(--surface-2);
}

.hot__score {
  width: 62px;
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-start;
  padding-top: 2px;
  border-right: 1px solid var(--line);
  padding-right: var(--s4);
}

.hot__score-num {
  font-size: 30px;
  line-height: 1;
  color: var(--accent);
}

.hot.is-unsuitable .hot__score-num {
  color: var(--muted);
}

.hot__score-label {
  font-size: var(--text-2xs);
  color: var(--muted);
  margin-top: 4px;
  letter-spacing: 0.1em;
}

.hot__main {
  flex: 1;
  min-width: 0;
}

.hot__title {
  font-family: var(--font-display);
  font-size: var(--text-md);
  line-height: 1.45;
}

.hot__summary {
  font-size: var(--text-sm);
  color: var(--ink-3);
  line-height: 1.65;
  margin-top: 4px;
}

.hot__fit {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  margin-top: 9px;
  padding: 8px 10px;
  border-radius: var(--r-sm);
  background: var(--accent-soft);
  color: var(--ink-2);
  font-size: var(--text-xs);
  line-height: 1.6;
}

.hot.is-unsuitable .hot__fit {
  background: var(--surface-3);
  color: var(--muted);
}

.hot__bars {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s4);
  margin-top: 11px;
  max-width: 460px;
}

.bar-item {
  display: grid;
  grid-template-columns: 54px 1fr 24px;
  align-items: center;
  gap: 8px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.bar-item em {
  font-style: normal;
  text-align: right;
  color: var(--ink-3);
}

/* 画像 */
.profile-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(260px, 1fr);
  gap: var(--s5);
  align-items: start;
}

.profile-card {
  padding: var(--s6);
}

.profile-card__head {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding-bottom: var(--s4);
  border-bottom: 1px solid var(--line);
}

.field-block__label {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: var(--text-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
  margin-bottom: 5px;
}

.field-block__value {
  font-size: var(--text-sm);
  line-height: 1.75;
  color: var(--ink);
}

.evi-inline {
  margin-top: 7px;
  padding: 7px 9px;
  border-left: 2px solid var(--line-strong);
  background: var(--surface-2);
  border-radius: 0 var(--r-xs) var(--r-xs) 0;
}

.evi-inline__asset {
  display: block;
  font-size: var(--text-2xs);
  color: var(--muted);
  margin-bottom: 2px;
}

.evi-inline__quote {
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--ink-2);
}

.metrics {
  margin: 0;
  display: flex;
  flex-direction: column;
}

.metrics > div {
  display: flex;
  justify-content: space-between;
  gap: var(--s3);
  padding: 6px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-xs);
}

.metrics dt {
  color: var(--muted);
}

.metrics dd {
  margin: 0;
  color: var(--ink-2);
}

.todo {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.todo li {
  display: flex;
  gap: 8px;
  font-size: var(--text-xs);
  line-height: 1.55;
  color: var(--ink-2);
}

.todo .mono {
  color: var(--accent);
  font-size: var(--text-2xs);
  padding-top: 2px;
}

/* 观点地图 */
.opinion-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.7fr) minmax(260px, 1fr);
  gap: var(--s6);
  align-items: start;
}

.opinion-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  padding-bottom: var(--s2);
  border-bottom: 1px solid var(--line);
}

.year-block {
  display: grid;
  grid-template-columns: 52px 1fr;
  gap: var(--s4);
}

.year {
  font-family: var(--font-display);
  font-size: var(--text-md);
  color: var(--muted);
  padding-top: 2px;
}

.timeline {
  border-left: 1px solid var(--line);
  padding-left: var(--s5);
  display: flex;
  flex-direction: column;
  gap: var(--s5);
  padding-bottom: var(--s5);
}

.point {
  position: relative;
}

.point__dot {
  position: absolute;
  left: calc(-1 * var(--s5) - 4px);
  top: 6px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--surface);
  border: 1.5px solid var(--line-strong);
}

.point__dot.is-last {
  border-color: var(--accent);
  background: var(--accent);
}

.point__statement {
  font-family: var(--font-display);
  font-size: var(--text-base);
  line-height: 1.5;
  margin-top: 4px;
}

.point__quote {
  margin-top: 5px;
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--ink-3);
  padding-left: 10px;
  border-left: 2px solid var(--line);
}

.point__src {
  display: inline-block;
  margin-top: 5px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.recur {
  padding-bottom: var(--s3);
  border-bottom: 1px solid var(--line);
}

.recur:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.recur__count {
  color: var(--accent);
  font-size: var(--text-2xs);
}

.recur__text {
  font-size: var(--text-xs);
  line-height: 1.6;
  margin-top: 3px;
}

.recur__span {
  color: var(--muted);
  font-size: 9.5px;
}

.change__row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--ink-3);
}

.change__tag {
  flex: none;
  font-size: var(--text-2xs);
  padding: 1px 6px;
  border-radius: var(--r-xs);
  background: var(--surface-2);
  color: var(--muted);
}

.change__row--now {
  color: var(--ink);
}

.change__row--now .change__tag {
  background: var(--accent-soft);
  color: var(--accent);
}

.change__arrow {
  padding: 1px 0 1px 15px;
  color: var(--line-strong);
  display: flex;
}

.change__tag {
  width: 34px;
  text-align: center;
  flex: none;
}

.change__note {
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px solid var(--line);
  font-size: var(--text-2xs);
  line-height: 1.65;
  color: var(--muted);
}

@media (max-width: 1180px) {
  .profile-grid,
  .opinion-grid {
    grid-template-columns: 1fr;
  }
}


.version-item {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
}

.pillar-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.pillar-row strong {
  display: block;
  font-size: var(--text-xs);
}

.pillar-row .mono {
  display: block;
  margin-top: 2px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.pillar-row.is-archived {
  opacity: 0.55;
}

.link--danger {
  color: var(--bad);
}

</style>
