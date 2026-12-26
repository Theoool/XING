import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import {
  createAgentConversation,
  getAgentConversation,
  listAgentConversations,
  streamAgentMessage,
  type AgentApprovalPending,
  type AgentConversation,
  type AgentMessage,
  type AgentMode,
} from '@/api/agent'
import {
  createAskConversation,
  getAskConversation,
  listAskConversations,
  saveAskAnswerAsAsset,
  streamAskMessage,
  type AskCitation,
  type AskConversation,
  type AskMessage,
} from '@/api/ask'
import { fetchDigests, fetchMemories, fetchToday, type Digest, type MemoryItem, type TodaySummary } from '@/api/memory'
import { answerToHtml } from '@/lib/answerHtml'
import { mergeBlocks, parseBlock, parseBlocks, type AgentBlock } from '@/lib/uiBlocks'
import { pendingApprovalBlock, useAgentBlocks } from '@/composables/useAgentBlocks'
import { useAppStore } from '@/stores/app'

/** 全局抽屉（问资产 / 助手）的会话与流式状态机：加载/切换会话、发送与停止、引用浮纸、记忆面板。
 *  从 ConversationDrawer.vue 拆出（行为不变）：组件只保留模板与样式，状态与动作原样解构使用。 */
export function useConversationChat() {
interface ToolProgress {
  tool: string
  status: 'running' | 'done'
  ok?: boolean
}

interface UiMessage {
  id: string
  clientKey?: string
  role: 'user' | 'assistant'
  content: string
  createdAt: string
  streaming?: boolean
  stopped?: boolean
  error?: string | null
  citations?: AskCitation[]
  progress?: ToolProgress[]
  /** Agent 输出的 UI block（v1）：工具结果 / 引用 / 审批卡；渲染交给 BlockList（json-render）。 */
  blocks?: AgentBlock[]
}

const app = useAppStore()
const router = useRouter()

const mode = computed<'ask' | 'agent'>(() => app.drawerMode ?? 'ask')
const showMemory = computed(() => mode.value === 'agent' && app.drawerTab === 'memory')

const bodyEl = ref<HTMLElement | null>(null)
const inputEl = ref<HTMLTextAreaElement | null>(null)
const draft = ref('')
const sending = ref(false)
const loading = ref(false)
const historyOpen = ref(false)
const agentMode = ref<AgentMode>('read')
const intentText = ref('')

const askConversations = ref<AskConversation[]>([])
const agentConversations = ref<AgentConversation[]>([])
const askActiveId = ref('')
const agentActiveId = ref('')
const messages = ref<UiMessage[]>([])
const activeCitations = ref<AskCitation[]>([])
const savingId = ref('')

let abortController: AbortController | null = null

const conversations = computed(() =>
  mode.value === 'ask'
    ? askConversations.value.map((c) => ({ id: c.id, title: c.title || '未命名问答', updated_at: c.updated_at }))
    : agentConversations.value.map((c) => ({ id: c.id, title: c.title || '未命名对话', updated_at: c.updated_at })),
)
const activeId = computed(() => (mode.value === 'ask' ? askActiveId.value : agentActiveId.value))
/** 问资产会话的范围在创建时固定（工作区 / 单篇资产），这里如实显示而不是假按钮。 */
const activeScopeLabel = computed(() => {
  if (mode.value !== 'ask') return '全部'
  const active = askConversations.value.find((c) => c.id === askActiveId.value)
  if (active?.scope_type === 'ASSET') return active.scope_id ? `单篇资产 ${active.scope_id.slice(0, 8)}` : '单篇资产'
  return '全部'
})

const placeholder = computed(() =>
  mode.value === 'ask' ? '就你的资产提问，或粘贴一段材料…' : '让助手做一件事，例如：把这周的热点和我的资产做交集',
)

const msgHtml = (m: UiMessage) => answerToHtml(m.content)

/* ── 记忆（只读） ─────────────────────────────────────────────── */
const memory = reactive<{
  loading: boolean
  today: TodaySummary | null
  digests: Digest[]
  items: MemoryItem[]
}>({ loading: false, today: null, digests: [], items: [] })

async function loadMemory() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  memory.loading = true
  try {
    const [today, digests, items] = await Promise.all([
      fetchToday(wsId).catch(() => null),
      fetchDigests(wsId, 2).catch(() => []),
      fetchMemories(wsId).catch(() => []),
    ])
    memory.today = today
    memory.digests = digests
    memory.items = items
  } finally {
    memory.loading = false
  }
}

