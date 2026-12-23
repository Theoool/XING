<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { ArrowUpRight, ChevronDown, Search } from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { createAuthor, listAuthors } from '@/api/authors'
import { fetchHotlistItems, fetchHotlistPlatforms, researchHotlistItem } from '@/api/hotlist'
import { createViralReport, getViralReport, listViralReports } from '@/api/viral'
import type { ViralReport, ViralReportCreate } from '@/api/viral'
import BaseModal from '@/components/BaseModal.vue'
import CreativeBriefDrawer from '@/components/CreativeBriefDrawer.vue'
import CreativeSessionPanel from '@/components/CreativeSessionPanel.vue'
import MeterBar from '@/components/MeterBar.vue'
import PageHead from '@/components/PageHead.vue'
import { inspector, openInspector } from '@/composables/useInspector'
import type { InspectorSection } from '@/composables/useInspector'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
import { useAppStore } from '@/stores/app'
import { useDiscoverController } from './discover/useDiscoverController'

type OuterTab = 'rec' | 'rank' | 'viral' | 'authors'

const route = useRoute()
const app = useAppStore()

const {
  STATUS_CHIPS, angleLine, assetCandidates, assetQuery, briefIdea, briefOpen,
  currentLeads, emptyLeadDescription, hasRelevance, headline, highlightedIdeaId, highlightedLeadId,
  isLeadExpanded, judgeMutation, leadLoading, leadMetrics, leadPrimaryMeta, leadStateLabel, leadStateTone,
  matchError, onlyRelevant, onlyUnresearched, openBrief, openRecommendation, openResearched,
  pipeline, pipelineBusy, pipelineProgress, pipelineStep, promoteMutation,
  recReason, recSourceLabel, refresh: refreshLeads, relativeTime, research, researchError,
  researchStatus, researchingKey, router, runAssetPipeline, setStatusFilter, statusFilter, switchTab, tab,
  tabCount, toggleLeadRow, toggleRelevant, toggleUnresearched, topRecommendation, wsId,
} = useDiscoverController()

// 页面被缓存：再次进入「发现」时刷新当前视图的数据，筛选与选中状态保留。
useActivateRefresh(() => refreshAll())

/* ── 外层四个标签：推荐 / 热榜 / 追爆款 / 作者 ─────────────────── */
function readOuter(value: unknown): OuterTab {
  if (value === 'hot' || value === 'match' || value === 'asset') return 'rec'
  if (value === 'rank' || value === 'hotlist') return 'rank'
  if (value === 'viral') return 'viral'
  if (value === 'authors') return 'authors'
  return 'rec'
}
const outer = ref<OuterTab>(readOuter(route.query.tab))
watch(
  () => route.query.tab,
  (v) => {
    outer.value = readOuter(v)
  },
)
function setOuter(next: OuterTab) {
  outer.value = next
  const q = { ...route.query }
  if (next === 'rec') q.tab = tab.value
  else q.tab = next
  delete q.lead
  void router.replace({ path: '/discover', query: q })
}

const leadLoadingAny = computed(() => leadLoading.value)

/* ── 筛选浮纸：状态 + 是否与我有关 ────────────────────────────── */
const filterOpen = ref(false)
const appliedCount = computed(() => {
  let n = 0
  if (statusFilter.value !== 'ALL') n++
  if (tab.value === 'hot' && !onlyRelevant.value) n++
  if (tab.value === 'match' && !onlyUnresearched.value) n++
  return n
})
const appliedTags = computed(() => {
  const tags: Array<{ key: string; label: string; value: string; remove: () => void }> = []
  if (statusFilter.value !== 'ALL') {
    const label = STATUS_CHIPS.find((c: { value: string; label: string }) => c.value === statusFilter.value)?.label ?? ''
    tags.push({ key: 'status', label: '状态', value: label, remove: () => setStatusFilter('ALL') })
  }
  if (tab.value === 'hot' && !onlyRelevant.value) {
    tags.push({ key: 'rel', label: '范围', value: '全部线索', remove: () => toggleRelevant() })
  }
  if (tab.value === 'match' && !onlyUnresearched.value) {
    tags.push({ key: 'unres', label: '范围', value: '含已调研', remove: () => toggleUnresearched() })
  }
  return tags
})
function clearFilters() {
  if (statusFilter.value !== 'ALL') setStatusFilter('ALL')
  if (tab.value === 'hot' && !onlyRelevant.value) toggleRelevant()
  if (tab.value === 'match' && !onlyUnresearched.value) toggleUnresearched()
}
const deck = computed(() => {
  if (outer.value === 'rec') {
    const n = tab.value === 'asset' ? assetCandidates.value.length : currentLeads.value.length
    return tab.value === 'asset'
      ? `${n} 条由你的资产派生的候选；先挑值得写的，再提升为选题。`
      : `${n} 条线索在「${tab.value === 'match' ? '外部匹配' : '热点'}」里；只有能和你资产求交集的才值得写。`
  }
  if (outer.value === 'rank') return '各平台实时热榜：只保留能与你资产求交集的条目。'
  if (outer.value === 'viral') return '粘贴一篇爆款，拆成可复用的结构、角度与标题。'
  return '你追踪的作者与最近更新。'
})

