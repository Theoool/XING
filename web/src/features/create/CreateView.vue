<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { ArrowRight, Check, CircleAlert, FileText, Loader2, MessageSquare, Sparkles, WandSparkles } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import type { BriefDoc } from '@/api/types'
import ArticleBody from '@/components/ArticleBody.vue'
import BriefCard from '@/components/BriefCard.vue'
import { waitForTask } from '@/entities/api/client'
import {
  createArticleBrief, createArticleDraft, createAskConversation, createCreativeSession,
  enqueueIdeas, enqueueMine, generateVariant, getAsset, getFactCheck, listAssets, listIdeas, listVariants, sendAskMessage, updateBriefAsset,
} from '@/entities/api/repository'
import { useWorkspaceStore } from '@/stores/workspace'

type Stage = 'assets' | 'ideas' | 'brief' | 'draft' | 'variants'
type Asset = Record<string, unknown>
type Idea = Record<string, unknown>

const ws = useWorkspaceStore()
const route = useRoute()
const router = useRouter()
const wsId = computed(() => ws.currentId ?? '')
const stage = computed<Stage>(() => {
  const value = String(route.query.stage ?? 'assets')
  return ['assets', 'ideas', 'brief', 'draft', 'variants'].includes(value) ? value as Stage : 'assets'
})
const stageIndex = computed(() => ['assets', 'ideas', 'brief', 'draft', 'variants'].indexOf(stage.value))
const steps = ['素材', '创意', 'Brief', '初稿', '变体'] as const
const selectedIds = ref<string[]>([])
const goal = ref('')
const audience = ref('')
const format = ref('ARTICLE')
const ideas = ref<Idea[]>([])
const briefAsset = ref<Asset | null>(null)
const draftAsset = ref<Asset | null>(null)
const variants = ref<Asset[]>([])
const working = ref(false)
const error = ref('')
const assistantOpen = ref(true)
const variantSkill = ref('variant.post')
const assistantText = ref('')
const assistantAnswer = ref('')
const assistantSending = ref(false)
const assistantConversationId = ref('')
const draftFactCheckQuery = useQuery({
  queryKey: computed(() => ['fact-check', wsId.value, draftAsset.value?.id]),
  queryFn: () => getFactCheck(wsId.value, String(draftAsset.value?.id)),
  enabled: computed(() => Boolean(wsId.value && draftAsset.value?.id)),
})
const draftFactCheck = computed(() => draftFactCheckQuery.data.value?.fact_check ?? null)
const draftMeta = computed(() => (draftAsset.value?.current_version as Record<string, unknown> | undefined)?.metadata as Record<string, unknown> | undefined)
const draftFacts = computed(() => (draftMeta.value?.facts_used as Array<Record<string, unknown>> | undefined) ?? [])
const draftConflicts = computed(() => (draftFactCheck.value?.conflicts as Array<Record<string, unknown>> | undefined) ?? [])
const draftNewFacts = computed(() => (draftFactCheck.value?.new_facts as string[] | undefined) ?? [])
const draftSegments = computed(() => {
  const meta = (draftAsset.value?.current_version as Record<string, unknown> | undefined)?.metadata as Record<string, unknown> | undefined
  const rows = meta?.segments
  return Array.isArray(rows) ? rows as Array<{ index: number; kind: string; hash: string; text: string }> : []
})
const draftVersion = computed(() => Number((draftAsset.value?.current_version as Record<string, unknown> | undefined)?.version_number ?? draftAsset.value?.current_version_number ?? 1))
const briefDoc = computed(() => {
  const metadata = briefAsset.value?.current_version as Record<string, unknown> | undefined
  const meta = metadata?.metadata as Record<string, unknown> | undefined
  return (meta?.brief ?? null) as BriefDoc | null
})

const assetsQuery = useQuery({
  queryKey: computed(() => ['assets', wsId.value]),
  queryFn: () => listAssets(wsId.value),
  enabled: computed(() => Boolean(wsId.value)),
})
const assets = computed(() => (assetsQuery.data.value ?? []) as Asset[])

