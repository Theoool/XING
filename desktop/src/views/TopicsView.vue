<script setup lang="ts">
import { ArrowRight, Check, CircleDashed, Lightbulb, Loader2, RefreshCw, RotateCcw, Sparkles, Trash2, TriangleAlert, X } from 'lucide-vue-next'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { waitForTask } from '@/api'
import { getActiveStrategy, type Strategy } from '@/api/operations'
import {
  getTopic,
  createTopicResearch,
  getTopicChain,
  getTopicReadiness,
  listTopics,
  recommendTopics,
  deleteTopic,
  rejectTopic,
  retryTopicChain,
  selectTopic,
  type ChainStatus,
  type Topic,
  type TopicReadiness,
  type TopicRecommendation,
} from '@/api/topics'
import { getQueueStatus, getTaskTrail, type TaskTrace } from '@/api/skills-tasks'
import BaseModal from '@/components/BaseModal.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import PageHead from '@/components/PageHead.vue'
import StatusChip from '@/components/StatusChip.vue'
import { fullDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

const topics = ref<Topic[]>([])
const recommendations = ref<TopicRecommendation[]>([])
const selected = ref<Topic | null>(null)
const chain = ref<ChainStatus | null>(null)
const readiness = ref<TopicReadiness | null>(null)
const strategy = ref<Strategy | null>(null)
const loading = ref(true)
const busy = ref('')
const tab = ref<'recommended' | 'all' | 'selected'>('recommended')
const selectOpen = ref(false)
const rejectOpen = ref(false)
const selectForm = ref({ option: '', rationale: '' })
const rejectReason = ref('')
const trailOpen = ref(false)
const trail = ref<TaskTrace | null>(null)
const researchOpen = ref(false)
const researchBusy = ref(false)
const prepareOpen = ref(false)
const prepareBusy = ref(false)
const prepareStatus = ref('')
const researchForm = ref({ direction: '' })

let chainTimer: ReturnType<typeof setInterval> | null = null

const canWrite = computed(() => app.currentWorkspace?.permissions?.includes('topic:write') || app.currentWorkspace?.role === 'OWNER')
const visibleTopics = computed(() => {
  if (tab.value === 'recommended') {
    const merged = new Map<string, Topic>()
    for (const row of recommendations.value) merged.set(row.id, row)
    for (const row of topics.value) {
      if (row.status === 'RECOMMENDED' || row.status === 'CANDIDATE') merged.set(row.id, row)
    }
    return [...merged.values()].sort((a, b) => {
      const aRank = a.status === 'RECOMMENDED' ? 1 : 0
      const bRank = b.status === 'RECOMMENDED' ? 1 : 0
      if (aRank !== bRank) return bRank - aRank
      return ('overall_score' in b ? (b as TopicRecommendation).overall_score : 0) -
        ('overall_score' in a ? (a as TopicRecommendation).overall_score : 0)
    })
  }
  if (tab.value === 'selected') return topics.value.filter((t) => t.status === 'SELECTED')
  return topics.value
})
const isSelectableTopic = computed(() => !!selected.value && ['CANDIDATE', 'RECOMMENDED'].includes(selected.value.status))
// 必须先「选定」：选题的 thesis/立场是创作台的唯一依据，绕过它会退化成
// 「拿一句标题重新出题」——那正是语义跑偏的源头。
const canStartWriting = computed(() => selected.value?.status === 'SELECTED')
const blockedLabel = (reason: string | null | undefined) => {
  switch (reason) {
    case 'OPINION_PENDING': return '等待舆论检测完成'
    case 'OPINION_FAILED': return '舆论检测失败，需要重跑'
    case 'OPINION_UNGROUNDED': return '舆论检测未通过'
    case 'TOPIC_NOT_SELECTABLE': return '当前状态不可选定'
    default: return reason || ''
  }
}
// 能不能点「选定」只问 readiness。chain 的 can_select 是同一份判定的展示面，
// 留作兜底（readiness 拉失败时），但不再作为主依据：两个来源会漂移。
const canSelectNow = computed(() => readiness.value?.can_select ?? chain.value?.can_select ?? false)
const selectBlockReason = computed(
  () => readiness.value?.reason ?? chain.value?.select_blocked_reason ?? null,
)
const selectBlockDetail = computed(
  () =>
    readiness.value?.reason_detail
    ?? chain.value?.select_blocked_detail
    ?? blockedLabel(selectBlockReason.value),
)
// 缺口（可以选、但选了会写虚）与拦截是两件事：前者提示，后者禁用。
const selectGaps = computed(
  () => readiness.value?.missing_details ?? chain.value?.select_gap_details ?? [],
)
// 热点候选：来自事件、且没有任何简报内容。这类题只有「用这个事件调研」才有救，
// 拿标题去重新展开等于把事件丢了，只剩一句二手转述。
const isHotspotCandidate = computed(() => {
  if (!selected.value?.primary_event_id) return false
  if (readiness.value) return readiness.value.stage === null
  return !selected.value.brief
})
const chainActive = computed(() => !!chain.value && ['EXPANDING', 'CHECKING', 'SCORING', 'DEEPENING', 'WRITING', 'REVIEWING'].includes(chain.value.phase))
const phaseLabel: Record<string, string> = {
  EXPANDING: '展开候选',
  CHECKING: '抽取立场',
  SCORING: '战略评分',
  AWAITING_SELECTION: '等待人选',
  DEEPENING: '深入',
  WRITING: '写作',
  REVIEWING: '审核',
  DONE: '完成',
  FAILED: '失败',
  REJECTED: '已拒绝',
}
const stepTone = (status: string) => {
  if (['DONE', 'SKIPPED'].includes(status)) return 'ok'
  if (['FAILED', 'CANCELLED'].includes(status)) return 'bad'
  if (['RUNNING', 'RETRYING', 'QUEUED', 'WAITING'].includes(status)) return 'warn'
  return 'plain'
}

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    const [list, rec, active] = await Promise.all([
      listTopics(wsId, { limit: 60 }).catch(() => []),
      recommendTopics(wsId, { limit: 20 }).catch(() => []),
      getActiveStrategy(wsId).catch(() => null),
    ])
    topics.value = list
    recommendations.value = rec
    strategy.value = active
    const id = typeof route.params.id === 'string' ? route.params.id : ''
    if (id) await openTopic(id)
    else if (!selected.value && list[0]) await openTopic(list[0].id)
  } finally { loading.value = false }
}

