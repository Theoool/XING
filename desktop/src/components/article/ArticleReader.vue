<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import { dataMode } from '@/api'
import {
  fetchIllustrations,
  type IllustrationList,
  type IllustrationSlot,
} from '@/api/illustrations'
import MarkdownBlocks from '@/components/article/MarkdownBlocks.vue'
import SocialCardCanvas from '@/components/SocialCardCanvas.vue'
import {
  articleStats,
  parseArticle,
  type ArticleSegmentLike,
} from '@/lib/articleMarkdown'
import {
  loadArticleVisualConfig,
  stripMarkdown,
  type ArticleVisualCard,
  type ContentSegment,
  type ContentSource,
} from '@/lib/contentStudio'
import type { CardRenderData } from '@/lib/cardRenderer'

const props = withDefaults(
  defineProps<{
    workspaceId: string
    contentId?: string
    versionNumber?: number
    title?: string
    summary?: string | null
    body: string
    segments?: ContentSegment[]
    refreshKey?: number
    showCover?: boolean
    showMeta?: boolean
    dropLeadingTitle?: boolean
    density?: 'reader' | 'compact'
  }>(),
  {
    contentId: '',
    versionNumber: 1,
    title: '',
    summary: '',
    segments: () => [],
    refreshKey: 0,
    showCover: true,
    showMeta: false,
    dropLeadingTitle: false,
    density: 'reader',
  },
)

interface ArticleIllustration {
  id: string
  imageUrl: string
  caption: string
  alt: string
  aiGenerated: boolean
  attribution: string
  width: number | null
  height: number | null
}

interface VisualEntry {
  card: ArticleVisualCard
  render: CardRenderData
}

