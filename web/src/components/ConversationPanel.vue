<script setup lang="ts">
/** 对话成稿面板：聊天 → 简报 → 写正文，一条链路在同一个面板里走完。
 *
 * ## 为什么「等任务」的是气泡而不是模态框
 *
 * 生成简报和写正文都走队列，几秒到几十秒不等。用模态框挡着，用户在这段
 * 时间里既看不了历史也给不了新输入；用一个「正在生成」的占位气泡，则是
 * 把它放进对话的时间线里 —— 与 ChatGPT 的体验一致，也符合「这是一次来回」。
 *
 * 占位气泡**不写库**：``conversation_messages`` 是 append-only（没有 UPDATE
 * 权限），所以「正在生成」只能是前端状态。等任务真完成，worker 会把真正的
 * 消息插进来，前端收到变化后重载。
 *
 * ## 为什么轮询而不是等 SSE
 *
 * 阶段进度用 SSE（P4）更细，但「完成了没有」这件事轮询足够：一次 1.5 秒的
 * ``GET /tasks/{id}``，最多几十次。用它做触发条件是稳妥的 —— SSE 断了要重连、
 * 要补事件，而这里丢一个 tick 毫无影响。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { CheckCircle2, CornerDownLeft, Loader2, PenLine, Sparkles, X } from 'lucide-vue-next'

import { conversationsApi, tasksApi } from '@/api'
import { errorMessage } from '@/api/client'
import BriefCard from '@/components/BriefCard.vue'
import { relativeTime } from '@/lib/format'
import type { BriefDoc, ConversationDetail, ConversationMessage, FocusSegment } from '@/api/types'

const props = defineProps<{
  wsId: string
  conversationId: string
  /** 从选题 / 知识条目带进来的开场白。只预填输入框，不自动发送 ——
   *  「点了就花一次模型调用」是用户没有同意的事。 */
  draftSeed?: string
  /** 同一个 seedNonce 递增才重新填：重复点同一条材料也要能再次带入。 */
  seedNonce?: number
  /** REVISE 会话的目标文章标题。面板顶部要回答「我现在改的是哪一篇」。 */
  focusTitle?: string | null
  /** 正文里选中的段落。发送时走「只改这一段」，不走聊天。 */
  focusSegment?: FocusSegment | null
  /** 与正文同屏：正文就在旁边，不再需要「看正文」这个跳转。 */
  sideBySide?: boolean
}>()

const emit = defineEmits<{
  /** 正文章写完了，父级可以跳转或刷新内容库。 */
  drafted: [contentId: string]
  /** 正文被改出新版本，父级要重新读那一篇。 */
  rewritten: []
  /** 取消选中段落，回到普通聊天。 */
  clearFocus: []
}>()

const detail = ref<ConversationDetail | null>(null)
const loading = ref(false)
const sending = ref(false)
const errorText = ref('')

/** 正在跑的任务：kind 决定占位气泡上写什么，也决定完成时要通知父级做什么。 */
type TaskKind = 'brief' | 'draft' | 'segment' | 'revise' | 'action'
const pending = ref<{ taskId: string; kind: TaskKind; label: string } | null>(null)

const draftContent = ref('')
const briefInstruction = ref('')
const showBriefInstruction = ref(false)

const scroller = ref<HTMLElement | null>(null)

const messages = computed<ConversationMessage[]>(() => detail.value?.messages ?? [])
const currentBrief = computed<BriefDoc | null>(() => detail.value?.current_brief ?? null)

/** 改稿会话的目标文章：有 content_id 才显示顶部条带。 */
const revisingContentId = computed(() => detail.value?.conversation.content_id ?? null)

/** 输入框提示随「在聊什么」变：选中段落时它问的是这一段。 */
const inputPlaceholder = computed(() => {
  if (props.focusSegment) {
    return `第 ${props.focusSegment.ordinal} 段要怎么改…（Enter 发送，Shift+Enter 换行）`
  }
  if (revisingContentId.value) {
    return '说说这篇要怎么改…（Enter 发送，Shift+Enter 换行）'
  }
  return '说说你想写什么…（Enter 发送，Shift+Enter 换行）'
})

/** 选题 / 知识材料带入的开场白：填进输入框，让用户自己按发送。 */
watch(
  [() => props.draftSeed, () => props.seedNonce],
  ([seed]) => {
    const text = seed?.trim()
    if (!text) return
    draftContent.value = draftContent.value.trim() ? `${draftContent.value}\n\n${text}` : text
  },
  { immediate: true },
)

/** 只有「最新那份简报」才给「按这份写正文」，历史简报给了会让人误点旧版。 */
function isCurrentBrief(message: ConversationMessage): boolean {
  return message.id === detail.value?.conversation.current_brief_message_id
}

