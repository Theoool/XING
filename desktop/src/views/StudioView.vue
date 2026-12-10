<script setup lang="ts">
import {
  ArrowRight,
  BookOpen,
  CheckCheck,
  ChevronRight,
  CircleAlert,
  CircleDashed,
  FileText,
  Layers,
  ListChecks,
  Loader2,
  PenLine,
  Plus,
  Quote,
  RefreshCw,
  Sparkles,
  Target,
  Trash2,
  TriangleAlert,
  Wand2,
} from 'lucide-vue-next'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  cancelTask,
  createCreativeBrief,
  createCreativeSession,
  deleteCreativeIdea,
  deleteCreativeSession,
  demoEvidence,
  detachVariant,
  extractAtoms,
  enqueueDraft,
  errorMessage,
  fetchBriefForIdea,
  fetchDraftByAsset,
  fetchIdeas,
  fetchSession,
  fetchSessions,
  fetchSignals,
  fetchVariants,
  generateIdeas,
  listAssets,
  mineSession,
  previewScope,
  selectIdea,
  updateBrief,
  waitForTask,
} from '@/api'
import type { Asset, Brief, CreativeSignal, Draft, Idea, Session, Task } from '@/api/types'
import { getQueueStatus, listTasks } from '@/api/skills-tasks'
import { getTopic } from '@/api/topics'
import BaseModal from '@/components/BaseModal.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import MeterBar from '@/components/MeterBar.vue'
import StatusChip from '@/components/StatusChip.vue'
import { IDEA_TYPE_LABEL, SIGNAL_LABEL, relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

type Stage = 'idea' | 'brief' | 'draft' | 'check' | 'variant'

const stages: { key: Stage; label: string; hint: string }[] = [
  { key: 'idea', label: '选题', hint: '从资产里挖出的候选' },
  { key: 'brief', label: '简报', hint: '结构、证据与缺口' },
  { key: 'draft', label: '初稿', hint: '落为新资产的正文' },
  { key: 'check', label: '事实检查', hint: '有无母文没有的事实' },
  { key: 'variant', label: '变体', hint: '同源派生，可脱钩' },
]

const sessions = ref<Session[]>([])
const ideas = ref<Idea[]>([])
const signals = ref<CreativeSignal[]>([])
const signalsOpen = ref(false)
const assets = ref<Asset[]>([])
const brief = ref<Brief | null>(null)
/** 可编辑副本。保存前一切改动都只在这里，界面因此能回答「有没有没存的改动」。 */
const briefDraft = ref<Brief | null>(null)
const briefMeta = ref<{ version: number; updatedAt?: string; stale: boolean }>({
  version: 1,
  stale: false,
})
const briefRecord = ref<{ conversation_id: string | null; brief_message_id: string | null } | null>(null)
const briefSaving = ref(false)
const briefPolling = ref(false)
const actionError = ref('')
const draft = ref<Draft | null>(null)
const variants = ref<Asset[]>([])
const activeIdeaId = ref('')
const activeSessionId = ref('')
const stage = ref<Stage>('idea')
const loading = ref(true)
const busy = ref('')
const newOpen = ref(false)
const pendingNew = ref(false)
// 受众不设默认值：它必须来自用户输入、选题简报或战略，不来自这段代码。
// 曾经这里写死 '产品负责人'（取自演示数据），于是每条从选题进入的会话都继承了
// 它，创意全部长成写给产品经理的，而选题自己的受众一次都没进过提示词。
const newForm = ref({ goal: '', audience: '', format: '长文', assets: [] as string[], topicId: '' })
/** 当前受众是否是从选题简报继承来的 —— 界面要如实标出来源，可改。 */
const audienceFromTopic = ref(false)

/** 默认勾选最近多少篇。20 篇足够跑出有区分度的信号，又不至于把预算全吃掉。 */
const RECENT_PICK = 20
const assetQuery = ref('')
const pickerLimit = ref(60)

const pickerAssets = computed(() => {
  const q = assetQuery.value.trim().toLowerCase()
  const rows = q
    ? assets.value.filter(
        (a) =>
          a.title.toLowerCase().includes(q) ||
          (a.summary ?? '').toLowerCase().includes(q) ||
          (a.tags ?? []).some((t) => t.toLowerCase().includes(q)),
      )
    : assets.value
  return rows.slice(0, pickerLimit.value)
})

const pickerHasMore = computed(() => {
  const q = assetQuery.value.trim().toLowerCase()
  const total = q
    ? assets.value.filter(
        (a) =>
          a.title.toLowerCase().includes(q) ||
          (a.summary ?? '').toLowerCase().includes(q) ||
          (a.tags ?? []).some((t) => t.toLowerCase().includes(q)),
      ).length
    : assets.value.length
  return total > pickerLimit.value
})

function selectRecent() {
  newForm.value.assets = assets.value.slice(0, RECENT_PICK).map((a) => a.id)
}

function clearPicked() {
  newForm.value.assets = []
}

function togglePicked(id: string) {
  const index = newForm.value.assets.indexOf(id)
  if (index >= 0) newForm.value.assets.splice(index, 1)
  else newForm.value.assets.push(id)
}

/** 会话切换是异步的：用序号丢弃旧请求的晚到结果，避免点 A 看到 B 的内容。 */
const sessionLoading = ref(false)
const sessionError = ref('')
const lastIdeaError = ref('')
let sessionSeq = 0
let inflightSessionId = ''
const emptyIdeaTitle = computed(() => {
  if (sessionError.value) return '这个会话打不开'
  if (activeSession.value?.status === 'MINING') return '正在挖掘信号'
  if (activeSession.value?.status === 'GENERATING') return '正在生成创意'
  if (!signals.value.length) return '这次没有挖到有效信号'
  return '信号有了，但没有创意通过机检'
})
const emptyIdeaBody = computed(() => {
  if (sessionError.value) return sessionError.value
  if (!signals.value.length) {
    return '信号来自资产原子（主题、矛盾、缺口、受众卡点）或选题里的外部立场。资产太少、正文太短、或选题证据不足，都会让这次会话停在 0 信号。'
  }
  return `挖到 ${signals.value.length} 条信号，但生成的方向没有通过机检：字段不全、引文对不上，或者只是复述主题。信号还在，可以直接重试。`
})

/** 正在跑的那一个任务。只跟踪用户此刻看着的那个，不做全局任务中心。 */
const task = ref<Task | null>(null)
const taskElapsed = ref(0)
let taskTimer: ReturnType<typeof setInterval> | null = null

const activeIdea = computed(() => ideas.value.find((i) => i.id === activeIdeaId.value) ?? ideas.value[0])
const activeSession = computed(
  () => sessions.value.find((s) => s.id === activeSessionId.value) ?? null,
)
const evidence = computed(() => {
  const refs = activeIdea.value?.evidence_refs ?? []
  if (refs.length) {
    return refs.map((e, i) => ({
      ref: i + 1,
      asset_id: e.asset_id,
      asset_title: e.title || '来源资产',
      quote: e.quote,
      score: undefined as number | undefined,
      url: e.url ?? undefined,
      source_type: e.source_type ?? 'CONTENT',
      asset_version: e.asset_version,
    }))
  }
  return app.demoMode ? demoEvidence : []
})
const scopeCount = computed(
  () => activeSession.value?.resolved_asset_count ?? activeIdea.value?.source_assets.length ?? 0,
)

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) {
    loading.value = false
    return
  }
  loading.value = true
  const [s, a] = await Promise.all([
    fetchSessions(wsId).catch(() => []),
    // 取 200 而不是 40：超过 40 篇的工作区里，用户找不到自己上周导入的那篇。
    // 选择器自己有搜索与「显示更多」，一次多拿一点比翻页更省事。
    listAssets(wsId, { limit: 200 }).catch(() => []),
  ])
  sessions.value = s
  assets.value = a
  const routeId = typeof route.params.id === 'string' ? route.params.id : ''
  // 路由里的 id 优先，哪怕它不在最近 20 条里 —— 深链不能悄悄跳到别的会话。
  const target = routeId || s[0]?.id || ''
  if (target) await loadSession(target)
  loading.value = false
  if (pendingNew.value) {
    pendingNew.value = false
    openNewSession()
  }
}

/** 打开一个还在 MINING/GENERATING 的会话时轮询状态：任务完成就自动重载。
 *  只拉会话详情，不整页重载，避免每 3 秒闪一次骨架屏。 */
let statusPoll: ReturnType<typeof setTimeout> | null = null
let statusPollDeadline = 0

function stopStatusPoll() {
  if (statusPoll) clearTimeout(statusPoll)
  statusPoll = null
  statusPollDeadline = 0
}

function pollRunningSession(sessionId: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId || statusPoll) return
  if (!statusPollDeadline) statusPollDeadline = Date.now() + 180_000
  statusPoll = setTimeout(async () => {
    statusPoll = null
    if (activeSessionId.value !== sessionId || Date.now() > statusPollDeadline) {
      statusPollDeadline = 0
      return
    }
    const fresh = await fetchSession(wsId, sessionId).catch(() => null)
    if (fresh) {
      const row = sessions.value.find((item) => item.id === sessionId)
      if (row) Object.assign(row, fresh)
    }
    if (fresh && ['MINING', 'GENERATING'].includes(fresh.status)) {
      pollRunningSession(sessionId)
    } else if (fresh) {
      statusPollDeadline = 0
      void loadSession(sessionId, { force: true })
    }
  }, 3000)
}

