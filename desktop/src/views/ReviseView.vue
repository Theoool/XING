<script setup lang="ts">
import { ArrowLeft, Loader2, MessageSquare, PenLine, RefreshCw, Send, Sparkles } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { getAsset, waitForTask } from '@/api'
import {
  createConversation,
  getConversation,
  listConversations,
  rewriteSegment,
  streamConversationMessage,
  type Conversation,
  type ConversationMessage,
} from '@/api/conversations'
import type { Asset } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

interface Segment { index: number; text: string }

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const asset = ref<Asset | null>(null)
const conversations = ref<Conversation[]>([])
const activeConversation = ref<Conversation | null>(null)
const messages = ref<ConversationMessage[]>([])
const loading = ref(true)
const busy = ref('')
const streamingId = ref('')
const draft = ref('')
const selectedSegment = ref<number | null>(null)

const body = computed(() => asset.value?.current_version?.body ?? '')
const segments = computed<Segment[]>(() => splitSegments(body.value))

function splitSegments(markdown: string): Segment[] {
  if (!markdown.trim()) return []
  const lines = markdown.replace(/\r\n/g, '\n').split('\n')
  const out: Segment[] = []
  let buf: string[] = []
  let inCode = false
  const flush = () => {
    const text = buf.join('\n').trim()
    if (text) out.push({ index: out.length, text })
    buf = []
  }
  for (const line of lines) {
    if (line.trim().startsWith('```') || line.trim().startsWith('~~~')) inCode = !inCode
    if (!inCode && !line.trim()) { flush(); continue }
    buf.push(line)
  }
  flush()
  return out
}

async function hashSegment(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text)
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 16)
}

async function load() {
  const wsId = app.currentWorkspaceId
  const id = typeof route.params.assetId === 'string' ? route.params.assetId : ''
  if (!wsId || !id) { loading.value = false; return }
  loading.value = true
  try {
    asset.value = await getAsset(wsId, id).catch(() => null)
    conversations.value = await listConversations(wsId, { content_id: id, limit: 20 }).catch(() => [])
    let conv = conversations.value[0]
    if (!conv) conv = await createConversation(wsId, { title: `修订：${asset.value?.title ?? '未命名'}`, content_id: id, kind: 'REVISE' })
    if (conv) {
      activeConversation.value = conv
      const detail = await getConversation(wsId, conv.id).catch(() => null)
      messages.value = detail?.messages ?? []
    }
  } finally { loading.value = false }
}

async function send() {
  const text = draft.value.trim()
  if (!text || !activeConversation.value || busy.value) return
  busy.value = 'send'
  const conversationId = activeConversation.value.id
  const stamp = Date.now()
  const tempUserId = `local-u-${stamp}`
  const tempAssistantId = `stream-a-${stamp}`
  const createdAt = new Date().toISOString()
  messages.value.push(
    { id: tempUserId, role: 'USER', kind: 'TEXT', content: text, metadata: {}, task_id: null, created_at: createdAt },
    { id: tempAssistantId, role: 'ASSISTANT', kind: 'TEXT', content: '', metadata: {}, task_id: null, created_at: createdAt },
  )
  streamingId.value = tempAssistantId
  draft.value = ''
  let streamError = ''
  try {
    await streamConversationMessage(
      app.currentWorkspaceId,
      conversationId,
      { content: text, segment_index: selectedSegment.value ?? undefined },
      {
        onDelta: (chunk) => {
          const row = messages.value.find((m) => m.id === tempAssistantId)
          if (row) row.content += chunk
        },
        onDone: (out) => {
          const userRow = messages.value.find((m) => m.id === tempUserId)
          if (userRow) Object.assign(userRow, out.user_message)
          const assistantRow = messages.value.find((m) => m.id === tempAssistantId)
          if (assistantRow) Object.assign(assistantRow, out.assistant_message)
        },
        onError: (message) => { streamError = message },
      },
    )
    if (streamError) throw new Error(streamError)
    selectedSegment.value = null
  } catch (e) {
    messages.value = messages.value.filter((m) => m.id !== tempAssistantId)
    if (!draft.value.trim()) draft.value = text
    app.toast(e instanceof Error ? e.message : '发送失败', 'bad')
  } finally {
    streamingId.value = ''
    busy.value = ''
  }
}

async function rewrite(index: number) {
  if (!activeConversation.value || !asset.value) return
  const instruction = await app.prompt({
    title: `重写第 ${index + 1} 段`,
    body: '告诉助手这一段要怎么改；会生成新版本，不覆盖原稿。',
    placeholder: '更具体一些，保留原有引用',
    defaultValue: '更具体一些，保留原有引用',
    confirmText: '开始重写',
  })
  if (!instruction?.trim()) return
  busy.value = `segment-${index}`
  try {
    const seg = segments.value[index]
    const ref = await rewriteSegment(app.currentWorkspaceId, activeConversation.value.id, index, {
      base_version: asset.value.current_version_number,
      segment_index: index,
      segment_hash: await hashSegment(seg.text),
      instruction: instruction.trim(),
    })
    await waitForTask(app.currentWorkspaceId, ref.task_id, () => undefined, 1500, 180000)
    await load()
    app.toast('段落已重写', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '重写失败', 'bad') }
  finally { busy.value = '' }
}

function useSegment(index: number) {
  selectedSegment.value = index
  draft.value = `把第 ${index + 1} 段改得更具体，保留引用。`
}