async function load(quiet = false): Promise<void> {
  if (!quiet) loading.value = true
  try {
    detail.value = await conversationsApi.get(props.wsId, props.conversationId)
    errorText.value = ''
    await scrollToBottom()
    await resumeAction()
  } catch (err) {
    errorText.value = err instanceof Error ? err.message : '加载对话失败'
  } finally {
    loading.value = false
  }
}

/** 刷新页面 / 从别处进到这个会话时，把还在跑的动作接回来。
 *
 * 没有这一步，用户昨天说了句「把第二段改短」、今天打开只看到一句「正在改」，
 * 而后台其实早就改完了 —— 他会以为功能够坏。
 */
async function resumeAction(): Promise<void> {
  if (pending.value) return
  const last = [...messages.value].reverse().find((message) => actionOf(message)?.task_id)
  if (!last) return
  const action = actionOf(last)
  if (!action) return
  try {
    const task = await tasksApi.get(props.wsId, String(action.task_id))
    if (task.status === 'READY' || task.status === 'RUNNING' || task.status === 'RETRYING') {
      watchTask(String(action.task_id), 'action', actionLabel(action))
    }
  } catch {
    // 任务查不到（被清理 / 别的工作区）就不跟踪：这条消息本身还在，用户能读。
  }
}

async function scrollToBottom(): Promise<void> {
  await nextTick()
  const el = scroller.value
  if (el) el.scrollTop = el.scrollHeight
}

// --- 发消息 ---------------------------------------------------------------

async function send(): Promise<void> {
  const text = draftContent.value.trim()
  if (!text || sending.value) return

  // 正文里选了某一段：这句话就是「怎么改这一段」，不再当成聊天。
  // 段落坐标随消息一起交给服务端 —— 它不需要再解析「第几段」，
  // 而且这句话会作为一条普通的用户消息留在对话里，改完能看到自己说了什么。
  const target = props.focusSegment
  sending.value = true
  draftContent.value = ''
  try {
    const added = await conversationsApi.sendMessage(
      props.wsId,
      props.conversationId,
      text,
      target
        ? {
            segmentIndex: target.index,
            segmentHash: target.hash,
            baseVersion: target.version,
          }
        : undefined,
    )
    if (target) emit('clearFocus')
    // 直接追加，不整表重载：重载会让用户刚写的那句闪一下再出现。
    if (detail.value) detail.value.messages.push(...added)
    await scrollToBottom()

    // 服务端可能把这句话读成了动作（「把第二段改短」，或上面带了段落坐标）。
    // 那就等它的任务 —— 否则界面会停在「说完了」，而实际上已经在改了。
    const action = added.map(actionOf).find((row) => row !== null) ?? null
    if (action?.task_id) {
      watchTask(String(action.task_id), 'action', actionLabel(action))
    }
  } catch (err) {
    // 发送失败把文字放回输入框 —— 用户刚写的字不该因为一次网络抖动消失
    draftContent.value = text
    errorText.value = errorMessage(err)
  } finally {
    sending.value = false
  }
}

/** 消息里挂的动作描述。后端的 ``metadata`` 是自由 JSON，这里收窄成可读的形状。 */
function actionOf(message: ConversationMessage): Record<string, unknown> | null {
  const raw = message.metadata?.action
  return raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : null
}

function actionLabel(action: Record<string, unknown>): string {
  const ordinal = action.segment_ordinal
  return typeof ordinal === 'number' ? `正在改第 ${ordinal} 段…` : '正在按你说的改整篇…'
}

function onEnter(event: KeyboardEvent): void {
  if (event.shiftKey) return
  event.preventDefault()
  void send()
}

// --- 排队 + 等任务 ---------------------------------------------------------

let timer: number | undefined
let ticks = 0

/** 1.5 秒一次轮询任务状态。超过 3 分钟就停 —— 那时该去任务流看，而不是干等。 */
function watchTask(taskId: string, kind: TaskKind, label: string): void {
  pending.value = { taskId, kind, label }
  ticks = 0
  stopTimer()
  timer = window.setInterval(() => {
    void tick()
  }, 1500)
}

async function tick(): Promise<void> {
  const current = pending.value
  if (!current) return stopTimer()
  ticks += 1
  if (ticks > 120) {
    errorText.value = '这一步等太久了，去「任务流」看具体卡在哪'
    return stopTimer()
  }

  try {
    const task = await tasksApi.get(props.wsId, current.taskId)
    if (task.status === 'SUCCEEDED') {
      stopTimer()
      pending.value = null
      await load(true)
      if (current.kind === 'draft') {
        const contentId = task.output?.content_id
        if (typeof contentId === 'string') emit('drafted', contentId)
      } else if (current.kind !== 'brief') {
        // 改写类任务产出了新版本：父级要重读正文，否则用户看见的还是旧稿。
        emit('rewritten')
      }
    } else if (task.status === 'FAILED' || task.status === 'CANCELLED') {
      stopTimer()
      pending.value = null
      errorText.value = `${task.error?.message ?? '任务失败'}（详情见「任务流」）`
      await load(true)
    }
  } catch {
    // 轮询失败不打断：下一次 tick 再试。网络抖动不该把「正在生成」变成红字。
  }
}

