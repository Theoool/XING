import { dataMode } from '@/api'
import { fetchIllustrations, type IllustrationSlot } from '@/api/illustrations'

import { resolveArticleIllustrations, type ArticleIllustration } from './articleIllustrations'
import { splitArticleSegments } from './articleMarkdown'
import { renderCardDataUrl, type CardRenderData } from './cardRenderer'
import {
  loadArticleVisualConfig,
  stripMarkdown,
  type ArticleVisualCard,
  type ContentSource,
} from './contentStudio'
import { buildArticleHtml } from '@/wechat/render'
import { WECHAT_THEMES } from '@/wechat/themes'

export interface WechatSnapshotInput {
  workspaceId: string
  contentId: string
  versionNumber: number
  title: string
  summary?: string | null
  body: string
  themeId?: string
}

export interface WechatSnapshotResult {
  html: string
  themeId: string
  imageCount: number
  illustrationCount: number
  visualCount: number
}

export function currentWechatThemeId(): string {
  try {
    const saved = localStorage.getItem('xing:wechat-theme')
    if (saved && WECHAT_THEMES.some((theme) => theme.id === saved)) return saved
  } catch {
    // 忽略本地存储错误
  }
  return WECHAT_THEMES.some((theme) => theme.id === 'default')
    ? 'default'
    : WECHAT_THEMES[0]?.id ?? 'default'
}

function cardRenderData(card: ArticleVisualCard): CardRenderData {
  return {
    id: card.id,
    role: card.kind === 'summary' ? 'summary' : card.kind === 'cover' ? 'cover' : 'quote',
    eyebrow: card.eyebrow,
    title: card.title,
    body: card.body,
    bullets: card.bullets,
    footnote: 'XING 星 · 从正文自动提炼',
  }
}

function figureCaption(visual: ArticleIllustration): string {
  return [visual.caption, visual.aiGenerated ? 'AI 生成插图' : visual.attribution]
    .filter(Boolean)
    .join(' · ')
}

function visualCardCaption(card: ArticleVisualCard): string {
  return `XING 文中信息图 · ${card.eyebrow.replace(/^文中信息图\s*[·・]\s*/, '')}`
}

function blobToOriginalDataUrl(blob: Blob): Promise<string | null> {
  return new Promise((resolve) => {
    try {
      const reader = new FileReader()
      reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : null)
      reader.onerror = () => resolve(null)
      reader.readAsDataURL(blob)
    } catch {
      resolve(null)
    }
  })
}

async function blobToImageDataUrl(blob: Blob, maxWidth = 1080): Promise<string | null> {
  if (!blob.type.startsWith('image/')) return null
  let bitmap: ImageBitmap | null = null
  try {
    bitmap = await createImageBitmap(blob)
    if (blob.type === 'image/png' && blob.size <= 600_000 && bitmap.width <= maxWidth) {
      return await blobToOriginalDataUrl(blob)
    }
    const scale = Math.min(1, maxWidth / Math.max(1, bitmap.width))
    const width = Math.max(1, Math.round(bitmap.width * scale))
    const height = Math.max(1, Math.round(bitmap.height * scale))
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) return await blobToOriginalDataUrl(blob)
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, width, height)
    ctx.drawImage(bitmap, 0, 0, width, height)
    return canvas.toDataURL('image/jpeg', 0.86)
  } catch {
    return await blobToOriginalDataUrl(blob)
  } finally {
    bitmap?.close?.()
  }
}

