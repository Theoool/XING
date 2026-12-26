import { useQuery } from '@tanstack/vue-query'
import { computed, ref, type Ref } from 'vue'
import { useRouter } from 'vue-router'

import { createViralReport, getViralReport, listViralReports, type ViralReport, type ViralReportCreate } from '@/api/viral'
import { inspector, openInspector, type InspectorSection } from '@/composables/useInspector'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

/** 「追爆款」：提交拆解（链接 / 手动正文）、报告列表轮询、检查器里的逐字稿与基因卡。
 *  从 DiscoverView.vue 拆出（行为不变）：视图把 wsId 传进来，返回的状态与动作原样使用。 */
export function useDiscoverViral(wsId: Ref<string>) {
const app = useAppStore()
const router = useRouter()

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

return {
  VIRAL_PENDING, viralUrl, viralBusy, viralPasteOpen, viralTitle, viralBody, viralQuery, viralReports,
  submitViral, createViral, createViralFromText, openViral,
}
}