function stopTimer(): void {
  if (timer !== undefined) {
    window.clearInterval(timer)
    timer = undefined
  }
}

// --- 动作 -----------------------------------------------------------------

async function generateBrief(): Promise<void> {
  if (pending.value) return
  try {
    const ref = await conversationsApi.generateBrief(props.wsId, props.conversationId, {
      instruction: briefInstruction.value.trim() || undefined,
    })
    showBriefInstruction.value = false
    briefInstruction.value = ''
    watchTask(ref.task_id, 'brief', '正在把这段对话整理成简报…')
  } catch (err) {
    errorText.value = err instanceof Error ? err.message : '生成简报失败'
  }
}

async function saveBrief(brief: BriefDoc, changeSummary: string): Promise<void> {
  try {
    const message = await conversationsApi.editBrief(
      props.wsId,
      props.conversationId,
      brief,
      changeSummary || undefined,
    )
    if (detail.value) {
      detail.value.messages.push(message)
      detail.value.conversation.current_brief_message_id = message.id
      detail.value.current_brief = brief
    }
    await scrollToBottom()
  } catch (err) {
    errorText.value = err instanceof Error ? err.message : '保存简报失败'
  }
}

async function requestDraft(): Promise<void> {
  if (pending.value) return
  try {
    const ref = await conversationsApi.requestDraft(props.wsId, props.conversationId, {
      brief_message_id: detail.value?.conversation.current_brief_message_id ?? undefined,
    })
    watchTask(ref.task_id, 'draft', '正在按这份简报写正文…')
  } catch (err) {
    errorText.value = err instanceof Error ? err.message : '排产失败'
  }
}

watch(
  () => props.conversationId,
  () => {
    stopTimer()
    pending.value = null
    detail.value = null
    void load()
  },
  { immediate: true },
)

onBeforeUnmount(stopTimer)
</script>

