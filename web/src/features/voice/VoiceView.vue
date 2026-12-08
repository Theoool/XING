<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Activity, AudioLines, Check, Loader2, RefreshCw, Sparkles, X } from 'lucide-vue-next'
import { computed, ref } from 'vue'

import {
  evaluateVoice,
  getVoice,
  getVoicePreview,
  listVoiceFeedback,
  rebuildVoice,
  resolveVoiceFeedback,
  type VoiceEvaluateResult,
  type VoiceFeedbackEvent,
} from '@/entities/api/repository'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const queryClient = useQueryClient()
const wsId = computed(() => ws.currentId ?? '')
const busy = ref(false)
const notice = ref('')
const error = ref('')
const evalText = ref('')
const evalResult = ref<VoiceEvaluateResult | null>(null)

const bodyQuery = useQuery({
  queryKey: computed(() => ['voice', wsId.value, 'BODY']),
  queryFn: () => getVoice(wsId.value, 'BODY'),
  enabled: computed(() => Boolean(wsId.value)),
})
const titleQuery = useQuery({
  queryKey: computed(() => ['voice', wsId.value, 'TITLE']),
  queryFn: () => getVoice(wsId.value, 'TITLE'),
  enabled: computed(() => Boolean(wsId.value)),
})
const previewQuery = useQuery({
  queryKey: computed(() => ['voice', wsId.value, 'preview', 'BODY']),
  queryFn: () => getVoicePreview(wsId.value, 'BODY'),
  enabled: computed(() => Boolean(wsId.value)),
})
const titlePreviewQuery = useQuery({
  queryKey: computed(() => ['voice', wsId.value, 'preview', 'TITLE']),
  queryFn: () => getVoicePreview(wsId.value, 'TITLE'),
  enabled: computed(() => Boolean(wsId.value)),
})
const feedbackQuery = useQuery({
  queryKey: computed(() => ['voice', wsId.value, 'feedback']),
  queryFn: () => listVoiceFeedback(wsId.value),
  enabled: computed(() => Boolean(wsId.value)),
})

const body = computed(() => bodyQuery.data.value)
const titleVoice = computed(() => titleQuery.data.value)
const preview = computed(() => previewQuery.data.value)
const titlePreview = computed(() => titlePreviewQuery.data.value)
const pending = computed(() => (feedbackQuery.data.value ?? []) as VoiceFeedbackEvent[])

const sentence = computed(() => (body.value?.fingerprint.sentence ?? {}) as Record<string, number>)
const person = computed(() => (body.value?.fingerprint.person ?? {}) as Record<string, number>)
const rhetoric = computed(() => (body.value?.fingerprint.rhetoric ?? {}) as Record<string, number>)
const paragraph = computed(() => (body.value?.fingerprint.paragraph ?? {}) as Record<string, number>)

function pct(value: number | undefined): string {
  return `${Math.round((value ?? 0) * 100)}%`
}

async function refreshAll(): Promise<void> {
  await queryClient.invalidateQueries({ queryKey: ['voice', wsId.value] })
}

async function rebuild(kind: 'BODY' | 'TITLE'): Promise<void> {
  if (!wsId.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await rebuildVoice(wsId.value, { kind })
    notice.value =
      kind === 'TITLE'
        ? '标题档案已排队，worker 完成后刷新。'
        : '正文档案已排队，worker 完成后刷新。'
    window.setTimeout(() => void refreshAll(), 2500)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '重算失败'
  } finally {
    busy.value = false
  }
}

async function resolve(event: VoiceFeedbackEvent, action: 'CONSUME' | 'REJECT'): Promise<void> {
  if (!wsId.value) return
  busy.value = true
  error.value = ''
  try {
    await resolveVoiceFeedback(wsId.value, event.id, action)
    await refreshAll()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '处理反馈失败'
  } finally {
    busy.value = false
  }
}

async function runEvaluate(): Promise<void> {
  if (!wsId.value) return
  if (!evalText.value.trim()) {
    error.value = '先粘贴一段正文再评测'
    return
  }
  busy.value = true
  error.value = ''
  evalResult.value = null
  try {
    evalResult.value = await evaluateVoice(wsId.value, { text: evalText.value })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '评测失败'
  } finally {
    busy.value = false
  }
}

function learnable(event: VoiceFeedbackEvent): boolean {
  return event.edit_type === 'VOICE' || event.edit_type === 'TONE'
}

function verdictLabel(verdict: string | undefined): string {
  if (verdict === 'IN_ENVELOPE') return '在包络内'
  if (verdict === 'DRIFTED') return '偏离你自己的分布'
  return '样本不足，无法判定'
}
</script>

