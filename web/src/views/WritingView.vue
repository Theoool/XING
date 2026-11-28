<script setup lang="ts">
/** 写作台：对话成稿的入口。
 *
 * 左边是会话列表，右边是当前会话。为什么不是「一个输入框直接开写」：
 * 一篇文章的来回会持续几天（今天定简报、明天改第三节），会话本身是一个
 * 需要被找回来的东西 —— 它得有标题、有最近活动时间、能被归档。
 *
 * ``?c=<conversation_id>`` 让会话可分享、可刷新。用 query 而不是路径段：
 * 会话是「写作台里的一个标签」，不是独立页面，切会话不该整页重挂。
 */
import { Loader2, Plus } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { conversationsApi } from '@/api'
import { errorMessage } from '@/api/client'
import type { Conversation } from '@/api/types'
import ConversationPanel from '@/components/ConversationPanel.vue'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const toast = useToastStore()
const route = useRoute()
const router = useRouter()

const rows = ref<Conversation[]>([])
const loading = ref(false)
const creating = ref(false)
const error = ref('')

const activeId = computed(() => {
  const raw = route.query.c
  return typeof raw === 'string' && raw ? raw : (rows.value[0]?.id ?? null)
})

async function load(): Promise<void> {
  if (!ws.currentId) return
  loading.value = true
  error.value = ''
  try {
    rows.value = await conversationsApi.list(ws.currentId, { limit: 50 })
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

function open(id: string): void {
  void router.replace({ query: { ...route.query, c: id } })
}

async function create(): Promise<void> {
  if (!ws.currentId || creating.value) return
  creating.value = true
  try {
    const created = await conversationsApi.create(ws.currentId)
    rows.value = [created, ...rows.value]
    open(created.id)
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    creating.value = false
  }
}

/** 正文章写完了：把会话的 content_id 记住，并提示去内容库。 */
async function onDrafted(contentId: string): Promise<void> {
  toast.push('正文已写好，正在内容库里等你审核', 'success')
  await load()
  void router.push(`/w/${ws.currentId}/contents/${contentId}`)
}

watch(() => ws.currentId, load)
onMounted(load)
</script>

<template>
  <div class="flex h-full min-h-0">
    <!-- 会话列表 -->
    <aside class="flex w-64 shrink-0 flex-col border-r border-line bg-paper-2/50">
      <div class="flex items-center gap-2 px-3 py-3">
        <h1 class="flex-1 font-serif text-[15px] text-ink">写作台</h1>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-ink-2 hover:bg-paper disabled:opacity-50"
          :disabled="creating"
          @click="create"
        >
          <Loader2 v-if="creating" class="size-3 animate-spin" />
          <Plus v-else class="size-3" />
          新对话
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        <p v-if="loading" class="px-2 py-3 text-[12px] text-muted">加载中…</p>
        <p v-else-if="error" class="px-2 py-3 text-[12px] text-bad">{{ error }}</p>
        <p v-else-if="!rows.length" class="px-2 py-3 text-[12px] text-muted">
          还没有对话。点「新对话」，说一句你想写什么。
        </p>

        <button
          v-for="row in rows"
          :key="row.id"
          type="button"
          class="mb-0.5 w-full rounded-md px-2 py-1.5 text-left transition-colors"
          :class="
            row.id === activeId
              ? 'bg-accent-soft text-accent'
              : 'text-ink-2 hover:bg-[#efece4]'
          "
          @click="open(row.id)"
        >
          <p class="truncate text-[12.5px] font-medium">
            {{ row.title || '未命名对话' }}
          </p>
          <p class="mt-0.5 flex items-center gap-1 text-[10.5px] text-muted">
            <span>{{ row.kind === 'REVISE' ? '改稿' : '从零写' }}</span>
            <span>·</span>
            <span>{{ new Date(row.updated_at).toLocaleDateString('zh-CN') }}</span>
            <span v-if="row.current_brief_message_id" class="text-accent">· 有简报</span>
          </p>
        </button>
      </div>
    </aside>

    <!-- 当前会话 -->
    <div v-if="activeId" class="flex min-h-0 min-w-0 flex-1 flex-col">
      <ConversationPanel
        :key="activeId"
        :ws-id="ws.currentId ?? ''"
        :conversation-id="activeId"
        @drafted="onDrafted"
      />
    </div>
    <div v-else class="flex flex-1 flex-col items-center justify-center gap-3 text-center">
      <p class="font-serif text-lg text-ink">先开一个对话</p>
      <p class="max-w-sm text-[13px] text-muted">
        写作从「说清楚要写什么」开始。聊几句，让模型整理出一份简报，
        你在简报上改，然后按它写正文。
      </p>
      <button type="button" class="btn-accent btn-sm" @click="create">
        <Plus class="size-3.5" />
        新对话
      </button>
    </div>
  </div>
</template>