<template>
  <section class="flex min-h-0 flex-1 flex-col">
    <!-- 改稿会话：先回答「我在改哪一篇」，再谈怎么改 -->
    <div
      v-if="revisingContentId"
      class="flex shrink-0 items-center gap-2 border-b border-line-soft bg-paper-2/70 px-4 py-2"
    >
      <PenLine :size="12" class="shrink-0 text-accent" />
      <span class="shrink-0 text-[11.5px] text-muted">正在改</span>
      <span class="min-w-0 flex-1 truncate text-[12px] font-medium text-ink">
        {{ focusTitle || '这篇稿子' }}
      </span>
      <RouterLink
        v-if="!sideBySide"
        :to="`/w/${wsId}/contents/${revisingContentId}`"
        class="shrink-0 text-[11px] text-accent hover:underline"
      >
        看正文
      </RouterLink>
    </div>

    <!-- 消息流 -->
    <div ref="scroller" class="min-h-0 flex-1 overflow-y-auto px-4 py-4">
      <p v-if="loading" class="text-sm text-muted">加载中…</p>

      <p v-else-if="!messages.length" class="mx-auto max-w-md py-10 text-center text-sm text-muted">
        <template v-if="revisingContentId">
          说说这篇要怎么改：哪里判断不对、想换成什么角度、哪一节要重写。<br />
          改完仍然存成新版本，旧版留在版本历史里。
        </template>
        <template v-else>
          先说一句你想写什么。<br />
          比如「我想写一篇讲推理成本为什么降不下来的文章，给做技术决策的人看」。
        </template>
      </p>

      <ol v-else class="space-y-3">
        <li v-for="message in messages" :key="message.id" class="flex flex-col gap-1">
          <!-- 用户 -->
          <div v-if="message.role === 'user'" class="ml-auto max-w-[85%]">
            <p
              class="rounded-card rounded-br-sm bg-ink px-3 py-2 text-[13.5px] leading-relaxed text-paper-2"
            >
              {{ message.content }}
            </p>
            <p class="mt-0.5 text-right text-[10.5px] text-muted">
              {{ relativeTime(message.created_at) }}
            </p>
          </div>

          <!-- 简报 -->
          <BriefCard
            v-else-if="message.kind === 'BRIEF' && message.metadata.brief"
            :brief="message.metadata.brief"
            :edited-by-human="message.metadata.source === 'human'"
            :change-summary="message.metadata.change_summary ?? null"
            :busy="!!pending"
            :can-draft="isCurrentBrief(message) && !pending"
            :drafting="pending?.kind === 'draft'"
            @save="saveBrief"
            @draft="requestDraft"
          />

          <!-- 通知 / 错误 -->
          <div
            v-else-if="message.kind === 'NOTICE'"
            class="max-w-[92%] rounded-card border border-bad/30 bg-bad-soft px-3 py-2 text-[12.5px] text-bad"
          >
            {{ message.content }}
          </div>

          <!-- 按段改完：一条落地回执，不是新段落全文（正文里已经有了） -->
          <div
            v-else-if="message.kind === 'SEGMENT'"
            class="flex items-start gap-1.5 rounded-md border border-ok/25 bg-ok-soft/60 px-2.5 py-1.5 text-[11.5px] leading-relaxed text-ink-2"
          >
            <CheckCircle2 :size="12" class="mt-0.5 shrink-0 text-ok" />
            <span class="min-w-0 flex-1">{{ message.content }}</span>
          </div>

          <!-- 普通回复 -->
          <div v-else class="max-w-[88%]">
            <p class="whitespace-pre-wrap text-[13.5px] leading-relaxed text-ink-2">
              {{ message.content }}
            </p>
            <p class="mt-0.5 text-[10.5px] text-muted">
              {{ relativeTime(message.created_at) }}
            </p>
          </div>
        </li>

        <!-- 占位气泡：正在跑的任务。不写库，纯前端状态 -->
        <li v-if="pending" class="flex items-center gap-2 text-[12.5px] text-muted">
          <Loader2 class="size-3.5 animate-spin text-accent" />
          {{ pending.label }}
          <span class="text-[11px]">（可以先看别的，好了会自己出来）</span>
        </li>
      </ol>
    </div>

    <p v-if="errorText" class="mx-4 mb-2 rounded-md bg-bad-soft px-2.5 py-1.5 text-[12px] text-bad">
      {{ errorText }}
    </p>

    <!-- 底部动作区 -->
    <footer class="border-t border-line bg-paper-2/60 px-4 py-3">
      <!-- 选中段落时，简报按钮让位给「正在改哪一段」——这时用户要的不是新简报 -->
      <div v-if="!focusSegment" class="mb-2 flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="btn-ghost btn-sm"
          :disabled="!messages.length || !!pending"
          title="把上面的对话整理成一份可以改的简报"
          @click="showBriefInstruction = !showBriefInstruction"
        >
          <Sparkles class="size-3.5" />
          {{ currentBrief ? '重新生成简报' : '生成简报' }}
        </button>
        <span v-if="!messages.length" class="text-[11px] text-muted">先聊两句，再生成简报</span>
        <span v-else-if="!currentBrief" class="text-[11px] text-muted">
          简报会写明：这篇要完成什么、写给谁、每节解决什么疑问
        </span>
        <span v-else class="text-[11px] text-muted">改简报是改文档，不会动已写好的正文</span>
      </div>

      <div v-if="focusSegment" class="mb-2 flex items-center gap-2">
        <span
          class="inline-flex items-center gap-1.5 rounded-full bg-accent-soft px-2 py-1 text-[11.5px] text-accent"
        >
          <PenLine :size="11" />
          第 {{ focusSegment.ordinal }} 段
          <button
            type="button"
            class="rounded-full p-0.5 hover:bg-accent/15"
            title="取消选中，回到整篇聊天"
            @click="emit('clearFocus')"
          >
            <X :size="10" />
          </button>
        </span>
        <span class="min-w-0 flex-1 truncate text-[11px] text-muted">只改这一段，其余不动</span>
      </div>

      <div v-if="showBriefInstruction && !focusSegment" class="mb-2 flex gap-2">
        <input
          v-model="briefInstruction"
          class="field h-9 py-1 text-[13px]"
          placeholder="这一版要额外注意什么？（可留空）"
          @keydown.enter.prevent="generateBrief"
        />
        <button type="button" class="btn-accent btn-sm shrink-0" @click="generateBrief">
          生成
        </button>
      </div>

      <div class="flex items-end gap-2">
        <textarea
          v-model="draftContent"
          class="field h-20 resize-none py-2 text-[13.5px]"
          :placeholder="inputPlaceholder"
          maxlength="4000"
          @keydown.enter="onEnter"
        />
        <button
          type="button"
          class="btn-primary btn-sm mb-0.5 shrink-0"
          :disabled="!draftContent.trim() || sending"
          @click="send"
        >
          <Loader2 v-if="sending" class="size-3.5 animate-spin" />
          <CornerDownLeft v-else class="size-3.5" />
          {{ focusSegment ? '改这段' : '发送' }}
        </button>
      </div>
    </footer>
  </section>
</template>