export async function imageUrlToDataUrl(
  url: string | null | undefined,
  maxWidth = 1080,
): Promise<string | null> {
  const raw = (url ?? '').trim()
  if (!raw) return null
  if (/^data:image\//i.test(raw)) return raw
  if (!/^https?:\/\//i.test(raw) && !raw.startsWith('/')) return null
  try {
    const response = await fetch(raw, { credentials: 'same-origin' })
    if (!response.ok) return null
    const blob = await response.blob()
    return await blobToImageDataUrl(blob, maxWidth)
  } catch {
    return null
  }
}

function createFigure(
  doc: Document,
  options: {
    src: string
    alt: string
    caption: string
    margin: string
    marker: string
  },
): HTMLElement {
  const figure = doc.createElement('figure')
  figure.setAttribute('data-xing-visual', options.marker)
  figure.setAttribute('style', `margin:${options.margin};padding:0;text-align:center;break-inside:avoid;`)
  const img = doc.createElement('img')
  img.setAttribute('src', options.src)
  img.setAttribute('alt', options.alt)
  img.setAttribute(
    'style',
    'display:block;width:100%;max-width:100%;height:auto;margin:0 auto;border-radius:8px;',
  )
  figure.appendChild(img)
  if (options.caption) {
    const caption = doc.createElement('figcaption')
    caption.textContent = options.caption
    caption.setAttribute(
      'style',
      'margin-top:8px;color:#8a8073;font-size:12px;line-height:1.5;letter-spacing:0.04em;text-align:center;',
    )
    figure.appendChild(caption)
  }
  return figure
}

export async function buildWechatSnapshot(input: WechatSnapshotInput): Promise<WechatSnapshotResult> {
  const body = input.body.trim()
  const title = input.title.trim()
  if (!body) throw new Error('没有正文，无法生成公众号排版')

  const themeId = input.themeId || currentWechatThemeId()
  const summaryText = (input.summary ?? '').trim()
  const segments = splitArticleSegments(body)
  const source: ContentSource = {
    title: title || '未命名文章',
    summary: summaryText,
    body,
    versionNumber: input.versionNumber,
  }
  const visualConfig = loadArticleVisualConfig(
    input.workspaceId,
    input.contentId,
    input.versionNumber,
    source,
    segments,
  )

  let slots: IllustrationSlot[] = []
  if (
    input.workspaceId &&
    input.contentId &&
    Number.isFinite(input.versionNumber) &&
    input.versionNumber >= 1 &&
    dataMode.value !== 'demo'
  ) {
    try {
      slots = (await fetchIllustrations(input.workspaceId, input.contentId, input.versionNumber)).slots
    } catch {
      slots = []
    }
  }
  const layout = resolveArticleIllustrations(slots, segments, title || '文章配图')

  const cardImages: Array<{ card: ArticleVisualCard; dataUrl: string }> = []
  for (const card of visualConfig.cards) {
    if (!card.enabled) continue
    try {
      const dataUrl = await renderCardDataUrl(cardRenderData(card), {
        format: 'wide',
        template: visualConfig.template,
      })
      cardImages.push({ card, dataUrl })
    } catch {
      // 单个信息图渲染失败不应阻止正文发布。
    }
  }

  const baseHtml = buildArticleHtml({
    title,
    summary: summaryText,
    body,
    themeId,
    withTitle: false,
    withSummary: Boolean(summaryText),
  })
  const doc = new DOMParser().parseFromString(baseHtml, 'text/html')
  const root = (doc.body.querySelector('section') ?? doc.body) as HTMLElement

  // 把正文 Markdown 中的图片也内嵌为 data URL，公众号粘贴时才会上传成本地素材。
  for (const img of Array.from(root.querySelectorAll('img'))) {
    const src = img.getAttribute('src') ?? ''
    if (/^https?:\/\//i.test(src)) {
      const dataUrl = await imageUrlToDataUrl(src)
      if (dataUrl) img.setAttribute('src', dataUrl)
    }
  }

  const children = Array.from(root.children) as HTMLElement[]
  const bodyOffset = summaryText ? 1 : 0
  let bodyElements = children.slice(bodyOffset, bodyOffset + Math.max(0, segments.length))
  let removedLeadingTitle = false
  const firstSegment = segments[0]
  if (firstSegment && /^#\s+/.test(firstSegment.text.trimStart()) && title) {
    const heading = stripMarkdown(firstSegment.text).trim()
    if (heading.length >= 4 && (heading === title || title.includes(heading) || heading.includes(title))) {
      bodyElements[0]?.remove()
      bodyElements = bodyElements.slice(1)
      removedLeadingTitle = true
    }
  }

  const elementForSegment = (index: number): HTMLElement | null => {
    if (!bodyElements.length) return null
    const raw = Math.trunc(index)
    const adjusted = removedLeadingTitle ? Math.max(0, raw - 1) : raw
    const position = Math.min(bodyElements.length - 1, Math.max(0, adjusted))
    return bodyElements[position] ?? null
  }

  const insertAfterMap = new Map<HTMLElement, HTMLElement>()
  const insertAfter = (anchor: HTMLElement | null, node: HTMLElement) => {
    if (!anchor) {
      root.appendChild(node)
      return
    }
    const previous = insertAfterMap.get(anchor) ?? anchor
    previous.insertAdjacentElement('afterend', node)
    insertAfterMap.set(anchor, node)
  }

  let illustrationCount = 0
  if (layout.cover) {
    const dataUrl = await imageUrlToDataUrl(layout.cover.imageUrl, 1200)
    if (dataUrl) {
      const figure = createFigure(doc, {
        src: dataUrl,
        alt: layout.cover.alt,
        caption: figureCaption(layout.cover),
        margin: '0 0 24px',
        marker: 'cover',
      })
      root.insertBefore(figure, root.firstChild)
      illustrationCount += 1
    }
  }

  for (const [segmentIndex, items] of layout.inline) {
    const anchor = elementForSegment(segmentIndex)
    for (const item of items) {
      const dataUrl = await imageUrlToDataUrl(item.imageUrl)
      if (!dataUrl) continue
      insertAfter(
        anchor,
        createFigure(doc, {
          src: dataUrl,
          alt: item.alt,
          caption: figureCaption(item),
          margin: '24px 0 26px',
          marker: 'illustration',
        }),
      )
      illustrationCount += 1
    }
  }

  let visualCount = 0
  for (const { card, dataUrl } of cardImages) {
    insertAfter(
      elementForSegment(card.anchor),
      createFigure(doc, {
        src: dataUrl,
        alt: card.title,
        caption: visualCardCaption(card),
        margin: '26px 0 30px',
        marker: card.id || 'visual',
      }),
    )
    visualCount += 1
  }

  const imageCount = root.querySelectorAll('img').length
  return {
    html: root.outerHTML,
    themeId,
    imageCount,
    illustrationCount,
    visualCount,
  }
}