async function loadSession(sessionId: string, opts: { force?: boolean } = {}) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  // 同一个会话正在加载时，重复点击不叠加请求。
  if (!opts.force && sessionLoading.value && inflightSessionId === sessionId) return
  const seq = ++sessionSeq
  inflightSessionId = sessionId
  activeSessionId.value = sessionId
  sessionLoading.value = true
  sessionError.value = ''
  lastIdeaError.value = ''
  // 先清空上一会话的产物：加载期间不能让人看到另一个会话的创意。
  ideas.value = []
  signals.value = []
  activeIdeaId.value = ''
  brief.value = null
  briefDraft.value = null
  briefRecord.value = null
  draft.value = null
  variants.value = []
  stage.value = 'idea'
  try {
    const cached = sessions.value.find((row) => row.id === sessionId)
    if (!cached) {
      const one = await fetchSession(wsId, sessionId)
      sessions.value.unshift(one)
    } else if (['MINING', 'GENERATING'].includes(cached.status)) {
      const fresh = await fetchSession(wsId, sessionId).catch(() => null)
      if (fresh) Object.assign(cached, fresh)
    }
    const [ideaRows, signalRows] = await Promise.all([
      fetchIdeas(wsId, sessionId),
      fetchSignals(wsId, sessionId),
    ])
    if (seq !== sessionSeq) return
    ideas.value = ideaRows
    signals.value = signalRows
    activeIdeaId.value =
      ideas.value.find((i) => i.status === 'SELECTED')?.id ?? ideas.value[0]?.id ?? ''
    await loadArtifacts(wsId)
    if (seq !== sessionSeq) return
    stage.value = draft.value ? 'draft' : brief.value ? 'brief' : 'idea'
    if (!ideas.value.length) await loadIdeaFailure(wsId, sessionId)
    if (['MINING', 'GENERATING'].includes(activeSession.value?.status ?? '')) {
      pollRunningSession(sessionId)
    }
  } catch (err) {
    if (seq !== sessionSeq) return
    sessionError.value = errorMessage(err)
  } finally {
    if (seq === sessionSeq) {
      sessionLoading.value = false
      inflightSessionId = ''
    }
  }
}

/** 没有创意时，找出生成任务失败的原因；别让用户对着一张空页面猜。 */
async function loadIdeaFailure(wsId: string, sessionId: string) {
  const rows = await listTasks(wsId, { task_type: 'generate_ideas', limit: 50 }).catch(() => [])
  const mine = rows
    .filter((t) => String(t.input?.session_id ?? '') === sessionId)
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
  const last = mine[0]
  if (last?.status === 'FAILED') {
    lastIdeaError.value = last.error?.message || last.error?.code || '创意生成失败'
  }
}

/** 空会话的两个恢复动作：重挖信号，或用已有信号重生成创意。
 *  会话停在 SIGNALS_READY 不该是死路，用户要能在这里把它救回来。 */
async function regenerateSignals() {
  const wsId = app.currentWorkspaceId
  const sid = activeSessionId.value
  if (!wsId || !sid || busy.value) return
  busy.value = 'signals'
  try {
    const ref = await mineSession(wsId, sid)
    startTaskTimer()
    const done = await waitForTask(wsId, ref.task_id, (t) => {
      task.value = t
    }, 1500, 180_000)
    assertTask(done, '信号挖掘')
    await loadSession(sid, { force: true })
    app.toast(signals.value.length ? `挖到 ${signals.value.length} 条信号` : '还是没有挖到有效信号', signals.value.length ? 'ok' : 'plain')
  } catch (err) {
    app.toast(errorMessage(err), 'bad')
    await loadSession(sid, { force: true })
  } finally {
    stopTaskTimer()
    busy.value = ''
  }
}

async function regenerateIdeas() {
  const wsId = app.currentWorkspaceId
  const sid = activeSessionId.value
  if (!wsId || !sid || busy.value) return
  busy.value = 'ideas'
  try {
    const ref = await generateIdeas(wsId, sid)
    startTaskTimer()
    const done = await waitForTask(wsId, ref.task_id, (t) => {
      task.value = t
    }, 1500, 180_000)
    assertTask(done, '创意生成')
    await loadSession(sid, { force: true })
    app.toast(ideas.value.length ? `生成了 ${ideas.value.length} 条创意` : '任务完成，但没有创意通过机检', ideas.value.length ? 'ok' : 'plain')
  } catch (err) {
    app.toast(errorMessage(err), 'bad')
    await loadSession(sid, { force: true })
  } finally {
    stopTaskTimer()
    busy.value = ''
  }
}

/** 简报与初稿都挂在「已采纳的创意」下。没有采纳就没有这两样东西 ——
 *  不去请求不存在的资源，避免界面上出现一串无意义的 404。 */
async function loadArtifacts(wsId: string) {
  const idea = activeIdea.value
  brief.value = null
  briefDraft.value = null
  briefRecord.value = null
  draft.value = null
  variants.value = []
  if (!idea) return
  if (!['SELECTED', 'DRAFTED'].includes(idea.status) && !app.demoMode) return
  const record = await fetchBriefForIdea(wsId, idea.id)
  brief.value = record?.brief ?? null
  briefDraft.value = record?.brief ? structuredClone(record.brief) : null
  briefMeta.value = {
    version: record?.version ?? 1,
    updatedAt: record?.updated_at,
    stale: !!record?.draft_is_stale,
  }
  briefRecord.value = record
    ? { conversation_id: record.conversation_id ?? null, brief_message_id: record.brief_message_id ?? null }
    : null
  if (record?.content_id) {
    draft.value = await fetchDraftByAsset(wsId, record.content_id)
    variants.value = await fetchVariants(wsId, record.content_id).catch(() => [])
  }
}

// ── 简报编辑 ────────────────────────────────────────────────────────────
// 只提交动过的字段：整份提交会让「谁改了哪一句」变成一次全量覆盖，
// 版本历史里再也看不出真实改动面。
const briefPatch = computed<Record<string, unknown>>(() => {
  if (!brief.value || !briefDraft.value) return {}
  const patch: Record<string, unknown> = {}
  for (const key of Object.keys(briefDraft.value) as (keyof Brief)[]) {
    if (JSON.stringify(briefDraft.value[key]) !== JSON.stringify(brief.value[key])) {
      patch[key] = briefDraft.value[key]
    }
  }
  return patch
})
const briefDirty = computed(() => Object.keys(briefPatch.value).length > 0)
const briefChangedFields = computed(() => Object.keys(briefPatch.value))

async function saveBrief() {
  const wsId = app.currentWorkspaceId
  const idea = activeIdea.value
  if (!wsId || !idea || !briefDirty.value) return
  briefSaving.value = true
  try {
    const record = await updateBrief(wsId, idea.id, {
      ...briefPatch.value,
      change_summary: `人工修改：${briefChangedFields.value.slice(0, 3).join('、')}`,
    })
    brief.value = record.brief
    briefDraft.value = structuredClone(record.brief)
    briefMeta.value = {
      version: record.version ?? briefMeta.value.version + 1,
      updatedAt: record.updated_at,
      stale: !!record.draft_is_stale,
    }
    app.toast(`已存为第 ${record.version ?? '—'} 版`, 'ok')
  } catch (err) {
    // 校验没过就原样说出来，不静默丢弃改动，也不假装保存成功。
    app.toast(errorMessage(err))
  } finally {
    briefSaving.value = false
  }
}

function revertBrief() {
  if (!brief.value) return
  briefDraft.value = structuredClone(brief.value)
  app.toast('已撤销未保存的改动')
}

// ── 异步任务 ────────────────────────────────────────────────────────────
function stopTaskTimer() {
  if (taskTimer) {
    clearInterval(taskTimer)
    taskTimer = null
  }
}

function startTaskTimer() {
  stopTaskTimer()
  taskElapsed.value = 0
  taskTimer = setInterval(() => {
    taskElapsed.value += 1
  }, 1000)
}

const taskLabel = computed(() => {
  if (!task.value) return ''
  const map: Record<string, string> = {
    PENDING: '排队中',
    READY: '等待领取',
    RUNNING: '正在写',
    RETRYING: '重试中',
    WAITING: '等待确认',
    SUCCEEDED: '已完成',
    FAILED: '失败',
    CANCELLED: '已取消',
  }
  return map[task.value.status] ?? task.value.status
})

const taskRunning = computed(() =>
  !!task.value && ['PENDING', 'READY', 'RUNNING', 'RETRYING', 'WAITING'].includes(task.value.status),
)

async function runDraft() {
  const wsId = app.currentWorkspaceId
  const conv = briefRecord.value?.conversation_id
  const msg = briefRecord.value?.brief_message_id
  if (!wsId || briefPolling.value) return
  if (briefDirty.value) {
    app.toast('先保存简报，再让初稿照着它写')
    return
  }
  if (!conv || !msg) {
    app.toast('这份简报没有关联会话，无法排写作任务')
    return
  }
  busy.value = 'draft'
  try {
    const ref = await enqueueDraft(wsId, conv, {
      brief_message_id: msg,
      content_type: 'ARTICLE',
      title: brief.value?.working_title,
    })
    startTaskTimer()
    const done = await waitForTask(wsId, ref.task_id, (t) => {
      task.value = t
    })
    if (done.status === 'FAILED') {
      app.toast(done.error?.message ? `写稿失败：${done.error.message}` : '写稿失败')
      return
    }
    if (done.status === 'CANCELLED') {
      app.toast('已取消')
      return
    }
    await loadArtifacts(wsId)
    if (draft.value) {
      stage.value = 'draft'
      app.toast('初稿已生成，落为新资产', 'ok')
    } else {
      app.toast('任务完成了，但没取到初稿，稍后刷新看看')
    }
  } catch (err) {
    app.toast(errorMessage(err))
  } finally {
    stopTaskTimer()
    busy.value = ''
  }
}

async function cancelRunning() {
  const wsId = app.currentWorkspaceId
  if (!wsId || !task.value) return
  await cancelTask(wsId, task.value.id).catch(() => null)
  app.toast('已请求取消')
}

function applyBriefRecord(record: NonNullable<Awaited<ReturnType<typeof fetchBriefForIdea>>>) {
  brief.value = record.brief
  briefDraft.value = structuredClone(record.brief)
  briefMeta.value = {
    version: record.version ?? 1,
    updatedAt: record.updated_at,
    stale: !!record.draft_is_stale,
  }
  briefRecord.value = {
    conversation_id: record.conversation_id ?? null,
    brief_message_id: record.brief_message_id ?? null,
  }
}

