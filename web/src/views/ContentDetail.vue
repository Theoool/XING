<script setup lang="ts">
import DOMPurify from 'dompurify'
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  Loader2,
  PenLine,
  ShieldCheck,
  ShieldX,
  Sparkles,
  XCircle,
} from 'lucide-vue-next'
import { marked } from 'marked'
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'

import { chainApi, contentsApi, conversationsApi, tasksApi, topicsApi } from '@/api'
import { errorMessage } from '@/api/client'
import type { Approval, Content, ContentVersion, ReviewVerdict, Topic } from '@/api/types'
import { segmentsOf } from '@/api/types'
import ArticleBody from '@/components/ArticleBody.vue'
import StatusChip from '@/components/StatusChip.vue'
import { formatDate } from '@/lib/format'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const props = withDefaults(
  defineProps<{
    id: string
    /** 嵌在写作台右栏里：去掉自己的返回链接和整页留白，窄容器下自动单列。 */
    embedded?: boolean
    /** 和副驾同屏：收起审核/版本侧栏，把宽度让给正文。 */
    compact?: boolean
    /** 正文里被选中的段落下标（由副驾回传），用于高亮。 */
    activeSegment?: number | null
    /** 自增即重读。改写完成后父级靠它让正文换成新版本。 */
    refreshNonce?: number
  }>(),
  { embedded: false, compact: false, activeSegment: null, refreshNonce: 0 },
)

const emit = defineEmits<{
  /** 用户点中了某一段：父级把它交给副驾。 */
  focusSegment: [{ index: number; ordinal: number; hash: string; version: number }]
}>()

const ws = useWorkspaceStore()
const toast = useToastStore()
const router = useRouter()

const content = ref<Content | null>(null)
const versions = ref<ContentVersion[]>([])
const approvals = ref<Approval[]>([])
const review = ref<ReviewVerdict | null>(null)
const topic = ref<Topic | null>(null)
const loading = ref(true)
const error = ref('')
const acting = ref(false)
const comment = ref('')
const startingChat = ref(false)

/** 整篇改写：输入一句要求，产出新版本。 */
const reviseOpen = ref(false)
const reviseInstruction = ref('')
const revising = ref(false)

const TYPE_LABEL: Record<string, string> = {
  ARTICLE: '文章',
  VIDEO_SCRIPT: '口播稿',
  POST: '短帖',
  AUDIO: '音频稿',
  OTHER: '其他',
}

marked.setOptions({ gfm: true, breaks: true })

const body = computed(() => content.value?.current_version?.body ?? '')

const html = computed(() => {
  if (!body.value) return ''
  const rendered = marked.parse(body.value, { async: false }) as string
  // 正文来自模型与人工，一律当不可信输入处理：渲染前消毒。
  return DOMPurify.sanitize(rendered, { USE_PROFILES: { html: true } })
})

const wordCount = computed(() => body.value.replace(/\s/g, '').length)

/** 当前版本的段落快照。有它才能按段改；旧版本没有快照，退回整篇渲染。 */
const segments = computed(() => segmentsOf(content.value?.current_version))

/** 改写完成后重取：正文、版本号、段落快照都变了。 */
async function reload(): Promise<void> {
  await load()
  toast.push('这一段已改写，旧版本留在版本历史里', 'success')
}