onMounted(load)
watch(() => route.params.assetId, () => { if (route.name === 'revise') void load() })
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead eyebrow="修订 · 对话修订" :title="asset?.title ?? '对话修订'" sub="左正文、右修订对话：改动以新版本保存，不覆盖原稿。">
        <template #actions>
          <button class="btn btn--sm" @click="router.push(`/library/${route.params.assetId}`)"><ArrowLeft :size="13" />回到资产</button>
          <button class="btn btn--sm" :disabled="loading" @click="load"><RefreshCw :size="13" />刷新</button>
        </template>
      </PageHead>

      <div v-if="loading" class="col gap-3"><div v-for="i in 5" :key="i" class="skeleton" style="height: 60px" /></div>
      <div v-else-if="asset" class="revise-layout">
        <section class="card revise-doc">
          <div class="section__head" style="padding: var(--s3) var(--s3-5); border-bottom: 1px solid var(--line)">
            <span class="section__title">正文 · {{ segments.length }} 段</span><span class="spacer" /><span class="mono muted">v{{ asset.current_version_number }}</span>
          </div>
          <div class="segments">
            <div v-for="seg in segments" :key="seg.index" class="seg" :class="{ 'is-on': selectedSegment === seg.index }">
              <span class="seg__no mono">{{ String(seg.index + 1).padStart(2, '0') }}</span>
              <div class="grow">
                <p class="seg__text selectable">{{ seg.text }}</p>
                <div class="row gap-2" style="margin-top: var(--s1-5)">
                  <button class="link" @click="useSegment(seg.index)"><MessageSquare :size="12" />对这段说</button>
                  <button class="link" :disabled="busy === `segment-${seg.index}`" @click="rewrite(seg.index)"><PenLine :size="12" />重写本段</button>
                </div>
              </div>
            </div>
            <EmptyState v-if="!segments.length" title="正文为空" body="先导入或生成一篇初稿。"><template #icon><PenLine :size="18" /></template></EmptyState>
          </div>
        </section>

        <aside class="card revise-chat">
          <div class="section__head" style="padding: var(--s3) var(--s3-5); border-bottom: 1px solid var(--line)"><span class="section__title">修订对话</span><span class="spacer" /><span class="mono muted">{{ messages.length }}</span></div>
          <div class="revise-messages">
            <article v-for="m in messages" :key="m.id" class="rmsg" :class="`rmsg--${m.role.toLowerCase()}`">
              <span class="mono muted">{{ m.role === 'USER' ? '你' : 'XING' }} · {{ relativeTime(m.created_at) }}</span>
              <p>{{ m.content }}<span v-if="streamingId === m.id && !m.content" class="muted">思考中…</span></p>
            </article>
            <div v-if="!messages.length" class="empty" style="padding: var(--s6)"><Sparkles :size="18" /><span>直接说你想改什么</span></div>
          </div>
          <div class="revise-composer">
            <textarea v-model="draft" class="textarea" rows="3" placeholder="例如：把开头改得更具体，保留所有引用" @keydown.meta.enter.prevent="send" @keydown.ctrl.enter.prevent="send" />
            <button class="btn btn--primary" :disabled="busy === 'send' || !draft.trim()" @click="send"><Loader2 v-if="busy === 'send'" :size="14" class="spin" /><Send v-else :size="14" />发送</button>
          </div>
        </aside>
      </div>
      <EmptyState v-else title="资产不存在" body="返回资产库重新选择。"><template #icon><PenLine :size="18" /></template></EmptyState>
    </div>
  </div>
</template>

<style scoped>
.revise-layout { display: grid; grid-template-columns: minmax(0, 1fr) 380px; gap: var(--s4); height: calc(100dvh - 210px); min-height: 420px; }
.revise-doc, .revise-chat { display: flex; flex-direction: column; min-height: 0; overflow: hidden; }
.segments { flex: 1; overflow: auto; padding: var(--s3-5); }
.seg { display: flex; gap: var(--s3); padding: var(--s2-5); border-radius: var(--r-sm); border: 1px solid transparent; }
.seg:hover, .seg.is-on { border-color: var(--line); background: var(--surface-2); }
.seg__no { color: var(--muted); font-size: var(--text-label); padding-top: var(--s1); }
.seg__text { white-space: pre-wrap; font-size: var(--text-body-sm); line-height: 1.85; color: var(--ink-2); }
.revise-messages { flex: 1; overflow: auto; padding: var(--s3-5); display: flex; flex-direction: column; gap: var(--s3); }
.rmsg { max-width: 92%; padding: var(--s2-5) var(--s3); border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface); }
.rmsg--user { align-self: flex-end; background: var(--accent-soft); }
.rmsg p { margin-top: var(--s1); white-space: pre-wrap; font-size: var(--text-body-sm); line-height: 1.7; color: var(--ink-2); }
.revise-composer { padding: var(--s3); border-top: 1px solid var(--line); background: var(--surface-2); display: flex; flex-direction: column; gap: var(--s2); }
.revise-composer .textarea { resize: none; }
@container viewport (width < 960px) {
  .revise-layout { grid-template-columns: 1fr; height: auto; min-height: 0; }
  .revise-doc { max-height: 60dvh; }
  .revise-chat { min-height: 360px; max-height: 70dvh; }
}
</style>