/** 创意简报会顺带排一个 write_content 任务，但接口不返回 task_id。
 *  所以这里以「brief.content_id 出现」为准，等到初稿真正落库为止。 */
async function waitBriefDraft(wsId: string, ideaId: string, sessionId: string) {
  const started = Date.now()
  for (;;) {
    // 用户切到别的会话后别再往全局 ref 里写旧会话的简报。
    if (activeSessionId.value !== sessionId) {
      throw new Error('已切换到别的创作会话；初稿会在后台继续完成')
    }
    const record = await fetchBriefForIdea(wsId, ideaId)
    if (record) applyBriefRecord(record)
    if (record?.content_id) {
      draft.value = await fetchDraftByAsset(wsId, record.content_id)
      variants.value = await fetchVariants(wsId, record.content_id).catch(() => [])
      return record
    }
    if (Date.now() - started > 150_000) {
      throw new Error('初稿生成超时；简报已保存，可稍后在初稿阶段重试')
    }
    await new Promise((r) => setTimeout(r, 2000))
  }
}

onMounted(load)
onUnmounted(() => {
  stopTaskTimer()
  stopStatusPoll()
})

watch(
  () => route.query.new,
  (v) => {
    if (v === '1') {
      if (typeof route.query.goal === 'string') newForm.value.goal = route.query.goal
      if (typeof route.query.topic === 'string') {
        newForm.value.topicId = route.query.topic
        void prefillAudienceFromTopic(route.query.topic)
      }
      pendingNew.value = true
      void router.replace({ path: '/studio', query: {} })
      if (!loading.value) {
        pendingNew.value = false
        openNewSession()
      }
    }
  },
  { immediate: true },
)

watch(
  () => route.params.id,
  (id) => {
    if (typeof id === 'string' && id && id !== activeSessionId.value) void loadSession(id)
  },
)

function pickIdea(id: string) {
  const wsId = app.currentWorkspaceId
  activeIdeaId.value = id
  stage.value = 'idea'
  void loadArtifacts(wsId)
}

function openEvidence(item: { asset_id: string; url?: string }) {
  if (item.url) {
    if (window.xing?.openExternal) void window.xing.openExternal(item.url)
    else window.open(item.url, '_blank')
    return
  }
  void router.push(`/library/${item.asset_id}`)
}

function openSignals() {
  signalsOpen.value = true
}

async function openSession(id: string) {
  // 不把加载交给路由 watcher（id 与当前相同时它不会触发，页面就会“点了没反应”）。
  if (route.params.id !== id) await router.push(`/studio/${id}`)
  stopStatusPoll()
  await loadSession(id)
}

/** 深链里的会话不存在时，给一条明确的退路，而不是停在空白页。 */
async function backToLatest() {
  await router.replace('/studio')
  await load()
}

async function chooseIdea() {
  if (!activeIdea.value) {
    app.toast('这条会话没有可采纳的创意；先看信号或重新生成', 'plain')
    return
  }
  const wsId = app.currentWorkspaceId
  busy.value = 'select'
  actionError.value = ''
  try {
    const selected = await selectIdea(wsId, activeIdea.value.id)
    Object.assign(activeIdea.value, selected)
    app.toast('已采纳，正在生成简报', 'ok')
    await runBrief()
  } catch (err) {
    actionError.value = errorMessage(err)
    app.toast(errorMessage(err))
  } finally {
    busy.value = ''
  }
}

async function runBrief() {
  const wsId = app.currentWorkspaceId
  const idea = activeIdea.value
  if (!wsId || !idea) return
  if (briefDirty.value) {
    app.toast('先保存当前简报改动，再重新生成')
    return
  }
  busy.value = 'brief'
  briefPolling.value = true
  try {
    const record = await createCreativeBrief(wsId, idea.id)
    applyBriefRecord(record)
    stage.value = 'brief'
    actionError.value = ''
    const queue = await getQueueStatus(wsId).catch(() => null)
    if (queue?.workers_online === 0) {
      app.toast('简报已生成；初稿需要 worker 在线。启动 worker 后点“重新生成初稿”。', 'bad')
      return
    }
    app.toast('简报已生成，初稿 Agent 正在写…')
    const final = await waitBriefDraft(wsId, idea.id, activeSessionId.value)
    if (final.content_id && draft.value) {
      stage.value = 'draft'
      app.toast('初稿已生成，落为新资产', 'ok')
    }
  } catch (err) {
    actionError.value = errorMessage(err)
    app.toast(errorMessage(err))
  } finally {
    briefPolling.value = false
    busy.value = ''
  }
}

function assertTask(task: Task, label: string) {
  if (task.status === 'FAILED') {
    throw new Error(`${label}失败：${task.error?.message ?? task.error?.code ?? '未知错误'}`)
  }
  if (task.status === 'CANCELLED') throw new Error(`${label}已取消`)
}

/**
 * 把「当前会话」这一整组状态清干净。
 *
 * 新建会话时必须先调用：中栏会立刻切成骨架，而左右两栏如果还挂着上一个
 * 会话的创意与初稿，用户看到的是「一篇稿子 + 一个空进度条」的混合态，
 * 分不清哪个是新会话的产物。
 */
function resetSessionState() {
  ideas.value = []
  signals.value = []
  activeIdeaId.value = ''
  brief.value = null
  briefDraft.value = null
  briefRecord.value = null
  draft.value = null
  variants.value = []
  stage.value = 'idea'
  sessionError.value = ''
  lastIdeaError.value = ''
  actionError.value = ''
}

const sessionToDelete = ref<Session | null>(null)
const ideaToDelete = ref<Idea | null>(null)

function askDeleteIdea(row: Idea) {
  ideaToDelete.value = row
}

async function confirmDeleteIdea() {
  const row = ideaToDelete.value
  if (!row) return
  const wsId = app.currentWorkspaceId
  try {
    await deleteCreativeIdea(wsId, row.id)
    ideas.value = ideas.value.filter((item) => item.id !== row.id)
    if (activeIdeaId.value === row.id) {
      activeIdeaId.value = ideas.value[0]?.id ?? ''
    }
    app.toast('创意已删除', 'ok')
  } catch (e) {
    // 409 的文案由后端给：它说的是「这条已经写了简报，删了会连带删简报」，
    // 前端不该改写成一句更含糊的话。
    app.toast(errorMessage(e), 'bad')
  }
}

function askDeleteSession(row: Session) {
  sessionToDelete.value = row
}

async function confirmDeleteSession() {
  const row = sessionToDelete.value
  if (!row) return
  const wsId = app.currentWorkspaceId
  try {
    await deleteCreativeSession(wsId, row.id)
    sessions.value = sessions.value.filter((item) => item.id !== row.id)
    app.toast('会话已删除；它产出的初稿还在资产库里', 'ok')
    if (activeSessionId.value === row.id) {
      const next = sessions.value[0]
      resetSessionState()
      activeSessionId.value = ''
      if (next) await openSession(next.id)
      else void router.replace('/studio')
    }
  } catch (e) {
    app.toast(errorMessage(e), 'bad')
  }
}

/**
 * 从选题进入创作时，受众先取选题简报里的那一句。
 *
 * 简报的 audience 是选题阶段认真写下的判断（「习惯性委曲求全的讨好倾向者」），
 * 比让用户在表单里凭记忆重打一遍可靠。只在用户还没自己填过时覆盖 ——
 * 换选题不该抹掉已经输入的受众。取不到就留空，让人自己填，不退回假默认值。
 */
async function prefillAudienceFromTopic(topicId: string) {
  const wsId = app.currentWorkspaceId
  if (!topicId || !wsId) return
  try {
    const topic = await getTopic(wsId, topicId)
    const brief = (topic.brief ?? {}) as Record<string, unknown>
    const value = typeof brief.audience === 'string' ? brief.audience.trim() : ''
    if (value && !newForm.value.audience.trim()) {
      newForm.value.audience = value
      audienceFromTopic.value = true
    }
  } catch {
    // 选题详情取不到不该挡住创建：留在空值，让用户直接写。
  }
}

function openNewSession() {
  // 没有资产也允许打开：模态框里会给出「去选题调研」的跳转。
  // 之前这里直接 toast 拦住，而提示里说的那个入口在别的页面，用户点不到。
  if (assets.value.length && !newForm.value.assets.length) {
    newForm.value.assets = assets.value.slice(0, Math.min(20, assets.value.length)).map((a) => a.id)
  }
  newOpen.value = true
}

function goResearch() {
  newOpen.value = false
  void router.push('/topics')
}

function goLibrary() {
  newOpen.value = false
  void router.push('/library')
}