/* ── 热榜 ─────────────────────────────────────────────────────── */
const platform = ref('')
const platformsQuery = useQuery({
  queryKey: ['hotlist-platforms'],
  queryFn: () => fetchHotlistPlatforms().catch(() => []),
})
const platforms = computed(() => platformsQuery.data.value ?? [])
const boardQuery = useQuery({
  queryKey: computed(() => ['hotlist-board', platform.value]),
  queryFn: () => fetchHotlistItems(platform.value, 30),
  enabled: computed(() => !!platform.value && outer.value === 'rank'),
})
watch(
  platforms,
  (list) => {
    if (!platform.value && list.length) platform.value = list[0].platform
  },
  { immediate: true },
)
const board = computed(() => boardQuery.data.value ?? null)
const rankingKey = ref('')
async function researchHot(itemId: string) {
  if (rankingKey.value) return
  rankingKey.value = itemId
  try {
    await researchHotlistItem(wsId.value, itemId)
    app.toast('已排入排字房：调研完成后会出现在选题池', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '调研失败', 'bad')
  } finally {
    rankingKey.value = ''
  }
}

/* ── 追爆款 ───────────────────────────────────────────────────── */
const VIRAL_PENDING = new Set([
  'QUEUED',
  'TRANSCRIBING',
  'STRUCTURING',
  'ANALYZING',
  'ANGLING',
  'ANGLES_READY',
  'GENERATING',
])
const viralUrl = ref('')
const viralBusy = ref(false)
const viralPasteOpen = ref(false)
const viralTitle = ref('')
const viralBody = ref('')
const viralQuery = useQuery({
  queryKey: computed(() => ['viral-reports', wsId.value]),
  queryFn: () => listViralReports(wsId.value, 30).catch(() => []),
  enabled: computed(() => !!wsId.value),
  // 有报告在转写 / 拆解 / 出稿时轮询，全部跑完自动停
  refetchInterval: (query) =>
    query.state.data?.some((r) => VIRAL_PENDING.has(r.status)) ? 3000 : false,
})
const viralReports = computed(() => viralQuery.data.value ?? [])

async function submitViral(payload: ViralReportCreate, onCreated?: () => void) {
  if (viralBusy.value) return
  viralBusy.value = true
  try {
    const report = await createViralReport(wsId.value, payload)
    onCreated?.()
    app.toast('已创建拆解报告，任务在排字房运行', 'ok')
    await viralQuery.refetch()
    void openViral(report.id)
  } catch (e) {
    // 抖音 / 小红书这类站点抓不到正文，后端会提示「请手动粘贴正文」：
    // 把正文粘贴表单直接展开，否则用户没有下一步可走。
    viralPasteOpen.value = true
    app.toast(e instanceof Error ? e.message : '拆解失败', 'bad')
  } finally {
    viralBusy.value = false
  }
}

async function createViral() {
  const url = viralUrl.value.trim()
  if (!url) return
  await submitViral({ source_url: url }, () => {
    viralUrl.value = ''
  })
}

async function createViralFromText() {
  const title = viralTitle.value.trim()
  const body = viralBody.value.trim()
  if (!title || !body) return
  const url = viralUrl.value.trim()
  await submitViral({ title, body, ...(url ? { source_url: url } : {}) }, () => {
    viralTitle.value = ''
    viralBody.value = ''
    viralPasteOpen.value = false
  })
}