/* ── 会话 ─────────────────────────────────────────────────────── */
function abortStream() {
  abortController?.abort()
  abortController = null
}

function scrollBottom(force = false) {
  void nextTick(() => {
    const el = bodyEl.value
    if (!el) return
    if (force || el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight
  })
}

async function loadAsk(preferId?: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  loading.value = true
  try {
    const rows = await listAskConversations(wsId).catch(() => [])
    askConversations.value = rows
    const id = preferId || askActiveId.value || rows[0]?.id || ''
    if (id && rows.some((c) => c.id === id)) await openAsk(id)
    else if (!rows.length) {
      messages.value = []
      askActiveId.value = ''
    }
  } finally {
    loading.value = false
  }
}

async function openAsk(id: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  abortStream()
  sending.value = false
  askActiveId.value = id
  historyOpen.value = false
  const detail = await getAskConversation(wsId, id).catch(() => null)
  const raw = detail?.messages ?? []
  messages.value = raw.map((m: AskMessage) => ({
    id: m.id,
    role: m.role === 'USER' ? 'user' : 'assistant',
    content: m.content,
    createdAt: m.created_at,
    citations: m.metadata?.citations,
  }))
  activeCitations.value = [...messages.value].reverse().find((m) => m.citations?.length)?.citations ?? []
  scrollBottom(true)
}

async function loadAgent(preferId?: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  loading.value = true
  try {
    const rows = await listAgentConversations(wsId).catch(() => [])
    agentConversations.value = rows
    const id = preferId || agentActiveId.value || rows[0]?.id || ''
    if (id && rows.some((c) => c.id === id)) await openAgent(id)
    else if (!rows.length) {
      messages.value = []
      agentActiveId.value = ''
    }
  } finally {
    loading.value = false
  }
}

async function openAgent(id: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  abortStream()
  sending.value = false
  agentActiveId.value = id
  historyOpen.value = false
  const detail = await getAgentConversation(wsId, id).catch(() => null)
  const raw = detail?.messages ?? []
  messages.value = raw.map((m: AgentMessage) => ({
    id: m.id,
    role: m.role === 'user' ? 'user' : 'assistant',
    content: m.content,
    createdAt: m.created_at,
    blocks: parseBlocks(m.metadata?.blocks),
  }))
  scrollBottom(true)
}


async function createNew() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  try {
    if (mode.value === 'ask') {
      const conv = await createAskConversation(wsId, { scope_type: 'WORKSPACE', scope_id: null })
      askConversations.value = [conv, ...askConversations.value]
      askActiveId.value = conv.id
      messages.value = []
      activeCitations.value = []
    } else {
      const conv = await createAgentConversation(wsId)
      agentConversations.value = [conv, ...agentConversations.value]
      agentActiveId.value = conv.id
      messages.value = []
    }
    historyOpen.value = false
    scrollBottom(true)
    void nextTick(() => inputEl.value?.focus())
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '没能创建会话', 'bad')
  }
}

/* ── 发送 ─────────────────────────────────────────────────────── */
async function sendAsk(content: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  if (!askActiveId.value) {
    const conv = await createAskConversation(wsId, { scope_type: 'WORKSPACE', scope_id: null }).catch(() => null)
    if (!conv) return
    askConversations.value = [conv, ...askConversations.value]
    askActiveId.value = conv.id
  }
  const conversationId = askActiveId.value
  const stamp = Date.now()
  const userKey = `local-u-${stamp}`
  const assistantKey = `local-a-${stamp}`
  const createdAt = new Date().toISOString()
  messages.value.push(
    { id: userKey, clientKey: userKey, role: 'user', content, createdAt },
    { id: assistantKey, clientKey: assistantKey, role: 'assistant', content: '', createdAt, streaming: true },
  )
  draft.value = ''
  sending.value = true
  activeCitations.value = []
  scrollBottom(true)

  const controller = new AbortController()
  abortController = controller
  const row = () => messages.value.find((m) => m.clientKey === assistantKey)
  let streamError = ''

  try {
    await streamAskMessage(
      wsId,
      conversationId,
      content,
      {
        onCitations: (citations) => {
          activeCitations.value = citations
          const r = row()
          if (r) r.citations = citations
        },
        onDelta: (chunk) => {
          const r = row()
          if (r) r.content += chunk
          scrollBottom()
        },
        onDone: (out) => {
          const u = messages.value.find((m) => m.clientKey === userKey)
          if (u) u.id = out.user_message.id
          const r = row()
          if (r) {
            r.id = out.assistant_message.id
            r.content = out.assistant_message.content
            r.streaming = false
            r.stopped = false
            r.error = null
          }
          scrollBottom()
        },
        onError: (message) => {
          streamError = message
        },
      },
      controller.signal,
    )
    if (streamError) {
      const r = row()
      if (r) {
        r.streaming = false
        r.error = `回答失败：${streamError}`
      }
    }
  } catch (e) {
    const r = row()
    if (r) {
      r.streaming = false
      if (controller.signal.aborted) r.stopped = true
      else r.error = `回答失败：${e instanceof Error ? e.message : '请求失败'}`
    }
    if (!controller.signal.aborted && !draft.value.trim()) draft.value = content
  } finally {
    if (abortController === controller) {
      abortController = null
      sending.value = false
    }
    scrollBottom()
  }
}