async function createSession() {
  const wsId = app.currentWorkspaceId
  if (!wsId || !newForm.value.goal.trim()) return
  const ids = newForm.value.assets
  const topicId = newForm.value.topicId
  // 校验放在关闭之前：不合格就留着表单让用户改，别关掉他刚填的东西。
  if (!ids.length && !topicId) {
    app.toast('至少需要一批资产，或从一条选题调研开始', 'bad')
    return
  }
  if (!newForm.value.audience.trim()) {
    // 不替用户编一个：受众错了，后面每一步都在放大这个错误。
    app.toast('先说清写给谁看：选题简报里没有受众时，这里要手动填一句', 'bad')
    return
  }

  // 意图已经表达清楚，立刻收起表单。后面的原子提取、挖掘、出题要几分钟，
  // 让用户盯着一个不动的弹窗等，比让他看着页面上的进度更糟。
  newOpen.value = false
  resetSessionState()
  activeSessionId.value = ''
  busy.value = 'session'
  loading.value = true
  let created: Session | null = null
  try {
    const researchMode = topicId ? (ids.length ? 'HYBRID' : 'TOPIC') : 'ASSET'
    const scope = { mode: 'ASSET' as const, ids }
    if (ids.length) {
      const preview = await previewScope(wsId, scope)
      app.toast(`准备 ${preview.count} 篇资产的原子，先做提取…`)
      const queue = [...preview.asset_ids]
      startTaskTimer()
      // 单篇提取失败不阻断整条链：20 篇里有 2 篇是扫描件、加密 PDF 或空正文，
      // 因为这两篇让整个会话创建失败，用户会以为是自己操作错了。
      // 收集失败数并在最后如实说出来，比静默跳过更诚实。
      const atomFailures: string[] = []
      const lanes = Array.from({ length: Math.min(4, Math.max(1, queue.length)) }, async () => {
        for (;;) {
          const assetId = queue.shift()
          if (!assetId) return
          try {
            const ref = await extractAtoms(wsId, assetId)
            const done = await waitForTask(wsId, ref.task_id, (t) => {
              task.value = t
            }, 1200, 180_000)
            assertTask(done, '原子提取')
          } catch {
            atomFailures.push(assetId)
          }
        }
      })
      await Promise.all(lanes)
      if (atomFailures.length) {
        app.toast(
          `${atomFailures.length} 篇资产没能提取出原子（可能是扫描件或正文过短），已跳过`,
          'bad',
        )
      }
    } else {
      app.toast('从选题外部证据开始挖掘…')
    }

    const session = await createCreativeSession(wsId, {
      goal: newForm.value.goal.trim(),
      audience: newForm.value.audience.trim(),
      format: newForm.value.format,
      source_scope: ids.length ? scope : { mode: 'TOPIC', ids: topicId ? [topicId] : [] },
      topic_id: topicId || null,
      research_mode: researchMode,
    })
    created = session
    sessions.value.unshift(session)
    activeSessionId.value = session.id
    activeIdeaId.value = ''
    ideas.value = []
    app.toast(ids.length ? '原子就绪，正在挖掘信号（约 20–60 秒）' : '选题证据就绪，正在挖掘信号（约 20–60 秒）')
    const mining = await mineSession(wsId, session.id)
    const mined = await waitForTask(wsId, mining.task_id, (t) => {
      task.value = t
    }, 1500, 180_000)
    assertTask(mined, '信号挖掘')
    app.toast('信号完成，正在生成创意…')
    const generation = await generateIdeas(wsId, session.id)
    const generated = await waitForTask(wsId, generation.task_id, (t) => {
      task.value = t
    }, 1500, 180_000)
    assertTask(generated, '创意生成')
    await loadSession(session.id)
    await router.replace(`/studio/${session.id}`)
    app.toast(ideas.value.length ? '创意已生成' : '任务完成，但没有生成创意；资产可能太少', ideas.value.length ? 'ok' : 'plain')
    newForm.value = { goal: '', audience: '', format: '长文', assets: [], topicId: '' }
    audienceFromTopic.value = false
  } catch (err) {
    app.toast(errorMessage(err), 'bad')
    // 挖掘/生成失败时，会话本身已经创建：把它真实的状态（信号数、失败原因）加载出来，
    // 否则用户会停在一个指向新会话、内容却是空的页面。
    if (created) await loadSession(created.id, { force: true })
  } finally {
    stopTaskTimer()
    busy.value = ''
    loading.value = false
  }
}

const variantRows = computed(() =>
  variants.value.map((a) => ({
    id: a.id,
    form: a.asset_type === 'POST' ? '帖子' : a.asset_type === 'SCRIPT' ? '脚本' : a.asset_type === 'SUMMARY' ? '摘要' : '变体',
    title: a.title,
    chars: a.current_version?.body?.replace(/\s/g, '').length ?? 0,
    status: a.status,
    facts: 0,
  })),
)

async function detachOne(variantId: string) {
  const wsId = app.currentWorkspaceId
  try {
    await detachVariant(wsId, variantId)
    await loadArtifacts(wsId)
    app.toast('已脱钩：此后它独立演进', 'ok')
  } catch (err) {
    app.toast(errorMessage(err))
  }
}

const masterTitle = computed(() => draft.value?.title ?? '')
const masterChars = computed(() => draft.value?.chars ?? 0)

const draftParagraphs = computed(() => {
  const body = draft.value?.body ?? ''
  return body.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean)
})

const conflict = computed(() => draft.value?.fact_check.find((c) => c.verdict === 'CONFLICT'))

function renderInline(text: string) {
  // 引用编号高亮：[1] → 可点击的小标。用 v-html 有注入风险，这里先转义。
  const escaped = text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
  return escaped.replace(/\[(\d+)\]/g, '<sup class="cite">[$1]</sup>')
}
</script>