function clock(totalSeconds: number): string {
  const total = Math.max(0, Math.round(totalSeconds))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

const VIRAL_METRIC_LABELS: [string, string][] = [
  ['likes', '点赞'],
  ['comments', '评论'],
  ['shares', '转发'],
  ['saves', '收藏'],
  ['views', '播放'],
  ['followers', '粉丝'],
  ['age_hours', '发布小时'],
]

function viralSections(report: ViralReport): InspectorSection[] {
  const sections: InspectorSection[] = []

  /* 爆款原文 / 视频逐字稿 —— 拆解之前先把「拆的是什么」摆出来 */
  if (report.media_kind === 'VIDEO') {
    const transcript = report.transcript
    if (transcript && transcript.segments.length) {
      const meta = [
        `时长 ${clock(transcript.duration_ms / 1000)}`,
        `${transcript.segments.length} 段`,
        transcript.language ?? '',
      ].filter(Boolean).join(' · ')
      sections.push({
        label: '视频逐字稿',
        text: meta,
        logs: transcript.segments.map((seg) => ({
          time: `${clock(seg.start_ms / 1000)}–${clock(seg.end_ms / 1000)}`,
          text: seg.text,
        })),
      })
    } else if (report.body && report.body !== '（视频待转写）') {
      sections.push({ label: '视频逐字稿', text: report.body })
    }
  } else if (report.body) {
    const paras = report.body.split(/\n+/).map((line) => line.trim()).filter(Boolean)
    const shown = paras.slice(0, 60)
    sections.push({
      label: '爆款原文',
      text: paras.length > shown.length ? `原文较长，只展示前 ${shown.length} 段（共 ${paras.length} 段）` : undefined,
      quotes: shown.map((para) => ({ quote: para })),
    })
  }

  /* 视频结构卡（只有视频报告有） */
  const vs = report.video_structure
  if (vs) {
    sections.push({ label: '视频结构 · 主旨', text: vs.thesis })
    sections.push({
      label: '前 3 秒钩子',
      text: `${vs.hook.type}｜“${vs.hook.first_sentence}” —— ${vs.hook.why_it_works}`,
    })
    if (vs.beats.length) {
      sections.push({
        label: '分段节拍',
        logs: vs.beats.map((beat) => ({
          time: `${clock(beat.start_s)}–${clock(beat.end_s)}`,
          text: `${beat.role}：${beat.summary}${beat.quote ? `｜“${beat.quote}”` : ''}`,
        })),
      })
    }
    const extra: string[] = []
    if (vs.pacing_note) extra.push(`节奏：${vs.pacing_note}`)
    if (vs.emotion_arc.length) extra.push(`情绪弧：${vs.emotion_arc.join(' → ')}`)
    if (vs.retention_devices.length) extra.push(`留人手法：${vs.retention_devices.join('；')}`)
    if (vs.transferable_templates.length) extra.push(`可迁移模板：${vs.transferable_templates.join('；')}`)
    if (vs.cta) extra.push(`结尾引导：${vs.cta}`)
    if (vs.risks.length) extra.push(`风险：${vs.risks.join('；')}`)
    if (extra.length) sections.push({ label: '视频结构 · 节奏与模板', text: extra.join('\n') })
  }

  /* 互动数据（有才算） */
  const metricText = VIRAL_METRIC_LABELS
    .filter(([key]) => typeof report.metrics[key] === 'number' && report.metrics[key] > 0)
    .map(([key, label]) => `${label} ${report.metrics[key]}`)
  if (metricText.length) sections.push({ label: '互动数据', text: metricText.join(' · ') })

  /* 爆款基因卡 */
  if (report.gene_card) {
    const g = report.gene_card
    sections.push({ label: '基因 · 主旨', text: g.thesis })
    sections.push({ label: '开场钩子', text: `${g.hook.pattern} —— ${g.hook.why_it_works}` })
    sections.push({ label: '结构', text: g.structure.map((s) => `${s.part}（${s.role}）：${s.summary}`).join('\n') })
    if (g.emotion_triggers.length) sections.push({ label: '情绪触发', text: g.emotion_triggers.join('；') })
    if (g.stance) sections.push({ label: '立场', text: g.stance })
    if (g.audience_tension) sections.push({ label: '受众张力', text: g.audience_tension })
    if (g.transferable_patterns.length) sections.push({ label: '可迁移的模式', text: g.transferable_patterns.join('；') })
    if (g.risks.length) sections.push({ label: '风险', text: g.risks.join('；') })
  } else if (report.status === 'FAILED') {
    const err = report.error ?? {}
    const message = typeof err.message === 'string' ? err.message : ''
    sections.push({ label: '失败原因', text: message || '拆解失败，可以重新提交一次' })
  } else if (!['ANGLES_READY', 'GENERATING', 'DRAFT_READY'].includes(report.status)) {
    sections.push({ label: '状态', text: '拆解任务仍在排字房运行，完成后可在这里查看基因卡与角度。' })
  }

  /* 可写角度 */
  if (report.angles.length) {
    sections.push({
      label: `可写角度 · ${report.angles.length} 个`,
      text: report.angles
        .map((a) => `· ${a.recommended ? '【推荐】' : ''}${a.title}：${a.hook}`)
        .join('\n'),
    })
  }

  return sections
}

function showViralInspector(report: ViralReport) {
  const done = ['ANGLES_READY', 'GENERATING', 'DRAFT_READY'].includes(report.status)
  const contentId = report.content_id
  openInspector({
    id: report.id,
    kicker: '爆款拆解 · 检查器',
    title: report.title,
    statusWord: done ? '已拆解' : report.status === 'FAILED' ? '失败' : '拆解中',
    statusCls: done ? 'ok' : report.status === 'FAILED' ? 'bad' : 'neutral',
    meta: `${report.platform}${report.tier ? ` · ${report.tier}` : ''} · ${relativeTime(report.created_at)}`,
    sections: viralSections(report),
    actions: contentId
      ? [{ label: '打开成稿', kind: 'inline', run: () => void router.push(`/library/${contentId}`) }]
      : [],
  })
}

let viralPollTimer: ReturnType<typeof setTimeout> | null = null
function stopViralPoll() {
  if (viralPollTimer) {
    clearTimeout(viralPollTimer)
    viralPollTimer = null
  }
}
function scheduleViralPoll(id: string) {
  stopViralPoll()
  viralPollTimer = setTimeout(() => {
    viralPollTimer = null
    void refreshViralInspector(id)
  }, 3000)
}
async function refreshViralInspector(id: string) {
  if (inspector.value?.id !== id) return
  const report = await getViralReport(wsId.value, id).catch(() => null)
  if (!report || inspector.value?.id !== id) return
  showViralInspector(report)
  if (VIRAL_PENDING.has(report.status)) scheduleViralPoll(id)
  else void viralQuery.refetch()
}
async function openViral(id: string) {
  const report = await getViralReport(wsId.value, id).catch(() => null)
  if (!report) return
  showViralInspector(report)
  if (VIRAL_PENDING.has(report.status)) scheduleViralPoll(id)
  else stopViralPoll()
}

/* ── 作者 ─────────────────────────────────────────────────────── */
const authorsQuery = useQuery({
  queryKey: computed(() => ['authors', wsId.value]),
  queryFn: () => listAuthors(wsId.value).catch(() => []),
  enabled: computed(() => !!wsId.value),
})
const authors = computed(() => authorsQuery.data.value ?? [])

async function refreshAll() {
  await Promise.all([refreshLeads(), viralQuery.refetch(), authorsQuery.refetch()])
}

const authorOpen = ref(false)
const authorUrl = ref('')
const authorBusy = ref(false)
async function addAuthor() {
  const raw = authorUrl.value.trim()
  if (!raw || authorBusy.value) return
  authorBusy.value = true
  try {
    // 链接 → 按 url（抖音主页 / 公众号文章，含无 __biz 的短链）；否则按公众号名称搜索。
    await createAuthor(
      wsId.value,
      /^https?:\/\//i.test(raw)
        ? { url: raw, auto_chase: true }
        : { platform: 'wechat_mp', nickname: raw, auto_chase: true },
    )
    authorUrl.value = ''
    authorOpen.value = false
    app.toast('已加入作者追踪，首次同步在排字房运行', 'ok')
    await authorsQuery.refetch()
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '添加失败', 'bad')
  } finally {
    authorBusy.value = false
  }
}

