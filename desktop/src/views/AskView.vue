<script setup lang="ts">
import { ArrowRight, BookOpen, Loader2, MessageSquare, Plus, Quote, Save, Send, Sparkles, Square } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { listAssets } from '@/api'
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
import type { Asset } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import EmptyState from '@/components/EmptyState.vue'
import PageHead from '@/components/PageHead.vue'
import { useChatScroll } from '@/composables/useChatScroll'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

type UiAskMessage = AskMessage & {
  /** 本地稳定 key：流式占位换成落库消息后不变，避免 DOM 重挂 / 滚动跳动。 */
  clientKey?: string
  streaming?: boolean
  stopped?: boolean
  error?: string | null
}

const app = useAppStore()
const route = useRoute()
const router = useRouter()

const conversations = ref<AskConversation[]>([])
const messages = ref<UiAskMessage[]>([])
const assets = ref<Asset[]>([])
const assetOptions = computed(() => [
  { value: '', label: '选择一篇' },
  ...assets.value.map((a) => ({ value: a.id, label: a.title })),
])
const activeId = ref('')
const draft = ref('')
const loading = ref(true)
const sending = ref(false)
const savingId = ref('')
/** 流式期间接管右侧「引用与来源」：先清空旧引用，等 citations 事件到达后再展示。 */
const citationsLive = ref(false)
const citationsReady = ref(false)
const liveCitations = ref<AskCitation[]>([])
const messagesEl = ref<HTMLElement | null>(null)
const { onScroll, scrollToBottom, jumpToBottom, hasNewBelow, pinned } = useChatScroll(messagesEl)
const newOpen = ref(false)
const newForm = ref<{ title: string; scope_type: 'WORKSPACE' | 'ASSET'; scope_id: string }>({
  title: '',
  scope_type: 'WORKSPACE',
  scope_id: '',
})

let abortController: AbortController | null = null

const activeConversation = computed(() => conversations.value.find((c) => c.id === activeId.value) ?? null)
const latestCitations = computed<AskCitation[]>(() => {
  if (citationsLive.value) return liveCitations.value
  for (let i = messages.value.length - 1; i >= 0; i--) {
    const citations = messages.value[i].metadata?.citations
    if (citations?.length) return citations
  }
  return []
})
const scopeLabel = computed(() => {
  const c = activeConversation.value
  if (!c) return ''
  if (c.scope_type === 'ASSET' && c.scope_id) return `单篇：${assets.value.find((a) => a.id === c.scope_id)?.title ?? c.scope_id}`
  return '全工作区'
})

function abortStream() {
  abortController?.abort()
  abortController = null
}

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    const [list, assetRows] = await Promise.all([
      listAskConversations(wsId).catch(() => []),
      listAssets(wsId, { limit: 100 }).catch(() => []),
    ])
    conversations.value = list
    assets.value = assetRows
    const routeId = typeof route.params.id === 'string' ? route.params.id : ''
    const id = routeId || list[0]?.id || ''
    if (id) await openConversation(id)
  } finally { loading.value = false }
}

async function openConversation(id: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  abortStream()
  sending.value = false
  activeId.value = id
  citationsLive.value = false
  citationsReady.value = false
  liveCitations.value = []
  if (route.params.id !== id) await router.replace(`/ask/${id}`)
  const detail = await getAskConversation(wsId, id).catch(() => null)
  messages.value = detail?.messages ?? []
  jumpToBottom()
}

async function createNew() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  try {
    const conv = await createAskConversation(wsId, {
      title: newForm.value.title.trim() || undefined,
      scope_type: newForm.value.scope_type,
      scope_id: newForm.value.scope_type === 'ASSET' ? newForm.value.scope_id : null,
    })
    conversations.value.unshift(conv)
    newOpen.value = false
    newForm.value = { title: '', scope_type: 'WORKSPACE', scope_id: '' }
    await openConversation(conv.id)
  } catch (e) { app.toast(e instanceof Error ? e.message : '创建失败', 'bad') }
}

function stop() {
  abortController?.abort()
}

