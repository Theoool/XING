<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import {
  fetchIllustrations,
  type IllustrationList,
  type IllustrationSlot,
} from '@/api/illustrations'
import SocialCardCanvas from '@/components/SocialCardCanvas.vue'
import type { CardRenderData } from '@/lib/cardRenderer'
import {
  loadArticleVisualConfig,
  type ArticleVisualCard,
  type ContentSegment,
  type ContentSource,
} from '@/lib/contentStudio'

const props = withDefaults(
  defineProps<{
    workspaceId: string
    contentId: string
    versionNumber: number
    body: string
    title?: string
    summary?: string | null
    segments?: ContentSegment[]
    refreshKey?: number
  }>(),
  { title: '', summary: '', segments: () => [], refreshKey: 0 },
)

interface AutoVisual {
  id: string
  imageUrl: string
  caption: string
  aiGenerated: boolean
  attribution: string
}

const renderedSegments = computed<ContentSegment[]>(() => {
  if (props.segments.length) return props.segments
  const text = props.body.trim()
  if (!text) return []
  return text.split(/\n\s*\n/).map((paragraph, index) => ({
    index,
    kind: 'paragraph',
    text: paragraph.trim(),
    hash: '',
  }))
})

const source = computed<ContentSource>(() => ({
  title: props.title || '未命名文章',
  summary: props.summary,
  body: props.body,
  versionNumber: props.versionNumber,
}))

const visualConfig = computed(() => {
  void props.refreshKey
  return loadArticleVisualConfig(
    props.workspaceId,
    props.contentId,
    props.versionNumber,
    source.value,
    renderedSegments.value,
  )
})

function renderData(card: ArticleVisualCard): CardRenderData {
  return {
    id: card.id,
    role: card.kind === 'summary' ? 'summary' : card.kind === 'cover' ? 'cover' : 'quote',
    eyebrow: card.eyebrow,
    title: card.title,
    body: card.body,
    bullets: card.bullets,
    footnote: 'XING 星 · 文中信息图',
  }
}

const inlineVisuals = computed(() => {
  const enabled = visualConfig.value.cards.filter((card) => card.enabled)
  const map = new Map<number, Array<{ card: ArticleVisualCard; render: CardRenderData }>>()
  enabled.forEach((card) => {
    const max = Math.max(0, renderedSegments.value.length - 1)
    const anchor = Math.min(max, Math.max(0, card.anchor))
    const rows = map.get(anchor) ?? []
    rows.push({ card, render: renderData(card) })
    map.set(anchor, rows)
  })
  return map
})

/* ── 自动配图（素材库 / 网络 / AI） ─────────────────────────── */

const autoData = ref<IllustrationList | null>(null)
const autoError = ref('')

async function loadAutoIllustrations() {
  if (!props.workspaceId || !props.contentId) {
    autoData.value = null
    autoError.value = ''
    return
  }
  autoError.value = ''
  try {
    autoData.value = await fetchIllustrations(
      props.workspaceId,
      props.contentId,
      props.versionNumber,
    )
  } catch (err) {
    autoError.value = err instanceof Error ? err.message : '配图读取失败'
  }
}

watch(
  () => [props.workspaceId, props.contentId, props.versionNumber, props.refreshKey] as const,
  () => void loadAutoIllustrations(),
  { immediate: true },
)

function selectedCandidate(slot: IllustrationSlot | null) {
  if (!slot?.selected_candidate_id) return null
  return slot.candidates.find((candidate) => candidate.id === slot.selected_candidate_id) ?? null
}

function toAutoVisual(slot: IllustrationSlot | null): AutoVisual | null {
  const candidate = selectedCandidate(slot)
  if (!candidate) return null
  const imageUrl = candidate.media.url || candidate.media.thumb_url || ''
  if (!imageUrl) return null
  return {
    id: candidate.id,
    imageUrl,
    caption: candidate.media.caption || candidate.media.alt_text || '',
    aiGenerated: Boolean(candidate.media.ai_generated),
    attribution: candidate.media.attribution_text || '',
  }
}

const autoSlots = computed(() => autoData.value?.slots ?? [])

const coverVisual = computed<AutoVisual | null>(() => {
  const coverSlot = autoSlots.value.find((slot) => slot.role === 'COVER') ?? null
  return toAutoVisual(coverSlot)
})

const autoVisuals = computed(() => {
  const map = new Map<number, AutoVisual>()
  for (const slot of autoSlots.value) {
    if (slot.role !== 'INLINE' || slot.anchor_segment_index == null) continue
    const visual = toAutoVisual(slot)
    if (visual) map.set(slot.anchor_segment_index, visual)
  }
  return map
})

