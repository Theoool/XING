import { marked } from 'marked'

import { stripMarkdown } from './contentStudio'

export type ArticleAlign = 'left' | 'center' | 'right'

export type ArticleInline =
  | { type: 'text'; text: string }
  | { type: 'strong'; children: ArticleInline[] }
  | { type: 'em'; children: ArticleInline[] }
  | { type: 'del'; children: ArticleInline[] }
  | { type: 'code'; text: string }
  | { type: 'break' }
  | { type: 'link'; href: string; title: string; children: ArticleInline[] }
  | { type: 'image'; src: string; alt: string; title: string }
  | { type: 'ref'; text: string }

export interface ArticleListItem {
  checked: boolean | null
  blocks: ArticleBlock[]
}

export type ArticleBlock =
  | { type: 'heading'; depth: number; inlines: ArticleInline[] }
  | { type: 'paragraph'; inlines: ArticleInline[] }
  | { type: 'image'; src: string; alt: string; title: string }
  | { type: 'blockquote'; blocks: ArticleBlock[] }
  | { type: 'list'; ordered: boolean; start: number; items: ArticleListItem[] }
  | { type: 'code'; lang: string; text: string }
  | {
      type: 'table'
      align: Array<ArticleAlign | null>
      header: ArticleInline[][]
      rows: ArticleInline[][][]
    }
  | { type: 'rule' }

export interface ArticleSegmentLike {
  index: number
  kind: string
  text: string
  hash: string
}

export interface ParsedArticleSegment extends ArticleSegmentLike {
  blocks: ArticleBlock[]
}

interface RawToken {
  type?: string
  raw?: string
  text?: string
  depth?: number
  ordered?: boolean
  start?: number | string
  lang?: string
  href?: string
  title?: string | null
  tokens?: RawToken[]
  items?: Array<{
    task?: boolean
    checked?: boolean | null
    tokens?: RawToken[]
    text?: string
  }>
  header?: Array<{ tokens?: RawToken[]; text?: string; align?: string | null }>
  rows?: Array<Array<{ tokens?: RawToken[]; text?: string; align?: string | null }>>
  align?: Array<string | null>
}

export function safeHref(raw: string | undefined | null): string | null {
  const value = (raw ?? '').trim()
  if (!value) return null
  if (/^(https?:|mailto:|tel:)/i.test(value)) return value
  if (value.startsWith('#') || value.startsWith('/')) return value
  if (value.startsWith('./') || value.startsWith('../')) return value
  return null
}

export function safeImageSrc(raw: string | undefined | null): string | null {
  const value = (raw ?? '').trim()
  if (!value) return null
  if (/^https?:\/\//i.test(value)) return value
  if (/^data:image\/(?:png|jpe?g|gif|webp);base64,/i.test(value)) return value
  if (value.startsWith('/') || value.startsWith('./') || value.startsWith('../')) return value
  return null
}

function classifySegment(text: string): string {
  const head = text.trimStart()
  if (head.startsWith('#')) return 'heading'
  if (head.startsWith('>')) return 'quote'
  if (head.startsWith('```') || head.startsWith('~~~')) return 'code'
  if (head.startsWith('|')) return 'table'
  if (/^[-*+] /.test(head) || /^\d[.)] /.test(head)) return 'list'
  const bare = head.trim()
  if (bare.length >= 3 && /^[-*_]+$/.test(bare)) return 'rule'
  return 'paragraph'
}

/**
 * 与后端 `xing.content.segments.split` 对齐的切分：
 * 空行分隔块，围栏代码块内的空行不切。插图槽位的 anchor_segment_index
 * 来自这份切分，所以前端渲染必须用同一套下标。
 */
