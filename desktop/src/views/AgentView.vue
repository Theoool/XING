<script setup lang="ts">
import { Bot, Loader2, Plus, Send, Sparkles, Wrench } from 'lucide-vue-next'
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
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

const conversations = ref<AgentConversation[]>([])
const activeId = ref('')
const messages = ref<AgentMessage[]>([])
const draft = ref('')
const mode = ref<AgentMode>('read')
const sending = ref(false)
const loading = ref(true)
const intent = ref('')
const liveAnswer = ref('')
const progress = ref<Array<{ tool: string; status: string; ok?: boolean }>>([])

function citationsOf(message: AgentMessage): Array<Record<string, string>> {
  const value = message.metadata.citations
  return Array.isArray(value) ? (value as Array<Record<string, string>>) : []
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
  activeId.value = id
  if (route.params.id !== id) await router.replace(`/agent/${id}`)
  const detail = await getAgentConversation(workspaceId, id).catch(() => null)
  messages.value = detail?.messages ?? []
  liveAnswer.value = ''
  progress.value = []
}

async function createNew() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) return
  const conversation = await createAgentConversation(workspaceId)
  conversations.value = [conversation, ...conversations.value]
  await open(conversation.id)
}

async function send() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId || !draft.value.trim() || sending.value) return
  if (!activeId.value) await createNew()
  if (!activeId.value) return

  const content = draft.value.trim()
  draft.value = ''
  sending.value = true
  intent.value = ''
  liveAnswer.value = ''
  progress.value = []
  messages.value.push({
    id: `local-${Date.now()}`,
    role: 'USER',
    kind: 'TEXT',
    content,
    metadata: {},
    task_id: null,
    created_at: new Date().toISOString(),
  })

  try {
    await streamAgentMessage(workspaceId, activeId.value, content, mode.value, (event) => {
      const type = String(event.type)
      if (type === 'intent') intent.value = String(event.intent ?? '')
      if (type === 'tool') {
        progress.value.push({ tool: String(event.tool), status: 'running' })
      }
      if (type === 'tool_result') {
        const row = progress.value.find((item) => item.tool === event.tool && item.status === 'running')
        if (row) {
          row.status = 'done'
          row.ok = Boolean(event.ok)
        }
      }
      if (type === 'answer') liveAnswer.value = String(event.text ?? '')
      if (type === 'error') app.toast(String(event.message ?? 'Agent 执行失败'), 'bad')
    })
    await open(activeId.value)
    const rows = await listAgentConversations(workspaceId).catch(() => conversations.value)
    conversations.value = rows
  } catch (error) {
    app.toast(error instanceof Error ? error.message : 'Agent 请求失败', 'bad')
  } finally {
    sending.value = false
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

          <div class="messages">
            <div v-if="!messages.length && !liveAnswer" class="empty" style="padding: var(--s8)">
              <Sparkles :size="24" />
              <span class="empty__body">问我：今天做了什么？有哪些失败任务？我的写作偏好是什么？</span>
            </div>

            <article
              v-for="message in messages"
              :key="message.id"
              class="msg"
              :class="message.role === 'user' ? 'msg--user' : 'msg--assistant'"
            >
              <div class="mono msg-role">{{ message.role === 'user' ? '你' : 'XING' }}</div>
              <div class="msg-body">{{ message.content }}</div>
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

            <div v-if="progress.length" class="progress">
              <span v-for="item in progress" :key="item.tool" class="chip" :class="item.ok === false ? 'chip--bad' : 'chip--info'">
                <Wrench :size="11" />{{ item.tool }}
              </span>
            </div>

            <article v-if="liveAnswer" class="msg msg--assistant">
              <div class="mono msg-role">XING</div>
              <div class="msg-body">{{ liveAnswer }}</div>
            </article>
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
            <button class="btn btn--primary" :disabled="sending || !draft.trim()" @click="send">
              <Loader2 v-if="sending" :size="14" class="spin" /><Send v-else :size="14" />
              {{ sending ? '执行中…' : '发送' }}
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
</style>
