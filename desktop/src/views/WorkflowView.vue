<script setup lang="ts">
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  Circle,
  Clock3,
  Coins,
  FileText,
  ImagePlus,
  Images,
  LayoutTemplate,
  Loader2,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Wifi,
  WifiOff,
  XCircle,
} from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { waitForTask } from '@/api'
import { errorMessage } from '@/api/client'
import { humanizeContent } from '@/api/operations'
import type {
  WorkflowCandidate,
  WorkflowStep,
  WorkflowStepDetail,
} from '@/api/workflows'
import ArticleVisualWorkspace from '@/components/ArticleVisualWorkspace.vue'
import AsyncStatePanel from '@/components/AsyncStatePanel.vue'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import IllustratedBody from '@/components/IllustratedBody.vue'
import NarrativePanel from '@/components/NarrativePanel.vue'
import PageHead from '@/components/PageHead.vue'
import SocialStudioModal from '@/components/SocialStudioModal.vue'
import WechatExportModal from '@/components/WechatExportModal.vue'
import { useWorkflowRun } from '@/composables/useWorkflowRun'
import type { SocialPlatform } from '@/lib/contentStudio'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

const wsId = computed(() => app.currentWorkspaceId)
const CONTENT_TYPE_LABELS: Record<string, string> = {
  ARTICLE: '公众号文章',
  VIDEO_SCRIPT: '口播稿',
  POST: '短帖',
  AUDIO: '音频稿',
  DIALOGUE: '对话稿',
  OTHER: '其他',
}
function contentTypeLabel(value: string): string {
  return CONTENT_TYPE_LABELS[value] ?? value
}
const workflowRef = computed(() =>
  typeof route.params.workflowRef === 'string' ? route.params.workflowRef : '',
)

const {
  snapshot,
  loading,
  error,
  connectionState,
  acting,
  stepDetail,
  stepLoading,
  stepError,
  refresh,
  loadStep,
  fetchStepDetail,
  act,
} = useWorkflowRun(wsId, workflowRef)

const workflowContentId = computed(() => snapshot.value?.artifacts.content_id ?? '')

const selectedStepKey = ref('')
const selectedStep = computed(
  () => snapshot.value?.steps.find((step) => step.key === selectedStepKey.value) ?? null,
)

const connectionLabel = computed(() => ({
  idle: '已同步',
  live: '实时',
  reconnecting: '重连中',
  polling: '刷新中',
  offline: '离线',
}[connectionState.value]))

const phaseLabel = computed(() => {
  const labels: Record<string, string> = {
    intake: '准备中', select: '选定选题', research: '研究取证', draft: '写作', writing: '写作',
    review: '评审', human: '待人工终审', done: '已完成', failed: '已中断',
  }
  return labels[snapshot.value?.phase ?? ''] ?? '进行中'
})

function approvalLabel(status: string) {
  return ({ APPROVED: '已通过', REJECTED: '已驳回', REQUEST_REVISION: '已退回' } as Record<string, string>)[status] ?? '已记录'
}

const connectionTone = computed(() =>
  connectionState.value === 'live'
    ? 'chip--ok'
    : connectionState.value === 'polling'
      ? 'chip--warn'
      : connectionState.value === 'offline' || connectionState.value === 'reconnecting'
        ? 'chip--bad'
        : 'chip--plain',
)

const statusLabels: Record<string, string> = {
  RUNNING: '执行中',
  WAITING_HUMAN: '等你处理',
  DONE: '已完成',
  FAILED: '失败',
  CANCELLED: '已中断',
  REJECTED: '未通过',
  PENDING: '未开始',
  WAITING: '等待中',
  RETRYING: '重试中',
  SKIPPED: '已跳过',
}

function statusLabel(status: string): string {
  return statusLabels[status] ?? status
}

function stepTone(status: string): string {
  if (status === 'DONE') return 'chip--ok'
  if (status === 'FAILED' || status === 'CANCELLED') return 'chip--bad'
  if (['RUNNING', 'RETRYING'].includes(status)) return 'chip--info'
  if (['WAITING', 'PENDING'].includes(status)) return 'chip--warn'
  return 'chip--plain'
}

function durationText(ms: number | null | undefined): string {
  if (ms == null) return ''
  if (ms < 1000) return `${ms}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)}s`
  return `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`
}

function timeText(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}
function costText(value: number | null | undefined): string {
  if (value == null) return ''
  return `¥${value.toFixed(2)}`
}

function canOpenStep(step: WorkflowStep): boolean {
  return step.inspectable || ['select', 'draft', 'review', 'human'].includes(step.key)
}

function openStep(step: WorkflowStep) {
  if (!canOpenStep(step)) return
  selectedStepKey.value = step.key
  void loadStep(step.key)
}

function closeStep() {
  selectedStepKey.value = ''
}

/* C 型工作台：进来先把「当前那一步」打开，右栏不留白 */
watch(
  () => snapshot.value?.steps,
  (steps) => {
    if (!steps?.length || selectedStepKey.value) return
    const openable = steps.filter((s) => canOpenStep(s))
    const current =
      openable.find((s) => ['RUNNING', 'RETRYING', 'WAITING'].includes(s.status)) ??
      [...openable].reverse().find((s) => s.status === 'DONE') ??
      openable[0]
    if (current) openStep(current)
  },
  { immediate: true },
)

function actionAvailable(id: string): boolean {
  return (snapshot.value?.allowed_actions ?? []).some((item) => item.id === id)
}

const humanDetail = ref<WorkflowStepDetail | null>(null)
const humanDetailLoading = ref(false)

async function loadHumanPreview() {
  if (!snapshot.value?.artifacts.content_id) {
    humanDetail.value = null
    return
  }
  humanDetailLoading.value = true
  try {
    humanDetail.value = await fetchStepDetail('human')
  } catch {
    humanDetail.value = null
  } finally {
    humanDetailLoading.value = false
  }
}

watch(
  () => [snapshot.value?.gate?.type, snapshot.value?.artifacts.content_id, snapshot.value?.status],
  () => {
    if (snapshot.value?.gate?.type === 'HUMAN_REVIEW') void loadHumanPreview()
  },
  { immediate: true },
)

const humanBody = computed(() => {
  const raw = humanDetail.value?.result?.body
  return typeof raw === 'string' ? raw : ''
})

const humanTitle = computed(() => {
  const raw = humanDetail.value?.result?.title
  return typeof raw === 'string' ? raw : snapshot.value?.title ?? '成稿'
})