function openAuthor(id: string) {
  void router.push(`/authors/${id}`)
}

</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead eyebrow="栏目 / 信号" title="发现" :sub="deck">
          <template #actions>
            <button class="btn btn--text btn--sm" @click="router.push('/discover/all')">阅览全部</button>
            <button class="btn btn--primary" @click="refreshAll">刷新线索</button>
          </template>
        </PageHead>

        <div class="tabs" role="tablist">
          <button class="tab" :class="{ active: outer === 'rec' }" role="tab" @click="setOuter('rec')">推荐</button>
          <button class="tab" :class="{ active: outer === 'rank' }" role="tab" @click="setOuter('rank')">热榜</button>
          <button class="tab" :class="{ active: outer === 'viral' }" role="tab" @click="setOuter('viral')">追爆款</button>
          <button class="tab" :class="{ active: outer === 'authors' }" role="tab" @click="setOuter('authors')">作者</button>
          <div class="tabs-right"><span class="keys-hint">J/K 选择 · Enter 打开 · 1 推进</span></div>
        </div>

        <!-- 推荐 -->
        <div v-if="outer === 'rec'">
          <div class="query">
            <div class="seg" role="tablist" aria-label="线索类型">
              <button class="seg-item" :class="{ active: tab === 'hot' }" @click="switchTab('hot')">热点 {{ tabCount('hot') }}</button>
              <button class="seg-item" :class="{ active: tab === 'match' }" @click="switchTab('match')">匹配 {{ tabCount('match') }}</button>
              <button class="seg-item" :class="{ active: tab === 'asset' }" @click="switchTab('asset')">资产派生 {{ tabCount('asset') }}</button>
            </div>
            <div v-if="tab !== 'asset'" class="query-right">
              <button class="btn btn--text btn--sm" :aria-expanded="filterOpen" @click="filterOpen = !filterOpen">
                筛选{{ appliedCount ? ` (${appliedCount})` : '' }}
              </button>
              <button v-if="appliedCount" class="btn btn--text btn--sm" @click="clearFilters">清除</button>
              <button
                class="btn btn--text btn--sm"
                :disabled="judgeMutation.isPending.value"
                @click="judgeMutation.mutate(tab === 'match' ? 'match' : 'hot')"
              >
                {{ tab === 'hot' ? '判定前 30 条' : '再判一批' }}
              </button>
            </div>
            <div v-else class="query-right">
              <span class="keys-hint">{{ pipeline?.assets_total ?? '—' }} 篇资产 · {{ pipeline?.asset_ideas ?? '—' }} 条候选</span>
              <button class="btn btn--text btn--sm" @click="router.push('/library')">补资产</button>
            </div>
          </div>

          <!-- 筛选浮纸：分组复选，应用后条件以 13px 文本显示 -->
          <div v-if="tab !== 'asset' && filterOpen" class="filter-pop" role="dialog" aria-label="筛选线索">
            <div class="fp-group">
              <div class="fp-label">状态</div>
              <button
                v-for="chip in STATUS_CHIPS"
                :key="chip.value"
                class="fp-row"
                role="checkbox"
                :aria-checked="statusFilter === chip.value"
                @click="setStatusFilter(chip.value)"
              >
                <span class="chk" :class="{ on: statusFilter === chip.value }" />
                <span>{{ chip.label }}</span>
              </button>
            </div>
            <div class="fp-group">
              <div class="fp-label">{{ tab === 'hot' ? '与我有关' : '调研状态' }}</div>
              <button
                v-if="tab === 'hot'"
                class="fp-row"
                role="checkbox"
                :aria-checked="onlyRelevant"
                @click="toggleRelevant"
              >
                <span class="chk" :class="{ on: onlyRelevant }" />
                <span>只看和我资产 / 画像有关的线索</span>
              </button>
              <button
                v-else
                class="fp-row"
                role="checkbox"
                :aria-checked="onlyUnresearched"
                @click="toggleUnresearched"
              >
                <span class="chk" :class="{ on: onlyUnresearched }" />
                <span>只看还没调研过的</span>
              </button>
            </div>
            <div class="fp-foot">
              <button class="btn btn--text btn--sm" @click="clearFilters">重置</button>
              <button class="btn btn--primary btn--sm" @click="filterOpen = false">应用</button>
            </div>
          </div>

          <div v-if="tab !== 'asset' && appliedTags.length" class="filter-line">
            <span>已应用</span>
            <span v-for="tag in appliedTags" :key="tag.key" class="filter-tag">
              <b>{{ tag.label }}：</b>{{ tag.value }}
              <button :aria-label="`移除${tag.label}筛选`" @click="tag.remove()">×</button>
            </span>
          </div>

          <!-- 今日优先 -->
          <div v-if="tab === 'hot' && topRecommendation" class="focus-wrap" style="margin-bottom: 20px">
            <article class="focus-paper" style="padding: 20px 26px" @click="openRecommendation(topRecommendation)">
              <div class="focus-top" style="margin-bottom: 10px">
                <span class="sm sm--todo"><i />今日优先</span>
                <span class="mono">{{ recSourceLabel(topRecommendation) }}</span>
              </div>
              <h2 class="focus-title" style="font-size: 22px">{{ topRecommendation.title }}</h2>
              <p class="focus-reason" style="margin-top: 8px">{{ recReason(topRecommendation) }}</p>
            </article>
          </div>

          <div v-if="researchingKey" class="sheet-block" style="margin-bottom: 14px; padding: 12px 20px">
            <div class="row gap-2">
              <span class="sm sm--todo"><i />{{ researchStatus || '正在调研…' }}</span>
              <span class="mono">{{ researchingKey.startsWith('hot:') ? '热点线索' : '匹配线索' }} · 完成后自动进入选题池</span>
            </div>
            <div style="margin-top: 8px"><MeterBar :value="60" tone="accent" :height="2" /></div>
          </div>
          <div v-if="researchError" class="state-fail" role="alert" style="margin-bottom: 14px">
            <p>{{ researchError }}</p>
          </div>

          <!-- 线索 -->
          <template v-if="tab !== 'asset'">
            <div v-if="tab === 'match' && matchError" class="empty-manuscript">
              <h3>还没有外部匹配</h3>
              <p>{{ matchError }}</p>
              <div style="margin-top: 14px">
                <button class="btn btn--primary" @click="router.push('/operations?tab=strategy')">先建战略</button>
              </div>
            </div>
            <div v-else-if="leadLoadingAny" class="sheet-block">
              <div class="state-stack">
                <div v-for="i in 6" :key="i" class="state-row">
                  <span class="state-line" :style="{ width: `${72 - i * 4}%` }" />
                  <span class="state-line state-line--sub" :style="{ width: '32%' }" />
                </div>
              </div>
            </div>
            <div v-else-if="!currentLeads.length" class="empty-manuscript">
              <h3>还没有符合条件的线索</h3>
              <p>{{ emptyLeadDescription }} 添加订阅源后，相关报道会汇总到这里。</p>
              <div style="margin-top: 14px">
                <button class="btn btn--primary" @click="router.push('/operations?tab=rss')">添加来源</button>
              </div>
            </div>
            <div v-else class="sheet-block">
              <div class="ledger">
                <div
                  v-for="item in currentLeads"
                  :key="item.event_id"
                  class="ledger-row lg-discover"
                  :class="{ selected: highlightedLeadId === item.event_id }"
                  :data-row-id="item.event_id"
                  :style="item.verdict?.tier === 'none' ? 'opacity:.62' : ''"
                  @click="toggleLeadRow(item)"
                >
                  <div class="row-main">
                    <div class="entry-title clamp2">{{ headline(item) }}</div>
                    <div v-if="angleLine(item)" class="entry-sub clamp2">{{ angleLine(item) }}</div>
                    <div class="entry-meta">
                      <span>{{ leadPrimaryMeta(item) }}</span>
                      <span class="sep">·</span>
                      <span>{{ relativeTime(item.published_at) }}</span>
                      <span class="sep">·</span>
                      <span class="sm sm--sm" :class="`sm--${leadStateTone(item) === 'ok' ? 'ok' : leadStateTone(item) === 'warn' ? 'wait' : 'neutral'}`">
                        <i />{{ leadStateLabel(item) }}
                      </span>
                      <span v-if="item.verdict?.evidence" class="sep">·</span>
                      <span v-if="item.verdict?.evidence">「{{ item.verdict.evidence }}」</span>
                    </div>

                    <!-- 行内展开：依据与度量 -->
                    <div v-if="isLeadExpanded(item)" style="margin-top: 14px; border-top: 1px solid var(--rule); padding-top: 12px" @click.stop>
                      <p v-if="headline(item) !== item.title" class="mono" style="margin-bottom: 8px">原文：{{ item.title }}</p>
                      <div v-if="hasRelevance(item)" class="entry-meta" style="margin-bottom: 10px">
                        <span v-if="item.profile_match_score !== undefined">IP {{ Math.round(item.profile_match_score * 100) }}</span>
                        <span v-if="item.strategy_match_score !== undefined">战略 {{ Math.round(item.strategy_match_score * 100) }}</span>
                        <span v-if="item.asset_match_score !== undefined">资产 {{ Math.round(item.asset_match_score * 100) }}</span>
                        <span v-if="tab === 'match' && item.style_match_score !== undefined">风格 {{ Math.round(item.style_match_score * 100) }}</span>
                        <em v-if="item.match_reasons?.length">{{ item.match_reasons.join('；') }}</em>
                        <em v-else-if="item.context_missing">还没有画像/战略，当前只按热度排序</em>
                      </div>
                      <div style="display: grid; gap: 8px; max-width: 520px">
                        <div v-for="metric in leadMetrics(item)" :key="metric.label" class="row gap-3">
                          <span class="mono" style="width: 64px">{{ metric.label }}</span>
                          <MeterBar :value="metric.value" :tone="metric.tone" :height="2" />
                          <em class="mono" style="width: 40px; text-align: right">{{ metric.display }}</em>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div class="row-action">
                    <button v-if="item.researching_topic_id" class="btn btn--inline" @click.stop="openResearched(item.researching_topic_id)">查看选题</button>
                    <button v-else class="btn btn--inline" :disabled="!!researchingKey" @click.stop="research(item)">调研</button>
                    <button class="row-more" :aria-label="isLeadExpanded(item) ? '收起详情' : '展开详情'" @click.stop="toggleLeadRow(item)">
                      <ChevronDown :size="16" :stroke-width="1.5" :style="isLeadExpanded(item) ? 'transform: rotate(180deg)' : ''" />
                    </button>
                  </div>
                </div>
              </div>
              <div class="ledger-foot">
                <span class="mono">热点线看「现在发生了什么」，匹配线看「为什么与你有关」</span>
              </div>
            </div>
          </template>

          <!-- 资产派生 -->
          <template v-else>
            <div v-if="pipeline" class="sheet-block" style="margin-bottom: 14px">
              <div class="sec-head" style="padding-top: 10px">
                <h2 class="sec-title">从资产生成候选</h2>
                <span class="sec-meta">{{ pipeline.assets_total }} 篇资产 · {{ pipeline.assets_with_body }} 篇有正文</span>
              </div>
              <div class="entry-meta" style="gap: 14px; margin-bottom: 12px">
                <span>资产 {{ pipeline.assets_total }}</span>
                <span>已整理 {{ pipeline.assets_with_atoms }}</span>
                <span>要点 {{ pipeline.atoms_total }}</span>
                <span>资产信号 {{ pipeline.asset_signals }}</span>
                <span>创意 {{ pipeline.asset_ideas }}</span>
              </div>
              <div class="row gap-3" style="flex-wrap: wrap">
                <button class="btn btn--secondary btn--sm" :disabled="pipelineBusy || pipeline.assets_with_body === 0" @click="runAssetPipeline">
                  {{
                    pipelineBusy
                      ? '正在整理…'
                      : pipeline.missing_atom_count
                        ? `整理 ${pipeline.missing_atom_count} 篇资产并生成候选`
                        : pipeline.asset_ideas
                          ? '再生成一批候选'
                          : '生成资产派生候选'
                  }}
                </button>
                <span class="mono">{{ pipelineStep || `${pipeline.assets_total} 篇资产预计 3–6 分钟完成` }}</span>
                <span class="grow" />
                <CreativeSessionPanel :workspace-id="wsId" />
              </div>
              <div v-if="pipelineBusy" style="margin-top: 12px"><MeterBar :value="pipelineProgress" tone="accent" :height="2" /></div>
            </div>

            <div v-if="assetQuery.isLoading.value" class="sheet-block">
              <div class="state-stack">
                <div v-for="i in 3" :key="i" class="state-row"><span class="state-line" :style="{ width: `${70 - i * 8}%` }" /></div>
              </div>
            </div>
            <div v-else-if="!assetCandidates.length" class="empty-manuscript">
              <h3>还没有资产派生候选</h3>
              <p>先生成一批候选，再回来挑选要写的题。</p>
            </div>
            <div v-else class="sheet-block">
              <div class="ledger">
                <div v-for="item in assetCandidates" :key="item.id" class="ledger-row lg-discover" :class="{ selected: highlightedIdeaId === item.id }" :data-row-id="item.id">
                  <div class="row-main">
                    <div class="entry-title">{{ item.title }}</div>
                    <div class="entry-sub clamp2">{{ item.one_liner }}</div>
                    <div class="entry-meta">
                      <span>{{ item.signal_types.join(' / ') || '信号' }}</span>
                      <span class="sep">·</span>
                      <span>来源 {{ item.source_assets.length }} 篇</span>
                      <span class="sep">·</span>
                      <span>引文 {{ item.evidence_count }}</span>
                      <span class="sep">·</span>
                      <span>拟合 {{ item.fit_score }} · 新颖 {{ item.novelty_score }} · 风险 {{ item.risk_score }} · 成本 {{ item.effort_score }}</span>
                      <span v-if="item.promoted_topic_id" class="sep">·</span>
                      <span v-if="item.promoted_topic_id">已进入选题池</span>
                    </div>
                  </div>
                  <div class="row-action">
                    <button v-if="item.promoted_topic_id" class="btn btn--inline" @click="router.push(`/topics/${item.promoted_topic_id}`)">查看选题</button>
                    <template v-else>
                      <button class="btn btn--text btn--sm" @click="openBrief(item)">写简报</button>
                      <button class="btn btn--inline" :disabled="promoteMutation.isPending.value" @click="promoteMutation.mutate({ id: item.id })">
                        提升为选题 <ArrowUpRight :size="12" />
                      </button>
                    </template>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </div>

        <!-- 热榜 -->
        <div v-else-if="outer === 'rank'">
          <div class="query">
            <div class="seg" role="tablist" aria-label="平台">
              <button
                v-for="p in platforms"
                :key="p.platform"
                class="seg-item"
                :class="{ active: platform === p.platform }"
                @click="platform = p.platform"
              >
                {{ p.name }} {{ p.item_count }}
              </button>
            </div>
            <div class="query-right">
              <span class="keys-hint">{{ board?.updated_at ? `更新 · ${relativeTime(board.updated_at)}` : '每 10 分钟更新' }}</span>
            </div>
          </div>

          <div v-if="platformsQuery.isLoading.value || boardQuery.isLoading.value" class="sheet-block">
            <div class="state-stack">
              <div v-for="i in 6" :key="i" class="state-row"><span class="state-line" :style="{ width: `${70 - i * 5}%` }" /></div>
            </div>
          </div>
          <div v-else-if="!board?.items?.length" class="empty-manuscript">
            <h3>这个平台还没有热榜数据</h3>
            <p>热度采集有自己的节奏；可以换成其他平台，或稍后刷新。</p>
          </div>
          <div v-else class="sheet-block">
            <div class="ledger">
              <div class="ledger-head lg-hot"><span>排名</span><span>话题</span><span>平台</span><span>热度</span><span /></div>
              <div v-for="item in board.items" :key="item.id" class="ledger-row lg-hot" :data-row-id="item.id">
                <span class="rank">{{ String(item.rank).padStart(2, '0') }}</span>
                <div class="row-main">
                  <div class="entry-title">{{ item.title }}</div>
                  <div v-if="item.is_new" class="entry-meta"><span>新上榜</span></div>
                </div>
                <span class="cell-13">{{ board.name }}</span>
                <span class="cell-time">{{ item.heat_text ?? (item.heat != null ? Math.round(item.heat) : '—') }}</span>
                <div class="row-action">
                  <button class="btn btn--inline" :disabled="rankingKey === item.id" @click="researchHot(item.id)">
                    {{ rankingKey === item.id ? '排队中…' : '调研' }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 追爆款 -->
        <div v-else-if="outer === 'viral'">
          <div class="query">
            <label class="search" style="max-width: 560px">
              <Search :size="14" :stroke-width="1.5" style="color: var(--ink-3); flex: none" />
              <input v-model="viralUrl" placeholder="粘贴爆款文章链接…" @keydown.enter="createViral" />
            </label>
            <div class="query-right">
              <button class="btn btn--text btn--sm" :aria-expanded="viralPasteOpen" @click="viralPasteOpen = !viralPasteOpen">
                {{ viralPasteOpen ? '收起正文' : '手动粘贴正文' }}
              </button>
              <button class="btn btn--secondary btn--sm" :disabled="viralBusy || !viralUrl.trim()" @click="createViral">
                {{ viralBusy ? '正在拆解…' : '拆解' }}
              </button>
            </div>
          </div>
          <div v-if="viralPasteOpen" class="viral-paste sheet-block">
            <div class="field">
              <label class="field-label">标题</label>
              <input v-model="viralTitle" class="input-line" placeholder="爆款标题 / 第一句话" />
            </div>
            <div class="field">
              <label class="field-label">正文 <span>抖音 / 小红书抓不到正文时，把文案贴到这里</span></label>
              <textarea v-model="viralBody" class="textarea" rows="5" placeholder="把爆款的正文 / 口播稿贴到这里…" />
            </div>
            <div class="row gap-2" style="justify-content: flex-end">
              <button class="btn btn--text btn--sm" @click="viralPasteOpen = false">取消</button>
              <button class="btn btn--primary btn--sm" :disabled="viralBusy || !viralTitle.trim() || !viralBody.trim()" @click="createViralFromText">
                {{ viralBusy ? '正在拆解…' : '拆解正文' }}
              </button>
            </div>
          </div>
          <div class="sec-head"><span class="sec-kicker">最近拆解</span></div>
          <div v-if="viralQuery.isLoading.value" class="sheet-block">
            <div class="state-stack"><div v-for="i in 3" :key="i" class="state-row"><span class="state-line" :style="{ width: `${60 - i * 6}%` }" /></div></div>
          </div>
          <div v-else-if="!viralReports.length" class="empty-manuscript">
            <h3>还没有拆解报告</h3>
            <p>把一篇爆款的链接粘到上面，拆出它的结构、角度与可复用的写法。</p>
          </div>
          <div v-else class="sheet-block">
            <div class="ledger">
              <div v-for="r in viralReports" :key="r.id" class="ledger-row lg-discover" :data-row-id="r.id" @click="openViral(r.id)">
                <div class="row-main">
                  <div class="entry-title">{{ r.title || '未命名拆解' }}</div>
                  <div class="entry-meta">
                    <span>{{ r.platform }}</span><span class="sep">·</span>
                    <span>{{ relativeTime(r.created_at) }}</span><span class="sep">·</span>
                    <span>{{ r.angles_count }} 个角度</span>
                    <template v-if="r.tier"><span class="sep">·</span><span>{{ r.tier }}</span></template>
                    <template v-if="r.viral_score != null"><span class="sep">·</span><span>爆款分 {{ Math.round(r.viral_score) }}</span></template>
                  </div>
                </div>
                <div class="row-action"><button class="btn btn--inline" @click.stop="openViral(r.id)">查看</button></div>
              </div>
            </div>
          </div>
        </div>

        <!-- 作者 -->
        <div v-else>
          <div class="query">
            <span class="keys-hint">共 {{ authors.length }} 位作者 · 首次同步与每日更新都在排字房运行</span>
            <div class="query-right">
              <button class="btn btn--primary btn--sm" @click="authorOpen = true">添加作者</button>
            </div>
          </div>
          <div v-if="authorsQuery.isLoading.value" class="sheet-block">
            <div class="state-stack"><div v-for="i in 3" :key="i" class="state-row"><span class="state-line" :style="{ width: `${55 - i * 5}%` }" /></div></div>
          </div>
          <div v-else-if="!authors.length" class="empty-manuscript">
            <h3>还没有追踪的作者</h3>
            <p>追踪几位你真正会读的作者，他们的更新会出现在这里与发现推荐里。</p>
            <div style="margin-top: 14px"><button class="btn btn--primary" @click="authorOpen = true">添加作者</button></div>
          </div>
          <div v-else class="sheet-block">
            <div class="ledger">
              <div class="ledger-head lg-author"><span /><span>作者</span><span>平台</span><span>最近同步</span><span /></div>
              <div v-for="a in authors" :key="a.id" class="ledger-row lg-author" :data-row-id="a.id" @click="openAuthor(a.id)">
                <span class="avatar-letter">{{ (a.nickname || '作').slice(0, 1) }}</span>
                <div class="row-main">
                  <div class="entry-title">{{ a.nickname || a.platform_author_id }}</div>
                  <div class="entry-sub">{{ a.signature || '—' }}</div>
                </div>
                <span class="cell-13">{{ a.platform === 'douyin' ? '抖音' : '公众号' }}</span>
                <span class="cell-time">{{ a.last_sync_at ? relativeTime(a.last_sync_at) : '未同步' }}</span>
                <div class="row-action"><button class="btn btn--inline" @click.stop="openAuthor(a.id)">查看</button></div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <BaseModal :open="authorOpen" title="添加作者" subtitle="粘贴抖音主页 / 公众号文章链接，或直接输入公众号名称；首次同步会把最近的作品拉进来。" :width="480" @close="authorOpen = false">
      <div class="field">
        <label class="field__label">主页链接 / 公众号名称</label>
        <input v-model="authorUrl" class="input" placeholder="https://www.douyin.com/user/... 或 公众号名称" @keydown.enter="addAuthor" />
      </div>
      <template #footer>
        <button class="btn btn--text" @click="authorOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="authorBusy || !authorUrl.trim()" @click="addAuthor">{{ authorBusy ? '正在添加…' : '添加并同步' }}</button>
      </template>
    </BaseModal>

    <CreativeBriefDrawer
      :workspace-id="wsId"
      :idea-id="briefIdea?.id ?? ''"
      :idea-title="briefIdea?.title ?? ''"
      :open="briefOpen"
      @close="briefOpen = false"
    />
  </section>
</template>

<style scoped>
.filter-pop {
  width: 360px; max-width: 100%; margin: -4px 0 14px; padding: 12px 0 0;
  border: 1px solid var(--ink); background: var(--paper);
}
.fp-group { padding: 0 14px 10px; }
.fp-label { font-family: var(--font-mono); font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; color: var(--ink-3); padding: 4px 0 6px; }
.fp-row { display: flex; align-items: center; gap: 10px; width: 100%; height: 32px; font-size: 13.5px; color: var(--ink-2); text-align: left; }
.fp-row:hover { color: var(--ink); background: var(--sheet-2); }
.fp-foot { display: flex; justify-content: flex-end; gap: 4px; padding: 10px 12px; border-top: 1px solid var(--rule); }

.viral-paste { max-width: 720px; margin: 0 0 18px; padding-top: 14px; }
.viral-paste .field { margin-bottom: 14px; }

.avatar-letter {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  background: var(--sheet-2);
  border: 1px solid var(--rule);
  font-family: var(--font-serif);
  font-size: 12px;
  font-weight: 800;
  color: var(--ink);
}
</style>