async function load(): Promise<void> {
  const workspaceId = ws.currentId
  if (!workspaceId) return
  loading.value = true
  error.value = ''
  try {
    const detail = await contentsApi.get(workspaceId, props.id)
    content.value = detail

    // 审核结论来自链路的派生状态，不再去任务表里找 review_content：
    // 那条任务可能早就被翻页翻掉了，找不到就等于「没有审核」，这是会骗人的。
    const [versionRows, approvalRows, chain] = await Promise.all([
      contentsApi.versions(workspaceId, detail.id).catch(() => []),
      contentsApi.approvals(workspaceId, detail.id).catch(() => []),
      detail.topic_id
        ? chainApi.status(workspaceId, detail.topic_id).catch(() => null)
        : Promise.resolve(null),
    ])
    versions.value = versionRows
    approvals.value = approvalRows
    review.value = chain?.review ?? null

    if (detail.topic_id) {
      topic.value = await topicsApi.get(workspaceId, detail.topic_id).catch(() => null)
    }
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

/** 用对话改这篇：复用已有的改稿会话，没有才新建。
 *
 * 为什么先查再建：同一篇文章点两次「用对话改」不该在左栏留下两个一模一样的
 * 会话。判据是 kind=REVISE + content_id —— 从零写的那条不该被复用。
 */
async function reviseInChat(): Promise<void> {
  const workspaceId = ws.currentId
  if (!workspaceId || !content.value) return
  startingChat.value = true
  try {
    const existing = await conversationsApi
      .list(workspaceId, { contentId: content.value.id, limit: 10 })
      .catch(() => [])
    const conversation =
      existing.find((row) => row.kind === 'REVISE') ??
      (await conversationsApi.create(workspaceId, {
        content_id: content.value.id,
        kind: 'REVISE',
        title: `改：${content.value.title}`.slice(0, 200),
      }))
    await router.push(`/w/${workspaceId}/write?c=${conversation.id}`)
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    startingChat.value = false
  }
}

/** 整篇改写：排一个 rewrite_content 任务，轮询到终态再刷新。
 *
 * 为什么等轮询而不是立刻返回：整篇生成是分钟级的，不等待的话用户看见的
 * 是一篇没变的稿子，会以为没生效而再点一次 —— 于是排了三个任务。
 */
async function reviseWhole(): Promise<void> {
  const workspaceId = ws.currentId
  const instruction = reviseInstruction.value.trim()
  if (!workspaceId || !content.value || !instruction) return
  revising.value = true
  try {
    const task = await contentsApi.revise(workspaceId, content.value.id, {
      instruction,
      base_version: content.value.current_version_number,
    })
    let status = ''
    for (let i = 0; i < 100; i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 3000))
      const row = await tasksApi.get(workspaceId, task.task_id)
      status = row.status
      if (status === 'SUCCEEDED' || status === 'FAILED' || status === 'CANCELLED') {
        if (status !== 'SUCCEEDED') {
          throw new Error(row.error?.message ?? '整篇改写失败')
        }
        break
      }
    }
    if (status !== 'SUCCEEDED') throw new Error('改写超时，去任务流里看')
    await load()
    reviseOpen.value = false
    reviseInstruction.value = ''
    toast.push('已产出新版本，旧版留在版本历史里', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    revising.value = false
  }
}

async function decide(action: 'approve' | 'reject'): Promise<void> {
  const workspaceId = ws.currentId
  if (!workspaceId || !content.value) return
  acting.value = true
  try {
    content.value =
      action === 'approve'
        ? await contentsApi.approve(workspaceId, content.value.id, comment.value || undefined)
        : await contentsApi.reject(workspaceId, content.value.id, comment.value || undefined)
    approvals.value = await contentsApi.approvals(workspaceId, content.value.id)
    comment.value = ''
    toast.push(action === 'approve' ? '已署名定稿' : '已退回草稿', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    acting.value = false
  }
}

onMounted(load)
watch(() => props.id, load)
// 副驾改出新版本后由父级递增：正文必须换成新版，否则用户会以为没生效。
watch(() => props.refreshNonce, load)
</script>

<template>
  <div
    class="mx-auto"
    :class="[
      compact
        ? 'max-w-[860px] px-5 py-5'
        : embedded
          ? 'max-w-[1180px] px-6 py-6'
          : 'max-w-[1180px] px-8 py-8 lg:px-10',
    ]"
  >
    <RouterLink
      v-if="!embedded"
      :to="`/w/${ws.currentId}/contents`"
      class="mb-6 inline-flex items-center gap-1.5 text-[12px] text-muted transition hover:text-ink"
    >
      <ArrowLeft :size="13" /> 内容库
    </RouterLink>

    <div v-if="loading" class="flex items-center gap-2 py-16 text-[12.5px] text-muted">
      <Loader2 :size="13" class="animate-spin" /> 读取中…
    </div>

    <div
      v-else-if="error"
      class="rounded-[var(--radius-card)] border border-[#eccbc6] bg-bad-soft px-5 py-4 text-[12.5px] text-bad"
    >
      {{ error }}
    </div>

    <template v-else-if="content">
      <header :class="compact ? 'mb-5' : 'mb-7'">
        <div class="mb-3 flex flex-wrap items-center gap-2">
          <StatusChip :status="content.status" kind="content" />
          <span class="text-[11.5px] text-muted">
            {{ TYPE_LABEL[content.content_type] ?? content.content_type }}
            · <span class="num">v{{ content.current_version_number }}</span>
            · {{ formatDate(content.updated_at) }}
            · <span class="num">{{ wordCount }}</span> 字
          </span>
        </div>
        <h1
          class="display max-w-[820px] font-semibold"
          :class="compact ? 'text-[22px] leading-[1.45]' : 'text-[27px] leading-[1.4]'"
        >
          {{ content.title }}
        </h1>
        <RouterLink
          v-if="topic"
          :to="`/w/${ws.currentId}/studio`"
          class="mt-3 inline-flex items-center gap-1 text-[11.5px] text-muted transition hover:text-accent"
        >
          来自选题「{{ topic.title }}」 <ChevronRight :size="11" />
        </RouterLink>

        <!-- 三个粒度：对话（结构/角度）、整篇改写（一句话要求）、按段改（正文里） -->
        <div v-if="!compact" class="mt-4 flex flex-wrap items-center gap-2">
          <button
            type="button"
            class="btn-ghost btn-sm"
            :disabled="startingChat"
            @click="reviseInChat"
          >
            <Loader2 v-if="startingChat" :size="12" class="animate-spin" />
            <PenLine v-else :size="12" />
            用对话改这篇
          </button>
          <button
            type="button"
            class="btn-ghost btn-sm"
            :disabled="revising"
            @click="reviseOpen = !reviseOpen"
          >
            <Loader2 v-if="revising" :size="12" class="animate-spin" />
            <Sparkles v-else :size="12" />
            {{ revising ? '正在整篇改写…' : '整篇改写' }}
          </button>
          <span class="text-[11px] text-muted">
            只改一句话用正文里的「重写」；调角度、换结构用这两个
          </span>
        </div>

        <div
          v-if="reviseOpen"
          class="mt-3 rounded-[var(--radius-card)] border border-line bg-paper-2/60 px-3.5 py-3"
        >
          <textarea
            v-model="reviseInstruction"
            rows="2"
            class="field resize-none !py-2 text-[12.5px]"
            placeholder="一句话说清楚要改成什么样，比如「压缩到 1200 字，删掉第二节的铺垫，结尾落到行动上」"
            :disabled="revising"
          />
          <div class="mt-2 flex items-center justify-between gap-3">
            <p class="text-[10.5px] leading-relaxed text-muted">
              会产出新版本，旧版留在版本历史里；原有事实与引用保留，不新增没依据的内容。
            </p>
            <div class="flex shrink-0 gap-2">
              <button
                type="button"
                class="btn-ghost btn-sm"
                :disabled="revising"
                @click="reviseOpen = false"
              >
                取消
              </button>
              <button
                type="button"
                class="btn-accent btn-sm"
                :disabled="revising || !reviseInstruction.trim()"
                @click="reviseWhole"
              >
                <Loader2 v-if="revising" :size="12" class="animate-spin" />
                改写
              </button>
            </div>
          </div>
        </div>
      </header>

      <div
        class="grid"
        :class="
          compact
            ? 'grid-cols-1'
            : embedded
              ? 'gap-6 xl:grid-cols-[minmax(0,1fr)_300px]'
              : 'gap-7 lg:grid-cols-[minmax(0,1fr)_318px]'
        "
      >
        <article class="surface" :class="compact ? 'px-6 py-5' : 'px-8 py-7'">
          <!-- 有段落快照就按段渲染：每段一个「重写」，改哪段由用户点，不由模型猜。
               没有快照的老版本退回整篇渲染 —— 那时还没有「按段」这件事。 -->
          <ArticleBody
            v-if="segments.length"
            :ws-id="ws.currentId ?? ''"
            :content-id="props.id"
            :segments="segments"
            :version="content?.current_version_number ?? 1"
            :active-index="activeSegment"
            @updated="reload"
            @focus="emit('focusSegment', $event)"
          />
          <div v-else-if="html" class="prose-xing" v-html="html" />
          <p v-else class="py-16 text-center text-[13px] text-muted">
            这条内容还没有正文版本。
          </p>
        </article>

        <aside
          v-if="!compact"
          class="space-y-4"
          :class="embedded ? 'xl:sticky xl:top-5 xl:self-start' : 'lg:sticky lg:top-7 lg:self-start'"
        >
          <!-- 审核结论：先给判断，再给理由 -->
          <section class="surface overflow-hidden">
            <div class="flex items-center gap-2 border-b border-line-soft px-4 py-3">
              <ShieldCheck v-if="review?.verdict === 'PASS'" :size="14" class="text-ok" />
              <ShieldX v-else-if="review" :size="14" class="text-bad" />
              <AlertTriangle v-else :size="14" class="text-muted" />
              <p class="text-[12px] font-medium">AI 审核</p>
              <span
                v-if="review"
                class="num ml-auto text-[12px] font-semibold"
                :class="review.verdict === 'PASS' ? 'text-ok' : 'text-bad'"
              >
                {{ review.verdict }} · {{ review.score }}
              </span>
            </div>

            <div class="px-4 py-3.5">
              <template v-if="review">
                <p v-if="!review.issues.length" class="flex items-start gap-1.5 text-[12px]"
                  :class="review.verdict === 'PASS' ? 'text-ok' : 'text-warn'"
                >
                  <component
                    :is="review.verdict === 'PASS' ? CheckCircle2 : AlertTriangle"
                    :size="13"
                    class="mt-0.5 shrink-0"
                  />
                  {{
                    review.verdict === 'PASS'
                      ? '没有发现事实或论证问题。'
                      : '审核判定为不通过，但没有返回具体条目 —— 请直接读正文判断。'
                  }}
                </p>
                <ul v-else class="space-y-2">
                  <li
                    v-for="(issue, i) in review.issues"
                    :key="i"
                    class="flex gap-2 text-[12px] leading-[1.65] text-ink-2"
                  >
                    <span class="num mt-[2px] shrink-0 text-[10.5px] text-[#b9b0a1]">
                      {{ String(i + 1).padStart(2, '0') }}
                    </span>
                    <span>{{ issue }}</span>
                  </li>
                </ul>
                <p class="mt-3 border-t border-line-soft pt-2.5 text-[10.5px] leading-relaxed text-muted">
                  审核只对「事实能否在证据里找到」负责，文风与取舍仍由你判断。
                </p>
              </template>
              <p v-else class="text-[12px] leading-relaxed text-muted">
                这条内容还没有审核记录。
              </p>
            </div>
          </section>

          <!-- 人工判断 -->
          <section class="surface p-4">
            <p class="eyebrow mb-2.5">人工判断</p>
            <textarea
              v-model="comment"
              rows="2"
              placeholder="可选：写一句判断理由"
              class="field resize-none !py-2 text-[12.5px]"
            />
            <div class="mt-2.5 grid grid-cols-2 gap-2">
              <button class="btn-primary btn-sm" :disabled="acting" @click="decide('approve')">
                <CheckCircle2 :size="12" /> 定稿
              </button>
              <button class="btn-ghost btn-sm" :disabled="acting" @click="decide('reject')">
                <XCircle :size="12" /> 退回
              </button>
            </div>
          </section>

          <section class="surface overflow-hidden">
            <div class="border-b border-line-soft px-4 py-3">
              <p class="text-[12px] font-medium">版本</p>
            </div>
            <ul class="divide-y divide-[#f0ece4]">
              <li
                v-for="version in versions"
                :key="version.id"
                class="flex items-baseline gap-2 px-4 py-2.5 text-[11.5px]"
              >
                <span class="num font-medium text-ink">v{{ version.version_number }}</span>
                <span class="min-w-0 flex-1 truncate text-muted">
                  {{ version.change_summary ?? '（无说明）' }}
                </span>
                <span class="shrink-0 text-[10.5px] text-[#b3ab9e]">
                  {{ formatDate(version.created_at) }}
                </span>
              </li>
              <li v-if="!versions.length" class="px-4 py-3 text-[11.5px] text-muted">暂无版本</li>
            </ul>
          </section>

          <section v-if="approvals.length" class="surface overflow-hidden">
            <div class="border-b border-line-soft px-4 py-3">
              <p class="text-[12px] font-medium">审批记录</p>
            </div>
            <ul class="divide-y divide-[#f0ece4]">
              <li v-for="item in approvals" :key="item.id" class="px-4 py-2.5 text-[11.5px]">
                <div class="flex items-center justify-between gap-2">
                  <span class="text-ink-2">{{ item.stage }}</span>
                  <StatusChip :status="item.status" />
                </div>
                <p v-if="item.comment" class="mt-1 leading-relaxed text-muted">
                  {{ item.comment }}
                </p>
                <p class="mt-0.5 text-[10.5px] text-[#b3ab9e]">
                  {{ formatDate(item.decided_at ?? item.created_at) }}
                </p>
              </li>
            </ul>
          </section>
        </aside>
      </div>
    </template>
  </div>
</template>