function setStage(next: Stage, extra: Record<string, string> = {}): void {
  void router.replace({ query: { ...route.query, stage: next, ...extra } })
}
function selectAsset(id: string): void {
  selectedIds.value = selectedIds.value.includes(id) ? selectedIds.value.filter((item) => item !== id) : [...selectedIds.value, id]
}
function bodyOf(asset: Asset | null): string {
  const version = asset?.current_version as Record<string, unknown> | null
  return String(version?.body ?? '')
}
function titleOf(idea: Idea): string {
  return String(idea.title ?? idea.one_liner ?? '未命名创意')
}
async function startIdeas(): Promise<void> {
  if (!wsId.value || !selectedIds.value.length || !goal.value.trim()) return
  working.value = true
  error.value = ''
  try {
    const session = await createCreativeSession(wsId.value, { goal: goal.value, audience: audience.value || '关注这个主题的读者', format: format.value, source_asset_ids: selectedIds.value })
    setStage('ideas', { session: session.id })
    const mine = await enqueueMine(wsId.value, session.id)
    await waitForTask(wsId.value, mine.task_id)
    const generated = await enqueueIdeas(wsId.value, session.id)
    await waitForTask(wsId.value, generated.task_id)
    ideas.value = await listIdeas(wsId.value, session.id)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '创意生成失败'
  } finally { working.value = false }
}
async function chooseIdea(idea: Idea): Promise<void> {
  if (!wsId.value) return
  working.value = true
  error.value = ''
  try {
    const queued = await createArticleBrief(wsId.value, {
      topic: titleOf(idea), objective: goal.value || String(idea.thesis ?? '解释一个问题'),
      audience: audience.value || String(idea.audience ?? '目标读者'), source_asset_ids: selectedIds.value,
    })
    const output = await waitForTask(wsId.value, queued.task_id)
    const contentId = String(output.content_id ?? '')
    briefAsset.value = await getAsset(wsId.value, contentId)
    setStage('brief', { brief: contentId })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '简报生成失败'
  } finally { working.value = false }
}
async function generateDraft(): Promise<void> {
  if (!wsId.value || !briefAsset.value) return
  working.value = true
  error.value = ''
  try {
    const queued = await createArticleDraft(wsId.value, { brief_asset_id: String(briefAsset.value.id) })
    const output = await waitForTask(wsId.value, queued.task_id)
    const contentId = String(output.content_id ?? '')
    draftAsset.value = await getAsset(wsId.value, contentId)
    setStage('draft', { draft: contentId })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '初稿生成失败'
  } finally { working.value = false }
}
function openAsset(assetId: unknown): void {
  if (!wsId.value || !assetId) return
  void router.push(`/w/${wsId.value}/assets/${String(assetId)}`)
}

async function refreshDraft(): Promise<void> {
  if (!wsId.value || !draftAsset.value) return
  draftAsset.value = await getAsset(wsId.value, String(draftAsset.value.id))
}

async function saveBriefDoc(brief: BriefDoc, summary: string): Promise<void> {
  if (!wsId.value || !briefAsset.value) return
  briefAsset.value = await updateBriefAsset(wsId.value, String(briefAsset.value.id), brief as unknown as Record<string, unknown>, summary || '编辑创作简报')
}
async function sendAsk(): Promise<void> {
  const question = assistantText.value.trim()
  if (!wsId.value || !question) return
  assistantSending.value = true
  error.value = ''
  try {
    if (!assistantConversationId.value) {
      const scopeId = String(briefAsset.value?.id ?? draftAsset.value?.id ?? selectedIds.value[0] ?? '')
      const conversation = await createAskConversation(wsId.value, {
        scope_type: scopeId ? 'ASSET' : 'WORKSPACE',
        scope_id: scopeId || null,
      })
      assistantConversationId.value = conversation.id
    }
    const output = await sendAskMessage(wsId.value, assistantConversationId.value, question)
    assistantAnswer.value = output.assistant_message.content
    assistantText.value = ''
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Ask 请求失败'
  } finally { assistantSending.value = false }
}

async function makeVariant(): Promise<void> {
  if (!wsId.value || !draftAsset.value) return
  working.value = true
  error.value = ''
  try {
    const assetType = variantSkill.value === 'variant.script' ? 'SCRIPT' : variantSkill.value === 'variant.note' ? 'NOTE' : variantSkill.value === 'variant.summary' ? 'SUMMARY' : 'POST'
    const queued = await generateVariant(wsId.value, String(draftAsset.value.id), { skill_key: variantSkill.value, asset_type: assetType })
    await waitForTask(wsId.value, queued.task_id)
    variants.value = await listVariants(wsId.value, String(draftAsset.value.id))
    setStage('variants', { draft: String(draftAsset.value.id) })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '变体生成失败'
  } finally { working.value = false }
}
onMounted(async () => {
  if (!wsId.value) return
  const briefId = String(route.query.brief ?? '')
  const draftId = String(route.query.draft ?? '')
  if (briefId) briefAsset.value = await getAsset(wsId.value, briefId)
  if (draftId) {
    draftAsset.value = await getAsset(wsId.value, draftId)
    variants.value = await listVariants(wsId.value, draftId)
  }
})

