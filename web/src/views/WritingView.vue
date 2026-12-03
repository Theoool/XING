<script setup lang="ts">
/** 写作台：所有写作输入都在这一个页面里汇合。
 *
 * 三样东西进入写作：
 *   - 内容库：已成稿的文章。点开就是改稿，不需要回列表再找一遍。
 *   - 选题库：已选定 / 已用过的选题。点「写」直接带着角度和论据开一段对话。
 *   - 知识库：确认过的材料。点一下把摘录带进输入框，而不是指望模型猜中。
 *
 * 左栏分两个页签而不是把四段堆在一起：
 *
 *   稿件 = 正在写（对话）+ 已成稿（内容）—— 「我在写什么」
 *   素材 = 选题 + 知识材料 —— 「我还能写什么、手里有什么」
 *
 * 堆成四段的后果是每一段都只剩三四行，反而不如分页看得清。
 *
 * URL 仍然可分享：会话用 ``?c=``，成稿用 ``/contents/:id``（旧链接原样可用）。
 */
import {
  BookOpen,
  ChevronRight,
  FileText,
  Lightbulb,
  Loader2,
  PenLine,
  Plus,
  RefreshCw,
} from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { contentsApi, conversationsApi, knowledgeApi, topicsApi } from '@/api'
import { errorMessage } from '@/api/client'
import type { Content, Conversation, FocusSegment, KnowledgeItemBrief, Topic } from '@/api/types'
import { ITEM_KIND_LABEL, TOPIC_STATUS_LABEL } from '@/api/types'
import ContentDetail from '@/views/ContentDetail.vue'
import ContentCompanion from '@/components/ContentCompanion.vue'
import ConversationPanel from '@/components/ConversationPanel.vue'
import { relativeTime } from '@/lib/format'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const toast = useToastStore()
const route = useRoute()
const router = useRouter()

const conversations = ref<Conversation[]>([])
const contents = ref<Content[]>([])
const topics = ref<Topic[]>([])
const knowledge = ref<KnowledgeItemBrief[]>([])
const loading = ref(false)
const creating = ref(false)
const error = ref('')

const tab = ref<'docs' | 'sources'>('docs')

/** 从素材带进对话的开场白。只预填，不自动发送 —— 不替用户花一次模型调用。 */
const seedText = ref('')
const seedNonce = ref(0)

type FilterKey = 'ALL' | 'DRAFT' | 'READY'
const filter = ref<FilterKey>('ALL')

/** 成稿详情走路径参数；会话走 query。两者同时只可能有一个成立。 */
const docId = computed(() => {
  const raw = route.params.id
  return typeof raw === 'string' && raw ? raw : null
})

const activeConversationId = computed(() => {
  const raw = route.query.c
  if (typeof raw === 'string' && raw) return raw
  return conversations.value[0]?.id ?? null
})

const activeConversation = computed(
  () => conversations.value.find((row) => row.id === activeConversationId.value) ?? null,
)

/** REVISE 会话的目标文章标题：面板顶部要能回答「我在改哪篇」。 */
const focusTitle = computed(() => {
  const contentId = activeConversation.value?.content_id
  if (!contentId) return null
  const hit = contents.value.find((row) => row.id === contentId)
  if (hit) return hit.title
  return activeConversation.value?.title?.replace(/^改：/, '') ?? null
})

/** 正在看的这篇稿子。成稿模式下正文与副驾同屏，标题要传给副驾。 */
const activeDoc = computed(() => contents.value.find((row) => row.id === docId.value) ?? null)

/** 正文里选中的段落。它是正文与副驾之间唯一的共享状态 —— 也是「同屏」
 *  相对于「跳去对话」的全部价值：用户不用复述「我说的是第几段」。 */
const focusSegment = ref<FocusSegment | null>(null)

/** 副驾改出新版本后递增，正文据此重读。 */
const docRefreshNonce = ref(0)

function onFocusSegment(segment: FocusSegment): void {
  focusSegment.value = segment
}

/** 改完一段就清掉选中：留着会让下一句话又落回那一段。 */
function onDocRewritten(): void {
  focusSegment.value = null
  docRefreshNonce.value += 1
  void load()
}

const visibleContents = computed(() =>
  filter.value === 'ALL'
    ? contents.value
    : contents.value.filter((row) => row.status === filter.value),
)