<template>
  <div class="studio">
    <!-- 顶部：会话 + 阶段 -->
    <header class="studio__head">
      <div class="col" style="gap: 1px; min-width: 0">
        <div class="row gap-2">
          <h1 class="page-head__title" style="font-size: var(--text-lg)">创作台</h1>
          <StatusChip :status="activeSession?.status ?? 'DRAFT'" />
        </div>
        <span class="truncate muted" style="font-size: var(--text-xs); max-width: 46ch">
          {{ activeSession?.goal ?? '还没有创作会话' }}
        </span>
      </div>

      <nav class="stepper">
        <button
          v-for="(s, i) in stages"
          :key="s.key"
          class="stepper__item"
          :class="{ 'is-on': stage === s.key, 'is-past': stages.findIndex((x) => x.key === stage) > i }"
          @click="stage = s.key"
        >
          <span class="stepper__no mono">{{ String(i + 1).padStart(2, '0') }}</span>
          <span class="stepper__label">{{ s.label }}</span>
          <ChevronRight v-if="i < stages.length - 1" :size="11" class="stepper__sep" />
        </button>
      </nav>

      <div class="row gap-2">
        <button class="btn btn--sm btn--ghost" @click="openSignals"><ListChecks :size="13" />信号 {{ signals.length }}</button>
        <button class="btn btn--sm" @click="openNewSession"><Plus :size="13" />新建</button>
        <button v-if="stage === 'idea'" class="btn btn--primary btn--sm" :disabled="!activeIdea || busy === 'brief'" @click="chooseIdea">
          <Loader2 v-if="busy === 'brief'" :size="13" class="spin" />
          <Sparkles v-else :size="13" />
          采纳并出简报
        </button>
        <button v-else-if="stage === 'brief'" class="btn btn--primary btn--sm" :disabled="busy === 'draft'" @click="runDraft">
          <Loader2 v-if="busy === 'draft'" :size="13" class="spin" />
          <PenLine v-else :size="13" />
          生成初稿
        </button>
        <button v-else-if="stage === 'check'" class="btn btn--primary btn--sm" @click="stage = 'draft'">
          <CheckCheck :size="13" />回到初稿
        </button>
        <button v-else class="btn btn--sm" @click="app.toast('已重新生成一版，旧版保留在版本历史')">
          <RefreshCw :size="13" />重生成
        </button>
      </div>
    </header>

    <!-- 正在跑的任务：写稿要几十秒，不给进度条用户只会反复点按钮 -->
    <div v-if="task && taskRunning" class="taskbar">
      <Loader2 :size="13" class="spin" />
      <span class="taskbar__label">{{ taskLabel }}</span>
      <span class="taskbar__meta mono">{{ taskElapsed }}s</span>
      <div class="taskbar__track"><div class="taskbar__fill" /></div>
      <span class="taskbar__hint">写稿任务已入队，可以先去资产库看别的</span>
      <button class="link" @click="cancelRunning">取消</button>
    </div>

    <div class="studio__body">
      <!-- 左：创意 -->
      <aside class="pane pane--left">
        <div class="pane__head">
          <span class="section__title">本次创意</span>
          <span class="mono muted">{{ ideas.length }}</span>
        </div>
        <div class="pane__scroll">
          <div
            v-for="idea in ideas"
            :key="idea.id"
            class="idea"
            :class="{ 'is-on': activeIdea?.id === idea.id }"
            role="button"
            tabindex="0"
            @click="pickIdea(idea.id)"
            @keydown.enter="pickIdea(idea.id)"
          >
            <div class="row gap-2">
              <span class="chip chip--plain" style="height: 18px">{{ IDEA_TYPE_LABEL[idea.type] ?? idea.type }}</span>
              <span class="spacer" />
              <span class="mono idea__fit">{{ idea.fit }}</span>
            </div>
            <span class="idea__title">{{ idea.title }}</span>
            <span class="idea__line clamp-2">{{ idea.one_liner }}</span>
            <div v-if="idea.source_assets.length" class="idea__srcs">
              <span class="idea__src truncate">{{ idea.source_assets[0].title }}</span>
              <span v-if="idea.source_assets.length > 1" class="idea__src-count mono">
                +{{ idea.source_assets.length - 1 }}
              </span>
            </div>
            <button class="idea__del" title="删除这条创意" @click.stop="askDeleteIdea(idea)">
              <Trash2 :size="12" />
            </button>
          </div>

          <div v-if="!loading && !ideas.length" class="pane__empty">
            <span>{{ sessionLoading ? '正在读取会话…' : '这次会话还没有创意' }}</span>
            <button v-if="!sessionLoading" class="link" @click="openSignals">看看信号</button>
          </div>

          <div class="pane__sub">历史会话</div>
          <div
            v-for="s in sessions"
            :key="s.id"
            class="session"
            :class="{ 'is-on': s.id === activeSession?.id }"
            role="button"
            tabindex="0"
            @click="openSession(s.id)"
            @keydown.enter="openSession(s.id)"
          >
            <span class="session__goal clamp-2">{{ s.goal }}</span>
            <span class="session__meta">
              {{ s.idea_count }} 条信号 · {{ relativeTime(s.updated_at) }}
            </span>
            <button
              class="session__del"
              title="删除这次会话"
              @click.stop="askDeleteSession(s)"
            >
              <Trash2 :size="12" />
            </button>
          </div>
        </div>
      </aside>

      <!-- 中：阶段内容 -->
      <section class="pane pane--center">
        <div class="docscroll">
        <div v-if="loading || sessionLoading" class="col gap-3" style="padding: var(--s6)">
          <div class="skeleton" style="height: 28px; width: 40%" />
          <div v-for="i in 5" :key="i" class="skeleton" style="height: 60px" />
        </div>

        <!-- 会话打开了，但没有创意：不能留一片空白 -->
        <div v-else-if="stage === 'idea' && !activeIdea" class="doc">
          <div class="doc__kicker">
            <CircleDashed :size="13" :stroke-width="1.9" />本次会话
            <span style="margin-left: auto">{{ emptyIdeaTitle }}</span>
          </div>
          <h2 class="doc__title display">{{ activeSession?.goal ?? '创作会话' }}</h2>
          <p class="doc__lede">{{ emptyIdeaBody }}</p>

          <div class="grid-2">
            <div class="fact">
              <span class="fact__label">信号</span>
              <p>{{ signals.length }} 条</p>
            </div>
            <div class="fact">
              <span class="fact__label">资产范围</span>
              <p>{{ scopeCount }} 篇</p>
            </div>
          </div>

          <div v-if="lastIdeaError" class="inline-warn" style="border-color: var(--bad)">
            <TriangleAlert :size="14" />
            <div><strong>上次出题失败：</strong>{{ lastIdeaError }}</div>
          </div>

          <div class="doc__actions">
            <button v-if="sessionError" class="btn btn--primary" @click="backToLatest">回到最近的会话</button>
            <template v-else>
              <button v-if="signals.length" class="btn btn--primary" :disabled="!!busy" @click="regenerateIdeas">
                <Loader2 v-if="busy === 'ideas'" :size="14" class="spin" />
                <Wand2 v-else :size="14" />
                {{ busy === 'ideas' ? '正在重新生成…' : '用这些信号重新生成创意' }}
              </button>
              <button v-else class="btn btn--primary" :disabled="!!busy" @click="regenerateSignals">
                <Loader2 v-if="busy === 'signals'" :size="14" class="spin" />
                <RefreshCw v-else :size="14" />
                {{ busy === 'signals' ? '正在重新挖掘…' : '重新挖信号' }}
              </button>
              <button class="btn" @click="openSignals"><ListChecks :size="13" />查看信号 {{ signals.length }}</button>
              <button class="btn btn--ghost" @click="openNewSession">新建创作</button>
            </template>
          </div>
        </div>

        <!-- 选题 -->
        <div v-else-if="stage === 'idea'" class="doc">
          <div class="doc__kicker">
            <Target :size="13" :stroke-width="1.9" />创意下注
            <span class="mono" style="margin-left: auto">FIT {{ activeIdea?.fit }} · NOVELTY {{ activeIdea?.novelty }}</span>
          </div>
          <h2 class="doc__title display">{{ activeIdea?.title }}</h2>
          <p class="doc__lede">{{ activeIdea?.one_liner }}</p>

          <div class="thesis">
            <span class="eyebrow">核心命题</span>
            <p>{{ activeIdea?.thesis }}</p>
          </div>

          <div class="grid-2">
            <div class="fact">
              <span class="fact__label">为什么是现在</span>
              <p>{{ activeIdea?.why_now }}</p>
            </div>
            <div class="fact">
              <span class="fact__label">为什么是你</span>
              <p>{{ activeIdea?.why_you }}</p>
            </div>
          </div>

          <div class="scores">
            <div v-for="s in [
              { label: '匹配度', value: activeIdea?.fit ?? 0, tone: 'accent' },
              { label: '新意', value: activeIdea?.novelty ?? 0, tone: 'info' },
              { label: '风险', value: activeIdea?.risk ?? 0, tone: 'warn' },
              { label: '成本', value: activeIdea?.effort ?? 0, tone: 'ok' },
            ]" :key="s.label" class="score">
              <div class="row" style="justify-content: space-between">
                <span style="font-size: var(--text-2xs); color: var(--muted)">{{ s.label }}</span>
                <span class="mono">{{ s.value }}</span>
              </div>
              <MeterBar :value="s.value" :tone="s.tone as 'accent' | 'ok' | 'info' | 'warn'" />
            </div>
          </div>

          <div v-if="busy === 'brief' || briefPolling" class="inline-warn">
            <Loader2 :size="14" class="spin" />
            <div><strong>简报已生成，writer Agent 正在写初稿。</strong> 需要 worker 在线；完成后会自动进入初稿阶段。</div>
          </div>
          <div v-if="actionError" class="inline-warn" style="border-color: var(--bad)">
            <TriangleAlert :size="14" />
            <div><strong>采纳失败：</strong>{{ actionError }} <button class="link" @click="actionError = ''">关闭</button></div>
          </div>
          <div class="doc__actions">
            <button class="btn btn--primary" :disabled="!activeIdea || !!busy || briefPolling" @click="chooseIdea">
              <Loader2 v-if="busy === 'select' || busy === 'brief'" :size="14" class="spin" />
              <ArrowRight v-else :size="14" />
              {{ busy === 'brief' ? '简报生成中…' : busy === 'select' ? '采纳中…' : '采纳这个方向' }}
            </button>
            <button class="btn btn--ghost" @click="app.toast('已拒绝，原因会进入下一次生成的负例')">不写这个</button>
          </div>
        </div>

        <!-- 简报 -->
        <div v-else-if="stage === 'brief' && briefDraft" class="doc">
          <div class="doc__kicker">
            <BookOpen :size="13" :stroke-width="1.9" />文章简报
            <span class="mono" style="margin-left: auto">
              第 {{ briefMeta.version }} 版<template v-if="briefMeta.updatedAt"> · 改于 {{ relativeTime(briefMeta.updatedAt) }}</template>
            </span>
          </div>
          <h2 class="doc__title display">{{ briefDraft.working_title }}</h2>

          <!-- 稿子过期比没稿子更危险：用户以为改简报就等于改稿子。 -->
          <div v-if="briefMeta.stale" class="inline-warn">
            <TriangleAlert :size="14" :stroke-width="1.9" />
            <div>
              <strong>初稿还是按上一版简报写的。</strong>
              <button class="link" @click="runDraft">重新生成</button>
            </div>
          </div>

          <div class="brief-grid">
            <label class="brief-field">
              <span class="brief-field__k">读者</span>
              <textarea v-model="briefDraft.audience" class="brief-field__v" rows="2" />
            </label>
            <label class="brief-field">
              <span class="brief-field__k">角度</span>
              <textarea v-model="briefDraft.angle" class="brief-field__v" rows="2" />
            </label>
            <label class="brief-field brief-field--wide">
              <span class="brief-field__k">读者状态<em>他已经知道什么、卡在哪、最可能反驳什么</em></span>
              <textarea v-model="briefDraft.audience_state" class="brief-field__v" rows="3" />
            </label>
            <label class="brief-field brief-field--wide">
              <span class="brief-field__k">核心命题</span>
              <textarea v-model="briefDraft.thesis" class="brief-field__v brief-field__v--lg" rows="2" />
            </label>
          </div>

          <div class="outline">
            <div class="section__head">
              <span class="section__title">论证路线</span>
              <span class="mono muted">{{ briefDraft.outline.length }} 节 · 约 {{ briefDraft.outline.reduce((n, s) => n + s.est_chars, 0) }} 字</span>
            </div>
            <div v-for="(sec, i) in briefDraft.outline" :key="i" class="sec">
              <span class="sec__no mono">{{ String(i + 1).padStart(2, '0') }}</span>
              <div class="grow">
                <input v-model="sec.heading" class="sec__heading" />
                <p class="sec__purpose">{{ sec.purpose }}</p>
                <ul class="sec__points">
                  <li v-for="(p, j) in sec.key_points" :key="j">{{ p }}</li>
                </ul>
                <div class="row gap-2" style="flex-wrap: wrap; margin-top: 6px">
                  <span v-for="r in sec.evidence_refs" :key="r" class="cite-chip">
                    <Quote :size="10" />证据 [{{ r }}]
                  </span>
                  <span v-if="!sec.evidence_refs.length" class="cite-chip cite-chip--none">过渡段，不需要证据</span>
                  <span class="mono muted" style="margin-left: auto">{{ sec.est_chars }} 字</span>
                </div>
              </div>
            </div>
          </div>

          <div class="grid-2" style="margin-top: var(--s6)">
            <div class="gap-box">
              <div class="gap-box__head"><TriangleAlert :size="12" />材料缺口</div>
              <ul>
                <li v-for="g in briefDraft.evidence_gaps" :key="g">{{ g }}</li>
              </ul>
            </div>
            <div class="gap-box gap-box--risk">
              <div class="gap-box__head"><CircleAlert :size="12" />风险自陈</div>
              <ul>
                <li v-for="r in briefDraft.risks" :key="r">{{ r }}</li>
              </ul>
            </div>
          </div>

          <div class="doc__actions">
            <button
              class="btn btn--primary"
              :disabled="busy === 'draft' || briefDirty || briefPolling"
              :title="briefDirty ? '先保存简报改动，再生成初稿' : ''"
              @click="runDraft"
            >
              <Loader2 v-if="busy === 'draft' || briefPolling" :size="14" class="spin" />
              <PenLine v-else :size="14" />
              {{ briefPolling ? '初稿生成中…' : briefDirty ? '先保存再生成' : '重新生成初稿' }}
            </button>
            <button v-if="briefDirty" class="btn" :disabled="briefSaving" @click="saveBrief">
              <Loader2 v-if="briefSaving" :size="13" class="spin" />
              <CheckCheck v-else :size="13" />
              保存（{{ briefChangedFields.length }} 处）
            </button>
            <button v-if="briefDirty" class="btn btn--ghost" @click="revertBrief">撤销改动</button>
            <button class="btn btn--ghost" :disabled="briefPolling" @click="runBrief">
              <RefreshCw :size="13" :class="{ spin: briefPolling }" />重生成简报
            </button>
          </div>
        </div>

        <!-- 初稿 -->
        <div v-else-if="stage === 'draft' && draft" class="doc doc--reading">
          <div class="doc__kicker">
            <PenLine :size="13" :stroke-width="1.9" />初稿
            <span class="mono" style="margin-left: auto">{{ draft.chars }} 字 · 引用 {{ evidence.length }} 处</span>
          </div>
          <h2 class="doc__title display">{{ draft.title }}</h2>

          <div v-if="conflict" class="inline-warn">
            <TriangleAlert :size="14" :stroke-width="1.9" />
            <div>
              <strong>有 {{ draft.fact_check.filter((c) => c.verdict === 'CONFLICT').length }} 处事实冲突：</strong>{{ conflict.note }}
              <button class="link" @click="stage = 'check'">去处理</button>
            </div>
          </div>

          <article class="prose selectable">
            <template v-for="(p, i) in draftParagraphs" :key="i">
              <h3 v-if="p.startsWith('## ')" class="prose__h">{{ p.replace(/^##\s*/, '') }}</h3>
              <p v-else class="prose__p" v-html="renderInline(p)" />
            </template>
          </article>

          <div class="doc__actions">
            <button class="btn btn--primary" @click="stage = 'check'"><ListChecks :size="14" />检查事实</button>
            <button class="btn" @click="app.toast('已保存为新版本')">保存版本</button>
            <button class="btn btn--ghost" @click="app.toast('已复制正文')">复制正文</button>
          </div>
        </div>

        <!-- 事实检查 -->
        <div v-else-if="stage === 'check' && draft" class="doc">
          <div class="doc__kicker">
            <ListChecks :size="13" :stroke-width="1.9" />事实检查
            <span class="mono" style="margin-left: auto">
              {{ draft.fact_check.filter((c) => c.verdict === 'SUPPORTED').length }} 有据 ·
              {{ draft.fact_check.filter((c) => c.verdict === 'CONFLICT').length }} 冲突 ·
              {{ draft.fact_check.filter((c) => c.verdict === 'UNVERIFIED').length }} 无据
            </span>
          </div>
          <h2 class="doc__title display">每一句结论，都要能点回原文</h2>
          <p class="doc__lede" style="margin-bottom: var(--s5)">
            检查只回答一个问题：这句话在母文里有没有依据。它不判断观点对错。
          </p>

          <div class="col gap-3">
            <div
              v-for="(c, i) in draft.fact_check"
              :key="i"
              class="check-card"
              :class="`check-card--${c.verdict.toLowerCase()}`"
            >
              <div class="row gap-2">
                <span
                  class="chip"
                  :class="{
                    'chip--ok': c.verdict === 'SUPPORTED',
                    'chip--bad': c.verdict === 'CONFLICT',
                    'chip--warn': c.verdict === 'UNVERIFIED',
                  }"
                >
                  {{ c.verdict === 'SUPPORTED' ? '有据' : c.verdict === 'CONFLICT' ? '冲突' : '无据' }}
                </span>
                <span v-if="c.evidence_ref" class="mono muted">证据 [{{ c.evidence_ref }}]</span>
                <span class="spacer" />
                <button v-if="c.verdict === 'CONFLICT'" class="btn btn--sm" @click="app.toast('已按原文拆成两句，保留引用')">
                  按原文修正
                </button>
                <button v-else-if="c.verdict === 'UNVERIFIED'" class="btn btn--sm btn--ghost" @click="app.toast('已标记为「我的判断」')">
                  标为我的判断
                </button>
              </div>
              <p class="check-card__claim selectable">{{ c.claim }}</p>
              <p class="check-card__note">{{ c.note }}</p>
            </div>
          </div>

          <div class="doc__actions">
            <button class="btn btn--primary" @click="stage = 'variant'">通过，进入变体 <ArrowRight :size="14" /></button>
            <button class="btn" @click="stage = 'draft'">回初稿修改</button>
          </div>
        </div>

        <!-- 变体 -->
        <div v-else-if="stage === 'variant'" class="doc">
          <div class="doc__kicker">
            <Layers :size="13" :stroke-width="1.9" />变体组
            <span class="mono" style="margin-left: auto">共享母文事实与来源</span>
          </div>
          <h2 class="doc__title display">同一批事实，不同表达</h2>
          <p class="doc__lede">
            变体继承母资产的证据链；任何一处与母文冲突都会标红。需要独立演进时可以脱钩。
          </p>

          <div class="variants">
            <div class="variant variant--master">
              <div class="variant__head">
                <span class="chip chip--accent">母文</span>
                <span class="mono muted nowrap">{{ masterChars }} 字</span>
              </div>
              <span class="variant__title">{{ masterTitle || '还没有初稿' }}</span>
              <span class="variant__meta">{{ evidence.length }} 处引用 · {{ draft ? '已落库' : '未生成' }}</span>
            </div>
            <div v-for="v in variantRows" :key="v.id" class="variant">
              <div class="variant__head">
                <span class="chip chip--plain">{{ v.form }}</span>
                <span class="mono muted nowrap">{{ v.chars }} 字</span>
                <span v-if="v.facts" class="chip chip--bad"><i class="dot" />{{ v.facts }} 冲突</span>
                <span class="spacer" />
                <StatusChip :status="v.status" />
              </div>
              <span class="variant__title clamp-2">{{ v.title }}</span>
              <div class="row gap-2" style="margin-top: auto">
                <button class="btn btn--sm btn--ghost" @click="router.push(`/library/${v.id}`)">查看</button>
                <button class="btn btn--sm btn--ghost" @click="detachOne(v.id)">脱钩</button>
              </div>
            </div>
            <button class="variant variant--add" @click="app.toast('变体生成接口已就绪，下一步接 Skill 参数表单')">
              <Plus :size="16" />
              <span>派生新形态</span>
              <span class="mono muted">帖子 / 脚本 / 清单 / 摘要</span>
            </button>
            <div v-if="draft && !variantRows.length" class="empty" style="padding: var(--s6); grid-column: 1 / -1">
              <Layers :size="18" />
              <span>还没有派生变体</span>
              <span class="empty__body">母文已经落库，可以从这里选择目标形态。</span>
            </div>
          </div>
        </div>

        <div v-else class="empty" style="height: 100%">
          <CircleDashed :size="18" />
          <span>这个阶段还没有内容</span>
          <button class="btn btn--sm" @click="stage = 'idea'">回到选题</button>
        </div>
        </div>

        <!-- 未保存提示固定在栏底：改动常常发生在文档最上方，
             如果只在文末放按钮，用户永远看不见「还有东西没存」。 -->
        <div v-if="stage === 'brief' && briefDirty" class="dirtybar">
          <span class="dot" style="color: var(--accent)" />
          <span class="dirtybar__text">
            {{ briefChangedFields.length }} 处改动未保存
            <em>改动会存为新版本，旧版保留</em>
          </span>
          <button class="btn btn--ghost btn--sm" @click="revertBrief">撤销</button>
          <button class="btn btn--primary btn--sm" :disabled="briefSaving" @click="saveBrief">
            <Loader2 v-if="briefSaving" :size="12" class="spin" />
            <CheckCheck v-else :size="12" />
            保存
          </button>
        </div>
      </section>

      <!-- 右：证据 -->
      <aside class="pane pane--right">
        <div class="pane__head">
          <span class="section__title">证据与来源</span>
          <span class="mono muted">{{ evidence.length }}</span>
        </div>
        <div class="pane__scroll">
          <div class="scope">
            <div class="row" style="justify-content: space-between">
              <span style="font-size: var(--text-2xs); color: var(--muted)">资产范围</span>
              <span class="mono">{{ scopeCount }} 篇</span>
            </div>
            <div class="scope__bar"><MeterBar :value="Math.min(100, (scopeCount / 200) * 100)" tone="info" :height="3" /></div>
            <span class="scope__hint">上限 200 篇；当前范围已冻结，挖掘只认这份清单。</span>
          </div>

          <div v-for="e in evidence" :key="e.ref" class="evi">
            <div class="row gap-2">
              <span class="evi__ref mono">[{{ e.ref }}]</span>
              <span class="evi__asset truncate">{{ e.asset_title }}</span>
            </div>
            <p class="evi__quote selectable">「{{ e.quote }}」</p>
            <div class="row gap-2">
              <span v-if="e.score !== undefined" class="mono muted">相似度 {{ e.score }}</span>
              <span class="spacer" />
              <button class="link" @click="openEvidence(e)">打开原文</button>
            </div>
          </div>

          <template v-if="app.demoMode">
            <div class="pane__sub">未采用的候选</div>
            <div class="evi evi--muted">
              <p class="evi__quote">「按篇报价最舒服，也最危险……」</p>
              <span class="mono muted">来自《不要按篇卖》· 与本篇命题相关度低</span>
            </div>
          </template>

          <div class="pane__foot-note">
            <FileText :size="12" />
            <span>引用由服务端重新切片校验，模型给出的片段不作为依据。</span>
          </div>
        </div>
      </aside>
    </div>

    <BaseModal :open="newOpen" title="新建创作" subtitle="资产不是前置条件；可以从资产、方向或选题调研开始。" :width="660" @close="newOpen = false">
      <div class="col gap-4">
        <div v-if="!assets.length && !newForm.topicId" class="cold-start">
          <div class="cold-start__body">
            <strong>还没有可引用的资产</strong>
            <p>创作需要一个起点：做一次选题调研（用外部媒体与社媒证据），或先去资产库导入几篇旧文。</p>
          </div>
          <div class="row gap-2" style="flex: none">
            <button class="btn btn--sm" @click="goResearch">去选题调研</button>
            <button class="btn btn--sm" @click="goLibrary">去导入资产</button>
          </div>
        </div>
        <div v-if="newForm.topicId" class="inline-warn" style="background: var(--accent-soft); border-color: color-mix(in srgb, var(--accent) 25%, var(--line))">
          <Sparkles :size="14" />
          <span>从选题调研启动：会使用选题的外部证据（媒体 + 社媒）。资产可选，不选也能继续。</span>
        </div>
        <div class="field">
          <label class="field__label">这次想完成什么</label>
          <input v-model="newForm.goal" class="input" placeholder="例如：把「不敢拒绝」写成一封给读者的回信" />
        </div>
        <div class="row gap-3">
          <div class="field grow">
            <label class="field__label">受众</label>
            <input
              v-model="newForm.audience"
              class="input"
              placeholder="写给谁看，越具体越好"
              @input="audienceFromTopic = false"
            />
            <span v-if="audienceFromTopic" class="muted" style="font-size: var(--text-xs); margin-top: 4px">
              取自这条选题的简报，可改
            </span>
          </div>
          <div class="field grow">
            <label class="field__label">形态</label>
            <BaseSelect v-model="newForm.format" :options="['长文', '帖子', '脚本', '清单']" />
          </div>
        </div>
        <div class="field">
          <div class="row gap-2" style="margin-bottom: 6px">
            <label class="field__label" style="margin: 0">资产范围<em v-if="newForm.topicId" class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label>
            <span class="muted" style="font-size: var(--text-xs)">
              已选 <strong class="mono">{{ newForm.assets.length }}</strong> / 共 {{ assets.length }}
            </span>
            <span class="spacer" />
            <button class="link" type="button" @click="selectRecent">选最近 {{ Math.min(RECENT_PICK, assets.length) }} 篇</button>
            <button class="link" type="button" :disabled="!newForm.assets.length" @click="clearPicked">清空</button>
          </div>
          <input
            v-if="assets.length > 6"
            v-model="assetQuery"
            class="input"
            style="height: 30px; margin-bottom: 6px"
            placeholder="搜标题、摘要或标签"
          />
          <div class="picker">
            <label v-for="a in pickerAssets" :key="a.id" class="picker__row">
              <input
                type="checkbox"
                :checked="newForm.assets.includes(a.id)"
                @change="togglePicked(a.id)"
              />
              <span class="grow truncate">{{ a.title }}</span>
              <span v-if="a.asset_kind === 'COMPOSED'" class="chip chip--plain">成稿</span>
              <StatusChip :status="a.status" />
            </label>
            <button
              v-if="pickerHasMore"
              type="button"
              class="picker__more"
              @click="pickerLimit += 60"
            >
              还有更多，显示下一批
            </button>
          </div>
          <span v-if="!assets.length" class="field__hint">还没有资产；可以从选题调研开始，或先去导入几篇。</span>
          <span v-else-if="!pickerAssets.length" class="field__hint">没有匹配「{{ assetQuery }}」的资产。</span>
          <span v-else class="field__hint">
            {{ newForm.topicId ? '选题模式下资产可选；加入资产会增强“为什么是你”的差异化。' : '默认勾选最近 20 篇；建议至少 10 篇，太少会让信号只剩一两处出处。' }}
          </span>
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="newOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="!newForm.goal.trim() || busy === 'session'" @click="createSession">
          <Loader2 v-if="busy === 'session'" :size="14" class="spin" />
          <Wand2 v-else :size="14" />
          {{ busy === 'session' ? '正在提取、挖信号、出创意…' : '开始挖掘' }}
        </button>
      </template>
    </BaseModal>

    <ConfirmDialog
      :open="ideaToDelete !== null"
      title="删除这条创意"
      :body="`「${ideaToDelete?.title ?? ''}」会从列表里移除。已经写了简报的创意不能删——先处理简报。`"
      confirm-text="删除创意"
      danger
      :on-confirm="confirmDeleteIdea"
      @close="ideaToDelete = null"
    />

    <ConfirmDialog
      :open="sessionToDelete !== null"
      title="删除这次创作会话"
      :body="`「${sessionToDelete?.goal ?? ''}」的信号与创意会一起删除。已经写出的初稿仍留在资产库里，不受影响。`"
      confirm-text="删除会话"
      danger
      :on-confirm="confirmDeleteSession"
      @close="sessionToDelete = null"
    />

    <BaseModal :open="signalsOpen" title="挖掘出的信号" subtitle="来自选中资产的原子的主题、矛盾、缺口与受众卡点；每条都带原文引用。" :width="720" @close="signalsOpen = false">
      <div v-if="signals.length" class="col gap-3">
        <div v-for="signal in signals" :key="signal.id" class="signal-card">
          <div class="row gap-2">
            <span class="chip chip--plain">{{ SIGNAL_LABEL[signal.signal_type] ?? signal.signal_type }}</span>
            <span class="spacer" />
            <span class="mono muted">置信度 {{ Math.round(signal.confidence * 100) }}%</span>
          </div>
          <p class="signal-card__text">{{ signal.text }}</p>
          <div v-for="e in signal.evidences" :key="e.asset_id + e.quote" class="signal-evi">
            <div class="row gap-2"><span class="mono muted">{{ e.title || '来源' }}</span><span class="spacer" /><button v-if="e.url" class="link" @click="openEvidence({ asset_id: e.asset_id, url: e.url })">打开原文</button></div>
            <p>「{{ e.quote }}」</p>
          </div>
        </div>
      </div>
      <EmptyState v-else title="还没有信号" body="先选择资产并完成一次挖掘。">
        <template #icon><ListChecks :size="18" /></template>
      </EmptyState>
    </BaseModal>
  </div>
</template>

<style scoped>
.picker__more {
  width: 100%;
  padding: 8px;
  border: 0;
  border-top: 1px dashed var(--line);
  background: transparent;
  color: var(--ink-3);
  font-size: var(--text-xs);
  cursor: pointer;
}
.picker__more:hover { color: var(--ink); }
.studio {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.studio__head {
  display: flex;
  align-items: center;
  gap: var(--s5);
  padding: var(--s4) var(--s5);
  border-bottom: 1px solid var(--line);
  flex: none;
}

.stepper {
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: var(--r-md);
  background: var(--surface-2);
  border: 1px solid var(--line);
}

.stepper__item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 27px;
  padding: 0 9px;
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
  color: var(--muted);
  transition: background var(--t-fast), color var(--t-fast);
}

.stepper__item:hover {
  color: var(--ink-2);
}

.stepper__item.is-on {
  background: var(--surface);
  color: var(--ink);
  box-shadow: var(--shadow-1);
  font-weight: 500;
}

.stepper__item.is-past {
  color: var(--ink-3);
}

.stepper__item.is-on .stepper__no {
  color: var(--accent);
}

.stepper__no {
  font-size: 9.5px;
  opacity: 0.7;
}

.stepper__sep {
  color: var(--line-strong);
  margin-left: 2px;
}

/* 任务条：不抢戏，但必须一直在——写稿是几十秒的事，没有它用户会以为点空了 */
.taskbar {
  display: flex;
  align-items: center;
  gap: var(--s2);
  padding: 7px var(--s5);
  border-bottom: 1px solid var(--line);
  background: var(--surface-2);
  font-size: var(--text-xs);
  color: var(--ink-2);
  flex: none;
}

.taskbar__label {
  font-weight: 500;
  color: var(--ink);
}

.taskbar__meta {
  font-size: var(--text-2xs);
  color: var(--muted);
  min-width: 28px;
}

.taskbar__track {
  position: relative;
  width: 120px;
  height: 3px;
  border-radius: 999px;
  background: var(--line);
  overflow: hidden;
}

.taskbar__fill {
  position: absolute;
  inset: 0 auto 0 0;
  width: 40%;
  border-radius: 999px;
  background: var(--accent);
  animation: taskbar-run 1.4s ease-in-out infinite;
}

@keyframes taskbar-run {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(250%); }
}

.taskbar__hint {
  color: var(--muted);
  margin-left: auto;
}

@media (prefers-reduced-motion: reduce) {
  .taskbar__fill { animation: none; width: 100%; opacity: 0.35; }
}

.studio__body {
  flex: 1;
  min-height: 0;
  display: flex;
}

.pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.pane--left {
  width: 268px;
  flex: none;
  border-right: 1px solid var(--line);
  background: var(--paper);
}

.pane--center {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  background: var(--surface);
}

/* 中栏必须自己滚：外层 .main 是 overflow:hidden，没有这一层，
   长文档的下半截在滚轮下永远够不着。 */
.docscroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
}