async function sendAgent(content: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  if (!agentActiveId.value) {
    const conv = await createAgentConversation(wsId).catch(() => null)
    if (!conv) return
    agentConversations.value = [conv, ...agentConversations.value]
    agentActiveId.value = conv.id
  }
  const conversationId = agentActiveId.value
  const stamp = Date.now()
  const userKey = `local-u-${stamp}`
  const assistantKey = `local-a-${stamp}`
  const createdAt = new Date().toISOString()
  messages.value.push(
    { id: userKey, clientKey: userKey, role: 'user', content, createdAt },
    { id: assistantKey, clientKey: assistantKey, role: 'assistant', content: '', createdAt, streaming: true, progress: [] },
  )
  draft.value = ''
  sending.value = true
  intentText.value = ''
  scrollBottom(true)

  const controller = new AbortController()
  abortController = controller
  const row = () => messages.value.find((m) => m.clientKey === assistantKey)

  try {
    await streamAgentMessage(
      wsId,
      conversationId,
      content,
      agentMode.value,
      (event) => {
        const type = String(event.type)
        const r = row()
        if (!r) return
        if (type === 'intent') {
          intentText.value = String(event.intent ?? '')
        } else if (type === 'tool') {
          r.progress = [...(r.progress ?? []), { tool: String(event.tool), status: 'running' }]
        } else if (type === 'tool_result') {
          const hit = (r.progress ?? []).find((p) => p.tool === String(event.tool) && p.status === 'running')
          if (hit) {
            hit.status = 'done'
            hit.ok = Boolean(event.ok)
            r.progress = [...(r.progress ?? [])]
          }
        } else if (type === 'delta') {
          r.content += String(event.text ?? '')
          scrollBottom()
        } else if (type === 'ui') {
          const block = parseBlock(event.block)
          if (block) r.blocks = mergeBlocks(r.blocks ?? [], [block])
        } else if (type === 'approval_request') {
          // 写工具审批闸门：后端同时发了 approval_card 的 ui 事件；没有就用载荷兜底造一张
          r.streaming = false
          const runId = String(event.run_id ?? '')
          const hasCard = r.blocks?.some((b) => b.kind === 'approval_card' && b.props.run_id === runId)
          if (runId && !hasCard) {
            const fallback = pendingApprovalBlock(runId, event as unknown as AgentApprovalPending)
            if (fallback) r.blocks = mergeBlocks(r.blocks ?? [], [fallback])
          }
          scrollBottom()
        } else if (type === 'answer') {
          r.content = String(event.text ?? '')
          scrollBottom()
        } else if (type === 'done') {
          const persisted = event.message as AgentMessage | undefined
          if (persisted) {
            r.id = persisted.id
            r.content = persisted.content
            const stored = parseBlocks(persisted.metadata?.blocks)
            if (stored.length) r.blocks = stored
          }
          r.streaming = false
          scrollBottom()
        } else if (type === 'error') {
          r.streaming = false
          r.error = `执行失败：${String(event.message ?? '未知错误')}`
        }
      },
      controller.signal,
    )
    const rows = await listAgentConversations(wsId).catch(() => agentConversations.value)
    agentConversations.value = rows
  } catch (e) {
    const r = row()
    if (r) {
      r.streaming = false
      if (controller.signal.aborted) r.stopped = true
      else r.error = `执行失败：${e instanceof Error ? e.message : '请求失败'}`
    }
    if (!controller.signal.aborted && !draft.value.trim()) draft.value = content
  } finally {
    if (abortController === controller) {
      abortController = null
      sending.value = false
    }
    scrollBottom()
  }
}

function send() {
  const content = draft.value.trim()
  if (!content || sending.value) return
  if (mode.value === 'ask') void sendAsk(content)
  else void sendAgent(content)
}