async function send() {
  const wsId = app.currentWorkspaceId
  const content = draft.value.trim()
  const conversationId = activeId.value
  if (!wsId || !conversationId || !content || sending.value) return

  sending.value = true
  citationsLive.value = true
  citationsReady.value = false
  liveCitations.value = []

  const stamp = Date.now()
  const userKey = `local-u-${stamp}`
  const assistantKey = `local-a-${stamp}`
  const createdAt = new Date().toISOString()
  messages.value.push(
    { id: userKey, clientKey: userKey, role: 'USER', kind: 'TEXT', content, metadata: {}, task_id: null, created_at: createdAt },
    { id: assistantKey, clientKey: assistantKey, role: 'ASSISTANT', kind: 'TEXT', content: '', metadata: {}, task_id: null, created_at: createdAt, streaming: true },
  )
  draft.value = ''
  scrollToBottom(true)

  const controller = new AbortController()
  abortController = controller
  const assistantRow = () => messages.value.find((m) => m.clientKey === assistantKey)
  const userRow = () => messages.value.find((m) => m.clientKey === userKey)
  let streamError = ''

  try {
    await streamAskMessage(
      wsId,
      conversationId,
      content,
      {
        onCitations: (citations) => {
          liveCitations.value = citations
          citationsReady.value = true
        },
        onDelta: (chunk) => {
          const row = assistantRow()
          if (row) row.content += chunk
          scrollToBottom()
        },
        onDone: (out) => {
          const u = userRow()
          if (u) Object.assign(u, out.user_message, { clientKey: userKey })
          const a = assistantRow()
          if (a) {
            Object.assign(a, out.assistant_message, {
              clientKey: assistantKey,
              streaming: false,
              stopped: false,
              error: null,
            })
          }
          citationsLive.value = false
          const conv = conversations.value.find((c) => c.id === conversationId)
          if (conv) conv.updated_at = new Date().toISOString()
          scrollToBottom()
        },
        onError: (message) => {
          streamError = message
        },
      },
      controller.signal,
    )
    if (streamError) {
      const row = assistantRow()
      if (row) {
        row.streaming = false
        row.error = `回答失败：${streamError}`
      }
      // 检索都没跑完时，右侧引用面板不能永远停在「正在检索」。
      if (!citationsReady.value) citationsLive.value = false
      scrollToBottom(true)
    }
  } catch (error) {
    if (controller.signal.aborted) {
      const row = assistantRow()
      if (row) {
        row.streaming = false
        row.stopped = true
      }
    } else {
      const message = error instanceof Error ? error.message : '请求失败'
      const row = assistantRow()
      if (row) {
        row.streaming = false
        row.error = `回答失败：${message}`
      }
      citationsLive.value = false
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

async function saveAsAsset(message: AskMessage) {
  const wsId = app.currentWorkspaceId
  if (!wsId || !activeId.value) return
  savingId.value = message.id
  try {
    const asset = await saveAskAnswerAsAsset(wsId, activeId.value, message.id)
    app.toast('回答已保存为资产', 'ok')
    await router.push(`/library/${asset.id}`)
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { savingId.value = '' }
}

function openCitation(c: AskCitation) {
  if (c.source_type === 'CONTENT') void router.push(`/library/${c.source_id}`)
  else void router.push(`/library?knowledge=${c.source_id}`)
}

onMounted(load)
watch(() => route.params.id, (id) => { if (typeof id === 'string' && id && id !== activeId.value) void openConversation(id) })
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead eyebrow="ASK 问答" title="先问清楚，再决定写什么" sub="回答只基于你的资产与知识条目；每一条引用都能点回原文。">
        <template #actions>
          <button class="btn btn--primary" @click="newOpen = true"><Plus :size="14" />新建问答</button>
        </template>
      </PageHead>

      <div class="ask-layout">
        <aside class="ask-list card">
          <div class="pane__head"><span class="section__title">会话</span><span class="mono muted">{{ conversations.length }}</span></div>
          <div v-if="loading" class="col gap-2" style="padding: 10px"><div v-for="i in 5" :key="i" class="skeleton" style="height: 50px" /></div>
          <EmptyState v-else-if="!conversations.length" title="还没有问答" body="新建一个会话，先问你的资产。">
            <template #icon><MessageSquare :size="18" /></template>
          </EmptyState>
          <button v-for="c in conversations" v-else :key="c.id" class="ask-row" :class="{ 'is-on': activeId === c.id }" @click="openConversation(c.id)">
            <span class="truncate" style="font-size: var(--text-sm)">{{ c.title || '未命名问答' }}</span>
            <span class="mono muted">{{ c.scope_type === 'ASSET' ? '单篇' : '工作区' }} · {{ relativeTime(c.updated_at) }}</span>
          </button>
        </aside>

        <section class="ask-main card">
          <template v-if="activeConversation">
            <div class="ask-head">
              <div>
                <h2 class="display" style="font-size: var(--text-lg)">{{ activeConversation.title || '未命名问答' }}</h2>
                <span class="mono muted">{{ scopeLabel }}</span>
              </div>
              <span class="chip chip--plain">{{ activeConversation.status }}</span>
            </div>
            <div ref="messagesEl" class="messages" @scroll="onScroll">
              <div v-if="!messages.length" class="empty" style="padding: var(--s8)">
                <Sparkles :size="18" /><span>问一个和资产有关的问题</span>
                <span class="empty__body">例如：我的资产里关于 AI 采用率有哪些互相矛盾的判断？</span>
              </div>
              <article
                v-for="m in messages"
                :key="m.clientKey ?? m.id"
                class="msg"
                :class="[`msg--${m.role.toLowerCase()}`, { 'msg--error': m.error }]"
              >
                <div class="msg__role mono">{{ m.role === 'USER' ? '你' : 'XING' }}</div>
                <div class="msg__body">
                  <template v-if="m.content">{{ m.content }}<span v-if="m.streaming" class="stream-caret" /></template>
                  <span v-else-if="m.streaming" class="msg__pending">
                    <Loader2 :size="13" class="spin" />
                    {{ citationsReady ? '正在生成回答…' : '正在检索资料…' }}
                  </span>
                  <span v-if="m.error" class="msg__error">{{ m.error }}</span>
                  <span v-else-if="m.stopped" class="msg__note">已停止生成</span>
                </div>
                <div v-if="m.role === 'ASSISTANT' && !m.streaming && !m.error" class="msg__actions">
                  <button class="link" :disabled="savingId === m.id" @click="saveAsAsset(m)">
                    <Save :size="12" />{{ savingId === m.id ? '保存中…' : '存为资产' }}
                  </button>
                </div>
              </article>
              <button v-if="hasNewBelow && !pinned" class="scroll-pill" type="button" @click="scrollToBottom(true)">
                回到底部
              </button>
            </div>
            <div class="composer">
              <textarea v-model="draft" class="textarea" rows="3" placeholder="问你的资产… ⌘Enter 发送" @keydown.meta.enter.prevent="send" @keydown.ctrl.enter.prevent="send" />
              <button v-if="sending" class="btn" type="button" @click="stop">
                <Square :size="13" />停止
              </button>
              <button v-else class="btn btn--primary" type="button" :disabled="!draft.trim()" @click="send">
                <Send :size="14" />发送
              </button>
            </div>
          </template>
          <EmptyState v-else title="选择一个会话" body="左侧新建或打开一个问答。">
            <template #icon><MessageSquare :size="18" /></template>
          </EmptyState>
        </section>

        <aside class="ask-cites card">
          <div class="pane__head"><span class="section__title">引用与来源</span><span class="mono muted">{{ latestCitations.length }}</span></div>
          <div v-if="latestCitations.length" class="col gap-3" style="padding: 12px">
            <button v-for="c in latestCitations" :key="c.chunk_id" class="cite-card" @click="openCitation(c)">
              <div class="row gap-2"><span class="mono">[{{ c.n }}]</span><span class="truncate">{{ c.title }}</span></div>
              <p>{{ c.snippet }}</p>
              <span class="mono muted">{{ c.source_type }} · {{ c.score.toFixed(3) }}</span>
            </button>
          </div>
          <div v-else-if="citationsLive && !citationsReady" class="col gap-2" style="padding: 14px">
            <span class="row gap-2 muted" style="font-size: var(--text-xs)"><Loader2 :size="12" class="spin" />正在检索相关资料…</span>
          </div>
          <EmptyState
            v-else
            :title="citationsLive ? '这次没有可引用的资料' : '还没有引用'"
            :body="citationsLive ? '回答会基于已有上下文给出，但不会带来源标号。' : '发一个问题，回答用到的材料会出现在这里。'"
          >
            <template #icon><Quote :size="18" /></template>
          </EmptyState>
          <div class="pane__foot-note"><BookOpen :size="12" /><span>引用来自检索命中，不是模型自述。</span></div>
        </aside>
      </div>
    </div>

    <BaseModal :open="newOpen" title="新建问答" subtitle="选择全工作区，或只问某一篇资产。" :width="520" @close="newOpen = false">
      <div class="col gap-4">
        <div class="field"><label class="field__label">标题<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label><input v-model="newForm.title" class="input" placeholder="例如：AI 采用率的主要矛盾" /></div>
        <div class="field">
          <label class="field__label">范围</label>
          <BaseSelect
            v-model="newForm.scope_type"
            :options="[
              { value: 'WORKSPACE', label: '全工作区' },
              { value: 'ASSET', label: '单篇资产' },
            ]"
          />
        </div>
        <div v-if="newForm.scope_type === 'ASSET'" class="field">
          <label class="field__label">资产</label>
          <BaseSelect v-model="newForm.scope_id" :options="assetOptions" placeholder="选择一篇" />
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="newOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="newForm.scope_type === 'ASSET' && !newForm.scope_id" @click="createNew">创建并打开 <ArrowRight :size="13" /></button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.ask-layout { display: grid; grid-template-columns: 250px minmax(0, 1fr) 300px; gap: var(--s4); height: calc(100vh - 215px); min-height: 560px; }
.ask-list, .ask-main, .ask-cites { min-height: 0; overflow: hidden; display: flex; flex-direction: column; }
.ask-row { display: flex; flex-direction: column; gap: 4px; padding: 10px 12px; border: 0; border-top: 1px solid var(--line); text-align: left; background: transparent; cursor: pointer; }
.ask-row:hover, .ask-row.is-on { background: var(--surface-2); }
.ask-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s3); padding: 14px 16px; border-bottom: 1px solid var(--line); }
.messages { flex: 1; overflow: auto; padding: 16px; display: flex; flex-direction: column; gap: 14px; }
.msg { max-width: 82%; padding: 11px 13px; border-radius: var(--r-md); border: 1px solid var(--line); background: var(--surface); }
.msg--user { align-self: flex-end; background: var(--accent-soft); border-color: color-mix(in srgb, var(--accent) 25%, var(--line)); }
.msg--assistant { align-self: flex-start; }
.msg__role { font-size: var(--text-2xs); color: var(--muted); margin-bottom: 5px; }
.msg__body { white-space: pre-wrap; font-size: var(--text-sm); line-height: 1.75; color: var(--ink-2); }
.msg__actions { margin-top: 8px; }
.composer { display: flex; align-items: flex-end; gap: 8px; padding: 12px 14px; border-top: 1px solid var(--line); background: var(--surface-2); }
.composer .textarea { flex: 1; resize: none; }
.cite-card { display: flex; flex-direction: column; gap: 5px; width: 100%; padding: 10px 12px; text-align: left; border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface); cursor: pointer; }
.cite-card:hover { border-color: var(--accent); }
.cite-card p { font-size: var(--text-xs); line-height: 1.6; color: var(--ink-2); }
@media (max-width: 1200px) { .ask-layout { grid-template-columns: 220px minmax(0, 1fr); } .ask-cites { grid-column: 1 / -1; max-height: 260px; } }

.msg__pending { display: inline-flex; align-items: center; gap: 6px; color: var(--muted); font-size: var(--text-xs); }
.msg__error { display: block; margin-top: 6px; color: var(--bad); font-size: var(--text-xs); line-height: 1.6; }
.msg__note { display: block; margin-top: 6px; color: var(--muted); font-size: var(--text-2xs); }
.msg--error { border-color: color-mix(in srgb, var(--bad) 30%, var(--line)); }
.stream-caret { display: inline-block; width: 2px; height: 1em; margin-left: 2px; vertical-align: -2px; background: currentColor; animation: caret-blink 1s steps(2, start) infinite; }
@keyframes caret-blink { to { visibility: hidden; } }
.scroll-pill { position: sticky; bottom: 0; align-self: center; padding: 4px 12px; border: 1px solid var(--line); border-radius: 999px; background: var(--surface); color: var(--ink-2); font-size: var(--text-2xs); cursor: pointer; box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08); }
</style>