.dirtybar {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--s2);
  padding: 9px var(--s5);
  border-top: 1px solid var(--line-strong);
  background: var(--surface);
  box-shadow: 0 -8px 20px rgb(26 22 17 / 0.06);
}

.dirtybar__text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: var(--text-xs);
  color: var(--ink);
  margin-right: auto;
}

.dirtybar__text em {
  font-style: normal;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.pane--right {
  width: 320px;
  flex: none;
  border-left: 1px solid var(--line);
  background: var(--paper);
}

.pane__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--s3) var(--s4);
  border-bottom: 1px solid var(--line);
  flex: none;
}

.pane__scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--s3);
}

.pane__empty {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: var(--s3) var(--s2) 0;
  font-size: var(--text-2xs);
  line-height: 1.6;
  color: var(--muted);
}

.pane__sub {
  padding: var(--s4) var(--s2) var(--s2);
  font-size: var(--text-2xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
}

.idea {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
  text-align: left;
  padding: 10px;
  border-radius: var(--r-sm);
  border: 1px solid transparent;
  margin-bottom: 4px;
  cursor: pointer;
}

.idea:hover {
  background: var(--surface-2);
}

.idea.is-on {
  background: var(--surface);
  border-color: var(--line-strong);
  box-shadow: var(--shadow-1);
}

.idea__fit {
  color: var(--accent);
  font-size: var(--text-xs);
}

.idea__title {
  font-size: var(--text-sm);
  font-weight: 500;
  line-height: 1.45;
  color: var(--ink);
}

.idea__line {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.55;
}

.idea__srcs {
  display: flex;
  gap: 4px;
  margin-top: 2px;
  overflow: hidden;
  min-width: 0;
}

.idea__src-count {
  flex: none;
  font-size: 9.5px;
  color: var(--muted);
  padding: 1px 4px;
  border-radius: var(--r-xs);
  background: var(--surface-2);
}

.idea__src {
  flex: 1;
  min-width: 0;
  font-size: var(--text-2xs);
  color: var(--ink-3);
  background: var(--surface-2);
  padding: 1px 5px;
  border-radius: var(--r-xs);
  max-width: 110px;
}

.session {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 3px;
  width: 100%;
  text-align: left;
  padding: 8px 26px 8px 10px;
  border-radius: var(--r-sm);
  cursor: pointer;
}

.idea__del {
  position: absolute;
  top: 6px;
  right: 6px;
  border: 0;
  background: transparent;
  color: var(--muted);
  padding: 2px;
  border-radius: 4px;
  opacity: 0;
  cursor: pointer;
}
.idea:hover .idea__del { opacity: 1; }
.idea__del:hover { color: var(--bad, #c0504d); }

.session__del {
  position: absolute;
  top: 6px;
  right: 4px;
  border: 0;
  background: transparent;
  color: var(--muted);
  padding: 2px;
  border-radius: 4px;
  opacity: 0;
  cursor: pointer;
}

.session:hover .session__del { opacity: 1; }
.session__del:hover { color: var(--bad, #c0504d); background: var(--surface-3, var(--surface-2)); }

.session:hover {
  background: var(--surface-2);
}

.session__goal {
  font-size: var(--text-xs);
  color: var(--ink-2);
  line-height: 1.5;
}

.session__meta {
  font-size: var(--text-2xs);
  color: var(--muted);
}

/* 文档区 */
.doc {
  max-width: 720px;
  margin: 0 auto;
  padding: var(--s8) var(--s8) var(--s12);
}

.doc--reading {
  max-width: 680px;
}

.doc__kicker {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-2xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
  margin-bottom: var(--s3);
}

.doc__title {
  font-size: var(--text-xl);
  line-height: 1.28;
  margin-bottom: var(--s2);
}

.doc__lede {
  font-size: var(--text-md);
  line-height: 1.7;
  color: var(--ink-3);
  margin-bottom: var(--s5);
}

.doc__actions {
  display: flex;
  gap: var(--s2);
  margin-top: var(--s8);
  padding-top: var(--s5);
  border-top: 1px solid var(--line);
}

.thesis {
  padding: var(--s4) var(--s5);
  border-left: 2px solid var(--accent);
  background: var(--accent-soft);
  border-radius: 0 var(--r-sm) var(--r-sm) 0;
  margin-bottom: var(--s5);
}

.thesis p {
  font-family: var(--font-display);
  font-size: var(--text-md);
  line-height: 1.6;
  margin-top: 6px;
}

.grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s3);
}

.fact {
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  padding: var(--s3) var(--s4);
}

.fact__label {
  font-size: var(--text-2xs);
  letter-spacing: 0.1em;
  color: var(--muted);
  text-transform: uppercase;
}

.fact p {
  margin-top: 6px;
  font-size: var(--text-sm);
  line-height: 1.68;
  color: var(--ink-2);
}

.scores {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: var(--s4);
  margin-top: var(--s5);
  padding: var(--s4) 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.score {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

/* 简报 */
.brief-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s4);
  margin-top: var(--s5);
}

.brief-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.brief-field--wide {
  grid-column: 1 / -1;
}

.brief-field__k em {
  font-style: normal;
  font-weight: 400;
  letter-spacing: 0;
  text-transform: none;
  color: var(--muted);
  margin-left: 6px;
}

.brief-field__k {
  font-size: var(--text-2xs);
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--muted);
}

.brief-field__v {
  border: 1px solid transparent;
  background: var(--surface-2);
  border-radius: var(--r-sm);
  padding: 8px 10px;
  font-size: var(--text-sm);
  font-weight: 400;
  line-height: 1.65;
  resize: none;
  /* Chrome 123+ 支持按内容自适应高度：简报字段长短差别很大，
     固定 rows 会把长文本裁掉，而滚动条在这类文档里很刺眼。 */
  field-sizing: content;
  min-height: 36px;
  max-height: 260px;
  user-select: text;
  transition: border-color var(--t-fast), background var(--t-fast);
}

.brief-field__v:hover {
  border-color: var(--line-strong);
}

.brief-field__v:focus {
  outline: none;
  background: var(--surface);
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

.brief-field__v--lg {
  font-family: var(--font-display);
  font-size: var(--text-md);
}

.outline {
  margin-top: var(--s6);
}

.sec {
  display: flex;
  gap: var(--s3);
  padding: var(--s3) 0;
  border-bottom: 1px solid var(--line);
}

.sec__no {
  color: var(--accent);
  padding-top: 3px;
  font-size: var(--text-2xs);
}

.sec__heading {
  width: 100%;
  border: none;
  background: transparent;
  font-family: var(--font-display);
  font-size: var(--text-md);
  font-weight: 600;
  padding: 0 0 2px;
  user-select: text;
}

.sec__heading:focus {
  outline: none;
  border-bottom: 1px dashed var(--line-strong);
}

.sec__purpose {
  font-size: var(--text-xs);
  color: var(--ink-3);
  margin-top: 3px;
  line-height: 1.6;
}

.sec__points {
  margin: 6px 0 0;
  padding-left: 16px;
  font-size: var(--text-xs);
  color: var(--ink-2);
  line-height: 1.7;
}

.cite-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 19px;
  padding: 0 6px;
  border-radius: var(--r-xs);
  background: var(--info-soft);
  color: var(--info);
  font-size: var(--text-2xs);
}

.cite-chip--none {
  background: var(--surface-2);
  color: var(--muted);
}

.gap-box {
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  padding: var(--s3) var(--s4);
  background: var(--warn-soft);
}

.gap-box--risk {
  background: var(--bad-soft);
}

.gap-box__head {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: var(--text-2xs);
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--warn);
}

.gap-box--risk .gap-box__head {
  color: var(--bad);
}

.gap-box ul {
  margin: 8px 0 0;
  padding-left: 16px;
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--ink-2);
}

