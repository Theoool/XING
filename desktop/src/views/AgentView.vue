<script setup lang="ts">
import { Bot, Loader2, Plus, Send, Sparkles, Square, Wrench } from 'lucide-vue-next'
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  createAgentConversation,
  getAgentConversation,
  listAgentConversations,
  streamAgentMessage,
  type AgentConversation,
  type AgentMessage,
  type AgentMode,
} from '@/api/agent'
import PageHead from '@/components/PageHead.vue'
import { useChatScroll } from '@/composables/useChatScroll'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

interface AgentToolProgress {
  tool: string
  status: 'running' | 'done'
  ok?: boolean
}

type UiAgentMessage = AgentMessage & {
  /** 本地稳定 key：流式占位换成落库消息后不变，避免 DOM 重挂 / 滚动跳动。 */
  clientKey?: string
  streaming?: boolean
  stopped?: boolean
  error?: string | null
  progress?: AgentToolProgress[]
}

const app = useAppStore()
const route = useRoute()
const router = useRouter()

const conversations = ref<AgentConversation[]>([])
const activeId = ref('')
const messages = ref<UiAgentMessage[]>([])
const draft = ref('')
const mode = ref<AgentMode>('read')
const sending = ref(false)
const loading = ref(true)
const intent = ref('')
const messagesEl = ref<HTMLElement | null>(null)
const { onScroll, scrollToBottom, jumpToBottom, hasNewBelow, pinned } = useChatScroll(messagesEl)

let abortController: AbortController | null = null

function citationsOf(message: AgentMessage): Array<Record<string, string>> {
  const value = message.metadata?.citations
  return Array.isArray(value) ? (value as Array<Record<string, string>>) : []
}

function abortStream() {
  abortController?.abort()
  abortController = null
}

async function refreshConversations(workspaceId: string) {
  const rows = await listAgentConversations(workspaceId).catch(() => conversations.value)
  conversations.value = rows
}

async function load() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const rows = await listAgentConversations(workspaceId).catch(() => [])
    conversations.value = rows
    const routeId = typeof route.params.id === 'string' ? route.params.id : ''
    const id = routeId || rows[0]?.id || ''
    if (id) await open(id)
  } finally {
    loading.value = false
  }
}

async function open(id: string) {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) return
  abortStream()
  sending.value = false
  activeId.value = id
  intent.value = ''
  if (route.params.id !== id) await router.replace(`/agent/${id}`)
  const detail = await getAgentConversation(workspaceId, id).catch(() => null)
  messages.value = detail?.messages ?? []
  jumpToBottom()
}

async function createNew() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) return
  const conversation = await createAgentConversation(workspaceId)
  conversations.value = [conversation, ...conversations.value]
  await open(conversation.id)
}

function stop() {
  abortController?.abort()
}

