<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import {
  fetchIllustrations,
  type IllustrationList,
  type IllustrationSlot,
} from '@/api/illustrations'

const props = withDefaults(
  defineProps<{
    workspaceId: string
    contentId: string
    versionNumber: number
    body: string
    segments?: Array<{ index: number; kind: string; text: string; hash: string }>
    refreshKey?: number
  }>(),
  { segments: () => [], refreshKey: 0 },
)

const data = ref<IllustrationList | null>(null)
const loading = ref(false)
const error = ref('')

async function load() {
  if (!props.workspaceId || !props.contentId) return
  loading.value = true
  error.value = ''
  try {
    data.value = await fetchIllustrations(
      props.workspaceId,
      props.contentId,
      props.versionNumber,
    )
  } catch (err) {
    error.value = err instanceof Error ? err.message : '配图读取失败'
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.workspaceId, props.contentId, props.versionNumber, props.refreshKey],
  () => void load(),
  { immediate: true },
)

const slots = computed(() => data.value?.slots ?? [])
const coverSlot = computed(() => slots.value.find((slot) => slot.role === 'COVER') ?? null)
const inlineByIndex = computed(() => {
  const map = new Map<number, IllustrationSlot>()
  for (const slot of slots.value) {
    if (slot.role !== 'INLINE' || slot.anchor_segment_index == null) continue
    if (!slot.selected_candidate_id) continue
    map.set(slot.anchor_segment_index, slot)
  }
  return map
})

const renderedSegments = computed(() => {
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

function selectedCandidate(slot: IllustrationSlot | null) {
  if (!slot?.selected_candidate_id) return null
  return slot.candidates.find((candidate) => candidate.id === slot.selected_candidate_id) ?? null
}

function coverCandidate() {
  return selectedCandidate(coverSlot.value)
}

function slotAt(index: number) {
  return inlineByIndex.value.get(index) ?? null
}

function candidateAt(index: number) {
  return selectedCandidate(slotAt(index))
}

function imageUrl(candidate: ReturnType<typeof selectedCandidate>): string {
  return candidate?.media.url || candidate?.media.thumb_url || ''
}

function captionFor(candidate: ReturnType<typeof selectedCandidate>): string {
  if (!candidate) return ''
  return candidate.media.caption || candidate.media.alt_text || ''
}

function tagFor(kind: string): string {
  if (kind === 'heading') return 'h2'
  if (kind === 'quote') return 'blockquote'
  if (kind === 'list') return 'div'
  return 'p'
}
</script>

<template>
  <div class="illustrated-body" :class="{ 'is-loading': loading }">
    <figure v-if="coverCandidate()" class="article-cover">
      <img :src="imageUrl(coverCandidate())" :alt="captionFor(coverCandidate())" />
      <figcaption v-if="captionFor(coverCandidate())">
        {{ captionFor(coverCandidate()) }}
        <span v-if="coverCandidate()?.media.ai_generated"> · AI 生成插图</span>
      </figcaption>
    </figure>

    <template v-for="segment in renderedSegments" :key="segment.index">
      <component :is="tagFor(segment.kind)" class="article-block" :class="`is-${segment.kind}`">
        {{ segment.text }}
      </component>
      <figure v-if="candidateAt(segment.index)" class="article-figure">
        <img
          :src="imageUrl(candidateAt(segment.index))"
          :alt="captionFor(candidateAt(segment.index))"
        />
        <figcaption v-if="captionFor(candidateAt(segment.index)) || candidateAt(segment.index)?.media.ai_generated">
          {{ captionFor(candidateAt(segment.index)) }}
          <span v-if="candidateAt(segment.index)?.media.ai_generated"> · AI 生成插图</span>
          <span v-else-if="candidateAt(segment.index)?.media.attribution_text">
            · {{ candidateAt(segment.index)?.media.attribution_text }}
          </span>
        </figcaption>
      </figure>
    </template>

    <p v-if="error" class="illustration-note">{{ error }}</p>
    <p v-else-if="loading && !slots.length" class="illustration-note">正在读取配图…</p>
    <p v-else-if="!coverCandidate() && !inlineByIndex.size" class="illustration-note">
      还没有选中的配图。打开「配图」选一张，它会出现在正文对应位置。
    </p>
  </div>
</template>

<style scoped>
.illustrated-body {
  font-family: var(--font-serif, 'Songti SC', 'Noto Serif SC', serif);
  color: var(--text);
  font-size: 16px;
  line-height: 1.95;
  letter-spacing: 0.02em;
}
.article-block {
  margin: 0 0 22px;
  white-space: pre-wrap;
  text-align: justify;
}
.article-block.is-heading {
  font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif);
  font-size: 21px;
  font-weight: 700;
  line-height: 1.5;
  margin: 30px 0 14px;
}
.article-block.is-quote {
  padding: 10px 14px;
  border-left: 3px solid var(--line);
  color: var(--muted);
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
  margin: 24px 0;
}
.article-figure img {
  width: 100%;
  border-radius: 8px;
  display: block;
}
.article-cover figcaption,
.article-figure figcaption {
  margin-top: 8px;
  color: var(--muted);
  font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif);
  font-size: 12px;
  line-height: 1.5;
}
.illustration-note {
  margin: 16px 0;
  padding: 10px 12px;
  border: 1px dashed var(--line);
  border-radius: 8px;
  color: var(--muted);
  font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif);
  font-size: 12px;
}
.illustrated-body.is-loading .article-block {
  opacity: 0.85;
}
</style>