async function openTopic(id: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  if (route.params.id !== id) await router.replace(`/topics/${id}`)
  selected.value = await getTopic(wsId, id).catch(() => null)
  // 闸门与链路并行取：前者决定按钮，后者决定进度条。串行会让按钮慢半拍亮起来，
  // 而「看得见、点不了」正是这次要修的东西。
  const [status, ready] = await Promise.all([
    getTopicChain(wsId, id).catch(() => null),
    getTopicReadiness(wsId, id).catch(() => null),
  ])
  chain.value = status
  readiness.value = ready
  if (chainActive.value) startPolling(id)
  else stopPolling()
}

function startPolling(id: string) {
  if (chainTimer) return
  chainTimer = setInterval(async () => {
    if (!app.currentWorkspaceId || !chainActive.value) { stopPolling(); return }
    chain.value = await getTopicChain(app.currentWorkspaceId, id).catch(() => chain.value)
    // 相位推进后闸门结论可能刚变（检测完成）。只在结论不一样时才多问一次，
    // 避免每 4 秒都为一个不常变的判断多打一次接口。
    const chainSays = chain.value?.can_select ?? false
    if (!readiness.value || readiness.value.can_select !== chainSays) {
      readiness.value = await getTopicReadiness(app.currentWorkspaceId, id).catch(() => readiness.value)
    }
  }, 4000)
}

function stopPolling() {
  if (chainTimer) { clearInterval(chainTimer); chainTimer = null }
}

async function startResearch() {
  if (!researchForm.value.direction.trim() || !app.currentWorkspaceId) return
  researchBusy.value = true
  try {
    const queue = await getQueueStatus(app.currentWorkspaceId).catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    const ref = await createTopicResearch(app.currentWorkspaceId, {
      seed_type: 'direction',
      direction: researchForm.value.direction.trim(),
    })
    // 任务已入队，表单没有继续存在的理由：关掉它，进度交给页面上的链路状态。
    researchOpen.value = false
    researchForm.value.direction = ''
    const done = await waitForTask(app.currentWorkspaceId, ref.task_id, () => undefined, 1500, 240_000)
    if (done.status === 'FAILED') throw new Error(done.error?.message ?? '调研任务失败')
    const ids = Array.isArray(done.output?.topic_ids) ? done.output.topic_ids as string[] : []
    await load()
    if (ids[0]) await openTopic(ids[0])
    app.toast('调研完成，已生成选题候选', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '调研失败；检查 worker 是否在线', 'bad') }
  finally { researchBusy.value = false }
}

