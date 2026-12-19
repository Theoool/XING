import type { IllustrationCandidate, IllustrationSlot } from '@/api/illustrations'

import { stripMarkdown } from './contentStudio'

export interface ArticleIllustration {
  id: string
  imageUrl: string
  caption: string
  alt: string
  aiGenerated: boolean
  attribution: string
  width: number | null
  height: number | null
}

export interface IllustrationSegmentAnchor {
  index: number
  text: string
}

export interface ArticleIllustrationLayout {
  cover: ArticleIllustration | null
  inline: Map<number, ArticleIllustration[]>
}

export function selectedIllustrationCandidate(slot: IllustrationSlot | null): IllustrationCandidate | null {
  if (!slot?.selected_candidate_id) return null
  return slot.candidates.find((candidate) => candidate.id === slot.selected_candidate_id) ?? null
}

export function illustrationFromSlot(
  slot: IllustrationSlot | null,
  fallbackAlt = '文章配图',
): ArticleIllustration | null {
  const candidate = selectedIllustrationCandidate(slot)
  if (!candidate) return null
  const imageUrl = candidate.media.url || candidate.media.thumb_url || ''
  if (!imageUrl) return null
  return {
    id: candidate.id,
    imageUrl,
    caption: candidate.media.caption || '',
    alt: candidate.media.alt_text || candidate.media.caption || fallbackAlt,
    aiGenerated: Boolean(candidate.media.ai_generated),
    attribution: candidate.media.attribution_text || '',
    width: candidate.media.width || null,
    height: candidate.media.height || null,
  }
}

export function resolveIllustrationAnchor(
  slot: IllustrationSlot,
  segments: IllustrationSegmentAnchor[],
): number | null {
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

export function resolveArticleIllustrations(
  slots: IllustrationSlot[],
  segments: IllustrationSegmentAnchor[],
  fallbackAlt = '文章配图',
): ArticleIllustrationLayout {
  let cover: ArticleIllustration | null = null
  const inline = new Map<number, ArticleIllustration[]>()
  for (const slot of slots) {
    const visual = illustrationFromSlot(slot, fallbackAlt)
    if (!visual) continue
    if (slot.role === 'COVER') {
      if (!cover) cover = visual
      continue
    }
    if (slot.role !== 'INLINE') continue
    const anchor = resolveIllustrationAnchor(slot, segments)
    if (anchor === null) continue
    const rows = inline.get(anchor) ?? []
    rows.push(visual)
    inline.set(anchor, rows)
  }
  return { cover, inline }
}