export function splitArticleSegments(markdown: string): ArticleSegmentLike[] {
  if (!markdown.trim()) return []
  const normalized = markdown.replace(/\r\n?/g, '\n')
  const lines = normalized.split('\n')
  const segments: ArticleSegmentLike[] = []
  let openAt = -1
  let inFence = false
  let fence = ''

  const emit = (start: number, end: number) => {
    if (end < start) return
    const text = lines.slice(start, end + 1).join('\n').trimEnd()
    if (!text.trim()) return
    segments.push({ index: segments.length, kind: classifySegment(text), text, hash: '' })
  }

  for (let i = 0; i < lines.length; i += 1) {
    const stripped = lines[i].trim()
    if (stripped.startsWith('```') || stripped.startsWith('~~~')) {
      const marker = stripped.slice(0, 3)
      if (!inFence) {
        inFence = true
        fence = marker
      } else if (marker === fence) {
        inFence = false
        fence = ''
      }
      if (openAt < 0) openAt = i
      continue
    }
    if (inFence) {
      if (openAt < 0) openAt = i
      continue
    }
    if (stripped === '') {
      if (openAt >= 0) {
        emit(openAt, i - 1)
        openAt = -1
      }
      continue
    }
    if (openAt < 0) openAt = i
  }
  if (openAt >= 0) emit(openAt, lines.length - 1)
  return segments
}

function normalizeAlign(value: string | null | undefined): ArticleAlign | null {
  return value === 'left' || value === 'center' || value === 'right' ? value : null
}

function pushText(result: ArticleInline[], text: string): void {
  if (!text) return
  for (const part of text.split(/(\[\d{1,2}\])/g)) {
    if (!part) continue
    if (/^\[\d{1,2}\]$/.test(part)) result.push({ type: 'ref', text: part })
    else result.push({ type: 'text', text: part })
  }
}

function toInlines(tokens: RawToken[] | undefined, fallbackText = ''): ArticleInline[] {
  if (!tokens || !tokens.length) {
    const result: ArticleInline[] = []
    pushText(result, fallbackText)
    return result
  }
  const result: ArticleInline[] = []
  for (const token of tokens) {
    const type = token.type ?? ''
    if (type === 'text' || type === 'escape') {
      if (token.tokens?.length) result.push(...toInlines(token.tokens))
      else pushText(result, token.text ?? '')
      continue
    }
    if (type === 'strong' || type === 'em' || type === 'del') {
      const children = toInlines(token.tokens, token.text ?? '')
      if (children.length) result.push({ type, children })
      continue
    }
    if (type === 'codespan') {
      result.push({ type: 'code', text: token.text ?? '' })
      continue
    }
    if (type === 'br') {
      result.push({ type: 'break' })
      continue
    }
    if (type === 'link' || type === 'autolink') {
      const href = safeHref(token.href)
      const children = toInlines(token.tokens, token.text ?? '')
      if (href) {
        result.push({ type: 'link', href, title: token.title ?? '', children })
      } else if (children.length) {
        result.push(...children)
      } else if (token.text) {
        pushText(result, token.text)
      }
      continue
    }
    if (type === 'image') {
      const src = safeImageSrc(token.href)
      const alt = token.text ?? ''
      if (src) result.push({ type: 'image', src, alt, title: token.title ?? '' })
      else if (alt) pushText(result, alt)
      continue
    }
    if (token.tokens?.length) {
      result.push(...toInlines(token.tokens, token.text ?? ''))
      continue
    }
    pushText(result, token.text ?? '')
  }
  return result
}

function imageOnlyBlocks(inlines: ArticleInline[]): ArticleBlock[] | null {
  const meaningful = inlines.filter((node) => !(node.type === 'text' && !node.text.trim()))
  if (!meaningful.length || !meaningful.every((node) => node.type === 'image')) return null
  return meaningful
    .filter((node): node is Extract<ArticleInline, { type: 'image' }> => node.type === 'image')
    .map((node) => ({ type: 'image', src: node.src, alt: node.alt, title: node.title }))
}

function fallbackBlocks(token: RawToken): ArticleBlock[] {
  const inlines = token.tokens?.length
    ? toInlines(token.tokens)
    : toInlines(undefined, token.text ?? token.raw ?? '')
  if (!inlines.length) return []
  return imageOnlyBlocks(inlines) ?? [{ type: 'paragraph', inlines }]
}