async function refreshRecommendations() {
  if (!app.currentWorkspaceId) return
  busy.value = 'recommend'
  try {
    recommendations.value = await recommendTopics(app.currentWorkspaceId, { limit: 20 })
    app.toast(`已推荐 ${recommendations.value.length} 条选题`, 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '推荐失败', 'bad') }
  finally { busy.value = '' }
}

function openSelect() {
  if (!selected.value) return
  if (!canSelectNow.value) {
    // 以前这里静默地改开「补做调研」弹窗，看起来像点击没反应。
    // 现在先说清为什么不能选定，再给补救入口。
    const reason = blockedLabel(selectBlockReason.value)
    const detail = selectBlockDetail.value ? `：${selectBlockDetail.value}` : ''
    app.toast(`${reason}${detail}`, 'plain')
    prepareOpen.value = true
    return
  }
  selectForm.value = { option: selected.value.title, rationale: '' }
  selectOpen.value = true
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

function friendlyError(message: string): string {
  if (/inappropriate content|data_inspection|content policy/i.test(message)) {
    return '模型侧内容审核拦截：请换一个更中性的方向或标题再试'
  }
  if (/检索请求失败|search.*fail/i.test(message)) {
    return '检索服务暂时不可用，稍后重试或换一个方向'
  }
  if (/OPINION_TOO_THIN|舆论样本不足/i.test(message)) {
    return '这个方向的公开讨论太少，舆论样本不足；换一个更具体、争议更充分的方向'
  }
  if (/NO_STANCE_POOL|立场池/i.test(message)) {
    return '这批候选没有形成立场池，换一个方向重新调研'
  }
  return message
}

async function prepareTopic() {
  const wsId = app.currentWorkspaceId
  if (!wsId || !selected.value || prepareBusy.value) return
  const originalTitle = selected.value.title
  // 有事件就按事件调研：事件带着原始标题、来源、时间，检索能落到原文；
  // 按标题重新展开等于把这条事件降级成一句二手转述，证据质量差一个量级。
  const eventId = selected.value.primary_event_id
  prepareBusy.value = true
  prepareStatus.value = '正在创建调研任务…'
  try {
    const ref = await createTopicResearch(
      wsId,
      eventId
        ? { seed_type: 'event', event_id: eventId }
        : { seed_type: 'direction', direction: originalTitle },
    )
    // 任务一旦入队就关掉弹窗：继续等在这里只会让人以为界面卡死。
    prepareOpen.value = false
    app.toast('调研已开始，展开候选与舆论检测在后台执行', 'plain')

    const done = await waitForTask(
      wsId,
      ref.task_id,
      (task) => {
        prepareStatus.value =
          task.status === 'RETRYING'
            ? '模型调用失败，正在自动重试…'
            : task.status === 'RUNNING'
              ? '正在展开候选、抽取立场…'
              : '正在收尾…'
      },
      1500,
      240_000,
    )
    if (done.status === 'FAILED') {
      throw new Error(done.error?.message ?? '调研任务失败')
    }
    prepareStatus.value = '调研完成，正在等待舆论检测…'
    const ids = Array.isArray(done.output?.topic_ids) ? done.output.topic_ids as string[] : []
    await load()
    const targetId = ids[0] || selected.value.id
    await openTopic(targetId)

    let ready = false
    for (let i = 0; i < 30; i++) {
      // 直接问闸门：can_select 为真才自动弹选定框。用链路状态去推会在
      // 「检测刚完成、相位还没刷新」的那几秒里误判。
      const current = await getTopicReadiness(wsId, targetId).catch(() => null)
      if (current) readiness.value = current
      if (current?.can_select) {
        ready = true
        break
      }
      await sleep(2000)
    }
    if (ready) {
      selectForm.value = {
        option: selected.value?.title || originalTitle,
        rationale: eventId ? '用这条热点事件补做调研后选定' : '用同一方向补做调研后选定',
      }
      selectOpen.value = true
      app.toast('舆论检测已通过，可以选定', 'ok')
    } else {
      app.toast('调研已完成，舆论检测仍在后台运行；稍后刷新再选定', 'plain')
    }
  } catch (e) {
    const message = e instanceof Error ? e.message : '补做调研失败'
    app.toast(friendlyError(message), 'bad')
  } finally {
    prepareBusy.value = false
    prepareStatus.value = ''
  }
}

async function doSelect() {
  if (!selected.value) return
  busy.value = 'select'
  try {
    const updated = await selectTopic(app.currentWorkspaceId, selected.value.id, {
      selected_option: selectForm.value.option || undefined,
      rationale: selectForm.value.rationale || undefined,
    })
    selected.value = updated
    selectOpen.value = false
    chain.value = await getTopicChain(app.currentWorkspaceId, updated.id).catch(() => chain.value)
    startPolling(updated.id)
    app.toast('已选定选题，链路继续推进', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '选定失败', 'bad') }
  finally { busy.value = '' }
}

async function doReject() {
  if (!selected.value) return
  busy.value = 'reject'
  try {
    selected.value = await rejectTopic(app.currentWorkspaceId, selected.value.id, { reason: rejectReason.value || undefined })
    rejectOpen.value = false
    rejectReason.value = ''
    app.toast('已拒绝选题', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '拒绝失败', 'bad') }
  finally { busy.value = '' }
}

async function retry(step: 'deepen' | 'write' | 'review') {
  if (!selected.value) return
  busy.value = `retry-${step}`
  try {
    chain.value = await retryTopicChain(app.currentWorkspaceId, selected.value.id, step)
    startPolling(selected.value.id)
    app.toast('已重新排产', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '重试失败', 'bad') }
  finally { busy.value = '' }
}

const topicToDelete = ref<Topic | null>(null)

function askDeleteTopic(row: Topic) {
  topicToDelete.value = row
}

async function confirmDeleteTopic() {
  const row = topicToDelete.value
  if (!row) return
  try {
    await deleteTopic(app.currentWorkspaceId, row.id)
    topics.value = topics.value.filter((item) => item.id !== row.id)
    if (selected.value?.id === row.id) selected.value = topics.value[0] ?? null
    app.toast('选题已删除', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '删除失败', 'bad')
  }
}

function startWriting() {
  if (!selected.value) return
  if (selected.value.status !== 'SELECTED') {
    app.toast('先选定这条选题，再开创作', 'bad')
    return
  }
  void router.push({ path: '/studio', query: { new: '1', goal: selected.value.title, topic: selected.value.id } })
}

async function openTrail() {
  if (!selected.value?.seed_task_id || !app.currentWorkspaceId) return
  trailOpen.value = true
  trail.value = await getTaskTrail(app.currentWorkspaceId, selected.value.seed_task_id).catch(() => null)
}

onMounted(load)
onBeforeUnmount(stopPolling)
watch(() => route.params.id, (id) => { if (typeof id === 'string' && id) void openTopic(id) })
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead eyebrow="选题流水线" title="先判断值不值得写，再动笔" sub="推荐来自事件、战略相关性与素材完备度；链路状态由后端七环派生，不靠前端猜任务。">
        <template #actions>
          <span v-if="prepareBusy" class="chip chip--info">{{ prepareStatus || '调研中…' }}</span>
          <button class="btn" :disabled="!canWrite" @click="researchOpen = true"><Sparkles :size="14" />新建调研</button>
          <button class="btn" :disabled="busy === 'recommend'" @click="refreshRecommendations">
            <RefreshCw :size="14" :class="{ spin: busy === 'recommend' }" />重新推荐
          </button>
          <button v-if="!strategy" class="btn btn--primary" @click="router.push('/operations?tab=strategy')">
            <Sparkles :size="14" />先建战略
          </button>
        </template>
      </PageHead>

      <div class="topic-layout">
        <aside class="topic-list card">
          <div class="segmented" style="margin: 12px">
            <button class="segmented__item" :class="{ 'is-active': tab === 'recommended' }" @click="tab = 'recommended'">推荐</button>
            <button class="segmented__item" :class="{ 'is-active': tab === 'all' }" @click="tab = 'all'">全部</button>
            <button class="segmented__item" :class="{ 'is-active': tab === 'selected' }" @click="tab = 'selected'">已选定</button>
          </div>
          <div v-if="loading" class="col gap-2" style="padding: 12px">
            <div v-for="i in 5" :key="i" class="skeleton" style="height: 58px" />
          </div>
          <EmptyState v-else-if="!visibleTopics.length" title="还没有选题" body="先添加 RSS 源或手动采集事件，再重新推荐。">
            <template #icon><Lightbulb :size="18" /></template>
          </EmptyState>
          <div
            v-for="t in visibleTopics"
            v-else
            :key="t.id"
            class="topic-row"
            :class="{ 'is-on': selected?.id === t.id }"
            role="button"
            tabindex="0"
            @click="openTopic(t.id)"
            @keydown.enter="openTopic(t.id)"
          >
            <div class="row gap-2">
              <span class="mono muted">{{ 'overall_score' in t ? Math.round((t as TopicRecommendation).overall_score * 100) : '—' }}</span>
              <span class="spacer" />
              <StatusChip :status="t.status" />
            </div>
            <span class="topic-row__title clamp-2">{{ t.title }}</span>
            <span class="topic-row__desc clamp-2">{{ t.description || '暂无描述' }}</span>
            <button
              v-if="t.status !== 'SELECTED' && t.status !== 'USED'"
              class="topic-row__del"
              title="删除这条选题"
              @click.stop="askDeleteTopic(t)"
            >
              <Trash2 :size="12" />
            </button>
          </div>
        </aside>

        <section class="topic-detail card">
          <template v-if="selected">
            <div class="row gap-2">
              <span class="eyebrow">选题详情</span>
              <span class="spacer" />
              <StatusChip :status="selected.status" />
            </div>
            <h2 class="display topic-detail__title">{{ selected.title }}</h2>
            <p class="topic-detail__desc">{{ selected.description || '暂无描述' }}</p>

            <div class="score-grid">
              <div><span class="mono">{{ selected.trend_score == null ? '—' : Math.round(selected.trend_score * 100) }}</span><em>趋势</em></div>
              <div><span class="mono">{{ selected.relevance_score == null ? '—' : Math.round(selected.relevance_score * 100) }}</span><em>相关性</em></div>
              <div><span class="mono">{{ selected.potential_score == null ? '—' : Math.round(selected.potential_score * 100) }}</span><em>潜力</em></div>
              <div><span class="mono">{{ selected.risk_score == null ? '—' : Math.round(selected.risk_score * 100) }}</span><em>风险</em></div>
            </div>

            <div class="section" style="margin-top: var(--s5)">
              <div class="section__head"><span class="section__title">推荐依据</span></div>
              <p class="muted" style="font-size: var(--text-sm); line-height: 1.7">
                发现于 {{ fullDate(selected.discovered_at) }}。建议先看七环，再到取证轨迹确认「这个切面凭什么成立」。
              </p>
              <div v-if="selectGaps.length" class="col gap-2" style="margin-top: 10px">
                <span class="eyebrow">还差这些</span>
                <div class="row gap-2" style="flex-wrap: wrap">
                  <span v-for="gap in selectGaps" :key="gap" class="chip chip--warn">{{ gap }}</span>
                </div>
              </div>
              <div class="row gap-2" style="margin-top: 10px; flex-wrap: wrap">
                <button
                  v-if="isHotspotCandidate && canWrite"
                  class="btn btn--sm btn--primary"
                  :disabled="prepareBusy"
                  @click="prepareOpen = true"
                >
                  <Sparkles :size="13" />用这条热点做调研
                </button>
                <button v-if="selected.seed_task_id" class="btn btn--sm" @click="openTrail">查看取证轨迹</button>
                <button
                  class="btn btn--sm"
                  :disabled="!canStartWriting"
                  :title="canStartWriting ? '' : '先在下方点「选定这条」，再开创作'"
                  @click="startWriting"
                >
                  从这条选题开创作 <ArrowRight :size="13" />
                </button>
              </div>
            </div>

            <div class="doc__actions" style="margin-top: auto">
              <button class="btn btn--primary" :disabled="!canWrite || !isSelectableTopic || !!busy" @click="openSelect">
                <Check :size="14" />{{ selected?.status === 'SELECTED' ? '已选定' : '选定这条' }}
              </button>
              <button class="btn btn--ghost" :disabled="!canWrite || !!busy" @click="rejectOpen = true">
                <X :size="14" />拒绝
              </button>
              <span v-if="selectBlockDetail" class="mono muted">{{ selectBlockDetail }}</span>
            </div>
          </template>
          <EmptyState v-else title="选一条选题" body="左侧点开任意候选，这里显示评分、链路与下一步。">
            <template #icon><Lightbulb :size="18" /></template>
          </EmptyState>
        </section>

        <aside class="chain-panel card">
          <div class="row gap-2">
            <span class="section__title">七环链路</span>
            <span class="spacer" />
            <span v-if="chain" class="chip chip--plain">{{ phaseLabel[chain.phase] ?? chain.phase }}</span>
          </div>
          <div v-if="chain?.workers_online === 0" class="inline-warn" style="margin: 12px 0">
            <TriangleAlert :size="14" />
            <span>没有 worker 在线，WAITING 任务不会自己前进。</span>
          </div>
          <div v-if="chain" class="chain">
            <div v-for="step in chain.steps" :key="step.key" class="chain-step">
              <span class="chain-step__dot" :class="`is-${stepTone(step.status)}`" />
              <div class="grow">
                <span class="chain-step__label">{{ step.label }}</span>
                <span class="chain-step__meta">{{ step.status }}<template v-if="step.waiting_s != null"> · 已等 {{ step.waiting_s }}s</template></span>
              </div>
              <button v-if="step.retryable" class="link" :disabled="!!busy" @click="retry(step.key as 'deepen' | 'write' | 'review')">
                <RotateCcw :size="12" />重试
              </button>
            </div>
          </div>
          <EmptyState v-else title="还没有链路" body="选定或推荐一条选题后，这里会显示七环进度。">
            <template #icon><CircleDashed :size="18" /></template>
          </EmptyState>
          <div v-if="chain?.review" class="review-box">
            <div class="row gap-2"><span class="section__title">审核结果</span><span class="spacer" /><span class="mono">{{ chain.review.verdict }} {{ Math.round(chain.review.score * 100) }}</span></div>
            <p v-for="issue in chain.review.issues" :key="issue">{{ issue }}</p>
          </div>
        </aside>
      </div>
    </div>

    <BaseModal :open="selectOpen" title="选定选题" subtitle="选定会写一条决策记录，并绑定当前生效战略版本。" :width="520" @close="selectOpen = false">
      <div class="col gap-4">
        <div class="field"><label class="field__label">选定选项</label><input v-model="selectForm.option" class="input" /></div>
        <div class="field"><label class="field__label">理由</label><textarea v-model="selectForm.rationale" class="textarea" rows="4" placeholder="为什么这条值得写？" /></div>
      </div>
      <template #footer>
        <button class="btn" @click="selectOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="busy === 'select'" @click="doSelect">
          <Loader2 v-if="busy === 'select'" :size="14" class="spin" /><Check v-else :size="14" />确认选定
        </button>
      </template>
    </BaseModal>

    <BaseModal
      :open="prepareOpen"
      :title="isHotspotCandidate ? '这条热点还没做过调研' : '这条选题还没完成舆论检测'"
      :subtitle="isHotspotCandidate ? '它现在只有标题和摘要，选定闸门不会放行。' : '选定前必须先跑一次调研与立场检测。'"
      :width="560"
      @close="prepareOpen = false"
    >
      <div class="col gap-4">
        <p style="line-height: 1.8">
          <template v-if="isHotspotCandidate">
            这条候选来自热点发现，没有简报、没有立场池 —— 它是一条线索，不是一个可以写的判断。
            用原始事件补做一次调研会走完展开 → 舆论检测；完成后会生成一条证据齐备的候选，
            并自动打开选定弹窗。
          </template>
          <template v-else>
            这条候选的调研还不完整，后端的「选定」闸门不会放行。
            可以用它的标题作为方向补做一次调研；生成的新候选会走完展开 → 舆论检测，然后自动打开选定弹窗。
          </template>
        </p>
        <div v-if="selectBlockDetail" class="chip chip--warn" style="align-self: flex-start">
          {{ selectBlockDetail }}
        </div>
        <div v-if="selectGaps.length" class="col gap-2">
          <span class="eyebrow">缺口</span>
          <span v-for="gap in selectGaps" :key="gap" class="muted" style="font-size: var(--text-sm)">· {{ gap }}</span>
        </div>
        <div class="mono muted">
          {{ selected?.primary_event_id ? '事件：' : '方向：' }}{{ selected?.title }}
        </div>
      </div>
      <template #footer>
        <button class="btn" :disabled="prepareBusy" @click="prepareOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="prepareBusy" @click="prepareTopic">
          <Loader2 v-if="prepareBusy" :size="14" class="spin" /><Sparkles v-else :size="14" />
          {{ prepareBusy ? '调研与检测中…' : isHotspotCandidate ? '用这条事件调研' : '用标题补做调研' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="rejectOpen" title="拒绝选题" subtitle="拒绝原因会帮助下一轮推荐避开同类候选。" :width="500" @close="rejectOpen = false">
      <textarea v-model="rejectReason" class="textarea" rows="5" placeholder="例如：材料不够、角度太泛、不是我的选题" />
      <template #footer>
        <button class="btn" @click="rejectOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="busy === 'reject'" @click="doReject">确认拒绝</button>
      </template>
    </BaseModal>

    <BaseModal :open="trailOpen" title="取证轨迹" subtitle="规划、检索、立场与模型步骤。" :width="760" @close="trailOpen = false">
      <div v-if="!trail" class="empty" style="padding: var(--s8)"><Loader2 :size="18" class="spin" /><span>正在读取轨迹…</span></div>
      <div v-else class="col gap-4">
        <div class="score-grid">
          <div><span class="mono">{{ trail.summary.query_count }}</span><em>查询</em></div>
          <div><span class="mono">{{ trail.summary.doc_count }}</span><em>材料</em></div>
          <div><span class="mono">{{ trail.summary.kept_count }}</span><em>保留</em></div>
          <div><span class="mono">{{ trail.summary.stance_count }}</span><em>立场</em></div>
        </div>
        <div class="row gap-2" style="flex-wrap: wrap">
          <span class="chip chip--plain">UGC 占比 {{ Math.round((trail.summary.ugc_ratio ?? 0) * 100) }}%</span>
          <span v-for="(count, kind) in trail.summary.source_mix" :key="kind" class="chip chip--plain">{{ kind }} {{ count }}</span>
        </div>
        <div v-for="round in trail.rounds" :key="round.round" class="section">
          <div class="section__head"><span class="section__title">第 {{ round.round }} 轮</span><span class="mono muted">{{ round.query_count }} 查询 · {{ round.new_count }} 新增</span></div>
          <div v-for="q in round.queries" :key="q.seq" class="trail-query">
            <span class="mono">{{ q.layer }}</span><span class="grow">{{ q.query }}</span><span class="mono muted">{{ q.status }} · {{ q.new_count }}/{{ q.result_count }}</span>
          </div>
          <div v-for="doc in round.queries.flatMap((q) => q.docs).slice(0, 8)" :key="doc.rank + doc.title" class="trail-doc">
            <span class="chip chip--plain">{{ doc.source_kind }}</span>
            <span class="truncate grow">{{ doc.title }}</span>
            <span class="mono muted">{{ doc.domain || '—' }}</span>
            <span class="mono" :style="{ color: doc.kept ? 'var(--ok)' : 'var(--bad)' }">{{ doc.kept ? '保留' : doc.drop_reason || '丢弃' }}</span>
          </div>
        </div>
        <div v-if="trail.stances.length" class="section">
          <div class="section__head"><span class="section__title">抽出的立场</span></div>
          <div v-for="s in trail.stances" :key="s.id" class="trail-stance">
            <span class="chip chip--plain">{{ s.camp }}</span><strong>{{ s.claim }}</strong><p>「{{ s.quote }}」</p>
          </div>
        </div>
      </div>
    </BaseModal>

    <ConfirmDialog
      :open="topicToDelete !== null"
      title="删除这条选题"
      :body="`「${topicToDelete?.title ?? ''}」会从选题池移除。已经选定并在写作中的选题不能删——先处理它对应的资产。`"
      confirm-text="删除选题"
      danger
      :on-confirm="confirmDeleteTopic"
      @close="topicToDelete = null"
    />

    <BaseModal :open="researchOpen" title="新建选题调研" subtitle="会检索媒体层与社媒讨论层；社媒层包含微博、知乎、小红书、豆瓣、贴吧、V2EX、B站、虎扑、X、Reddit。" :width="560" @close="researchOpen = false">
      <div class="col gap-4">
        <div class="field">
          <label class="field__label">想调研的方向</label>
          <textarea v-model="researchForm.direction" class="textarea" rows="5" placeholder="例如：AI 功能采用率低，团队为什么还在优化准确率" />
          <span class="field__hint">调研会先搜索公开材料与社媒讨论，再生成带来源的选题候选。需要 worker 在线。</span>
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="researchOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="researchBusy || !researchForm.direction.trim()" @click="startResearch">
          <Loader2 v-if="researchBusy" :size="14" class="spin" />{{ researchBusy ? '正在检索与抽取…' : '开始调研' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.topic-layout { display: grid; grid-template-columns: 280px minmax(0, 1fr) 320px; gap: var(--s4); align-items: stretch; min-height: 0; }
.topic-list, .topic-detail, .chain-panel { min-height: 620px; max-height: calc(100vh - 210px); overflow: auto; }
.topic-list { padding-bottom: 8px; }
.topic-row { display: flex; flex-direction: column; gap: 5px; width: 100%; padding: 11px 14px; text-align: left; border: 0; border-top: 1px solid var(--line); background: transparent; cursor: pointer; }
.topic-row:hover, .topic-row.is-on { background: var(--surface-2); }
.topic-row__title { font-size: var(--text-sm); color: var(--ink); }
.topic-row__desc { font-size: var(--text-2xs); line-height: 1.55; color: var(--muted); }
.topic-detail { display: flex; flex-direction: column; padding: var(--s5); }
.topic-detail__title { font-size: clamp(24px, 2.4vw, 34px); line-height: 1.2; margin-top: 14px; }
.topic-detail__desc { margin-top: 10px; font-size: var(--text-sm); line-height: 1.75; color: var(--ink-2); }
.score-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: var(--s5); }
.score-grid > div { padding: 9px; border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface-2); }
.score-grid span { display: block; font-size: var(--text-lg); }
.score-grid em { display: block; margin-top: 2px; font-style: normal; font-size: var(--text-2xs); color: var(--muted); }
.chain-panel { padding: var(--s4); }
.chain { display: flex; flex-direction: column; gap: 0; margin-top: 14px; }
.chain-step { display: flex; align-items: center; gap: 9px; padding: 9px 0; border-bottom: 1px solid var(--line); }
.chain-step__dot { width: 7px; height: 7px; border-radius: 50%; background: var(--line-strong); flex: none; }
.chain-step__dot.is-ok { background: var(--ok); }
.chain-step__dot.is-bad { background: var(--bad); }
.chain-step__dot.is-warn { background: var(--warn); animation: pulse-dot 1.2s infinite; }
.chain-step__label { display: block; font-size: var(--text-xs); color: var(--ink); }
.chain-step__meta { display: block; margin-top: 2px; font-family: var(--font-mono); font-size: var(--text-2xs); color: var(--muted); }
.review-box { margin-top: 14px; padding: 10px; border-radius: var(--r-sm); background: var(--surface-2); font-size: var(--text-xs); }
.review-box p { margin-top: 5px; color: var(--ink-2); }
.trail-query { display: flex; gap: 8px; align-items: center; padding: 7px 0; border-bottom: 1px solid var(--line); font-size: var(--text-xs); }
.trail-stance { padding: 9px 0; border-bottom: 1px solid var(--line); font-size: var(--text-xs); }
.trail-stance p { margin-top: 4px; color: var(--ink-3); }
@keyframes pulse-dot { 50% { opacity: .3; } }
@media (max-width: 1200px) { .topic-layout { grid-template-columns: 240px minmax(0, 1fr); } .chain-panel { grid-column: 1 / -1; min-height: 0; } }


.trail-doc {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-2xs);
}

</style>
