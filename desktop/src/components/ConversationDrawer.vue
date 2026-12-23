<script setup lang="ts">
import { X } from 'lucide-vue-next'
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
import BlockList from '@/components/agent/BlockList.vue'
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
import { relativeTime } from '@/lib/format'
import { mergeBlocks, parseBlock, parseBlocks, type AgentBlock } from '@/lib/uiBlocks'
import { pendingApprovalBlock, useAgentBlocks } from '@/composables/useAgentBlocks'
import { useAppStore } from '@/stores/app'

/** 全局抽屉：问资产（带资产范围）/ 助手（可执行、带记忆）。
 *  不离开当前工作、不遮挡纸页阅读（透明遮罩），引用在抽屉内浮纸展开。 */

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
</script>

<template>
  <aside v-if="app.drawerMode" class="drawer" role="dialog" aria-modal="true" aria-label="问资产与助手">
    <div class="drawer-head">
      <div class="seg" role="tablist" aria-label="对话模式" style="gap: 0">
        <button class="seg-item" :class="{ active: mode === 'ask' }" role="tab" @click="setMode('ask')">问资产</button>
        <button class="seg-item" :class="{ active: mode === 'agent' }" role="tab" @click="setMode('agent')">助手</button>
      </div>
      <div class="drawer-tools">
        <button class="btn btn--text btn--sm" @click="historyOpen = !historyOpen">
          {{ activeId ? '最近 ▾' : '会话 ▾' }}
        </button>
        <button class="btn btn--text btn--sm" @click="createNew">新建</button>
        <button class="icon-btn" aria-label="关闭抽屉" @click="app.closeDrawer()">
          <X :size="16" :stroke-width="1.5" />
        </button>
      </div>
    </div>

    <div v-if="historyOpen && !showMemory" class="drawer-history">
      <div class="dh-label">{{ mode === 'ask' ? '问答会话' : '助手会话' }}</div>
      <button
        v-for="c in conversations"
        :key="c.id"
        class="dh-item"
        :class="{ active: c.id === activeId }"
        @click="mode === 'ask' ? openAsk(c.id) : openAgent(c.id)"
      >
        <span class="ellip">{{ c.title }}</span>
        <span class="mono">{{ relativeTime(c.updated_at) }}</span>
      </button>
      <div v-if="!conversations.length" class="dh-label">还没有会话</div>
    </div>

    <div ref="bodyEl" class="drawer-body" @click="onBodyClick">
      <!-- 记忆（助手抽屉的第三个标签） -->
      <template v-if="showMemory">
        <p class="mem-lead">记忆由助手在对话中自动积累，只读为主；删除需要确认。</p>
        <div v-if="memory.loading" class="mono" style="padding: 8px 0">载入中…</div>
        <div class="mem-sec">
          <div class="label">今天</div>
          <div v-for="e in memory.today?.highlights ?? []" :key="e.id" class="mem-item">
            <span class="mono">{{ relativeTime(e.occurred_at) }}</span>
            <span>{{ String(e.payload?.summary ?? e.payload?.text ?? e.event_type) }}</span>
          </div>
          <div v-if="!memory.today?.highlights?.length" class="mem-item">
            <span class="mono">—</span><span>今天还没有可摘要的活动。</span>
          </div>
        </div>
        <div class="mem-sec">
          <div class="label">摘要</div>
          <div v-for="d in memory.digests" :key="d.id" class="mem-item">
            <span class="mono">{{ d.digest_date }}</span>
            <span>{{ d.summary_md || d.highlights?.map((h) => h.text).slice(0, 3).join('；') || '（无摘要）' }}</span>
          </div>
          <div v-if="!memory.digests.length" class="mem-item"><span class="mono">—</span><span>还没有周摘要。</span></div>
        </div>
        <div class="mem-sec">
          <div class="label">长期事实</div>
          <div v-for="m in memory.items" :key="m.id" class="mem-item">
            <span class="mono">{{ m.kind }}</span>
            <span><b>{{ m.title }}</b> · {{ m.content }}</span>
          </div>
          <div v-if="!memory.items.length" class="mem-item"><span class="mono">—</span><span>还没有沉淀出长期事实。</span></div>
        </div>
      </template>

      <!-- 对话流 -->
      <template v-else>
        <div v-if="!messages.length && !loading" class="drawer-empty">
          <p class="mem-lead">
            {{ mode === 'ask' ? '就你的资产提问，回答会带可回溯的引用。' : '让助手读资产、查热榜、给出下一步。' }}
          </p>
        </div>
        <template v-for="m in messages" :key="m.clientKey ?? m.id">
          <div v-if="m.role === 'user'" class="msg-user">
            <div class="q">{{ m.content }}</div>
            <div class="t mono">{{ relativeTime(m.createdAt) }}</div>
          </div>
          <div v-else class="answer">
            <details v-if="m.progress?.length || intentText" class="process">
              <summary>
                过程 · {{ m.progress?.length ?? 0 }} 次工具调用{{ intentText ? ` · ${intentText}` : '' }}
              </summary>
              <div class="pl">
                <div v-if="intentText">意图：{{ intentText }}</div>
                <div v-for="(p, i) in m.progress ?? []" :key="i">
                  {{ p.status === 'done' ? (p.ok ? '✓' : '✕') : '…' }} {{ p.tool }}
                </div>
              </div>
            </details>
            <div v-if="m.content" v-html="msgHtml(m)" />
            <div v-else-if="m.streaming" class="typing">
              {{ mode === 'agent' ? '正在读取资产与热榜…' : '正在检索资产…' }}
            </div>
            <div v-if="m.streaming && m.content" class="caret" aria-hidden="true" />
            <BlockList
              v-if="m.blocks?.length"
              :blocks="m.blocks"
              :on-route="onBlockRoute"
              :on-prompt="onBlockPrompt"
              :on-resume="decideApproval"
            />
            <div v-if="m.error" class="field__error" role="alert">{{ m.error }}</div>
            <div v-else-if="m.stopped" class="mono">已停止生成</div>
            <div v-if="!m.streaming && !m.error && m.content" class="answer-actions">
              <button v-if="mode === 'ask'" :disabled="savingId === m.id" @click="saveAsAsset(m)">
                {{ savingId === m.id ? '保存中…' : '保存为资产' }}
              </button>
              <button @click="copy(m)">复制</button>
              <button @click="retry(m)">重试</button>
            </div>
          </div>
        </template>
      </template>

      <div v-if="citePop" class="cite-pop" :style="{ left: citePop.left + 'px', top: citePop.top + 'px' }">
        <div class="cp-k">引用 [{{ citePop.c.n }}]</div>
        <div class="cp-t">{{ citePop.c.title }}</div>
        <div class="cp-q">{{ citePop.c.snippet }}</div>
        <div class="cp-a">
          <button class="link" @click="openCitation(citePop.c)">在资产库中打开 →</button>
        </div>
      </div>
    </div>

    <div class="drawer-foot">
      <template v-if="showMemory">
        <div class="mem-tabs">
          <button @click="app.drawerTab = 'chat'">对话</button>
          <button class="active" @click="app.drawerTab = 'memory'">记忆</button>
        </div>
        <div class="mono" style="padding: 4px 0 2px">只读视图 · 删除记忆需在对话里确认</div>
      </template>
      <template v-else>
        <div v-if="mode === 'agent'" class="mem-tabs">
          <button class="active" @click="app.drawerTab = 'chat'">对话</button>
          <button @click="app.drawerTab = 'memory'">记忆</button>
        </div>
        <div class="ask-input">
          <textarea
            ref="inputEl"
            v-model="draft"
            rows="1"
            :placeholder="placeholder"
            @keydown="onInputKey"
          />
          <div class="ask-tools">
            <button v-if="mode === 'agent'" class="tool" @click="agentMode = agentMode === 'read' ? 'act' : 'read'">
              {{ agentMode === 'act' ? '工具 · 可读写' : '工具 · 只读' }}
            </button>
            <span v-else class="tool" title="会话创建时固定，新的会话默认覆盖整个工作区资产">
              资产范围 · {{ activeScopeLabel }}
            </span>
            <button v-if="sending" class="send" @click="stop">停止</button>
            <button v-else class="send" @click="send">
              发送 <span style="font-family: var(--font-mono); font-weight: 400">Enter</span>
            </button>
          </div>
        </div>
      </template>
    </div>
  </aside>
