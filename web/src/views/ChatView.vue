<script setup lang="ts">
import { BookOpen, CheckCircle2, Loader2, MessageSquare, Plus, Send, Sparkles } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'

import { askApi, assetsApi } from '@/api'
import { errorMessage } from '@/api/client'
import type { AskCitation, Asset, Conversation, ConversationDetail, ConversationMessage } from '@/api/types'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const toast = useToastStore()

const conversations = ref<Conversation[]>([])
const activeId = ref<string | null>(null)
const detail = ref<ConversationDetail | null>(null)
const assets = ref<Asset[]>([])
const archivedCount = ref(0)
const loading = ref(false)
const sending = ref(false)
const question = ref('')
const scopeType = ref<'WORKSPACE' | 'ASSET'>('WORKSPACE')
const scopeId = ref<string>('')

const activeConversation = computed(
  () => conversations.value.find((row) => row.id === activeId.value) ?? null,
)
const messages = computed(() => detail.value?.messages ?? [])
const canSend = computed(() => Boolean(question.value.trim()) && !sending.value)

async function loadConversations(): Promise<void> {
  if (!ws.currentId) return
  loading.value = true
  try {
    conversations.value = await askApi.list(ws.currentId)
    if (!activeId.value && conversations.value.length) {
      activeId.value = conversations.value[0].id
      await loadDetail()
    }
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    loading.value = false
  }
}

async function loadAssets(): Promise<void> {
  if (!ws.currentId) return
  try {
    const rows = await assetsApi.list(ws.currentId, { limit: 100 })
    archivedCount.value = rows.filter((row) => row.status === 'ARCHIVED').length
    assets.value = rows.filter((row) => row.status !== 'ARCHIVED')
  } catch {
    assets.value = []
    archivedCount.value = 0
  }
}