async function send() {
  const workspaceId = app.currentWorkspaceId
  const content = draft.value.trim()
  if (!workspaceId || !content || sending.value) return
  if (!activeId.value) await createNew()
  if (!activeId.value) return

  draft.value = ''
  sending.value = true
  intent.value = ''
  const stamp = Date.now()
  const userKey = `local-u-${stamp}`
  const assistantKey = `local-a-${stamp}`
  const createdAt = new Date().toISOString()
  messages.value.push(
    {
      id: userKey,
      clientKey: userKey,
      role: 'user',
      kind: 'TEXT',
      content,
      metadata: {},
      task_id: null,
      created_at: createdAt,
    },
    {
      id: assistantKey,
      clientKey: assistantKey,
      role: 'assistant',
      kind: 'TEXT',
      content: '',
      metadata: {},
      task_id: null,
      created_at: createdAt,
      streaming: true,
      progress: [],
    },
  )
  scrollToBottom(true)

  const controller = new AbortController()
  abortController = controller
  const placeholder = () => messages.value.find((m) => m.clientKey === assistantKey)

  try {
    await streamAgentMessage(
      workspaceId,
      activeId.value,
      content,
      mode.value,
      (event) => {
        const type = String(event.type)
        const row = placeholder()
        if (!row) return
        if (type === 'intent') {
          intent.value = String(event.intent ?? '')
        } else if (type === 'tool') {
          row.progress = [...(row.progress ?? []), { tool: String(event.tool), status: 'running' }]
        } else if (type === 'tool_result') {
          const hit = (row.progress ?? []).find(
            (item) => item.tool === String(event.tool) && item.status === 'running',
          )
          if (hit) {
            hit.status = 'done'
            hit.ok = Boolean(event.ok)
            row.progress = [...(row.progress ?? [])]
          }
        } else if (type === 'delta') {
          row.content += String(event.text ?? '')
          scrollToBottom()
        } else if (type === 'answer') {
          row.content = String(event.text ?? '')
          scrollToBottom()
        } else if (type === 'done') {
          const persisted = event.message as AgentMessage | undefined
          if (persisted) {
            Object.assign(row, persisted, {
              clientKey: assistantKey,
              streaming: false,
              stopped: false,
              error: null,
              progress: [],
            })
          } else {
            row.streaming = false
          }
          scrollToBottom()
        } else if (type === 'error') {
          row.streaming = false
          row.error = `执行失败：${String(event.message ?? '未知错误')}`
          scrollToBottom(true)
        }
      },
      controller.signal,
    )
    await refreshConversations(workspaceId)
  } catch (error) {
    if (controller.signal.aborted) {
      const row = placeholder()
      if (row) {
        row.streaming = false
        row.stopped = true
      }
    } else {
      const text = error instanceof Error ? error.message : '请求失败'
      const row = placeholder()
      if (row) {
        row.streaming = false
        row.error = `执行失败：${text}`
      }
      if (!draft.value.trim()) draft.value = content
      scrollToBottom(true)
    }
  } finally {
    if (abortController === controller) {
      abortController = null
      sending.value = false
    }
    scrollToBottom()
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead
        eyebrow="AGENT"
        title="系统助手"
        sub="它先读今天、任务、审批和记忆，再决定查什么；act 模式下可以把动作投成任务。"
      >
        <template #actions>
          <div class="mode-switch">
            <button :class="{ 'is-on': mode === 'read' }" @click="mode = 'read'">只读</button>
            <button :class="{ 'is-on': mode === 'act' }" @click="mode = 'act'">可行动</button>
          </div>
          <button class="btn btn--primary" @click="createNew"><Plus :size="14" />新对话</button>
        </template>
      </PageHead>

      <div class="agent-layout">
        <aside class="agent-list card">
          <div class="pane-head">会话<span class="mono muted">{{ conversations.length }}</span></div>
          <button
            v-for="conversation in conversations"
            :key="conversation.id"
            class="agent-row"
            :class="{ 'is-on': conversation.id === activeId }"
            @click="open(conversation.id)"
          >
            <span class="truncate">{{ conversation.title || '未命名对话' }}</span>
            <span class="mono muted">{{ relativeTime(conversation.updated_at) }}</span>
          </button>
          <div v-if="!conversations.length && !loading" class="empty" style="padding: var(--s6)">
            <Bot :size="22" />
            <span class="empty__body">还没有对话。问一句「我今天做了什么」。</span>
          </div>
        </aside>

        <section class="agent-main card">
          <div class="agent-head">
            <span class="chip chip--plain">{{ mode === 'act' ? '可行动' : '只读' }}</span>
            <span v-if="intent" class="chip chip--info">意图 {{ intent }}</span>
            <span class="grow" />
            <span class="mono muted">{{ messages.length }} 条消息</span>
          </div>

          <div ref="messagesEl" class="messages" @scroll="onScroll">
            <div v-if="!messages.length" class="empty" style="padding: var(--s8)">
              <Sparkles :size="24" />
              <span class="empty__body">问我：今天做了什么？有哪些失败任务？我的写作偏好是什么？</span>
            </div>

            <article
              v-for="message in messages"
              :key="message.clientKey ?? message.id"
              class="msg"
              :class="[message.role === 'user' ? 'msg--user' : 'msg--assistant', { 'msg--error': message.error }]"
            >
              <div class="mono msg-role">{{ message.role === 'user' ? '你' : 'XING' }}</div>

              <div v-if="message.role === 'assistant' && message.progress?.length" class="tool-line">
                <span
                  v-for="(item, index) in message.progress"
                  :key="`${item.tool}-${index}`"
                  class="tool-chip"
                  :class="{ 'is-bad': item.ok === false, 'is-done': item.status === 'done' }"
                >
                  <Loader2 v-if="item.status === 'running'" :size="11" class="spin" />
                  <Wrench v-else :size="11" />
                  {{ item.tool }}
                </span>
              </div>

              <div class="msg-body">
                <template v-if="message.content">{{ message.content }}<span v-if="message.streaming" class="stream-caret" /></template>
                <span v-else-if="message.streaming" class="msg-pending">
                  <Loader2 :size="13" class="spin" />
                  {{ message.progress?.length ? '正在整理回答…' : '正在思考…' }}
                </span>
                <span v-if="message.error" class="msg-error">{{ message.error }}</span>
                <span v-else-if="message.stopped" class="msg-note">已停止生成</span>
              </div>

              <div v-if="message.role === 'assistant' && citationsOf(message).length" class="cites">
                <span
                  v-for="(citation, index) in citationsOf(message)"
                  :key="index"
                  class="chip chip--plain"
                >
                  {{ citation.type }} · {{ citation.label || citation.id }}
                </span>
              </div>
            </article>

            <button v-if="hasNewBelow && !pinned" class="scroll-pill" type="button" @click="scrollToBottom(true)">
              回到底部
            </button>
          </div>

          <div class="composer">
            <textarea
              v-model="draft"
              class="textarea grow"
              rows="2"
              placeholder="问系统状态、任务、记忆，或让它排一个任务… ⌘Enter 发送"
              @keydown.meta.enter.prevent="send"
              @keydown.ctrl.enter.prevent="send"
            />
            <button v-if="sending" class="btn" type="button" @click="stop">
              <Square :size="13" />停止
            </button>
            <button v-else class="btn btn--primary" type="button" :disabled="!draft.trim()" @click="send">
              <Send :size="14" />发送
            </button>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.agent-layout {
  display: grid;
  grid-template-columns: 240px minmax(0, 1fr);
  gap: var(--s4);
  height: calc(100vh - 215px);
  min-height: 560px;
}
.agent-list,
.agent-main {
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-sm);
  font-weight: 600;
}
.agent-row {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 14px;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: var(--ink);
}
.agent-row:hover,
.agent-row.is-on {
  background: var(--surface-2);
}
.agent-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--line);
}
.messages {
  flex: 1;
  overflow: auto;
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.msg {
  max-width: 78%;
  padding: 11px 14px;
  border-radius: 14px;
}
.msg--user {
  align-self: flex-end;
  background: var(--ink);
  color: var(--surface);
}
.msg--assistant {
  align-self: flex-start;
  background: var(--surface-2);
}
.msg-role {
  font-size: var(--text-2xs);
  opacity: 0.6;
  margin-bottom: 5px;
}
.msg-body {
  white-space: pre-wrap;
  line-height: 1.7;
}
.cites {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.progress {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.composer {
  display: flex;
  gap: 8px;
  padding: 12px;
  border-top: 1px solid var(--line);
}
.mode-switch {
  display: flex;
  padding: 3px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-2);
}
.mode-switch button {
  border: 0;
  background: transparent;
  padding: 5px 12px;
  border-radius: 999px;
  cursor: pointer;
  color: var(--ink-3);
  font-size: var(--text-xs);
}
.mode-switch button.is-on {
  background: var(--surface);
  color: var(--ink);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}

.tool-line {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}
.tool-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  font-size: var(--text-2xs);
  color: var(--muted);
}
.tool-chip.is-bad {
  color: var(--bad);
  border-color: color-mix(in srgb, var(--bad) 35%, var(--line));
}
.msg-pending {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--muted);
  font-size: var(--text-xs);
}
.msg-error {
  display: block;
  margin-top: 6px;
  color: var(--bad);
  font-size: var(--text-xs);
  line-height: 1.6;
}
.msg-note {
  display: block;
  margin-top: 6px;
  color: var(--muted);
  font-size: var(--text-2xs);
}
.msg--error {
  border: 1px solid color-mix(in srgb, var(--bad) 30%, var(--line));
}
.stream-caret {
  display: inline-block;
  width: 2px;
  height: 1em;
  margin-left: 2px;
  vertical-align: -2px;
  background: currentColor;
  animation: caret-blink 1s steps(2, start) infinite;
}
@keyframes caret-blink {
  to { visibility: hidden; }
}
.scroll-pill {
  position: sticky;
  bottom: 0;
  align-self: center;
  padding: 4px 12px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  color: var(--ink-2);
  font-size: var(--text-2xs);
  cursor: pointer;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08);
}
</style>