/* 正文 */
.prose__h {
  font-family: var(--font-display);
  font-size: var(--text-lg);
  margin: var(--s6) 0 var(--s3);
}

.prose__p {
  font-size: var(--text-md);
  line-height: 1.9;
  color: var(--ink-2);
  margin-bottom: var(--s4);
}

.prose :deep(.cite) {
  color: var(--accent);
  font-family: var(--font-mono);
  font-size: 9px;
  vertical-align: super;
  margin-left: 1px;
}

.cold-start {
  display: flex;
  align-items: center;
  gap: var(--s4);
  padding: var(--s4);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  margin-bottom: var(--s5);
}

.cold-start__body {
  flex: 1;
  min-width: 0;
}

.cold-start__body strong {
  display: block;
  font-size: var(--text-sm);
  font-weight: 500;
  margin-bottom: 3px;
}

.cold-start__body p {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.6;
}

.inline-warn {
  display: flex;
  gap: 9px;
  align-items: flex-start;
  padding: 10px 12px;
  border-radius: var(--r-sm);
  background: var(--bad-soft);
  border: 1px solid color-mix(in srgb, var(--bad) 24%, transparent);
  color: var(--bad);
  font-size: var(--text-xs);
  line-height: 1.65;
  margin-bottom: var(--s5);
}