function stop() {
  abortStream()
}

function onInputKey(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    send()
  }
}

/* ── 回答下方动作 ─────────────────────────────────────────────── */
async function saveAsAsset(m: UiMessage) {
  const wsId = app.currentWorkspaceId
  if (!wsId || !askActiveId.value) return
  savingId.value = m.id
  try {
    const asset = await saveAskAnswerAsAsset(wsId, askActiveId.value, m.id)
    app.closeDrawer()
    app.toast('回答已保存为资产', 'ok')
    void router.push(`/library/${asset.id}`)
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '保存失败', 'bad')
  } finally {
    savingId.value = ''
  }
}

async function copy(m: UiMessage) {
  try {
    await navigator.clipboard.writeText(m.content)
    app.showSlip('已复制回答')
  } catch {
    app.toast('没能复制到剪贴板', 'bad')
  }
}

function retry(m: UiMessage) {
  const idx = messages.value.indexOf(m)
  for (let i = idx - 1; i >= 0; i--) {
    if (messages.value[i].role === 'user') {
      if (messages.value[i].content) {
        if (mode.value === 'ask') void sendAsk(messages.value[i].content)
        else void sendAgent(messages.value[i].content)
      }
      return
    }
  }
}

/* ── UI block（json-render）：路由 / 追问 / 审批 ────────────────── */
const { onBlockRoute, onBlockPrompt, decideApproval } = useAgentBlocks({
  messages: () => messages.value,
  sending,
  sendPrompt: (text) => (mode.value === 'ask' ? sendAsk(text) : sendAgent(text)),
  reload: async () => {
    if (agentActiveId.value) await openAgent(agentActiveId.value)
  },
})
/* ── 引用浮纸 ─────────────────────────────────────────────────── */
const citePop = ref<{ c: AskCitation; left: number; top: number } | null>(null)

function onBodyClick(e: MouseEvent) {
  const el = (e.target as HTMLElement | null)?.closest?.('.cite') as HTMLElement | null
  if (!el) {
    citePop.value = null
    return
  }
  const n = Number(el.dataset.cite)
  const c = activeCitations.value.find((x) => x.n === n)
  if (!c || !bodyEl.value) return
  const br = bodyEl.value.getBoundingClientRect()
  const cr = el.getBoundingClientRect()
  citePop.value = {
    c,
    left: Math.max(8, Math.min(bodyEl.value.clientWidth - 296, cr.left - br.left - 190)),
    top: cr.bottom - br.top + bodyEl.value.scrollTop + 8,
  }
}

function openCitation(c: AskCitation) {
  citePop.value = null
  app.closeDrawer()
  if (c.source_type === 'CONTENT') void router.push(`/library/${c.source_id}`)
  else void router.push('/library?tab=knowledge')
}

/* ── 打开 / 切换模式 ──────────────────────────────────────────── */
function setMode(m: 'ask' | 'agent') {
  if (app.drawerMode === m) return
  abortStream()
  sending.value = false
  messages.value = []
  app.drawerMode = m
  app.drawerTab = 'chat'
  historyOpen.value = false
}

watch(
  () => [app.drawerMode, app.drawerTab, app.currentWorkspaceId] as const,
  async ([m, tab]) => {
    if (!m) {
      abortStream()
      citePop.value = null
      return
    }
    if (m === 'agent' && tab === 'memory') {
      void loadMemory()
      return
    }
    if (m === 'ask') await loadAsk()
    else await loadAgent()
    void nextTick(() => {
      inputEl.value?.focus()
      scrollBottom(true)
    })
  },
  { immediate: true },
)

function onPrefill(e: Event) {
  const text = (e as CustomEvent<string>).detail
  if (typeof text === 'string') draft.value = text
}

onMounted(() => window.addEventListener('desk:ask-prefill', onPrefill as EventListener))

return {
  app, mode, showMemory, bodyEl, inputEl, draft, sending, loading, historyOpen, agentMode, intentText,
  askConversations, agentConversations, askActiveId, agentActiveId, messages, activeCitations, savingId,
  conversations, activeId, activeScopeLabel, placeholder, msgHtml, memory, loadMemory, abortStream,
  scrollBottom, loadAsk, openAsk, loadAgent, openAgent, createNew, sendAsk, sendAgent, send, stop,
  onInputKey, saveAsAsset, copy, retry, onBlockRoute, onBlockPrompt, decideApproval, citePop,
  onBodyClick, openCitation, setMode, onPrefill,
}
}