const segmentRows = computed(() =>
  renderedSegments.value.map((segment) => ({
    segment,
    auto: autoVisuals.value.get(segment.index) ?? null,
    visuals: inlineVisuals.value.get(segment.index) ?? [],
  })),
)

function tagFor(kind: string): string {
  if (kind === 'heading') return 'h2'
  if (kind === 'quote') return 'blockquote'
  if (kind === 'list') return 'div'
  return 'p'
}
</script>

<template>
  <div class="illustrated-body">
    <figure v-if="coverVisual" class="article-cover">
      <img :src="coverVisual.imageUrl" :alt="coverVisual.caption" />
      <figcaption v-if="coverVisual.caption || coverVisual.aiGenerated || coverVisual.attribution">
        {{ coverVisual.caption }}
        <span v-if="coverVisual.aiGenerated"> · AI 生成插图</span>
        <span v-else-if="coverVisual.attribution"> · {{ coverVisual.attribution }}</span>
      </figcaption>
    </figure>

    <template v-for="row in segmentRows" :key="row.segment.index">
      <component :is="tagFor(row.segment.kind)" class="article-block" :class="`is-${row.segment.kind}`">
        {{ row.segment.text }}
      </component>

      <figure v-if="row.auto" class="article-figure article-figure--auto">
        <img :src="row.auto.imageUrl" :alt="row.auto.caption" />
        <figcaption v-if="row.auto.caption || row.auto.aiGenerated || row.auto.attribution">
          {{ row.auto.caption }}
          <span v-if="row.auto.aiGenerated"> · AI 生成插图</span>
          <span v-else-if="row.auto.attribution"> · {{ row.auto.attribution }}</span>
        </figcaption>
      </figure>

      <figure
        v-for="item in row.visuals"
        :key="item.card.id"
        class="article-visual"
        :data-visual-id="item.card.id"
      >
        <SocialCardCanvas
          :card="item.render"
          format="wide"
          :template="visualConfig.template"
          :label="`${item.card.eyebrow}：${item.card.title}`"
        />
        <figcaption>
          <span>{{ item.card.eyebrow }}</span>
          <span>由正文提炼 · 可在「文中信息图」中编辑</span>
        </figcaption>
      </figure>
    </template>

    <p v-if="autoError" class="illustration-note">配图读取失败：{{ autoError }}</p>
  </div>
</template>

<style scoped>
.illustrated-body {
  font-family: var(--font-display, 'Songti SC', 'Noto Serif SC', serif);
  color: var(--ink);
  font-size: 16px;
  line-height: 1.95;
  letter-spacing: 0.015em;
}

.article-block {
  margin: 0 0 22px;
  white-space: pre-wrap;
  text-align: justify;
  color: var(--ink-2);
}

.article-block.is-heading {
  font-family: var(--font-ui, -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif);
  color: var(--ink);
  font-size: 21px;
  font-weight: 700;
  line-height: 1.5;
  margin: 30px 0 14px;
  text-align: left;
}

.article-block.is-quote {
  padding: 11px 14px;
  border-left: 3px solid var(--accent-line, var(--line));
  color: var(--ink-3);
  font-size: 15px;
}

.article-cover {
  margin: 0 0 24px;
}

.article-cover img {
  width: 100%;
  max-height: 420px;
  object-fit: cover;
  border-radius: 10px;
  display: block;
}

.article-figure {
  margin: 24px 0 28px;
}

.article-figure img {
  width: 100%;
  border-radius: 8px;
  display: block;
}

.article-visual {
  margin: 26px 0 30px;
  padding: 0;
}

.article-visual :deep(.social-card-canvas) {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-1);
}

.article-cover figcaption,
.article-figure figcaption {
  margin-top: 8px;
  color: var(--muted);
  font-family: var(--font-ui, -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif);
  font-size: 12px;
  line-height: 1.5;
  letter-spacing: 0.02em;
}

.article-visual figcaption {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: 8px;
  color: var(--muted);
  font-family: var(--font-ui, -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif);
  font-size: 12px;
  line-height: 1.5;
  letter-spacing: 0.02em;
}

.illustration-note {
  margin: 16px 0;
  padding: 10px 12px;
  border: 1px dashed var(--line);
  border-radius: 8px;
  color: var(--muted);
  font-family: var(--font-ui, -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif);
  font-size: 12px;
}
</style>