.link {
  color: var(--accent);
  text-decoration: underline;
  text-underline-offset: 2px;
  font-size: inherit;
  margin-left: 4px;
}

/* 事实检查 */
.check-card {
  border: 1px solid var(--line);
  border-left-width: 2px;
  border-radius: var(--r-sm);
  padding: var(--s3) var(--s4);
  background: var(--surface-2);
}

.check-card--supported { border-left-color: var(--ok); }
.check-card--conflict { border-left-color: var(--bad); background: var(--bad-soft); }
.check-card--unverified { border-left-color: var(--warn); background: var(--warn-soft); }

.check-card__claim {
  margin-top: 8px;
  font-size: var(--text-sm);
  line-height: 1.65;
  color: var(--ink);
}

.check-card__note {
  margin-top: 6px;
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--ink-3);
}

/* 变体 */
.variants {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s3);
  margin-top: var(--s5);
}

.variant__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.variant {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: var(--s4);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  min-height: 132px;
}

.variant--master {
  border-color: var(--accent-line);
  background: var(--accent-soft);
}

.variant__title {
  font-family: var(--font-display);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.variant__meta {
  font-size: var(--text-2xs);
  color: var(--muted);
  margin-top: auto;
}

.variant--add {
  grid-column: 1 / -1;
  min-height: 64px;
  flex-direction: row;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border-style: dashed;
  color: var(--muted);
  font-size: var(--text-xs);
}

.variant--add:hover {
  border-color: var(--accent);
  color: var(--accent);
}

/* 右栏 */
.scope {
  padding: var(--s3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  margin-bottom: var(--s3);
}

.scope__bar {
  margin: 7px 0 6px;
}

.scope__hint {
  font-size: var(--text-2xs);
  color: var(--muted);
  line-height: 1.5;
}

.evi {
  padding: var(--s3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  margin-bottom: 6px;
}

.evi--muted {
  opacity: 0.7;
}

.evi__ref {
  color: var(--accent);
  font-size: var(--text-2xs);
}

.evi__asset {
  font-size: var(--text-2xs);
  color: var(--ink-3);
  flex: 1;
}

.evi__quote {
  margin: 6px 0;
  font-size: var(--text-xs);
  line-height: 1.7;
  color: var(--ink-2);
}

.pane__foot-note {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  margin-top: var(--s4);
  font-size: var(--text-2xs);
  color: var(--muted);
  line-height: 1.55;
}

.picker {
  max-height: 220px;
  overflow-y: auto;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
}

.picker__row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-xs);
  cursor: pointer;
}

.picker__row:hover {
  background: var(--surface-2);
}

.picker__row input {
  accent-color: var(--accent);
}

.spin {
  animation: spin 900ms linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}


.signal-card {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.signal-card__text {
  margin-top: 8px;
  font-size: var(--text-sm);
  line-height: 1.7;
  color: var(--ink);
}

.signal-evi {
  margin-top: 8px;
  padding: 8px 10px;
  border-left: 2px solid var(--accent);
  background: var(--surface-2);
}

.signal-evi p {
  margin-top: 3px;
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--ink-2);
}

</style>
