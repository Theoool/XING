<script setup lang="ts">
/** 稿件副驾：正文旁边的对话栏。
 *
 * ## 为什么不是「点按钮跳去对话」
 *
 * 改稿时要一边看正文一边说哪里不对。跳走再跳回来，用户得记住「我刚才说的是
 * 第几段」；同屏之后，正文里点一段，副驾就知道在说哪一段。
 *
 * ## 为什么首次会话是懒创建的
 *
 * 打开一篇稿子只是「看」，不该顺手建一条会话 —— 那会让「正在写」列表里堆满
 * 用户从没说过话的空壳。所以这里先用一条横幅接住第一句，发送时才建会话。
 * 一旦建立，后续都交给 ``ConversationPanel``，两种形态之间的切换对用户
 * 是不可见的。
 */
import { Loader2, PenLine } from 'lucide-vue-next'
import { onMounted, ref, watch } from 'vue'

import { conversationsApi } from '@/api'
import { errorMessage } from '@/api/client'
import ConversationPanel from '@/components/ConversationPanel.vue'
import type { FocusSegment } from '@/api/types'

const props = defineProps<{
  wsId: string
  contentId: string
  /** 稿件标题：新会话用它当名字，左栏才认得出这条对话在改什么。 */
  title?: string | null
  /** 正文里选中的段落，原样交给对话面板。 */
  focusSegment?: FocusSegment | null
}>()

const emit = defineEmits<{
  rewritten: []
  clearFocus: []
}>()

const conversationId = ref<string | null>(null)
const loading = ref(true)
const booting = ref(false)
const draft = ref('')
const error = ref('')

async function findConversation(): Promise<void> {
  if (!props.wsId || !props.contentId) return
  loading.value = true
  error.value = ''
  try {
    const rows = await conversationsApi.list(props.wsId, {
      contentId: props.contentId,
      limit: 1,
    })
    conversationId.value = rows[0]?.id ?? null
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

/** 第一句：建会话 + 发出去。用户按一次，只花一次调用。 */
async function start(): Promise<void> {
  const text = draft.value.trim()
  if (!text || booting.value) return
  booting.value = true
  error.value = ''
  try {
    const created = await conversationsApi.create(props.wsId, {
      content_id: props.contentId,
      kind: 'REVISE',
      title: (props.title ?? '改稿').slice(0, 200),
    })
    await conversationsApi.sendMessage(props.wsId, created.id, text)
    draft.value = ''
    conversationId.value = created.id
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    booting.value = false
  }
}

onMounted(findConversation)
watch(() => props.contentId, findConversation)
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col">
    <ConversationPanel
      v-if="conversationId"
      :key="conversationId"
      :ws-id="wsId"
      :conversation-id="conversationId"
      :focus-title="title"
      :focus-segment="focusSegment"
      side-by-side
      @rewritten="emit('rewritten')"
      @clear-focus="emit('clearFocus')"
    />

    <div v-else class="flex min-h-0 flex-1 flex-col">
      <div class="flex shrink-0 items-center gap-2 border-b border-line-soft px-4 py-2">
        <PenLine :size="12" class="shrink-0 text-accent" />
        <span class="text-[11.5px] text-muted">副驾</span>
        <span class="min-w-0 flex-1 truncate text-[12px] font-medium text-ink">
          {{ title || '这篇稿子' }}
        </span>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto px-4 py-5">
        <p v-if="loading" class="flex items-center gap-2 text-[12.5px] text-muted">
          <Loader2 :size="12" class="animate-spin" /> 读取中…
        </p>
        <div v-else class="space-y-3">
          <p class="text-[13px] leading-relaxed text-ink-2">
            说要改什么就行。可以整篇说，也可以在左边正文里点一段，只改那一段。
          </p>
          <ul class="space-y-1.5 text-[12px] leading-relaxed text-muted">
            <li>· 「整篇压缩到 1200 字，删掉第二节的铺垫」</li>
            <li>· 「开头改得更直接」</li>
            <li>· 点正文某一段，再说「换成成本视角」</li>
          </ul>
          <p class="text-[11.5px] leading-relaxed text-[#a89c88]">
            每次改动都存成新版本，旧版留在版本历史里，随时能切回去。
          </p>
        </div>
      </div>

      <p v-if="error" class="mx-4 mb-2 rounded-md bg-bad-soft px-2.5 py-1.5 text-[12px] text-bad">
        {{ error }}
      </p>

      <footer class="border-t border-line bg-paper-2/60 px-4 py-3">
        <textarea
          v-model="draft"
          class="field h-20 resize-none py-2 text-[13.5px]"
          placeholder="这篇要怎么改…（Enter 发送，Shift+Enter 换行）"
          maxlength="2000"
          @keydown.enter.exact.prevent="start"
        />
        <div class="mt-2 flex items-center justify-between gap-2">
          <span class="text-[10.5px] text-muted">说第一句就会开一个改稿对话</span>
          <button
            type="button"
            class="btn-primary btn-sm"
            :disabled="!draft.trim() || booting"
            @click="start"
          >
            <Loader2 v-if="booting" class="size-3.5 animate-spin" />
            开始改
          </button>
        </div>
      </footer>
    </div>
  </div>
</template>