const parsedAll = computed(() => parseArticle(props.body, (props.segments ?? []) as ArticleSegmentLike[]))
const parsed = computed(() => {
  const source = parsedAll.value
  if (!props.dropLeadingTitle || !source.length) return source
  const first = source[0]
  if (!/^#\s+/.test(first.text.trimStart())) return source
  const heading = stripMarkdown(first.text).trim()
  const title = (props.title ?? '').trim()
  if (title && heading.length >= 4 && (heading === title || title.includes(heading) || heading.includes(title))) {
    return source.slice(1)
  }
  return source
})
const stats = computed(() => articleStats(props.body))

const source = computed<ContentSource>(() => ({
  title: props.title || '未命名文章',
  summary: props.summary,
  body: props.body,
  versionNumber: props.versionNumber,
}))

const visualConfig = computed(() => {
  void props.refreshKey
  const segments: ContentSegment[] = parsedAll.value.map((segment) => ({
    index: segment.index,
    kind: segment.kind,
    text: segment.text,
    hash: segment.hash ?? '',
  }))
  return loadArticleVisualConfig(
    props.workspaceId,
    props.contentId,
    props.versionNumber,
    source.value,
    segments,
  )
})

const illustrationData = ref<IllustrationList | null>(null)

async function loadIllustrations() {
  if (
    !props.workspaceId ||
    !props.contentId ||
    !Number.isFinite(props.versionNumber) ||
    props.versionNumber < 1 ||
    dataMode.value === 'demo'
  ) {
    illustrationData.value = null
    return
  }
  try {
    illustrationData.value = await fetchIllustrations(
      props.workspaceId,
      props.contentId,
      props.versionNumber,
    )
  } catch {
    illustrationData.value = null
  }
}

watch(
  () => [props.workspaceId, props.contentId, props.versionNumber, props.refreshKey] as const,
  () => void loadIllustrations(),
  { immediate: true },
)

function selectedCandidate(slot: IllustrationSlot | null) {
  if (!slot?.selected_candidate_id) return null
  return slot.candidates.find((candidate) => candidate.id === slot.selected_candidate_id) ?? null
}

function toIllustration(slot: IllustrationSlot | null): ArticleIllustration | null {
  const candidate = selectedCandidate(slot)
  if (!candidate) return null
  const imageUrl = candidate.media.url || candidate.media.thumb_url || ''
  if (!imageUrl) return null
  return {
    id: candidate.id,
    imageUrl,
    caption: candidate.media.caption || '',
    alt: candidate.media.alt_text || candidate.media.caption || props.title || '文章配图',
    aiGenerated: Boolean(candidate.media.ai_generated),
    attribution: candidate.media.attribution_text || '',
    width: candidate.media.width || null,
    height: candidate.media.height || null,
  }
}

const slots = computed(() => illustrationData.value?.slots ?? [])

const coverVisual = computed<ArticleIllustration | null>(() => {
  const coverSlot = slots.value.find((slot) => slot.role === 'COVER') ?? null
  return toIllustration(coverSlot)
})

function resolveAnchor(slot: IllustrationSlot): number | null {
  const segments = parsed.value
  if (!segments.length) return null
  const last = segments.length - 1
  const indexed = slot.anchor_segment_index
  if (indexed != null && Number.isFinite(indexed)) {
    const pos = Math.min(last, Math.max(0, Math.trunc(indexed)))
    return segments[pos]?.index ?? null
  }
  const rawAnchor = stripMarkdown(slot.anchor_text ?? '').replace(/\s+/g, ' ').trim()
  const needle = rawAnchor.slice(0, 24)
  if (needle) {
    const found = segments.findIndex((segment) =>
      stripMarkdown(segment.text).replace(/\s+/g, ' ').includes(needle),
    )
    if (found >= 0) return segments[found].index
  }
  return null
}

const inlineMap = computed(() => {
  const map = new Map<number, ArticleIllustration[]>()
  for (const slot of slots.value) {
    if (slot.role !== 'INLINE') continue
    const visual = toIllustration(slot)
    if (!visual) continue
    const anchor = resolveAnchor(slot)
    if (anchor === null) continue
    const rows = map.get(anchor) ?? []
    rows.push(visual)
    map.set(anchor, rows)
  }
  return map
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

const cardMap = computed(() => {
  const map = new Map<number, VisualEntry[]>()
  const segments = parsed.value
  if (!segments.length) return map
  const last = segments.length - 1
  for (const card of visualConfig.value.cards) {
    if (!card.enabled) continue
    const pos = Math.min(last, Math.max(0, Math.trunc(Number(card.anchor) || 0)))
    const index = segments[pos]?.index
    if (index === undefined) continue
    const rows = map.get(index) ?? []
    rows.push({ card, render: renderData(card) })
    map.set(index, rows)
  }
  return map
})
</script>

<template>
  <article class="article-reader" :class="[`is-${density}`, { 'selectable': true }]">
    <figure v-if="showCover && coverVisual" class="article-reader__cover">
      <img
        :src="coverVisual.imageUrl"
        :alt="coverVisual.alt"
        :width="coverVisual.width || undefined"
        :height="coverVisual.height || undefined"
        loading="lazy"
        decoding="async"
        referrerpolicy="no-referrer"
      />
      <figcaption v-if="coverVisual.caption || coverVisual.aiGenerated || coverVisual.attribution">
        <span v-if="coverVisual.caption">{{ coverVisual.caption }}</span>
        <span v-if="coverVisual.aiGenerated">AI 生成插图</span>
        <span v-else-if="coverVisual.attribution">{{ coverVisual.attribution }}</span>
      </figcaption>
    </figure>

    <div v-if="showMeta && body.trim()" class="article-reader__meta">
      <span>{{ stats.chars }} 字</span>
      <i aria-hidden="true" />
      <span>约 {{ stats.minutes }} 分钟读完</span>
      <template v-if="versionNumber > 0">
        <i aria-hidden="true" />
        <span>v{{ versionNumber }}</span>
      </template>
      <template v-if="parsed.length">
        <i aria-hidden="true" />
        <span>{{ parsed.length }} 段</span>
      </template>
    </div>

    <div v-if="parsed.length" class="article-reader__flow">
      <template v-for="segment in parsed" :key="segment.index">
        <MarkdownBlocks :blocks="segment.blocks" />

        <figure
          v-for="visual in inlineMap.get(segment.index) ?? []"
          :key="visual.id"
          class="article-reader__figure"
        >
          <img
            :src="visual.imageUrl"
            :alt="visual.alt"
            :width="visual.width || undefined"
            :height="visual.height || undefined"
            loading="lazy"
            decoding="async"
            referrerpolicy="no-referrer"
          />
          <figcaption v-if="visual.caption || visual.aiGenerated || visual.attribution">
            <span v-if="visual.caption">{{ visual.caption }}</span>
            <span v-if="visual.aiGenerated">AI 生成插图</span>
            <span v-else-if="visual.attribution">{{ visual.attribution }}</span>
          </figcaption>
        </figure>

        <figure
          v-for="entry in cardMap.get(segment.index) ?? []"
          :key="entry.card.id"
          class="article-reader__card"
        >
          <SocialCardCanvas
            :card="entry.render"
            format="wide"
            :template="visualConfig.template"
            :label="`${entry.card.eyebrow}：${entry.card.title}`"
          />
          <figcaption>
            <span>{{ entry.card.eyebrow }}</span>
            <span>由正文提炼 · 可在「文中信息图」中编辑</span>
          </figcaption>
        </figure>
      </template>
    </div>
    <div v-else class="article-reader__empty">这篇还没有正文。</div>
  </article>
</template>

<style scoped>
.article-reader {
  --article-size: 15.5px;
  --article-line: 1.92;
  --article-para-gap: 1.05em;
  display: block;
  color: var(--ink);
  user-select: text;
}
.article-reader.is-compact {
  --article-size: 14px;
  --article-line: 1.86;
  --article-para-gap: 0.95em;
}

.article-reader__cover {
  margin: 0 0 18px;
}
.article-reader__cover img {
  display: block;
  width: 100%;
  max-height: 360px;
  object-fit: cover;
  border-radius: var(--r-lg);
  background: var(--surface-2);
}
.article-reader.is-compact .article-reader__cover img { max-height: 210px; }
.article-reader__cover figcaption {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  margin-top: 8px;
  color: var(--muted);
  font-family: var(--font-ui);
  font-size: 11.5px;
  line-height: 1.5;
  letter-spacing: 0.02em;
}
.article-reader__cover figcaption span + span::before {
  content: '·';
  margin-right: 8px;
  color: var(--line-strong);
}

.article-reader__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px 8px;
  margin: 0 0 16px;
  color: var(--muted);
  font-family: var(--font-ui);
  font-size: 11px;
  line-height: 1.4;
  letter-spacing: 0.02em;
}
.article-reader__meta i {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--line-strong);
}

.article-reader__flow { display: block; }
.article-reader__flow > :deep(.md-blocks):first-child > :first-child { margin-top: 0; }
.article-reader__flow > :last-child { margin-bottom: 0; }

.article-reader__figure {
  margin: 1.55em 0;
}
.article-reader__figure img {
  display: block;
  width: 100%;
  max-height: 360px;
  object-fit: cover;
  border-radius: var(--r-md);
  background: var(--surface-2);
}
.article-reader.is-compact .article-reader__figure img { max-height: 230px; }
.article-reader__figure figcaption {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  margin-top: 8px;
  color: var(--muted);
  font-family: var(--font-ui);
  font-size: 11.5px;
  line-height: 1.5;
  letter-spacing: 0.02em;
}
.article-reader__figure figcaption span + span::before {
  content: '·';
  margin-right: 8px;
  color: var(--line-strong);
}

.article-reader__card {
  margin: 1.7em 0 1.85em;
  padding: 0;
}
.article-reader__card :deep(.social-card-canvas) {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-1);
}
.article-reader__card figcaption {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: 8px;
  color: var(--muted);
  font-family: var(--font-ui);
  font-size: 11px;
  line-height: 1.5;
  letter-spacing: 0.02em;
}
.article-reader.is-compact .article-reader__card figcaption {
  flex-direction: column;
  gap: 2px;
}

.article-reader__empty {
  padding: 18px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
  color: var(--muted);
  font-size: var(--text-sm);
  text-align: center;
}
</style>