async function loadDetail(): Promise<void> {
  if (!ws.currentId || !activeId.value) return
  try {
    detail.value = await askApi.get(ws.currentId, activeId.value)
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function createConversation(): Promise<Conversation | null> {
  if (!ws.currentId) return null
  try {
    const created = await askApi.create(ws.currentId, {
      scope_type: scopeType.value,
      scope_id: scopeType.value === 'ASSET' ? scopeId.value || null : null,
    })
    conversations.value = [created, ...conversations.value]
    activeId.value = created.id
    detail.value = { conversation: created, messages: [], has_more: false, current_brief: null }
    return created
  } catch (err) {
    toast.push(errorMessage(err), 'error')
    return null
  }
}

async function send(): Promise<void> {
  if (!ws.currentId || !canSend.value) return
  const text = question.value.trim()
  question.value = ''
  sending.value = true
  try {
    let conversation = activeConversation.value
    if (!conversation) {
      conversation = await createConversation()
    }
    if (!conversation) return
    await askApi.send(ws.currentId, conversation.id, text)
    await loadDetail()
    await loadConversations()
  } catch (err) {
    question.value = text
    toast.push(errorMessage(err), 'error')
  } finally {
    sending.value = false
  }
}

async function saveAnswer(message: ConversationMessage): Promise<void> {
  if (!ws.currentId || !activeId.value) return
  try {
    await askApi.saveAsAsset(ws.currentId, activeId.value, message.id)
    toast.push('已保存为资产', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

function citationsOf(message: ConversationMessage): AskCitation[] {
  const raw = message.metadata?.citations
  return Array.isArray(raw) ? (raw as AskCitation[]) : []
}

function selectConversation(id: string): void {
  activeId.value = id
  void loadDetail()
}

function formatTime(value: string): string {
  return new Date(value).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

onMounted(async () => {
  await Promise.all([loadConversations(), loadAssets()])
})

watch(
  () => ws.currentId,
  async () => {
    activeId.value = null
    detail.value = null
    await Promise.all([loadConversations(), loadAssets()])
  },
)
</script>

<template>
  <div class="mx-auto flex max-w-[1320px] gap-4 px-8 py-9 lg:px-10">
    <aside class="w-[260px] shrink-0">
      <div class="mb-3 flex items-end justify-between">
        <div>
          <p class="eyebrow">Ask · 对话</p>
          <h1 class="display mt-1 text-[24px]">问你的内容</h1>
        </div>
        <button class="btn-primary h-9 px-3" @click="createConversation">
          <Plus :size="14" /> 新对话
        </button>
      </div>

      <div class="surface mb-3 p-3">
        <p class="mb-2 text-[10.5px] tracking-[0.12em] text-muted uppercase">新对话范围</p>
        <select v-model="scopeType" class="field h-9 text-[12px]">
          <option value="WORKSPACE">全部内容资产</option>
          <option value="ASSET">只问一篇资产</option>
        </select>
        <select v-if="scopeType === 'ASSET'" v-model="scopeId" class="field mt-2 h-9 text-[12px]">
          <option value="">选择资产…</option>
          <option v-for="asset in assets" :key="asset.id" :value="asset.id">{{ asset.title }}</option>
        </select>
        <p v-if="archivedCount" class="mt-2 text-[10.5px] leading-relaxed text-muted">
          有 {{ archivedCount }} 篇已归档资产不参与检索；可在内容库恢复。
        </p>
      </div>

      <div v-if="loading" class="surface flex items-center gap-2 p-4 text-[12px] text-muted">
        <Loader2 :size="13" class="animate-spin" /> 读取对话…
      </div>
      <div v-else class="grid gap-1.5">
        <button
          v-for="conversation in conversations"
          :key="conversation.id"
          class="w-full rounded-md border px-3 py-2.5 text-left transition"
          :class="activeId === conversation.id ? 'border-accent/50 bg-[#fbf7ef]' : 'border-line bg-white/50 hover:border-[#cfc6b6]'"
          @click="selectConversation(conversation.id)"
        >
          <span class="block truncate text-[12.5px] text-ink">{{ conversation.title || '未命名对话' }}</span>
          <span class="mt-1 block text-[10.5px] text-muted">
            {{ conversation.scope_type === 'ASSET' ? '单篇资产' : '全部内容' }} · {{ formatTime(conversation.updated_at) }}
          </span>
        </button>
        <p v-if="!conversations.length" class="rounded-md border border-line bg-white/50 px-3 py-4 text-[12px] leading-relaxed text-muted">
          还没有对话。先导入几篇内容，然后问一个只有你的内容能回答的问题。
        </p>
      </div>
    </aside>

    <main class="surface flex min-h-[720px] min-w-0 flex-1 flex-col">
      <header class="flex items-center justify-between border-b border-line-soft px-5 py-4">
        <div>
          <p class="text-[13px] font-medium text-ink">{{ activeConversation?.title || '新的内容对话' }}</p>
          <p class="mt-1 text-[11px] text-muted">
            只基于你的内容回答；每个结论都会带引用。
          </p>
        </div>
        <span class="inline-flex items-center gap-1.5 rounded-full bg-[#f1eee7] px-2.5 py-1 text-[10.5px] text-ink-2">
          <Sparkles :size="12" /> RAG
        </span>
      </header>

      <div class="flex-1 space-y-4 overflow-y-auto px-5 py-5">
        <div v-if="!messages.length" class="grid h-full place-items-center">
          <div class="max-w-[520px] text-center">
            <MessageSquare :size="28" class="mx-auto text-muted" />
            <p class="mt-3 text-[15px] text-ink">先问一个只有你的内容能回答的问题。</p>
            <p class="mt-1 text-[12px] leading-relaxed text-muted">
              例如：“我对内容资产生成的核心判断是什么？”<br />
              “我有哪些证据支持这个判断？”<br />
              “把这几篇里关于选题的观点整理成 5 条。”
            </p>
          </div>
        </div>

        <div v-for="message in messages" :key="message.id" class="flex gap-3" :class="message.role === 'user' ? 'justify-end' : 'justify-start'">
          <div
            class="max-w-[78%] rounded-lg px-4 py-3 text-[13px] leading-relaxed"
            :class="message.role === 'user' ? 'bg-ink text-[#f6f1e8]' : 'border border-line bg-[#fbfaf7] text-ink-2'"
          >
            <div class="whitespace-pre-wrap">{{ message.content }}</div>

            <div v-if="message.role === 'assistant' && citationsOf(message).length" class="mt-3 border-t border-line-soft pt-3">
              <p class="mb-2 flex items-center gap-1.5 text-[10.5px] tracking-[0.1em] text-muted uppercase">
                <BookOpen :size="11" /> 引用
              </p>
              <div class="grid gap-1.5">
                <div v-for="citation in citationsOf(message)" :key="`${citation.source_type}-${citation.chunk_id}`" class="rounded border border-line bg-white/60 px-2.5 py-2">
                  <p class="text-[11px] font-medium text-ink">[{{ citation.n }}] {{ citation.title }}</p>
                  <p class="mt-0.5 line-clamp-2 text-[10.5px] leading-relaxed text-muted">{{ citation.snippet }}</p>
                </div>
              </div>
              <button class="btn-ghost btn-sm mt-2" @click="saveAnswer(message)">
                <CheckCircle2 :size="12" /> 保存为资产
              </button>
            </div>
            <p class="mt-2 text-[10px] opacity-50">{{ formatTime(message.created_at) }}</p>
          </div>
        </div>

        <div v-if="sending" class="flex items-center gap-2 text-[12px] text-muted">
          <Loader2 :size="14" class="animate-spin" /> 正在检索并回答…
        </div>
      </div>

      <footer class="border-t border-line-soft p-4">
        <div class="flex items-end gap-2">
          <textarea
            v-model="question"
            rows="2"
            class="field flex-1 resize-none leading-relaxed"
            placeholder="问你的内容…（Enter 发送，Shift+Enter 换行）"
            @keydown.enter.exact.prevent="send"
          />
          <button class="btn-primary h-10 px-4" :disabled="!canSend" @click="send">
            <Loader2 v-if="sending" :size="14" class="animate-spin" />
            <Send v-else :size="14" />
            发送
          </button>
        </div>
      </footer>
    </main>
  </div>
</template>