</script>

<template>
  <div class="flex min-h-full">
    <section class="min-w-0 flex-1 px-7 py-8 lg:px-10">
      <header class="mb-7 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p class="xing-eyebrow">Create · 创作</p>
          <h1 class="xing-title mt-2">从一个判断，走到一篇作品。</h1>
          <p class="xing-muted mt-2 max-w-[680px]">资产、信号、Brief、初稿和变体都在同一条链上。</p>
        </div>
        <span class="xing-chip"><Sparkles :size="12" /> {{ steps[stageIndex] }}</span>
      </header>

      <div class="mb-7 flex items-center gap-2 overflow-x-auto">
        <button v-for="(step, index) in steps" :key="step" class="flex items-center gap-2 text-[11.5px]" :class="index <= stageIndex ? 'text-[var(--xing-ink)]' : 'text-[#aaa79f]'" @click="index <= stageIndex && setStage(['assets','ideas','brief','draft','variants'][index] as Stage)">
          <span class="grid h-6 w-6 place-items-center rounded-full border" :class="index <= stageIndex ? 'border-[var(--xing-accent)] bg-[var(--xing-accent-soft)] text-[var(--xing-accent)]' : 'border-[var(--xing-line)]'">{{ index + 1 }}</span>
          {{ step }}<ArrowRight v-if="index < steps.length - 1" :size="12" class="text-[#c4c0b7]" />
        </button>
      </div>

      <div v-if="error" class="mb-5 flex items-start gap-2 rounded-lg border border-[#ebc4bf] bg-[#fdf0ee] p-3 text-[12px] text-[var(--xing-danger)]"><CircleAlert :size="15" /> {{ error }}</div>

      <div v-if="stage === 'assets'" class="grid gap-5 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div class="xing-surface p-5">
          <div class="mb-4 flex items-center justify-between"><div><p class="xing-eyebrow">01 / 选择素材</p><h2 class="mt-1 text-[20px] font-semibold">这次要写什么？</h2></div><span class="xing-chip">{{ selectedIds.length }} 篇已选</span></div>
          <div v-if="assetsQuery.isLoading.value" class="xing-muted">读取资产…</div>
          <div v-else class="grid max-h-[520px] gap-2 overflow-y-auto pr-1">
            <button v-for="asset in assets" :key="String(asset.id)" class="flex items-center gap-3 rounded-lg border p-3 text-left transition" :class="selectedIds.includes(String(asset.id)) ? 'border-[var(--xing-accent)] bg-[var(--xing-accent-soft)]' : 'border-[var(--xing-line)] hover:bg-[var(--xing-surface-muted)]'" @click="selectAsset(String(asset.id))">
              <span class="grid h-8 w-8 place-items-center rounded-md bg-white text-[var(--xing-muted)]"><FileText :size="15" /></span>
              <span class="min-w-0 flex-1"><span class="block truncate text-[13px] font-medium">{{ asset.title }}</span><span class="mt-1 block text-[11px] text-[var(--xing-muted)]">{{ asset.asset_type }} · v{{ asset.current_version_number }}</span></span>
              <Check v-if="selectedIds.includes(String(asset.id))" :size="16" class="text-[var(--xing-accent)]" />
            </button>
            <div v-if="!assets.length" class="py-10 text-center xing-muted">还没有资产，先去 Assets 导入材料。</div>
          </div>
        </div>
        <div class="xing-surface p-5">
          <p class="xing-eyebrow">创作意图</p>
          <label class="mt-4 block text-[12px] font-medium">你想解决什么？<textarea v-model="goal" class="xing-input mt-2 min-h-[110px] resize-none" placeholder="例如：解释为什么签字权会变成责任转嫁" /></label>
          <label class="mt-4 block text-[12px] font-medium">写给谁？<input v-model="audience" class="xing-input mt-2" placeholder="例如：带团队的技术负责人" /></label>
          <label class="mt-4 block text-[12px] font-medium">内容形态<select v-model="format" class="xing-input mt-2"><option value="ARTICLE">长文</option><option value="POST">帖子</option><option value="VIDEO_SCRIPT">视频脚本</option></select></label>
          <button class="xing-button xing-button-accent mt-5 w-full" :disabled="working || !selectedIds.length || !goal.trim()" @click="startIdeas"><Loader2 v-if="working" :size="14" class="animate-spin" /><WandSparkles v-else :size="14" /> 生成创意方向</button>
        </div>
      </div>

      <div v-else-if="stage === 'ideas'">
        <div class="mb-4 flex items-center justify-between"><div><p class="xing-eyebrow">02 / 选择一条路</p><h2 class="mt-1 text-[20px] font-semibold">先选一个站得住的判断。</h2></div><button class="xing-button xing-button-ghost" @click="setStage('assets')">返回素材</button></div>
        <div v-if="working" class="xing-surface flex items-center gap-2 p-6 xing-muted"><Loader2 :size="15" class="animate-spin" /> 正在挖掘信号并生成创意…</div>
        <div v-else class="grid gap-3 md:grid-cols-2">
          <button v-for="(idea, index) in ideas" :key="String(idea.id ?? index)" class="xing-surface p-5 text-left transition hover:border-[#cfc9bd]" @click="chooseIdea(idea)">
            <span class="xing-chip">0{{ index + 1 }} · {{ idea.idea_type }}</span>
            <h3 class="mt-3 text-[17px] font-semibold">{{ titleOf(idea) }}</h3>
            <p class="mt-2 line-clamp-3 text-[12.5px] leading-relaxed text-[var(--xing-muted)]">{{ idea.thesis }}</p>
            <p class="mt-4 text-[11px] text-[var(--xing-accent)]">{{ idea.why_you }}</p>
          </button>
          <div v-if="!ideas.length" class="xing-surface p-8 xing-muted">还没有创意。返回素材重试，或检查 worker 是否运行。</div>
        </div>
      </div>

      <div v-else-if="stage === 'brief'" class="grid gap-5 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div class="xing-surface p-6"><div class="mb-4 flex items-center justify-between"><div><p class="xing-eyebrow">03 / Brief</p><h2 class="mt-1 text-[20px] font-semibold">{{ briefAsset?.title ?? '创作简报' }}</h2></div><button class="xing-button xing-button-ghost" @click="setStage('ideas')">换一个创意</button></div><BriefCard v-if="briefDoc" :brief="briefDoc" can-draft :busy="working" @save="saveBriefDoc" @draft="generateDraft" /></div>
        <div class="xing-surface h-fit p-5"><p class="xing-eyebrow">下一步</p><p class="mt-3 text-[13px] leading-relaxed text-[var(--xing-muted)]">Brief 会保存为资产的新版本。确认结构后生成初稿。</p><button class="xing-button xing-button-accent mt-5 w-full" :disabled="working" @click="generateDraft"><Loader2 v-if="working" :size="14" class="animate-spin" /><Sparkles v-else :size="14" /> 生成初稿</button></div>
      </div>

      <div v-else-if="stage === 'draft'" class="grid gap-5 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div class="xing-surface p-6"><div class="mb-4 flex items-center justify-between"><div><p class="xing-eyebrow">04 / 初稿</p><h2 class="mt-1 text-[20px] font-semibold">{{ draftAsset?.title ?? '文章初稿' }}</h2></div><button class="xing-button xing-button-ghost" @click="setStage('brief')">返回 Brief</button></div><ArticleBody v-if="draftSegments.length" :ws-id="wsId" :content-id="String(draftAsset?.id ?? '')" :segments="draftSegments" :version="draftVersion" @updated="refreshDraft" /><div v-else class="min-h-[520px] whitespace-pre-wrap text-[15px] leading-8">{{ bodyOf(draftAsset) || '初稿生成后会出现在这里。' }}</div></div>
        <div class="xing-surface h-fit p-5"><p class="xing-eyebrow">变体</p><p class="mt-3 text-[13px] leading-relaxed text-[var(--xing-muted)]">保持事实基底不变，生成本次创作的平台变体。</p><select v-model="variantSkill" class="xing-input mt-4"><option value="variant.post">平台帖子</option><option value="variant.note">清单笔记</option><option value="variant.script">短视频脚本</option><option value="variant.summary">摘要</option></select><button class="xing-button xing-button-accent mt-4 w-full" :disabled="working" @click="makeVariant"><Loader2 v-if="working" :size="14" class="animate-spin" /><Sparkles v-else :size="14" /> 生成变体</button><div class="mt-5 border-t border-[var(--xing-line)] pt-4"><p class="xing-eyebrow">引用与事实</p><div v-if="draftFacts.length" class="mt-2 grid gap-2"><button v-for="(fact, index) in draftFacts" :key="index" class="rounded-md bg-[var(--xing-surface-muted)] p-2 text-left" @click="openAsset(fact.source_asset_id)"><p class="text-[11px] font-medium">{{ fact.claim }}</p><p class="mt-1 text-[10.5px] leading-relaxed text-[var(--xing-muted)]">“{{ fact.quote }}”</p></button></div><p v-else class="mt-2 text-[11px] text-[var(--xing-muted)]">当前初稿没有结构化引用。</p><div v-if="draftFactCheck" class="mt-4"><p class="text-[11px]" :class="draftFactCheck.passed ? 'text-[var(--xing-success)]' : 'text-[var(--xing-danger)]'">{{ draftFactCheck.passed ? '事实检查通过' : '发现事实冲突' }}</p><div v-if="draftConflicts.length" class="mt-2 grid gap-1.5"><div v-for="(conflict, index) in draftConflicts" :key="index" class="rounded-md border border-[#ebc4bf] bg-[#fdf0ee] p-2 text-[10.5px] text-[var(--xing-danger)]">原文 {{ conflict.source }} → 初稿 {{ conflict.variant }}<br />{{ conflict.sentence }}</div></div><p v-if="draftNewFacts.length" class="mt-2 text-[10.5px] text-[var(--xing-warning)]">新增事实：{{ draftNewFacts.join(' / ') }}</p><p v-if="draftFactCheck.unchecked" class="mt-1 text-[10.5px] leading-relaxed text-[#aaa79f]">未覆盖：{{ (draftFactCheck.unchecked as string[]).join(' / ') }}</p></div></div></div>
      </div>

      <div v-else>
        <div class="mb-4 flex items-center justify-between"><div><p class="xing-eyebrow">05 / 变体</p><h2 class="mt-1 text-[20px] font-semibold">同一事实基底，不同平台表达。</h2></div><button class="xing-button xing-button-ghost" @click="setStage('draft')">返回初稿</button></div>
        <div class="grid gap-3 md:grid-cols-2"><article v-for="variant in variants" :key="String(variant.id)" class="xing-surface p-5"><span class="xing-chip">{{ variant.asset_type }}</span><h3 class="mt-3 text-[16px] font-semibold">{{ variant.title }}</h3><p class="mt-2 line-clamp-4 text-[12.5px] leading-relaxed text-[var(--xing-muted)]">{{ bodyOf(variant) }}</p></article><div v-if="!variants.length" class="xing-surface p-8 xing-muted">还没有变体。</div></div>
      </div>
    </section>

    <aside v-if="assistantOpen" class="hidden w-[300px] shrink-0 border-l border-[var(--xing-line)] bg-white xl:block">
      <div class="flex items-center justify-between border-b border-[var(--xing-line)] px-4 py-4"><div class="flex items-center gap-2 text-[12px] font-medium"><MessageSquare :size="14" /> Ask 助手</div><button class="text-[var(--xing-muted)]" @click="assistantOpen = false">−</button></div>
      <div class="p-4"><p class="text-[11.5px] leading-relaxed text-[var(--xing-muted)]">围绕当前资产和简报提问。回答不会替代事实检查。</p><textarea v-model="assistantText" class="xing-input mt-4 min-h-[96px] resize-none text-[12px]" placeholder="问：这篇的核心判断是什么？" /><button class="xing-button xing-button-ghost mt-2 w-full" :disabled="assistantSending || !assistantText.trim()" @click="sendAsk"><Loader2 v-if="assistantSending" :size="13" class="animate-spin" /> 发送</button><div v-if="assistantAnswer" class="mt-3 rounded-lg bg-[var(--xing-surface-muted)] p-3 text-[12px] leading-relaxed whitespace-pre-wrap">{{ assistantAnswer }}</div></div>
    </aside>
  </div>
</template>