<template>
  <div class="xing-page">
    <header class="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div>
        <p class="xing-eyebrow">Voice · 风格档案</p>
        <h1 class="xing-title mt-2">让 AI 学会你怎么说，而不是说什么。</h1>
        <p class="xing-muted mt-2 max-w-[700px]">
          档案来自你定稿或导入的正文；修改意见先进入待确认池，确认后才会在下一轮重算里被学习。
        </p>
      </div>
      <div class="flex flex-wrap gap-2">
        <button class="xing-button xing-button-ghost" :disabled="busy" @click="refreshAll">
          <RefreshCw :size="14" :class="{ 'animate-spin': busy }" /> 刷新
        </button>
        <button class="xing-button xing-button-ghost" :disabled="busy" @click="rebuild('TITLE')">
          <AudioLines :size="14" /> 重算标题
        </button>
        <button class="xing-button xing-button-accent" :disabled="busy" @click="rebuild('BODY')">
          <Loader2 v-if="busy" :size="14" class="animate-spin" /><Sparkles v-else :size="14" />
          重算正文
        </button>
      </div>
    </header>

    <div v-if="error" class="mb-5 rounded-lg border border-[#ebc4bf] bg-[#fdf0ee] p-3 text-[12px] text-[var(--xing-danger)]">{{ error }}</div>
    <div v-if="notice" class="mb-5 rounded-lg border border-[#b9decf] bg-[#eef8f3] p-3 text-[12px] text-[var(--xing-success)]">{{ notice }}</div>

    <div v-if="bodyQuery.isLoading.value" class="xing-surface p-8 xing-muted">读取风格档案…</div>
    <template v-else-if="body?.exists">
      <section class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div class="xing-surface p-5"><p class="xing-eyebrow">版本</p><p class="mt-2 text-[28px] font-semibold">v{{ body.version_number }}</p></div>
        <div class="xing-surface p-5"><p class="xing-eyebrow">置信度</p><p class="mt-2 text-[28px] font-semibold">{{ pct(body.confidence) }}</p></div>
        <div class="xing-surface p-5"><p class="xing-eyebrow">样本</p><p class="mt-2 text-[28px] font-semibold">{{ body.sample_count }}</p></div>
        <div class="xing-surface p-5"><p class="xing-eyebrow">待确认修改</p><p class="mt-2 text-[28px] font-semibold">{{ body.pending_feedback }}</p></div>
      </section>

      <section class="mt-5 grid gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div class="xing-surface p-6">
          <div class="flex items-center justify-between gap-3">
            <div><p class="xing-eyebrow">AI 会怎么学你</p><h2 class="mt-1 text-[19px] font-semibold">三段式 Style Context</h2></div>
            <span class="xing-chip">置信度 {{ pct(body.confidence) }}</span>
          </div>
          <pre class="mt-4 whitespace-pre-wrap rounded-lg bg-[var(--xing-surface-muted)] p-4 text-[12.5px] leading-relaxed text-[var(--xing-ink)]">{{ preview?.text || '还没有可渲染的风格段。先导入或定稿几篇正文。' }}</pre>
        </div>

        <div class="xing-surface p-5">
          <p class="xing-eyebrow">指纹速览</p>
          <div class="mt-4 grid grid-cols-2 gap-3 text-[12px]">
            <div class="rounded-lg bg-[var(--xing-surface-muted)] p-3"><p class="text-[var(--xing-muted)]">平均句长</p><p class="mt-1 text-[18px] font-semibold">{{ Number(sentence.mean ?? 0).toFixed(1) }} 字</p></div>
            <div class="rounded-lg bg-[var(--xing-surface-muted)] p-3"><p class="text-[var(--xing-muted)]">短句占比</p><p class="mt-1 text-[18px] font-semibold">{{ pct(sentence.short_share) }}</p></div>
            <div class="rounded-lg bg-[var(--xing-surface-muted)] p-3"><p class="text-[var(--xing-muted)]">第一人称</p><p class="mt-1 text-[18px] font-semibold">{{ pct(person.first) }}</p></div>
            <div class="rounded-lg bg-[var(--xing-surface-muted)] p-3"><p class="text-[var(--xing-muted)]">平均段长</p><p class="mt-1 text-[18px] font-semibold">{{ Number(paragraph.mean_chars ?? 0).toFixed(0) }} 字</p></div>
            <div class="rounded-lg bg-[var(--xing-surface-muted)] p-3"><p class="text-[var(--xing-muted)]">对比句式</p><p class="mt-1 text-[18px] font-semibold">{{ pct(rhetoric.contrast) }}</p></div>
            <div class="rounded-lg bg-[var(--xing-surface-muted)] p-3"><p class="text-[var(--xing-muted)]">绝对化</p><p class="mt-1 text-[18px] font-semibold">{{ pct(rhetoric.absolute) }}</p></div>
          </div>
          <div v-if="body.exemplars?.length" class="mt-5 border-t border-[var(--xing-line)] pt-4">
            <p class="xing-eyebrow mb-2">范文切片</p>
            <div class="grid gap-2">
              <details v-for="item in body.exemplars" :key="item.role + item.text" class="rounded-lg bg-[var(--xing-surface-muted)] p-3 text-[12px]">
                <summary class="cursor-pointer text-[var(--xing-muted)]">{{ item.role }} · {{ item.char_count }} 字</summary>
                <p class="mt-2 leading-relaxed">{{ item.text }}</p>
              </details>
            </div>
          </div>
        </div>
      </section>

      <section class="mt-5 grid gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div class="xing-surface p-6">
          <div class="flex items-center justify-between gap-3">
            <div><p class="xing-eyebrow">待确认修改</p><h2 class="mt-1 text-[19px] font-semibold">哪些修改值得学</h2></div>
            <span class="xing-chip">{{ pending.length }} 条</span>
          </div>
          <div v-if="pending.length" class="mt-4 grid gap-3">
            <article v-for="event in pending" :key="event.id" class="rounded-lg border border-[var(--xing-line)] p-4">
              <div class="flex flex-wrap items-center gap-2 text-[11px] text-[var(--xing-muted)]">
                <span class="xing-chip">{{ event.edit_type }}</span>
                <span class="xing-chip">{{ event.signal }}</span>
                <span>置信度 {{ pct(event.confidence) }}</span>
              </div>
              <div class="mt-3 grid gap-2 md:grid-cols-2">
                <div class="rounded-lg bg-[#fdf0ee] p-3 text-[12px] leading-relaxed"><p class="mb-1 text-[10px] uppercase tracking-[0.12em] text-[var(--xing-danger)]">改前</p>{{ event.before_text }}</div>
                <div class="rounded-lg bg-[#eef8f3] p-3 text-[12px] leading-relaxed"><p class="mb-1 text-[10px] uppercase tracking-[0.12em] text-[var(--xing-success)]">改后</p>{{ event.after_text }}</div>
              </div>
              <div class="mt-3 flex gap-2">
                <button class="xing-button xing-button-accent" :disabled="busy" @click="resolve(event, 'CONSUME')"><Check :size="13" /> {{ learnable(event) ? '确认学习' : '标记已看' }}</button>
                <button class="xing-button xing-button-ghost" :disabled="busy" @click="resolve(event, 'REJECT')"><X :size="13" /> 忽略</button>
              </div>
            </article>
          </div>
          <p v-else class="xing-muted mt-4">没有待确认的修改。你改稿后，这里会出现「改前 → 改后」的对照。</p>
        </div>

        <div class="xing-surface p-5">
          <p class="xing-eyebrow">标题档案</p>
          <p class="mt-2 text-[13px] text-[var(--xing-muted)]">v{{ titleVoice?.version_number ?? 0 }} · 置信度 {{ pct(titleVoice?.confidence) }}</p>
          <pre class="mt-3 whitespace-pre-wrap rounded-lg bg-[var(--xing-surface-muted)] p-3 text-[12px] leading-relaxed">{{ titlePreview?.text || '还没有足够的标题样本（至少 5 个）。' }}</pre>
        </div>
      </section>
    </template>

    <div v-else class="xing-surface p-8">
      <h2 class="xing-title text-[24px]">还没有正文档案。</h2>
      <p class="xing-muted mt-2">先导入或定稿几篇正文；导入会自动触发重算，也可以点右上角「重算正文」。</p>
      <button class="xing-button xing-button-accent mt-5" :disabled="busy" @click="rebuild('BODY')"><Sparkles :size="14" /> 现在重算</button>
    </div>

    <section class="xing-surface mt-5 p-6">
      <div class="flex flex-wrap items-end justify-between gap-3">
        <div><p class="xing-eyebrow">Self-envelope · 自包络评测</p><h2 class="mt-1 text-[19px] font-semibold">这段像不像你写的？</h2></div>
        <button class="xing-button xing-button-accent" :disabled="busy" @click="runEvaluate"><Loader2 v-if="busy" :size="14" class="animate-spin" /><Activity :size="14" /> 评测</button>
      </div>
      <textarea v-model="evalText" class="xing-input mt-4 min-h-[130px] w-full resize-y" placeholder="粘贴一段正文，跟作者自己的分布比。只给分位数与差异项，不给总分。" />
      <div v-if="evalResult" class="mt-4 rounded-lg border border-[var(--xing-line)] p-4">
        <div class="flex flex-wrap items-center gap-2">
          <span class="xing-chip">{{ verdictLabel(evalResult.verdict) }}</span>
          <span v-if="evalResult.percentile != null" class="xing-chip">{{ pct(evalResult.percentile) }} 分位</span>
          <span v-if="evalResult.reference_docs != null" class="xing-chip">{{ evalResult.reference_docs }} 篇参照</span>
        </div>
        <p v-if="evalResult.reason" class="xing-muted mt-2">{{ evalResult.reason }}</p>
        <ul v-if="evalResult.issues.length" class="mt-3 grid gap-2 text-[12.5px] leading-relaxed">
          <li v-for="issue in evalResult.issues" :key="issue.type" class="border-l-2 border-[var(--xing-accent)] pl-3">
            <span class="text-[11px] text-[var(--xing-muted)]">{{ issue.severity }} · {{ issue.type }}</span>
            <p>{{ issue.description }}</p>
          </li>
        </ul>
      </div>
    </section>
  </div>
</template>