</template>

<style scoped>
/* 抽屉内容列是 agent 输出 block 的容器刻度（@container drawer）—— 见 styles/agent-blocks.css */
.drawer-body {
  container-type: inline-size;
  container-name: drawer;
}
.drawer-history {
  flex: none;
  max-height: 220px;
  overflow-y: auto;
  border-bottom: 1px solid var(--rule);
  padding: 6px 0;
  background: var(--sheet-2);
}
.dh-label {
  padding: 6px 22px 4px;
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.1em;
  color: var(--ink-3);
}
.dh-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  height: 32px;
  padding: 0 22px;
  font-size: 13px;
  color: var(--ink-2);
  text-align: left;
}
.dh-item:hover,
.dh-item.active {
  background: var(--sheet);
  color: var(--ink);
}
.drawer-empty {
  padding: 6px 0;
}
.caret {
  display: inline-block;
  width: 2px;
  height: 15px;
  margin-left: 2px;
  vertical-align: -2px;
  background: var(--cinnabar);
  animation: caretBlink 1s steps(1) infinite;
}
.answer :deep(.ah) {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
  margin: 14px 0 6px;
}
.answer :deep(code) {
  font-family: var(--font-mono);
  font-size: 12.5px;
  background: var(--sheet-2);
  padding: 1px 4px;
}
.answer :deep(ul) {
  list-style: disc;
  padding-left: 20px;
  margin: 0 0 14px;
}
.answer :deep(ul li) {
  margin-bottom: 6px;
  font-family: var(--font-serif);
  font-size: 15px;
  line-height: 1.75;
}
.answer :deep(blockquote) {
  margin: 0 0 14px;
  padding-left: 14px;
  border-left: 2px solid var(--rule-strong);
  color: var(--ink-2);
}
.ts-actions button:hover {
  color: var(--ink);
}
</style>