const articleSummary = computed(() => {
  const plain = humanBody.value
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/[*_>`#-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (!plain) return ''
  const sentence = plain.match(/[^。！？!?]+[。！？!?]?/)?.[0]?.trim() || plain
  return sentence.length > 110 ? `${sentence.slice(0, 108)}…` : sentence
})

async function runAction(payload: Parameters<typeof act>[0]) {
  try {
    const result = await act(payload)
    if (result.message) app.toast(result.message, 'ok')
    return result
  } catch (cause) {
    app.toast(errorMessage(cause), 'bad')
    return null
  }
}

const selectTarget = ref<WorkflowCandidate | null>(null)
const selectOpen = ref(false)
const selectRationale = ref('')
const selectMaxChars = ref('')
const selectContentType = ref<'ARTICLE' | 'VIDEO_SCRIPT' | 'POST' | 'AUDIO' | 'DIALOGUE' | 'OTHER'>('ARTICLE')
const CONTENT_TYPE_OPTIONS = [
  { value: 'ARTICLE', label: '公众号文章（ARTICLE）' },
  { value: 'VIDEO_SCRIPT', label: '口播稿（VIDEO_SCRIPT）' },
  { value: 'POST', label: '短帖（POST）' },
  { value: 'AUDIO', label: '音频稿（AUDIO）' },
  { value: 'DIALOGUE', label: '对话稿（DIALOGUE）' },
  { value: 'OTHER', label: '其他（OTHER）' },
]

function openSelect(candidate: WorkflowCandidate) {
  if (!candidate.can_select) return
  selectTarget.value = candidate
  selectRationale.value = ''
  selectMaxChars.value = ''
  selectContentType.value = 'ARTICLE'
  selectOpen.value = true
}

async function submitSelect() {
  if (!selectTarget.value) return
  const result = await runAction({
    action: 'select_topic',
    topic_id: selectTarget.value.id,
    rationale: selectRationale.value.trim() || undefined,
    max_chars: Number(selectMaxChars.value) > 0 ? Number(selectMaxChars.value) : undefined,
    content_type: selectContentType.value,
  })
  if (result?.redirect_workflow_id) {
    selectOpen.value = false
    await router.replace(`/workflows/${result.redirect_workflow_id}`)
  }
}

const rejectTarget = ref<WorkflowCandidate | null>(null)
const rejectOpen = ref(false)
const rejectReason = ref('')

function openReject(candidate: WorkflowCandidate) {
  rejectTarget.value = candidate
  rejectReason.value = ''
  rejectOpen.value = true
}

async function submitReject() {
  if (!rejectTarget.value) return
  const result = await runAction({
    action: 'reject_topic',
    topic_id: rejectTarget.value.id,
    reason: rejectReason.value.trim() || undefined,
  })
  if (result) rejectOpen.value = false
}

const humanOpen = ref(false)
const humanMode = ref<'approve' | 'request_revision'>('approve')
const humanComment = ref('')

function openHuman(mode: 'approve' | 'request_revision') {
  humanMode.value = mode
  humanComment.value = ''
  humanOpen.value = true
}

async function submitHuman() {
  if (humanMode.value === 'request_revision' && !humanComment.value.trim()) {
    app.toast('驳回修订需要填写修改意见', 'bad')
    return
  }
  const result = await runAction({
    action: humanMode.value,
    comment: humanComment.value.trim() || undefined,
  })
  if (result) humanOpen.value = false
}

const cancelOpen = ref(false)
const cancelReason = ref('')

async function submitCancel() {
  const result = await runAction({ action: 'cancel', reason: cancelReason.value.trim() || undefined })
  if (result) cancelOpen.value = false
}

async function restart() {
  const result = await runAction({ action: 'restart' })
  if (result?.redirect_workflow_id) await router.replace(`/workflows/${result.redirect_workflow_id}`)
}

async function retry() {
  await runAction({ action: 'retry_stage' })
}

function openContent() {
  const contentId = snapshot.value?.artifacts.content_id
  if (contentId) void router.push(`/library/${contentId}`)
}

const studioOpen = ref(false)
const studioPlatform = ref<SocialPlatform>('wechat')
const wechatOpen = ref(false)
const illustrationOpen = ref(false)
const illustrationRefreshKey = ref(0)

// ── 成稿后 · 去 AI 味 ─────────────────────────────────────────────
type HumanizeStatus =
  | 'PENDING'
  | 'READY'
  | 'RUNNING'
  | 'WAITING'
  | 'RETRYING'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'CANCELLED'
interface HumanizeRun {
  status: HumanizeStatus
  message: string
  versionNumber: number | null
  changed: boolean
  conflict: boolean
}
const humanizeOpen = ref(false)
const humanizeInstruction = ref('')
const humanizeBusy = ref(false)
const humanizeRun = ref<HumanizeRun | null>(null)
const humanizeActive = computed(() => {
  const s = humanizeRun.value?.status
  return s === 'PENDING' || s === 'READY' || s === 'RUNNING' || s === 'WAITING' || s === 'RETRYING'
})
const humanizeTitle = computed(() => {
  const run = humanizeRun.value
  if (!run) return ''
  if (run.status === 'RETRYING') return '模型暂时不可用，正在自动重试'
  if (humanizeActive.value) return '正在去 AI 味'
  if (run.status === 'SUCCEEDED') {
    if (run.conflict) return '已生成新版，需复核事实'
    return run.changed ? '已生成新版' : '扫描完成'
  }
  return '去 AI 味失败'
})

function openHumanize() {
  if (!snapshot.value?.artifacts.content_id) return
  humanizeInstruction.value = ''
  humanizeOpen.value = true
}

// 从「创作」列表的待终审行点「去 AI 味」进来时带 ?humanize=1，快照就绪后自动弹窗。
const humanizePromptShownFor = ref('')
watch(
  () => [snapshot.value?.workflow_id, snapshot.value?.gate?.type, route.query.humanize],
  () => {
    const snap = snapshot.value
    if (!snap || snap.gate?.type !== 'HUMAN_REVIEW' || route.query.humanize !== '1') return
    if (!snap.artifacts.content_id || humanizePromptShownFor.value === snap.workflow_id) return
    humanizePromptShownFor.value = snap.workflow_id
    openHumanize()
  },
  { immediate: true },
)

async function submitHumanize() {
  const contentId = snapshot.value?.artifacts.content_id
  if (!contentId || humanizeBusy.value) return
  humanizeBusy.value = true
  try {
    const instruction = humanizeInstruction.value.trim()
    const ref = await humanizeContent(wsId.value, contentId, {
      instruction: instruction || undefined,
    })
    humanizeOpen.value = false
    humanizeInstruction.value = ''
    humanizeRun.value = {
      status: 'PENDING',
      message: '正在准备处理…',
      versionNumber: null,
      changed: false,
      conflict: false,
    }

    const finished = await waitForTask(
      wsId.value,
      ref.task_id,
      (task) => {
        const current = humanizeRun.value
        if (task.status === 'SUCCEEDED' || task.status === 'FAILED' || task.status === 'CANCELLED') {
          humanizeRun.value = {
            status: current?.status ?? 'RUNNING',
            message: task.status === 'SUCCEEDED' ? '处理完成，正在刷新新版…' : '任务结束，正在整理结果…',
            versionNumber: current?.versionNumber ?? null,
            changed: current?.changed ?? false,
            conflict: current?.conflict ?? false,
          }
          return
        }
        const message =
          task.status === 'RUNNING'
            ? '正在改写正文并保留事实和引用…'
            : task.status === 'RETRYING'
              ? '服务暂时不可用，正在自动重试。'
              : task.status === 'READY'
                ? '已准备执行，马上开始…'
                : task.status === 'WAITING'
                  ? '正在等待必要信息…'
                  : '正在准备处理…'
        humanizeRun.value = {
          status: task.status,
          message,
          versionNumber: current?.versionNumber ?? null,
          changed: current?.changed ?? false,
          conflict: current?.conflict ?? false,
        }
      },
      1000,
      240000,
    )
    if (finished.status !== 'SUCCEEDED') {
      throw new Error(finished.error?.message ?? '去 AI 味任务失败')
    }

    const output = finished.output ?? {}
    const changed = output.changed !== false
    const versionNumber = typeof output.version_number === 'number' ? output.version_number : null
    const factCheck = output.fact_check
    const conflict =
      !!factCheck &&
      typeof factCheck === 'object' &&
      (factCheck as { passed?: boolean }).passed === false
    const slopBefore = typeof output.slop_before === 'number' ? output.slop_before : null
    const slopAfter = typeof output.slop_after === 'number' ? output.slop_after : null
    const scoreText =
      slopBefore != null && slopAfter != null ? `（AI 腔扫描 ${slopBefore} → ${slopAfter}）` : ''
    humanizeRun.value = {
      status: 'SUCCEEDED',
      message: changed
        ? versionNumber
          ? `已生成 v${versionNumber} 并切换为当前版本${scoreText}；旧版本仍保留。`
          : `已生成新版并切换为当前版本${scoreText}；旧版本仍保留。`
        : `扫描完成，当前版本没有需要改写的表达${scoreText}。`,
      versionNumber,
      changed,
      conflict,
    }
    await refresh()
    await loadHumanPreview()
    if (selectedStepKey.value) void loadStep(selectedStepKey.value)
    if (!changed) {
      app.toast('扫描完成，当前版本不需要改写', 'plain')
    } else if (conflict) {
      app.toast('新版本已生成，但事实校验存在冲突，请人工复核', 'bad')
    } else {
      app.toast('已生成更自然的版本，旧版保留', 'ok')
    }
  } catch (cause) {
    const message = errorMessage(cause)
    humanizeRun.value = {
      status: 'FAILED',
      message,
      versionNumber: null,
      changed: false,
      conflict: false,
    }
    app.toast(message, 'bad')
  } finally {
    humanizeBusy.value = false
  }
}

async function ensureHumanBody(): Promise<boolean> {
  if (!snapshot.value?.artifacts.content_id) return false
  if (humanBody.value) return true
  await loadHumanPreview()
  return Boolean(humanBody.value)
}

async function openStudio(platform: SocialPlatform = 'wechat') {
  if (!(await ensureHumanBody())) {
    app.toast('正文还没准备好，先打开成稿继续操作', 'plain')
    openContent()
    return
  }
  studioPlatform.value = platform
  studioOpen.value = true
}

async function openWechatExport() {
  if (!(await ensureHumanBody())) {
    app.toast('正文还没准备好，先打开成稿继续操作', 'plain')
    openContent()
    return
  }
  wechatOpen.value = true
}

async function openArticleVisuals() {
  if (!(await ensureHumanBody())) {
    app.toast('正文还没准备好，先打开成稿继续操作', 'plain')
    openContent()
    return
  }
  illustrationOpen.value = true
}

function openTopic() {
  const topicId = snapshot.value?.artifacts.topic_id
  if (topicId) void router.push(`/topics/${topicId}`)
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

const detailContext = computed(() => asRecord(stepDetail.value?.context))
const detailGrounding = computed(() => asRecord(stepDetail.value?.checks?.grounding))
const detailGate = computed(() => asRecord(stepDetail.value?.checks?.gate))
const detailResult = computed(() => asRecord(stepDetail.value?.result))
const detailBody = computed(() => {
  const raw = detailResult.value.body
  return typeof raw === 'string' ? raw : ''
})
const detailTrace = computed(() => asRecord(stepDetail.value?.trace))
const traceRounds = computed(() =>
  Array.isArray(detailTrace.value.rounds) ? (detailTrace.value.rounds as Record<string, unknown>[]) : [],
)
const traceStances = computed(() =>
  Array.isArray(detailTrace.value.stances) ? (detailTrace.value.stances as Record<string, unknown>[]) : [],
)
const traceSteps = computed(() =>
  Array.isArray(detailTrace.value.steps) ? (detailTrace.value.steps as Record<string, unknown>[]) : [],
)
const traceSummary = computed(() => asRecord(detailTrace.value.summary))
const gateFindings = computed(() =>
  Array.isArray(detailGate.value.findings) ? (detailGate.value.findings as Record<string, unknown>[]) : [],
)

function queryDocs(query: Record<string, unknown>): Record<string, unknown>[] {
  return Array.isArray(query.docs) ? (query.docs as Record<string, unknown>[]) : []
}

function queryList(round: Record<string, unknown>): Record<string, unknown>[] {
  return Array.isArray(round.queries) ? (round.queries as Record<string, unknown>[]) : []
}

const pageTitle = computed(() => snapshot.value?.title ?? '工作流')
const pageSub = computed(() => snapshot.value?.summary ?? '正在读取工作流状态…')
</script>

<template>
  <div class="page">
    <div class="page-inner page-inner--wide">
      <PageHead :title="pageTitle" :sub="pageSub">
        <template #actions>
          <button type="button" class="btn btn--secondary" @click="router.push('/work')">
            <span class="btn__ico"><ArrowLeft :size="14" /></span>
            返回创作
          </button>
          <button
            type="button"
            class="btn btn--secondary"
            :class="{ 'is-loading': loading }"
            :disabled="loading"
            @click="refresh"
          >
            <span class="btn__ico"><RefreshCw :size="14" /></span>
            刷新
          </button>
        </template>
      </PageHead>

      <AsyncStatePanel
        :loading="loading && !snapshot"
        :error="!snapshot ? error : null"
        :empty="!snapshot && !loading"
        empty-title="没有找到这条工作流"
        empty-body="这条工作流可能已失效，或不属于当前工作区。"
        @retry="refresh"
      >
        <div v-if="snapshot" class="wf-shell">
          <section class="card wf-overview">
            <div class="wf-overview__top">
              <div class="col gap-1">
                <div class="row gap-2 wrap">
                  <span class="chip" :class="stepTone(snapshot.status)">{{ statusLabel(snapshot.status) }}</span>
                  <span class="chip chip--plain">{{ phaseLabel }}</span>
                  <span v-if="snapshot.artifacts.content_type" class="chip chip--plain">
                    体裁 · {{ contentTypeLabel(snapshot.artifacts.content_type) }}
                  </span>
                  <span class="chip" :class="connectionTone">
                    <Wifi v-if="connectionState === 'live'" :size="11" />
                    <WifiOff v-else :size="11" />
                    {{ connectionLabel }}
                  </span>
                </div>
              </div>
              <div class="wf-overview__meta">
                <span><Coins :size="12" /> {{ costText(snapshot.cost_total) || '—' }}</span>
                <span><Clock3 :size="12" /> 更新 {{ timeText(snapshot.updated_at) || '—' }}</span>
                <span><CheckCircle2 :size="12" /> {{ snapshot.progress.done }}/{{ snapshot.progress.total }} 步</span>
              </div>
            </div>
            <p class="wf-overview__summary">{{ snapshot.summary }}</p>
            <div class="wf-progress" aria-hidden="true">
              <i :style="{ width: `${snapshot.progress.percent}%` }" />
            </div>
            <div class="row gap-2 wrap" style="margin-top: var(--s3)">
              <button
                v-if="actionAvailable('restart')"
                type="button"
                class="btn btn--primary"
                :class="{ 'is-loading': acting === 'restart' }"
                :disabled="acting === 'restart'"
                @click="restart"
              >
                <span class="btn__ico"><RotateCcw :size="13" /></span>
                重新开始
              </button>
              <button
                v-if="snapshot.artifacts.content_id"
                type="button"
                class="btn btn--secondary"
                @click="openContent"
              >
                <span class="btn__ico"><FileText :size="13" /></span>
                打开成稿
              </button>
              <button
                v-if="snapshot.artifacts.content_id"
                type="button"
                class="btn btn--secondary"
                @click="openArticleVisuals"
              >
                <span class="btn__ico"><ImagePlus :size="13" /></span>
                文中信息图
              </button>
              <button
                v-if="snapshot.artifacts.content_id"
                type="button"
                class="btn btn--secondary"
                @click="openStudio('wechat')"
              >
                <span class="btn__ico"><Images :size="13" /></span>
                贴图工坊
              </button>
              <button
                v-if="snapshot.artifacts.content_id"
                type="button"
                class="btn btn--secondary"
                @click="openWechatExport"
              >
                <span class="btn__ico"><LayoutTemplate :size="13" /></span>
                公众号导出
              </button>
              <button v-if="snapshot.artifacts.topic_id" type="button" class="btn btn--secondary" @click="openTopic">
                查看选题
              </button>
              <button
                v-if="actionAvailable('cancel') && !snapshot.gate"
                type="button"
                class="btn btn--secondary"
                @click="cancelOpen = true"
              >
                中断工作流
              </button>
            </div>
          </section>

          <NarrativePanel
            v-if="snapshot.artifacts.topic_id"
            :workspace-id="wsId"
            :topic-id="snapshot.artifacts.topic_id"
          />

          <section
            v-if="humanizeRun"
            class="card wf-humanize"
            :class="{
              'is-success': humanizeRun.status === 'SUCCEEDED' && !humanizeRun.conflict,
              'is-warn': humanizeRun.status === 'RETRYING' || (humanizeRun.status === 'SUCCEEDED' && humanizeRun.conflict),
              'is-error': humanizeRun.status === 'FAILED' || humanizeRun.status === 'CANCELLED',
            }"
          >
            <Loader2 v-if="humanizeActive" :size="16" class="spin" />
            <CheckCircle2 v-else-if="humanizeRun.status === 'SUCCEEDED' && !humanizeRun.conflict" :size="16" />
            <XCircle v-else :size="16" />
            <div class="grow">
              <span class="eyebrow">终审前 · 去 AI 味</span>
              <strong>{{ humanizeTitle }}</strong>
              <p>{{ humanizeRun.message }}</p>
            </div>
            <button
              v-if="!humanizeActive"
              type="button"
              class="btn btn--sm btn--secondary"
              @click="humanizeRun = null"
            >
              关闭
            </button>
          </section>

          <section v-if="snapshot.gate" class="card wf-gate">
            <div class="wf-gate__head">
              <div>
                <span class="eyebrow">需要你决定</span>
                <h2>{{ snapshot.gate.title }}</h2>
                <p>{{ snapshot.gate.description }}</p>
              </div>
              <span v-if="snapshot.gate.blocking_reason" class="chip chip--warn mono">{{ snapshot.gate.blocking_reason }}</span>
            </div>

            <template v-if="snapshot.gate.type === 'TOPIC_SELECTION'">
              <div class="wf-candidates">
                <article
                  v-for="candidate in snapshot.artifacts.candidates"
                  :key="candidate.id"
                  class="wf-candidate"
                  :class="{ 'is-rejected': !candidate.can_select }"
                >
                  <div class="wf-candidate__head">
                    <div class="grow">
                      <div class="row gap-2 wrap">
                        <span class="chip" :class="candidate.can_select ? 'chip--accent' : 'chip--bad'">
                          {{ candidate.can_select ? '可选' : '不可选' }}
                        </span>
                        <span v-if="candidate.recommended" class="chip chip--ok">推荐</span>
                        <span v-if="candidate.verdict" class="chip chip--plain">{{ candidate.verdict }}</span>
                      </div>
                      <h3>{{ candidate.title }}</h3>
                    </div>
                    <div class="wf-score">
                      <strong>{{ candidate.relevance_score != null ? candidate.relevance_score.toFixed(2) : '—' }}</strong>
                      <span>相关度</span>
                    </div>
                  </div>
                  <p v-if="candidate.thesis" class="wf-candidate__thesis">{{ candidate.thesis }}</p>
                  <div class="wf-candidate__meta">
                    <span v-if="candidate.angle">角度：{{ candidate.angle }}</span>
                    <span v-if="candidate.audience">受众：{{ candidate.audience }}</span>
                    <span>{{ candidate.stance_count }} 条立场 · {{ candidate.evidence_count }} 条证据</span>
                    <span v-if="candidate.potential_score != null">潜力 {{ candidate.potential_score.toFixed(2) }}</span>
                  </div>
                  <p v-if="candidate.reason" class="wf-candidate__reason">{{ candidate.reason }}</p>
                  <p v-if="candidate.blocked_detail" class="wf-candidate__blocked">{{ candidate.blocked_detail }}</p>
                  <div v-if="candidate.gaps.length" class="row gap-1 wrap">
                    <span v-for="gap in candidate.gaps" :key="gap" class="chip chip--warn">{{ gap }}</span>
                  </div>
                  <div class="row gap-2" style="justify-content: flex-end">
                    <button
                      v-if="actionAvailable('reject_topic')"
                      type="button"
                      class="btn btn--sm btn--secondary"
                      @click="openReject(candidate)"
                    >
                      放弃
                    </button>
                    <button
                      v-if="actionAvailable('select_topic')"
                      type="button"
                      class="btn btn--sm btn--primary"
                      :disabled="!candidate.can_select"
                      @click="openSelect(candidate)"
                    >
                      选定并开始创作
                    </button>
                  </div>
                </article>
              </div>
            </template>

            <template v-else-if="snapshot.gate.type === 'HUMAN_REVIEW'">
              <div class="wf-human">
                <div class="wf-human__doc">
                  <div class="row gap-2" style="justify-content: space-between">
                    <strong>{{ humanTitle }}</strong>
                    <span v-if="humanDetail?.result?.char_count" class="mono muted">
                      {{ humanDetail.result.char_count }} 字
                    </span>
                  </div>
                  <div v-if="humanDetailLoading" class="wf-preview-loading">
                    <Loader2 :size="14" class="spin" /> 正在加载成稿…
                  </div>
                  <div v-else-if="humanBody" class="wf-preview wf-preview--article">
                    <IllustratedBody
                      :workspace-id="wsId"
                      :content-id="snapshot.artifacts.content_id ?? ''"
                      :version-number="1"
                      :title="humanTitle"
                      :summary="articleSummary"
                      :body="humanBody"
                      :refresh-key="illustrationRefreshKey"
                    />
                  </div>
                  <p v-else class="muted">这条流程还没有可展示的正文，请打开成稿查看。</p>
                </div>
                <div class="wf-human__actions">
                  <button
                    v-if="actionAvailable('approve')"
                    type="button"
                    class="btn btn--primary"
                    :class="{ 'is-loading': acting === 'approve' }"
                    :disabled="acting === 'approve'"
                    @click="openHuman('approve')"
                  >
                    <span class="btn__ico"><CheckCircle2 :size="14" /></span>
                    通过终审
                  </button>
                  <button
                    v-if="actionAvailable('request_revision')"
                    type="button"
                    class="btn btn--danger-solid"
                    :class="{ 'is-loading': acting === 'request_revision' }"
                    :disabled="acting === 'request_revision'"
                    @click="openHuman('request_revision')"
                  >
                    <span class="btn__ico"><XCircle :size="14" /></span>
                    驳回并修订
                  </button>
                  <button
                    v-if="snapshot.artifacts.content_id"
                    type="button"
                    class="btn btn--secondary"
                    :class="{ 'is-loading': humanizeBusy }"
                    :disabled="humanizeBusy"
                    @click="openHumanize"
                  >
                    <span class="btn__ico"><Sparkles :size="14" /></span>
                    去 AI 味
                  </button>
                  <button
                    v-if="actionAvailable('cancel')"
                    type="button"
                    class="btn btn--secondary"
                    @click="cancelOpen = true"
                  >
                    中断工作流
                  </button>
                </div>
              </div>
            </template>

            <template v-else>
              <div class="wf-attention">
                <AlertTriangle :size="16" />
                <p>{{ snapshot.gate.description }}</p>
                <div class="row gap-2">
                  <button
                    v-if="actionAvailable('retry_stage')"
                    type="button"
                    class="btn btn--primary"
                    :class="{ 'is-loading': acting === 'retry_stage' }"
                    :disabled="acting === 'retry_stage'"
                    @click="retry"
                  >
                    <span class="btn__ico"><RotateCcw :size="13" /></span>
                    重试当前步骤
                  </button>
                  <button
                    v-if="actionAvailable('cancel')"
                    type="button"
                    class="btn btn--secondary"
                    @click="cancelOpen = true"
                  >
                    中断工作流
                  </button>
                </div>
              </div>
            </template>
          </section>

          <div class="wf-layout">
            <section class="card wf-timeline">
              <div class="wf-section-head">
                <div>
                  <h2>工作流步骤</h2>
                </div>
              </div>
              <div class="wf-steps">
                <button
                  v-for="(step, index) in snapshot.steps"
                  :key="step.key"
                  class="wf-step"
                  :class="{
                    'is-active': ['RUNNING', 'RETRYING', 'WAITING'].includes(step.status),
                    'is-done': step.status === 'DONE',
                    'is-failed': ['FAILED', 'CANCELLED'].includes(step.status),
                    'is-open': step.key === selectedStepKey,
                  }"
                  :disabled="!canOpenStep(step)"
                  @click="openStep(step)"
                >
                  <span class="wf-step__num">
                    <CheckCircle2 v-if="step.status === 'DONE'" :size="16" />
                    <XCircle v-else-if="step.status === 'FAILED' || step.status === 'CANCELLED'" :size="16" />
                    <Loader2 v-else-if="step.status === 'RUNNING' || step.status === 'RETRYING'" :size="16" class="spin" />
                    <Circle v-else :size="15" />
                  </span>
                  <span class="wf-step__body">
                    <span class="wf-step__title">
                      <strong>{{ step.label }}</strong>
                      <span class="mono muted">{{ String(index + 1).padStart(2, '0') }}</span>
                    </span>
                    <span class="wf-step__summary">{{ step.summary }}</span>
                    <span v-if="step.error" class="wf-step__error">
                      {{ step.error.message ?? step.error.code ?? '步骤出错' }}
                    </span>
                    <span class="wf-step__meta">
                      <span v-if="step.duration_ms != null">{{ durationText(step.duration_ms) }}</span>
                      <span v-if="step.cost != null">{{ costText(step.cost) }}</span>
                      <span v-if="step.attempt">第 {{ step.attempt }} 轮修订</span>
                    </span>
                  </span>
                  <span class="wf-step__tail">
                    <span class="chip" :class="stepTone(step.status)">{{ statusLabel(step.status) }}</span>
                    <ChevronRight v-if="canOpenStep(step)" :size="15" />
                  </span>
                </button>
              </div>
            <div v-if="selectedStepKey" class="wf-detail-pane" :data-asset-id="workflowContentId || undefined">
              <div class="wf-detail-head">
                <div>
                  <div class="kicker">步骤详情</div>
                  <h2>{{ selectedStep?.label ?? '步骤详情' }}</h2>
                </div>
                <button class="btn btn--text btn--sm" @click="closeStep">关闭</button>
              </div>
        <AsyncStatePanel :loading="stepLoading" :error="stepError" @retry="selectedStepKey && loadStep(selectedStepKey)">
          <div v-if="stepDetail" class="col gap-4">
            <section class="wf-detail-summary">
              <span class="chip" :class="stepTone(stepDetail.step.status)">{{ statusLabel(stepDetail.step.status) }}</span>
              <p>{{ stepDetail.summary }}</p>
              <span v-if="stepDetail.step.error" class="wf-detail-error">
                {{ stepDetail.step.error.message ?? stepDetail.step.error.code ?? '步骤出错' }}
              </span>
            </section>

            <section v-if="detailBody" class="wf-detail-block">
              <span class="eyebrow">正文</span>
              <pre class="wf-detail-body">{{ detailBody }}</pre>
            </section>

            <section v-if="detailGrounding.anchors != null || detailGrounding.evidence_count != null" class="wf-detail-block">
              <span class="eyebrow">事实检查</span>
              <div class="wf-stat-grid">
                <div v-if="detailGrounding.evidence_count != null"><strong>{{ detailGrounding.evidence_count }}</strong><span>证据数</span></div>
                <div v-if="detailGrounding.anchors != null"><strong>{{ detailGrounding.anchors }}</strong><span>引用位置</span></div>
                <div v-if="detailGrounding.bandwidth != null"><strong>{{ Number(detailGrounding.bandwidth).toFixed(1) }}%</strong><span>证据覆盖</span></div>
                <div v-if="detailGrounding.citation_range_ok != null"><strong>{{ detailGrounding.citation_range_ok ? '通过' : '越界' }}</strong><span>引用检查</span></div>
              </div>
            </section>

            <section v-if="detailGate.name || gateFindings.length" class="wf-detail-block">
              <span class="eyebrow">检查结果</span>
              <p class="wf-gate-line">
                <strong>{{ detailGate.name || '检查' }}</strong>
                <span class="chip" :class="detailGate.passed ? 'chip--ok' : 'chip--warn'">
                  {{ detailGate.passed ? '通过' : '未通过' }}
                </span>
                <span>{{ detailGate.summary }}</span>
              </p>
              <ul v-if="gateFindings.length" class="wf-findings">
                <li v-for="(finding, index) in gateFindings" :key="index">
                  <strong>{{ finding.code }}</strong>：{{ finding.detail }}
                </li>
              </ul>
            </section>

            <section v-if="Object.keys(detailContext).length" class="wf-detail-block">
              <span class="eyebrow">上下文用量</span>
              <div class="wf-stat-grid">
                <div v-if="detailContext.used_tokens != null"><strong>{{ detailContext.used_tokens }}</strong><span>已用额度</span></div>
                <div v-if="detailContext.budget != null"><strong>{{ detailContext.budget }}</strong><span>额度上限</span></div>
                <div v-if="Array.isArray(detailContext.knowledge)"><strong>{{ detailContext.knowledge.length }}</strong><span>参考条目</span></div>
                <div v-if="detailContext.background != null"><strong>{{ detailContext.background }}</strong><span>背景材料</span></div>
              </div>
              <details v-if="detailContext.dropped" class="wf-raw-details">
                <summary>预算丢弃明细</summary>
                <pre>{{ JSON.stringify(detailContext.dropped, null, 2) }}</pre>
              </details>
            </section>

            <section v-if="stepDetail.decision" class="wf-detail-block">
              <span class="eyebrow">选定记录</span>
              <p><strong>{{ stepDetail.decision.selected_option || '已选定' }}</strong></p>
              <p v-if="stepDetail.decision.rationale" class="muted">{{ stepDetail.decision.rationale }}</p>
            </section>

            <section v-if="stepDetail.approval" class="wf-detail-block">
              <span class="eyebrow">人工终审记录</span>
              <p><strong>{{ approvalLabel(String(stepDetail.approval.status ?? '')) }}</strong><span v-if="stepDetail.approval.comment">：{{ stepDetail.approval.comment }}</span></p>
            </section>

            <section v-if="traceSummary.query_count != null || traceSummary.doc_count != null || traceSummary.stance_count != null" class="wf-detail-block">
              <span class="eyebrow">取证摘要</span>
              <div class="wf-stat-grid">
                <div v-if="traceSummary.query_count != null"><strong>{{ traceSummary.query_count }}</strong><span>检索次数</span></div>
                <div v-if="traceSummary.doc_count != null"><strong>{{ traceSummary.doc_count }}</strong><span>返回文档</span></div>
                <div v-if="traceSummary.kept_count != null"><strong>{{ traceSummary.kept_count }}</strong><span>留下材料</span></div>
                <div v-if="traceSummary.stance_count != null"><strong>{{ traceSummary.stance_count }}</strong><span>抽取立场</span></div>
              </div>
            </section>

            <section v-if="traceRounds.length" class="wf-detail-block">
              <span class="eyebrow">检索轨迹</span>
              <details v-for="round in traceRounds" :key="String(round.round)" class="wf-raw-details">
                <summary>第 {{ round.round }} 轮 · {{ round.query_count }} 个查询 · {{ round.new_count }} 条新增</summary>
                <div v-for="query in queryList(round)" :key="String(query.seq)" class="wf-query">
                  <p><strong>{{ query.query }}</strong> <span class="mono">{{ query.provider }} · {{ query.status }} · {{ query.result_count }} 条</span></p>
                  <div v-for="doc in queryDocs(query).slice(0, 8)" :key="String(doc.url ?? doc.title)" class="wf-doc">
                    <span>{{ doc.title }}</span>
                    <span class="mono">{{ doc.domain || doc.source_kind }}{{ doc.kept ? '' : ` · 丢弃：${doc.drop_reason || '原因未知'}` }}</span>
                  </div>
                </div>
              </details>
            </section>

            <section v-if="traceStances.length" class="wf-detail-block">
              <span class="eyebrow">抽出的立场</span>
              <article v-for="stance in traceStances" :key="String(stance.id)" class="wf-stance">
                <div class="row gap-2">
                  <strong>{{ stance.label }}</strong>
                  <span class="chip chip--plain">{{ stance.camp }}</span>
                </div>
                <p>{{ stance.claim }}</p>
                <blockquote>{{ stance.quote }}</blockquote>
                <span class="mono muted">{{ stance.title }} · {{ stance.domain }}</span>
              </article>
            </section>

            <section v-if="traceSteps.length" class="wf-detail-block">
              <span class="eyebrow">生成记录</span>
              <details v-for="call in traceSteps" :key="String(call.call_seq)" class="wf-raw-details">
                <summary>
                  #{{ call.call_seq }} {{ call.purpose }} · {{ call.status }} · {{ call.model }}
                  <span class="mono muted">用量 {{ call.input_tokens }}/{{ call.output_tokens }} · {{ costText(Number(call.cost || 0)) }}</span>
                </summary>
                <div class="wf-call">
                  <p class="mono">系统说明</p>
                  <pre>{{ call.system || '（空）' }}</pre>
                  <p class="mono">输入</p>
                  <pre>{{ call.prompt || '（空）' }}</pre>
                  <p class="mono">输出</p>
                  <pre>{{ call.response || call.error || '（空）' }}</pre>
                </div>
              </details>
            </section>

            <details class="wf-raw-details">
              <summary>技术详情</summary>
              <pre>{{ JSON.stringify(stepDetail, null, 2) }}</pre>
            </details>
          </div>
        </AsyncStatePanel>
      
            </div>
            </section>
          </div>
        </div>
      </AsyncStatePanel>


      <BaseModal :open="selectOpen" title="选定并开始创作" :width="540" @close="selectOpen = false">
        <div class="col gap-4">
          <div v-if="selectTarget">
            <span class="eyebrow">候选选题</span>
            <h3>{{ selectTarget.title }}</h3>
            <p class="muted" style="line-height: 1.7">{{ selectTarget.thesis }}</p>
          </div>
          <label class="field">
            <span class="field__label">为什么选它（可选）</span>
            <textarea
              v-model="selectRationale"
              class="textarea"
              rows="3"
              placeholder="记录你的判断依据，之后能在决策里回看。"
            />
          </label>
          <label class="field">
            <span class="field__label">目标字数（可选）</span>
            <input v-model="selectMaxChars" class="input" placeholder="留空使用默认篇幅，例如 1800" />
          </label>
          <label class="field">
            <span class="field__label">体裁</span>
            <BaseSelect v-model="selectContentType" :options="CONTENT_TYPE_OPTIONS" />
          </label>
        </div>
        <template #footer>
          <div class="row gap-2" style="justify-content: flex-end">
            <button type="button" class="btn btn--secondary" @click="selectOpen = false">取消</button>
            <button
              type="button"
              class="btn btn--primary"
              :class="{ 'is-loading': acting === 'select_topic' }"
              :disabled="acting === 'select_topic'"
              @click="submitSelect"
            >
              开始创作
            </button>
          </div>
        </template>
      </BaseModal>

      <BaseModal :open="rejectOpen" title="放弃这条候选" :width="500" @close="rejectOpen = false">
        <div class="col gap-4">
          <p v-if="rejectTarget" class="muted">放弃「{{ rejectTarget.title }}」不会影响其他候选。</p>
          <textarea v-model="rejectReason" class="textarea" rows="3" placeholder="可选：为什么放弃？" />
        </div>
        <template #footer>
          <div class="row gap-2" style="justify-content: flex-end">
            <button type="button" class="btn btn--secondary" @click="rejectOpen = false">取消</button>
            <button
              type="button"
              class="btn btn--danger-solid"
              :class="{ 'is-loading': acting === 'reject_topic' }"
              :disabled="acting === 'reject_topic'"
              @click="submitReject"
            >
              确认放弃
            </button>
          </div>
        </template>
      </BaseModal>

      <BaseModal
        :open="humanOpen"
        :title="humanMode === 'approve' ? '通过终审' : '驳回并修订'"
        :width="540"
        @close="humanOpen = false"
      >
        <div class="col gap-4">
          <p class="muted" style="line-height: 1.7">
            {{ humanMode === 'approve' ? '通过后这条工作流会归档为完成。' : '驳回会把你的修改意见带进下一轮修订，然后重新评审。' }}
          </p>
          <textarea
            v-model="humanComment"
            class="textarea"
            rows="3"
            :placeholder="humanMode === 'approve' ? '可选：终审备注' : '说明需要改什么，例如：结论前置，并补充反例回应。'"
          />
        </div>
        <template #footer>
          <div class="row gap-2" style="justify-content: flex-end">
            <button type="button" class="btn btn--secondary" @click="humanOpen = false">取消</button>
            <button
              type="button"
              class="btn"
              :class="[
                humanMode === 'approve' ? 'btn--primary' : 'btn--danger-solid',
                { 'is-loading': acting === humanMode },
              ]"
              :disabled="acting === humanMode"
              @click="submitHuman"
            >
              {{ humanMode === 'approve' ? '确认通过' : '确认驳回' }}
            </button>
          </div>
        </template>
      </BaseModal>

      <BaseModal
        :open="humanizeOpen"
        title="终审前 · 去 AI 味"
        :width="560"
        @close="humanizeOpen = false"
      >
        <div class="col gap-4">
          <p class="muted" style="line-height: 1.7; margin: 0">
            改写正文，保留事实、数字和引用。结果另存为新版本，不会自动通过终审。
          </p>
          <label class="field">
            <span class="field__label">补充要求（可选）</span>
            <textarea
              v-model="humanizeInstruction"
              class="textarea"
              rows="3"
              maxlength="1000"
              placeholder="例如：更直接一些，保留所有数字和引用"
            />
          </label>
        </div>
        <template #footer>
          <div class="row gap-2" style="justify-content: flex-end">
            <button type="button" class="btn btn--secondary" @click="humanizeOpen = false">取消</button>
            <button
              type="button"
              class="btn btn--primary"
              :class="{ 'is-loading': humanizeBusy }"
              :disabled="humanizeBusy"
              @click="submitHumanize"
            >
              开始改写
            </button>
          </div>
        </template>
      </BaseModal>

      <BaseModal :open="cancelOpen" title="中断工作流" :width="500" @close="cancelOpen = false">
        <div class="col gap-4">
          <p class="muted" style="line-height: 1.7">已生成的稿件会保留，之后可以重新开始。</p>
          <textarea v-model="cancelReason" class="textarea" rows="3" placeholder="可选：为什么停下？" />
        </div>
        <template #footer>
          <div class="row gap-2" style="justify-content: flex-end">
            <button type="button" class="btn btn--secondary" @click="cancelOpen = false">取消</button>
            <button
              type="button"
              class="btn btn--danger-solid"
              :class="{ 'is-loading': acting === 'cancel' }"
              :disabled="acting === 'cancel'"
              @click="submitCancel"
            >
              确认中断
            </button>
          </div>
        </template>
      </BaseModal>

      <WechatExportModal
        :workspace-id="wsId"
        :content-id="workflowContentId"
        :version-number="1"
        :title="humanTitle"
        :summary="articleSummary"
        :body="humanBody"
        :open="wechatOpen && !!workflowContentId"
        @close="wechatOpen = false"
      />

      <SocialStudioModal
        :workspace-id="wsId"
        :asset-id="workflowContentId"
        :platform="studioPlatform"
        :title="humanTitle"
        :summary="articleSummary"
        :body="humanBody"
        :version-number="1"
        :can-save="true"
        :open="studioOpen && !!workflowContentId"
        @close="studioOpen = false"
        @saved="app.toast('分发包已保存到资产库', 'ok')"
      />

      <BaseModal
        :open="illustrationOpen"
        title="文中信息图"
        :width="1120"
        @close="illustrationOpen = false"
      >
        <ArticleVisualWorkspace
          v-if="workflowContentId && humanBody"
          :workspace-id="wsId"
          :content-id="workflowContentId"
          :version-number="1"
          :title="humanTitle"
          :body="humanBody"
          :visible="illustrationOpen"
          @changed="illustrationRefreshKey++"
        />
      </BaseModal>
    </div>
  </div>
</template>

<style scoped>
.wf-shell { display: grid; gap: var(--s4); }
.wf-overview { padding: var(--s4-5) var(--s5); }
.wf-overview__top { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s4); }
.wf-overview__meta { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: var(--s3); color: var(--muted); font-size: var(--text-caption); }
.wf-overview__meta span { display: inline-flex; align-items: center; gap: var(--s1-5); }
.wf-overview__summary { margin: var(--s3-5) 0 var(--s2-5); color: var(--ink-2); font-size: var(--text-body-sm); line-height: 1.7; }
.wf-progress { height: 5px; overflow: hidden; border-radius: var(--r-full); background: var(--surface-2); }
.wf-progress i { display: block; height: 100%; min-width: 4px; border-radius: inherit; background: var(--accent); transition: width var(--t-base); }
.wf-gate { padding: var(--s4-5) var(--s5); border-color: var(--accent-line); background: linear-gradient(180deg, var(--accent-soft), var(--surface)); }
.wf-gate__head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s4); margin-bottom: var(--s3-5); }
.wf-gate__head h2 { margin: var(--s1) 0 var(--s1-5); font-family: var(--font-display); font-size: var(--text-title-sm); }
.wf-gate__head p { margin: 0; color: var(--ink-2); font-size: var(--text-body-sm); line-height: 1.65; }
.wf-candidates { display: grid; gap: var(--s2-5); }
.wf-candidate { display: grid; gap: var(--s2-5); padding: var(--s3-5); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.wf-candidate.is-rejected { opacity: 0.72; }
.wf-candidate__head { display: flex; align-items: flex-start; gap: var(--s3); }
.wf-candidate__head h3 { margin: var(--s1-5) 0 0; font-size: var(--text-body-lg); line-height: 1.5; }
.wf-score { min-width: 54px; text-align: right; }
.wf-score strong { display: block; font-family: var(--font-display); font-size: var(--text-title); color: var(--ink); }
.wf-score span { color: var(--muted); font-size: var(--text-micro); }
.wf-candidate__thesis { margin: 0; color: var(--ink-2); font-size: var(--text-body-sm); line-height: 1.7; }
.wf-candidate__meta { display: flex; flex-wrap: wrap; gap: var(--s1) var(--s3); color: var(--muted); font-size: var(--text-label); line-height: 1.6; }
.wf-candidate__reason { margin: 0; padding: var(--s2) var(--s2-5); border-left: 2px solid var(--line-strong); color: var(--ink-3); font-size: var(--text-caption); line-height: 1.6; }
.wf-candidate__blocked { margin: 0; color: var(--bad); font-size: var(--text-caption); }
.wf-human { display: grid; grid-template-columns: minmax(0, 1fr) 170px; gap: var(--s4); align-items: start; }
.wf-human__doc { padding: var(--s3-5); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.wf-human__actions { display: grid; gap: var(--s2); }
.wf-preview { margin: var(--s3) 0 0; max-height: 320px; overflow: auto; white-space: pre-wrap; font-family: var(--font-display); font-size: var(--text-body-sm); line-height: 1.9; color: var(--ink-2); }
.wf-preview--article { white-space: normal; max-height: 420px; padding-right: var(--s1-5); }
.wf-preview-loading { display: flex; align-items: center; gap: var(--s2); padding: var(--s5) 0; color: var(--muted); font-size: var(--text-caption); }
.wf-attention { display: grid; gap: var(--s2-5); padding: var(--s3-5); border: 1px solid var(--bad-soft); border-radius: var(--r-md); background: var(--surface); color: var(--bad); }
.wf-attention p { margin: 0; color: var(--ink-2); font-size: var(--text-body-sm); line-height: 1.7; }
.wf-layout { display: block; }
.wf-timeline { padding: var(--s4-5) var(--s5); }
.wf-section-head { display: flex; justify-content: space-between; align-items: flex-start; gap: var(--s3); margin-bottom: var(--s3); }
.wf-section-head h2 { margin: var(--s1) 0 0; font-family: var(--font-display); font-size: var(--text-lead); }
.wf-steps { display: grid; gap: var(--s1); }
.wf-step { display: flex; align-items: flex-start; gap: var(--s3); width: 100%; padding: var(--s3) var(--s2); border: 1px solid transparent; border-radius: var(--r-md); background: transparent; text-align: left; cursor: pointer; }
.wf-step:hover:not(:disabled) { border-color: var(--line); background: var(--surface-2); }
.wf-step:disabled { cursor: default; }
.wf-step.is-open { border-color: var(--accent-line); background: var(--accent-soft); }
.wf-step__num { display: inline-flex; align-items: center; justify-content: center; width: 24px; height: 24px; flex: none; color: var(--muted); }
.wf-step.is-done .wf-step__num { color: var(--ok); }
.wf-step.is-active .wf-step__num { color: var(--accent); }
.wf-step.is-failed .wf-step__num { color: var(--bad); }
.wf-step__body { display: grid; flex: 1; min-width: 0; gap: var(--s1); }
.wf-step__title { display: flex; align-items: baseline; gap: var(--s2); }
.wf-step__title strong { color: var(--ink); font-size: var(--text-body-sm); }
.wf-step__summary { color: var(--ink-2); font-size: var(--text-caption); line-height: 1.6; }
.wf-step__error { color: var(--bad); font-size: var(--text-caption); line-height: 1.5; }
.wf-step__meta { display: flex; flex-wrap: wrap; gap: var(--s2-5); color: var(--muted); font-size: var(--text-micro); }
.wf-step__tail { display: inline-flex; align-items: center; gap: var(--s1-5); flex: none; color: var(--muted); }
.wf-side { display: grid; gap: var(--s4); }
.wf-side-card { padding: var(--s4); display: grid; gap: var(--s3); }
.wf-facts { display: grid; gap: var(--s2); margin: 0; }
.wf-facts div { display: flex; justify-content: space-between; gap: var(--s2-5); border-bottom: 1px solid var(--line); padding-bottom: var(--s2); }
.wf-facts div:last-child { border-bottom: 0; padding-bottom: 0; }
.wf-facts dt { color: var(--muted); font-size: var(--text-label); }
.wf-facts dd { margin: 0; color: var(--ink-2); font-size: var(--text-label); text-align: right; word-break: break-all; }
.wf-side-note { margin: 0; font-size: var(--text-label); line-height: 1.7; }
.wf-detail-summary { display: grid; gap: var(--s2); padding: var(--s3); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface-2); }
.wf-detail-summary p { margin: 0; color: var(--ink-2); font-size: var(--text-body-sm); line-height: 1.7; }
.wf-detail-error { color: var(--bad); font-size: var(--text-caption); }
.wf-detail-block { display: grid; gap: var(--s2); }
.wf-detail-body { margin: 0; max-height: 360px; overflow: auto; white-space: pre-wrap; padding: var(--s3); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface-2); font-family: var(--font-display); font-size: var(--text-body-sm); line-height: 1.8; }
.wf-stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(100px, 1fr)); gap: var(--s2); }
.wf-stat-grid div { display: grid; gap: var(--s-half); padding: var(--s2-5); border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface); }
.wf-stat-grid strong { font-size: var(--text-lead); color: var(--ink); }
.wf-stat-grid span { color: var(--muted); font-size: var(--text-micro); }
.wf-gate-line { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); margin: 0; font-size: var(--text-caption); line-height: 1.6; }
.wf-findings { margin: 0; padding-left: var(--s4-5); color: var(--ink-2); font-size: var(--text-caption); line-height: 1.7; }
.wf-raw-details { border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface); overflow: hidden; }
.wf-raw-details summary { padding: var(--s2-5) var(--s3); cursor: pointer; color: var(--ink-2); font-size: var(--text-caption); }
.wf-raw-details pre { margin: 0; padding: var(--s2-5) var(--s3); max-height: 280px; overflow: auto; border-top: 1px solid var(--line); background: var(--surface-2); font-family: var(--font-mono); font-size: var(--text-micro); line-height: 1.6; white-space: pre-wrap; word-break: break-word; }
.wf-query { padding: var(--s2) var(--s3); border-top: 1px solid var(--line); display: grid; gap: var(--s1-5); }
.wf-query p { margin: 0; font-size: var(--text-caption); line-height: 1.6; }
.wf-doc { display: flex; justify-content: space-between; gap: var(--s2); color: var(--muted); font-size: var(--text-micro); }
.wf-stance { display: grid; gap: var(--s1-5); padding: var(--s2-5); border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface); }
.wf-stance p { margin: 0; font-size: var(--text-caption); line-height: 1.6; color: var(--ink-2); }
.wf-stance blockquote { margin: 0; padding-left: var(--s2-5); border-left: 2px solid var(--accent-line); color: var(--ink-3); font-size: var(--text-caption); line-height: 1.6; }
.wf-call { padding: var(--s2) var(--s3); border-top: 1px solid var(--line); display: grid; gap: var(--s1); }
.wf-call p { margin: 0; font-size: var(--text-micro); color: var(--muted); }
.wf-call pre { border-top: 0; padding: 0 0 var(--s1-5); max-height: 180px; }
.wf-humanize { display: flex; align-items: flex-start; gap: var(--s2-5); padding: var(--s3) var(--s4); border-color: var(--accent-line); background: var(--accent-soft); color: var(--accent); }
.wf-humanize strong { display: block; margin-top: var(--s-half); font-size: var(--text-body-sm); }
.wf-humanize p { margin: var(--s1) 0 0; color: var(--ink-2); font-size: var(--text-caption); line-height: 1.65; }
.wf-humanize.is-success { border-color: var(--ok); background: var(--ok-soft); color: var(--ok); }
.wf-humanize.is-warn { border-color: var(--warn); background: var(--warn-soft); color: var(--warn); }
.wf-humanize.is-error { border-color: var(--bad); background: var(--bad-soft); color: var(--bad); }
.spin { animation: wf-spin 1s linear infinite; }
@keyframes wf-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
@container viewport (width < 720px) {
  .wf-layout, .wf-human { grid-template-columns: 1fr; }
  .wf-overview__top { display: grid; }
  .wf-overview__meta { justify-content: flex-start; }
}
/* ---- v5 · Signal Print 覆盖：进度 2px 墨线、无渐变/无阴影、12px 字号下限 ---- */
.wf-progress { height: 2px; border-radius: 0; background: var(--rule); }
.wf-progress i { background: var(--ink); border-radius: 0; }
.wf-gate { border-color: var(--ink); background: var(--sheet-2); }
.wf-gate__head h2 { font-family: var(--font-serif); font-stretch: 112%; font-weight: var(--fw-black); }
.wf-candidate { border-color: var(--rule); background: var(--paper); }
.wf-candidate:hover { border-color: var(--ink); }
.wf-step.is-open { border-color: var(--ink); background: var(--sheet-2); }
.wf-step.is-open { box-shadow: inset 3px 0 0 var(--cinnabar); }
.wf-step__meta, .wf-doc, .wf-score span, .wf-stat-grid span, .wf-call p, .wf-facts dt, .wf-facts dd, .wf-side-note { font-size: var(--text-caption); }
.wf-raw-details pre { font-size: var(--text-caption); }
.wf-humanize { border-color: var(--ink); background: var(--sheet-2); color: var(--ink); }
.wf-humanize.is-success { border-color: var(--moss); background: var(--moss-wash); color: var(--moss); }
.wf-humanize.is-warn { border-color: var(--ochre); background: var(--ochre-wash); color: var(--ochre); }
.wf-humanize.is-error { border-color: var(--claret); background: var(--claret-wash); color: var(--claret); }
.wf-overview { border: 1px solid var(--rule); background: var(--paper); }
.wf-score strong { font-family: var(--font-mono); font-size: var(--text-title-md); font-weight: var(--fw-medium); }
/* ---- C 型工作台：左 208px 步骤栏 + 中栏正文，栏间发丝线 ---- */
.wf-timeline {
  display: grid; grid-template-columns: 208px minmax(0, 1fr); column-gap: var(--s9); align-items: start;
  border: 0; background: transparent; padding: 0;
}
.wf-timeline > .wf-section-head { grid-column: 1 / -1; }
.wf-steps { position: sticky; top: 8px; display: flex; flex-direction: column; gap: 0; border-top: 1px solid var(--rule); }
.wf-step {
  display: grid; grid-template-columns: 26px minmax(0, 1fr); align-items: start; gap: var(--s2);
  padding: var(--s3) var(--s2-5) var(--s3) var(--s3); border: 0; border-bottom: 1px solid var(--rule); border-radius: 0; background: transparent;
}
.wf-step:hover:not(:disabled) { background: var(--sheet-2); border-color: var(--rule); }
.wf-step.is-open { background: var(--sheet-2); box-shadow: inset 3px 0 0 var(--cinnabar); border-color: var(--rule); }
.wf-step__num { width: 22px; height: 22px; justify-content: flex-start; color: var(--ink-3); }
.wf-step.is-done .wf-step__num { color: var(--ink); }
.wf-step.is-active .wf-step__num { color: var(--cinnabar); }
.wf-step.is-failed .wf-step__num { color: var(--claret); }
.wf-step__title strong { font-size: var(--text-body-lg); font-weight: var(--fw-semibold); }
.wf-step__summary { font-size: var(--text-sub); line-height: 1.55; color: var(--ink-3); }
.wf-timeline > .col { min-width: 0; max-width: 720px; }
.wf-detail-summary { border: 0; border-left: 2px solid var(--rule-strong); border-radius: 0; background: transparent; padding: var(--s-half) 0 var(--s-half) var(--s3-5); }
.wf-detail-body { border-radius: 0; background: var(--paper); }
.wf-stat-grid div { border-radius: 0; background: var(--paper); }
.wf-stance { border-radius: 0; background: var(--paper); }
@container viewport (width < 960px) {
  .wf-timeline { grid-template-columns: 1fr; }
  .wf-steps { position: static; }
}

/* C 型工作台：中栏步骤详情（原位显示，不再弹抽屉） */
.wf-detail-pane { min-width: 0; max-width: 720px; }
.wf-detail-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s3); padding-bottom: var(--s2-5); margin-bottom: var(--s3-5); border-bottom: 1px solid var(--ink); }
.wf-detail-head h2 { margin-top: var(--s1-5); font-family: var(--font-serif); font-stretch: 112%; font-size: var(--text-title); line-height: 1.3; font-weight: var(--fw-black); letter-spacing: -0.015em; color: var(--ink); }
/* 步骤栏更紧凑：序号 + 步骤名 + 状态词（状态词用文字，不占芯片） */
.wf-step { padding: var(--s2-5) var(--s2) var(--s2-5) var(--s3); }
.wf-step__summary { display: -webkit-box; -webkit-line-clamp: 1; -webkit-box-orient: vertical; overflow: hidden; }
.wf-step__tail { display: none; }
.wf-step__meta { font-size: var(--text-label); }.wf-detail-summary .chip { justify-self: start; }</style>