function toBlocks(tokens: RawToken[]): ArticleBlock[] {
  const blocks: ArticleBlock[] = []
  for (const token of tokens) {
    const type = token.type ?? ''
    if (type === 'space' || type === 'def') continue
    if (type === 'heading') {
      blocks.push({
        type: 'heading',
        depth: Math.min(6, Math.max(1, Number(token.depth) || 2)),
        inlines: toInlines(token.tokens, token.text ?? ''),
      })
      continue
    }
    if (type === 'paragraph' || type === 'text') {
      const inlines = toInlines(token.tokens, token.text ?? '')
      const images = imageOnlyBlocks(inlines)
      if (images) blocks.push(...images)
      else if (inlines.length) blocks.push({ type: 'paragraph', inlines })
      continue
    }
    if (type === 'blockquote') {
      const inner = token.tokens?.length ? toBlocks(token.tokens) : fallbackBlocks(token)
      if (inner.length) blocks.push({ type: 'blockquote', blocks: inner })
      continue
    }
    if (type === 'list') {
      const items: ArticleListItem[] = (token.items ?? []).map((item) => {
        const inner = item.tokens?.length ? toBlocks(item.tokens) : fallbackBlocks(item)
        return {
          checked: item.task ? Boolean(item.checked) : null,
          blocks: inner.length ? inner : [{ type: 'paragraph', inlines: toInlines(undefined, item.text ?? '') }],
        }
      })
      if (items.length) {
        const start = Number(token.start)
        blocks.push({
          type: 'list',
          ordered: Boolean(token.ordered),
          start: Number.isFinite(start) && start > 0 ? start : 1,
          items,
        })
      }
      continue
    }
    if (type === 'code') {
      blocks.push({ type: 'code', lang: token.lang ?? '', text: token.text ?? '' })
      continue
    }
    if (type === 'table') {
      const align = (token.align ?? []).map(normalizeAlign)
      const header = (token.header ?? []).map((cell) => toInlines(cell.tokens, cell.text ?? ''))
      const rows = (token.rows ?? []).map((row) =>
        row.map((cell) => toInlines(cell.tokens, cell.text ?? '')),
      )
      blocks.push({ type: 'table', align, header, rows })
      continue
    }
    if (type === 'hr') {
      blocks.push({ type: 'rule' })
      continue
    }
    if (type === 'html') {
      const raw = (token.raw ?? token.text ?? '').trim()
      if (!raw) continue
      if (/^<br\s*\/?>$/i.test(raw)) {
        blocks.push({ type: 'paragraph', inlines: [{ type: 'break' }] })
      } else {
        blocks.push({ type: 'paragraph', inlines: [{ type: 'text', text: raw }] })
      }
      continue
    }
    blocks.push(...fallbackBlocks(token))
  }
  return blocks
}

export function parseMarkdownBlocks(markdown: string): ArticleBlock[] {
  if (!markdown.trim()) return []
  const tokens = marked.lexer(markdown, { gfm: true, breaks: false }) as unknown as RawToken[]
  return toBlocks(tokens)
}

export function segmentsFromMetadata(
  metadata: Record<string, unknown> | null | undefined,
): ArticleSegmentLike[] {
  const raw = metadata?.segments
  if (!Array.isArray(raw)) return []
  return raw
    .filter((item): item is Record<string, unknown> => !!item && typeof item === 'object')
    .map((item, index) => ({
      index: Number.isFinite(Number(item.index)) ? Number(item.index) : index,
      kind: String(item.kind ?? 'paragraph'),
      text: String(item.text ?? ''),
      hash: String(item.hash ?? ''),
    }))
    .filter((item) => item.text)
}

export function parseArticle(
  body: string,
  segments: ArticleSegmentLike[] = [],
): ParsedArticleSegment[] {
  const source = segments.length
    ? segments.map((segment, index) => ({
        index: Number.isFinite(segment.index) ? segment.index : index,
        kind: segment.kind || 'paragraph',
        text: segment.text,
        hash: segment.hash,
      }))
    : splitArticleSegments(body)
  return source.map((segment) => ({
    ...segment,
    blocks: parseMarkdownBlocks(segment.text),
  }))
}

export function articleStats(body: string): { chars: number; minutes: number } {
  const plain = stripMarkdown(body ?? '')
  const chars = plain.replace(/\s/g, '').length
  return { chars, minutes: Math.max(1, Math.round(chars / 400)) }
}