const counts = computed(() => ({
  all: contents.value.length,
  draft: contents.value.filter((row) => row.status === 'DRAFT').length,
  ready: contents.value.filter((row) => row.status === 'READY').length,
}))

/** 只有两个有意义的分档：「还没定」和「已定稿」。归档不在这里出现。 */
const filters = computed<Array<{ key: FilterKey; label: string; n: number }>>(() => [
  { key: 'ALL', label: '全部', n: counts.value.all },
  { key: 'DRAFT', label: '草稿', n: counts.value.draft },
  { key: 'READY', label: '已定稿', n: counts.value.ready },
])

/** 只把「已经选过、可以写」的选题放进素材区：候选池是选题台的事。 */
const writableTopics = computed(() =>
  topics.value.filter((row) => row.status === 'SELECTED' || row.status === 'USED').slice(0, 12),
)

async function load(): Promise<void> {
  const workspaceId = ws.currentId
  if (!workspaceId) return
  loading.value = true
  error.value = ''

  // 四路各自成败：知识库挂了不该让会话列表也空着。
  const [conversationResult, contentResult, topicResult, knowledgeResult] = await Promise.allSettled(
    [
      conversationsApi.list(workspaceId, { limit: 50 }),
      contentsApi.list(workspaceId, { limit: 100 }),
      topicsApi.list(workspaceId, undefined, 100),
      knowledgeApi.items(workspaceId, { confirmed: true, limit: 20 }),
    ],
  )
  if (conversationResult.status === 'fulfilled') conversations.value = conversationResult.value
  if (contentResult.status === 'fulfilled') contents.value = contentResult.value
  if (topicResult.status === 'fulfilled') topics.value = topicResult.value
  if (knowledgeResult.status === 'fulfilled') knowledge.value = knowledgeResult.value

  const failed = [conversationResult, contentResult, topicResult, knowledgeResult].find(
    (item) => item.status === 'rejected',
  )
  if (failed && failed.status === 'rejected') error.value = errorMessage(failed.reason)
  loading.value = false
}

/** 切到会话：显式回 /write，否则会停在 /contents/:id 上，右栏还是成稿。 */
function openConversation(id: string): void {
  seedText.value = ''
  void router.replace({ path: `/w/${ws.currentId}/write`, query: { c: id } })
}

function openContent(id: string): void {
  void router.push(`/w/${ws.currentId}/contents/${id}`)
}

/** 左栏点一条会话：已经出稿的直接打开那篇稿子 —— 下一步一定是改它，
 * 而不是继续看聊天记录。想回看对话用行尾的「对话」。 */
function openDraftRow(row: Conversation): void {
  if (row.content_id) openContent(row.content_id)
  else openConversation(row.id)
}

function seed(text: string): void {
  seedText.value = text
  seedNonce.value += 1
}

async function create(): Promise<void> {
  if (!ws.currentId || creating.value) return
  creating.value = true
  try {
    const created = await conversationsApi.create(ws.currentId)
    conversations.value = [created, ...conversations.value]
    openConversation(created.id)
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    creating.value = false
  }
}

