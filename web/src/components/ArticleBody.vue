<script setup lang="ts">
/** 正文分段视图：每段一个「重写」入口。
 *
 * 为什么按段而不是整篇：整篇重写会让用户已经满意的那几段也变一遍，于是
 * 他得重新读 1800 字才知道有没有变差。按段改是「只动我不满意的那一处」，
 * 改动量可核对。
 *
 * 三个实现细节值得说明：
 *
 * 1. **段坐标来自服务端的版本快照**（``metadata.segments``），不由前端自己切。
 *    前端切一份、后端切一份，两份规则一旦有细微差别，「改第三段」就会改到
 *    第四段 —— 而两边都不会报错。
 * 2. **``segment_hash`` 原样回传**。它防的是「我看着 v3 点重写，别人已存了 v4」。
 *    服务端比对不上会以 ``SEGMENT_DRIFT`` 失败，这里刷新版本即可。
 * 3. **改写不改历史**。每次产出新版本，旧的留在版本历史里 —— 想撤回就切回去。
 */
import DOMPurify from 'dompurify'
import { Check, Loader2, Pencil, X } from 'lucide-vue-next'
import { marked } from 'marked'
import { computed, ref } from 'vue'

import { conversationsApi, tasksApi } from '@/api'
import { errorMessage } from '@/api/client'

marked.setOptions({ gfm: true, breaks: true })

interface SegmentRow {
  index: number
  kind: string
  hash: string
  text: string
}

const props = defineProps<{
  wsId: string
  contentId: string
  segments: SegmentRow[]
  /** 当前版本号：作为 ``base_version`` 传给服务端。 */
  version: number
  /** 副驾那边选中的段落下标。高亮它，让「我在改哪一段」有视觉落点。 */
  activeIndex?: number | null
}>()

const emit = defineEmits<{
  updated: []
  /** 点中某一段。父级把它交给副驾，输入框就变成「改第 N 段」。 */
  focus: [{ index: number; ordinal: number; hash: string; version: number }]
}>()

/** 用户口中的「第几段」：跳过标题与分隔线。标题是块，但不是一段话。 */
const ordinals = computed(() => {
  const map = new Map<number, number>()
  let seen = 0
  for (const segment of props.segments) {
    if (segment.kind === 'heading' || segment.kind === 'rule') continue
    seen += 1
    map.set(segment.index, seen)
  }
  return map
})

function onSegmentClick(segment: SegmentRow): void {
  const ordinal = ordinals.value.get(segment.index)
  if (ordinal === undefined) return
  emit('focus', {
    index: segment.index,
    ordinal,
    hash: segment.hash,
    version: props.version,
  })
}


/** 正在改写的段落下标。 */
const rewriting = ref<number | null>(null)
/** 正在输入要求的段落下标。 */
const prompting = ref<number | null>(null)
const instruction = ref('')
const error = ref('')

const rendered = computed(() =>
  props.segments.map((segment) => {
    const raw = marked.parse(segment.text, { async: false }) as string
    return DOMPurify.sanitize(raw, { USE_PROFILES: { html: true } })
  }),
)

function startPrompt(index: number): void {
  prompting.value = index
  instruction.value = ''
  error.value = ''
}

function cancelPrompt(): void {
  prompting.value = null
  instruction.value = ''
}

async function submit(index: number, hash: string): Promise<void> {
  const text = instruction.value.trim()
  if (!text || rewriting.value !== null) return

  rewriting.value = index
  prompting.value = null
  error.value = ''
  try {
    const conversationId = await ensureConversation()
    const ref = await conversationsApi.rewriteSegment(
      props.wsId,
      conversationId,
      index,
      props.version,
      hash,
      text,
    )
    await waitFor(ref.task_id)
    emit('updated')
    instruction.value = ''
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    rewriting.value = null
  }
}

/** 这篇文章的会话；没有就建一个 —— 改写要留痕，而留痕的落点是对话。 */
async function ensureConversation(): Promise<string> {
  const existing = await conversationsApi.list(props.wsId, { contentId: props.contentId, limit: 1 })
  if (existing.length) return existing[0].id
  const created = await conversationsApi.create(props.wsId, {
    content_id: props.contentId,
    kind: 'REVISE',
    title: '按段改写',
  })
  return created.id
}

/** 轮询到终态。一次改写通常十几秒；超过两分钟就交还给「任务流」。 */
async function waitFor(taskId: string): Promise<void> {
  for (let i = 0; i < 80; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 1500))
    const task = await tasksApi.get(props.wsId, taskId)
    if (task.status === 'SUCCEEDED') return
    if (task.status === 'FAILED' || task.status === 'CANCELLED') {
      const code = task.error?.code
      throw new Error(
        code === 'SEGMENT_DRIFT'
          ? '这一段已经被改过了，页面已刷新，请重新选择要改的段落'
          : `${task.error?.message ?? '改写失败'}（详情见「任务流」）`,
      )
    }
  }
  throw new Error('等太久了，去「任务流」看这一步卡在哪')
}
</script>

<template>
  <div>
    <p v-if="error" class="mb-3 rounded-md bg-bad-soft px-3 py-2 text-[12px] text-bad">
      {{ error }}
    </p>

    <div
      v-for="(segment, i) in segments"
      :key="segment.index"
      :data-segment="segment.index"
      class="group relative -mx-3 rounded-md px-3 py-1 transition-colors"
      :class="[
        ordinals.has(segment.index) ? 'cursor-pointer hover:bg-[#f2efe7]' : '',
        activeIndex === segment.index ? 'bg-accent-soft/50 ring-1 ring-accent/30' : '',
      ]"
      @click="onSegmentClick(segment)"
    >
      <!-- 左侧操作：悬停才出现，不占版面 -->
      <div
        class="absolute top-1 -left-9 flex flex-col items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100"
      >
        <button
          type="button"
          class="rounded-md border border-line bg-paper-2 p-1 text-muted shadow-sm hover:text-accent"
          :disabled="rewriting !== null"
          :title="`就地重写第 ${ordinals.get(segment.index) ?? segment.index + 1} 段`"
          @click.stop="startPrompt(segment.index)"
        >
          <Pencil class="size-3" />
        </button>
        <Loader2
          v-if="rewriting === segment.index"
          class="size-3 animate-spin text-accent"
        />
      </div>

      <div class="prose-xing" v-html="rendered[i]" />

      <!-- 就地输入要求：不弹窗，因为用户要一边看着原文一边描述不满意在哪 -->
      <div
        v-if="prompting === segment.index"
        class="mt-2 mb-2 rounded-md border border-accent/40 bg-paper-2 p-2"
      >
        <textarea
          v-model="instruction"
          class="field-auto text-[13px]"
          placeholder="这一段要怎么改？例如：换成成本视角，删掉类比，句子拆短"
          maxlength="1000"
          @keydown.enter.exact.prevent="submit(segment.index, segment.hash)"
        />
        <div class="mt-1.5 flex items-center gap-2">
          <button
            type="button"
            class="btn-accent btn-sm"
            :disabled="!instruction.trim() || rewriting !== null"
            @click="submit(segment.index, segment.hash)"
          >
            <Check class="size-3.5" />
            改写这一段
          </button>
          <button type="button" class="btn-ghost btn-sm" @click="cancelPrompt">
            <X class="size-3.5" />
            取消
          </button>
          <span class="text-[11px] text-muted">其余段一个字都不会动，旧版留在版本历史里</span>
        </div>
      </div>
    </div>
  </div>
</template>