/** 从选题开写：复用该选题已有的对话，没有才新建，然后把目标预填进输入框。 */
async function writeFromTopic(topic: Topic): Promise<void> {
  if (!ws.currentId) return
  try {
    const existing = conversations.value.find(
      (row) => row.topic_id === topic.id && row.kind === 'DRAFT',
    )
    const conversation =
      existing ??
      (await conversationsApi.create(ws.currentId, {
        topic_id: topic.id,
        kind: 'DRAFT',
        title: topic.title.slice(0, 200),
      }))
    if (!existing) conversations.value = [conversation, ...conversations.value]

    openConversation(conversation.id)
    tab.value = 'docs'

    const brief = topic.brief
    const lines = [`我想写这篇：${topic.title}。`]
    if (brief?.angle) lines.push(`角度：${brief.angle}`)
    if (brief?.audience) lines.push(`读者：${brief.audience}`)
    if (brief?.thesis) lines.push(`我想说的判断：${brief.thesis}`)
    lines.push('帮我理一下这篇该怎么组织，再生成简报。')
    seed(lines.join('\n'))
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

/** 引用一条材料：没有打开的会话就先建一个，然后把摘录带进输入框。 */
async function quoteKnowledge(item: KnowledgeItemBrief): Promise<void> {
  if (!ws.currentId) return
  try {
    let conversationId = activeConversationId.value
    if (!conversationId) {
      const created = await conversationsApi.create(ws.currentId, { kind: 'DRAFT' })
      conversations.value = [created, ...conversations.value]
      conversationId = created.id
    }
    openConversation(conversationId)
    tab.value = 'docs'
    seed(
      [
        '请把这条材料用进这篇（能对上就用，对不上就告诉我缺什么）：',
        `【${item.title || '材料'}】`,
        item.excerpt,
      ].join('\n'),
    )
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

/** 正文写完：刷新左栏，右栏直接切到这篇 —— 用户下一步一定是看它。 */
async function onDrafted(contentId: string): Promise<void> {
  toast.push('正文已写好，正在右边打开', 'success')
  await load()
  openContent(contentId)
}

const STATUS_LABEL: Record<string, string> = {
  DRAFT: '草稿',
  READY: '已定稿',
  ARCHIVED: '已归档',
}

watch(() => ws.currentId, load)
// 换一篇稿子，之前选中的段落就没有意义了 —— 留着会把「第 3 段」指向新文章的第三段。
watch(docId, () => {
  focusSegment.value = null
})
// 从内容详情「用对话改这篇」跳过来时，会话可能是刚建的、不在列表里。
watch(
  () => route.query.c,
  (id) => {
    if (typeof id === 'string' && id && !conversations.value.some((row) => row.id === id)) {
      void load()
    }
  },
)
onMounted(load)
</script>

<template>
  <div class="flex h-full min-h-0">
    <aside class="flex w-[300px] shrink-0 flex-col border-r border-line bg-paper-2/50">
      <div class="flex items-center gap-2 px-3 pt-3 pb-2">
        <h1 class="flex-1 font-serif text-[15px] text-ink">写作台</h1>
        <button
          type="button"
          class="rounded-md p-1.5 text-muted transition hover:bg-paper hover:text-ink disabled:opacity-50"
          title="刷新"
          :disabled="loading"
          @click="load"
        >
          <RefreshCw :size="12" :class="{ 'animate-spin': loading }" />
        </button>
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

      <!-- 两个页签：稿件是「我在写什么」，素材是「还能写什么 / 有什么可用」 -->
      <div class="mx-2 mb-1 flex rounded-md bg-[#ece8df] p-0.5">
        <button
          type="button"
          class="flex-1 rounded px-2 py-1 text-[11.5px] transition"
          :class="tab === 'docs' ? 'bg-paper text-ink shadow-sm' : 'text-muted hover:text-ink-2'"
          @click="tab = 'docs'"
        >
          稿件
        </button>
        <button
          type="button"
          class="flex-1 rounded px-2 py-1 text-[11.5px] transition"
          :class="tab === 'sources' ? 'bg-paper text-ink shadow-sm' : 'text-muted hover:text-ink-2'"
          @click="tab = 'sources'"
        >
          素材
          <span
            v-if="writableTopics.length"
            class="num ml-1 rounded-full bg-accent/15 px-1 text-[9.5px] text-accent"
          >
            {{ writableTopics.length }}
          </span>
        </button>
      </div>

      <p v-if="error" class="mx-2 mb-2 rounded-md bg-bad-soft px-2 py-1.5 text-[11px] text-bad">
        {{ error }}
      </p>

      <div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        <!-- 稿件：正在写 + 已成稿 -->
        <template v-if="tab === 'docs'">
          <div class="flex items-baseline gap-1.5 px-2 pt-1 pb-1.5">
            <span class="text-[10px] tracking-[0.14em] text-[#8a8173] uppercase">正在写</span>
            <span class="num text-[10px] text-muted">{{ conversations.length }}</span>
          </div>

          <p v-if="loading && !conversations.length" class="px-2 py-2 text-[12px] text-muted">
            加载中…
          </p>
          <p
            v-else-if="!conversations.length"
            class="px-2 py-2 text-[11.5px] leading-relaxed text-muted"
          >
            还没有对话。点「新对话」，或去「素材」里挑一个选题。
          </p>

          <div
            v-for="row in conversations"
            :key="row.id"
            class="group mb-0.5 flex items-start gap-0.5 rounded-md pr-1 transition-colors"
            :class="
              row.id === activeConversationId && !docId
                ? 'bg-accent-soft text-accent'
                : 'text-ink-2 hover:bg-[#efece4]'
            "
          >
            <button
              type="button"
              class="min-w-0 flex-1 px-2 py-1.5 text-left"
              @click="openDraftRow(row)"
            >
              <p class="truncate text-[12.5px] font-medium">
                {{ row.title || '未命名对话' }}
              </p>
              <p class="mt-0.5 flex items-center gap-1 text-[10.5px] text-muted">
                <span>{{ row.kind === 'REVISE' ? '改稿' : '从零写' }}</span>
                <span>·</span>
                <span>{{ relativeTime(row.updated_at) }}</span>
                <span v-if="row.content_id" class="text-ok">· 已成稿</span>
                <span v-else-if="row.current_brief_message_id" class="text-accent">· 有简报</span>
              </p>
            </button>
            <button
              v-if="row.content_id"
              type="button"
              class="mt-1.5 shrink-0 rounded px-1 py-0.5 text-[10px] text-muted opacity-0 transition group-hover:opacity-100 hover:text-accent"
              title="打开这段对话"
              @click.stop="openConversation(row.id)"
            >
              对话
            </button>
          </div>

          <div class="mx-1 my-2.5 border-t border-line-soft" />

          <div class="flex items-baseline gap-1.5 px-2 pb-1">
            <span class="text-[10px] tracking-[0.14em] text-[#8a8173] uppercase">已成稿</span>
            <span class="num text-[10px] text-muted">{{ contents.length }}</span>
          </div>

          <div class="mb-1 flex items-center gap-0.5 px-1">
            <button
              v-for="item in filters"
              :key="item.key"
              type="button"
              class="rounded px-1.5 py-0.5 text-[10.5px] transition"
              :class="
                filter === item.key
                  ? 'bg-ink text-paper-2'
                  : 'text-muted hover:bg-[#efece4] hover:text-ink-2'
              "
              @click="filter = item.key"
            >
              {{ item.label }}<span class="num ml-0.5 opacity-60">{{ item.n }}</span>
            </button>
          </div>

          <p v-if="!contents.length" class="px-2 py-2 text-[11.5px] leading-relaxed text-muted">
            正文写完后会出现在这里，点开就能改。
          </p>
          <button
            v-for="row in visibleContents"
            :key="row.id"
            type="button"
            class="mb-0.5 flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors"
            :class="row.id === docId ? 'bg-accent-soft text-accent' : 'text-ink-2 hover:bg-[#efece4]'"
            @click="openContent(row.id)"
          >
            <FileText
              :size="12"
              class="mt-[3px] shrink-0"
              :class="row.id === docId ? 'text-accent' : 'text-[#b3ab9e]'"
            />
            <span class="min-w-0 flex-1">
              <span
                class="block truncate text-[12.5px]"
                :class="{ 'font-medium': row.id === docId }"
              >
                {{ row.title }}
              </span>
              <span class="mt-0.5 flex items-center gap-1 text-[10.5px] text-muted">
                <span class="num">v{{ row.current_version_number }}</span>
                <span>·</span>
                <span
                  :class="{
                    'text-ok': row.status === 'READY',
                  }"
                >
                  {{ STATUS_LABEL[row.status] ?? row.status }}
                </span>
                <template v-if="row.pending_approval">
                  <span>·</span>
                  <span class="text-warn">待审</span>
                </template>
                <span>·</span>
                <span>{{ relativeTime(row.updated_at) }}</span>
              </span>
            </span>
          </button>
        </template>

        <!-- 素材：选题 + 知识材料 -->
        <template v-else>
          <div class="flex items-baseline gap-1.5 px-2 pt-1 pb-1.5">
            <Lightbulb :size="11" class="text-[#a89c88]" />
            <span class="text-[10px] tracking-[0.14em] text-[#8a8173] uppercase">可写选题</span>
            <span class="num text-[10px] text-muted">{{ writableTopics.length }}</span>
          </div>

          <p v-if="!writableTopics.length" class="px-2 py-2 text-[11.5px] leading-relaxed text-muted">
            选题台里「选定」的选题会出现在这里。
          </p>

          <button
            v-for="topic in writableTopics"
            :key="topic.id"
            type="button"
            class="group mb-0.5 flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-[#efece4]"
            @click="writeFromTopic(topic)"
          >
            <span class="min-w-0 flex-1">
              <span class="block truncate text-[12.5px] text-ink-2">{{ topic.title }}</span>
              <span class="mt-0.5 flex min-w-0 items-center gap-1 text-[10.5px] text-muted">
                <span class="shrink-0">{{ TOPIC_STATUS_LABEL[topic.status] ?? topic.status }}</span>
                <span v-if="topic.brief?.angle" class="min-w-0 flex-1 truncate">
                  · {{ topic.brief.angle }}
                </span>
              </span>
            </span>
            <span
              class="mt-0.5 flex shrink-0 items-center gap-0.5 text-[10.5px] text-[#b3ab9e] transition group-hover:text-accent"
            >
              写
              <ChevronRight :size="10" />
            </span>
          </button>

          <div class="mx-1 my-2.5 border-t border-line-soft" />

          <div class="flex items-baseline gap-1.5 px-2 pb-1.5">
            <BookOpen :size="11" class="text-[#a89c88]" />
            <span class="text-[10px] tracking-[0.14em] text-[#8a8173] uppercase">知识材料</span>
            <span class="num text-[10px] text-muted">{{ knowledge.length }}</span>
          </div>

          <p v-if="!knowledge.length" class="px-2 py-2 text-[11.5px] leading-relaxed text-muted">
            知识库里「已确认」的条目会出现在这里。
          </p>

          <button
            v-for="item in knowledge"
            :key="item.id"
            type="button"
            class="group mb-0.5 flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-[#efece4]"
            @click="quoteKnowledge(item)"
          >
            <span class="min-w-0 flex-1">
              <span class="block truncate text-[12.5px] text-ink-2">
                {{ item.title || item.excerpt.slice(0, 20) }}
              </span>
              <span class="mt-0.5 flex items-center gap-1 text-[10.5px] text-muted">
                <span>{{ ITEM_KIND_LABEL[item.kind] ?? item.kind }}</span>
                <span>·</span>
                <span class="num">{{ item.char_count }} 字</span>
              </span>
            </span>
            <span
              class="mt-0.5 flex shrink-0 items-center gap-0.5 text-[10.5px] text-[#b3ab9e] transition group-hover:text-accent"
            >
              引用
              <ChevronRight :size="10" />
            </span>
          </button>
        </template>
      </div>
    </aside>

    <!-- 右栏：成稿模式下「正文 + 副驾」同屏；对话模式下整栏是对话。 -->
    <div v-if="docId" class="flex min-h-0 min-w-0 flex-1">
      <div class="min-h-0 min-w-0 flex-1 overflow-y-auto">
        <ContentDetail
          :id="docId"
          :key="docId"
          embedded
          compact
          :active-segment="focusSegment?.index ?? null"
          :refresh-nonce="docRefreshNonce"
          @focus-segment="onFocusSegment"
        />
      </div>
      <aside
        class="hidden w-[340px] shrink-0 flex-col border-l border-line bg-paper-2/40 lg:flex"
      >
        <ContentCompanion
          :ws-id="ws.currentId ?? ''"
          :content-id="docId"
          :title="activeDoc?.title ?? null"
          :focus-segment="focusSegment"
          @rewritten="onDocRewritten"
          @clear-focus="focusSegment = null"
        />
      </aside>
    </div>

    <div v-else-if="activeConversationId" class="flex min-h-0 min-w-0 flex-1 flex-col">
      <ConversationPanel
        :key="activeConversationId"
        :ws-id="ws.currentId ?? ''"
        :conversation-id="activeConversationId"
        :draft-seed="seedText"
        :seed-nonce="seedNonce"
        :focus-title="focusTitle"
        @drafted="onDrafted"
      />
    </div>

    <div v-else class="flex flex-1 flex-col items-center justify-center gap-3 text-center">
      <PenLine :size="22" class="text-[#c9c1b3]" />
      <p class="font-serif text-lg text-ink">先开一个对话</p>
      <p class="max-w-sm text-[13px] leading-relaxed text-muted">
        写作从「说清楚要写什么」开始。可以自己说，也可以去「素材」里挑一个选题、
        带一条材料进来 —— 聊几句，让模型整理出一份简报，你在简报上改，再按它写正文。
      </p>
      <button type="button" class="btn-accent btn-sm" @click="create">
        <Plus class="size-3.5" />
        新对话
      </button>
    </div>
  </div>
</template>
