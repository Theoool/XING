import type { CardRole, CardTemplateId, SocialPlatform } from '@/lib/contentStudio'

const FONT_DISPLAY = '"Noto Serif SC", "Source Han Serif SC", "Songti SC", "STSong", SimSun, serif'
const FONT_SANS = '"Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif'

export interface CardRenderData {
  id?: string
  role: CardRole
  eyebrow: string
  title: string
  body: string
  footnote?: string
  bullets?: string[]
}

export type CardFormat = 'portrait' | 'wide'

export interface CardRenderOptions {
  format: CardFormat
  template: CardTemplateId
  platform?: SocialPlatform
  index?: number
  total?: number
}

interface Palette {
  bg: string
  ink: string
  sub: string
  accent: string
  line: string
  accentInk: string
  panel: string
  panelInk: string
  panelSub: string
  panelAccent: string
}

const PALETTES: Record<CardTemplateId, Palette> = {
  paper: {
    bg: '#f4efe5', ink: '#171410', sub: '#5d5549', accent: '#b33f26', line: '#d4c9b7',
    accentInk: '#fff8f1', panel: '#1c1814', panelInk: '#f7f0e5', panelSub: '#c7bcad', panelAccent: '#f07c5b',
  },
  ink: {
    bg: '#171410', ink: '#f7f1e7', sub: '#c2b7a7', accent: '#f07c5b', line: '#3a322a',
    accentInk: '#24110b', panel: '#f1e8db', panelInk: '#1c1712', panelSub: '#64594c', panelAccent: '#b33f26',
  },
  coral: {
    bg: '#f8e5db', ink: '#35221d', sub: '#775b52', accent: '#9f3426', line: '#dfc0b1',
    accentInk: '#fff7f1', panel: '#4a2b24', panelInk: '#fff0e7', panelSub: '#e2c3b6', panelAccent: '#f0a17f',
  },
  mint: {
    bg: '#e6eee6', ink: '#1d312a', sub: '#51645b', accent: '#27654d', line: '#c1d2c6',
    accentInk: '#f6fbf7', panel: '#1f332b', panelInk: '#eef6ef', panelSub: '#b9cbc0', panelAccent: '#82c29d',
  },
}

export const PORTRAIT_SIZE = { width: 1080, height: 1440 }
export const WIDE_SIZE = { width: 1600, height: 900 }

function font(weight: number, size: number, family: 'display' | 'sans' = 'sans'): string {
  return `${weight} ${size}px ${family === 'display' ? FONT_DISPLAY : FONT_SANS}`
}

function roundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  const r = Math.min(radius, width / 2, height / 2)
  ctx.beginPath()
  ctx.moveTo(x + r, y)
  ctx.arcTo(x + width, y, x + width, y + height, r)
  ctx.arcTo(x + width, y + height, x, y + height, r)
  ctx.arcTo(x, y + height, x, y, r)
  ctx.arcTo(x, y, x + width, y, r)
  ctx.closePath()
}

function isClosingPunctuation(token: string): boolean {
  return /^[，。！？；：、）》】”’」』…—]$/.test(token)
}

function textTokens(text: string): string[] {
  return (
    text.match(/[\u2e80-\u9fff\uf900-\ufaff]|[，。！？；：、“”‘’（）【】《》「」『』—…·]|[^\s\u2e80-\u9fff\uf900-\ufaff，。！？；：、“”‘’（）【】《》「」『』—…·]+|\s+/g) ?? []
  )
}

function splitLongToken(ctx: CanvasRenderingContext2D, token: string, maxWidth: number): string[] {
  const out: string[] = []
  let current = ''
  for (const ch of token) {
    const candidate = current + ch
    if (current && ctx.measureText(candidate).width > maxWidth) {
      out.push(current)
      current = ch
    } else {
      current = candidate
    }
  }
  if (current) out.push(current)
  return out
}

export function wrapCanvasText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
  maxLines = 99,
): { lines: string[]; truncated: boolean } {
  const value = text.replace(/\r/g, '').trim()
  if (!value) return { lines: [], truncated: false }
  const lines: string[] = []
  const paragraphs = value.split(/\n+/)
  let truncated = false

  for (let pIndex = 0; pIndex < paragraphs.length; pIndex += 1) {
    if (pIndex > 0) {
      if (lines.length >= maxLines) {
        truncated = true
        break
      }
      if (lines.length && lines[lines.length - 1] !== '') lines.push('')
    }
    let line = ''
    const tokens = textTokens(paragraphs[pIndex])
    for (const rawToken of tokens) {
      const token = /^\s+$/.test(rawToken) ? ' ' : rawToken
      const candidate = line + token
      if (ctx.measureText(candidate).width <= maxWidth) {
        line = candidate
        continue
      }
      if (isClosingPunctuation(token) && line) {
        line += token
        continue
      }
      if (line.trim()) {
        lines.push(line.trimEnd())
        line = ''
        if (lines.length >= maxLines) {
          truncated = true
          break
        }
      }
      if (token === ' ') continue
      if (ctx.measureText(token).width <= maxWidth) {
        line = token
      } else {
        const parts = splitLongToken(ctx, token, maxWidth)
        parts.forEach((part, index) => {
          if (index < parts.length - 1) lines.push(part)
          else line = part
        })
        if (lines.length >= maxLines) {
          truncated = true
          break
        }
      }
    }
    if (truncated) break
    if (line.trim()) {
      if (lines.length >= maxLines) {
        truncated = true
        break
      }
      lines.push(line.trimEnd())
    }
  }

  let result = lines.filter((line, index, all) => !(line === '' && (index === 0 || index === all.length - 1 || all[index - 1] === '')))
  if (result.length > maxLines) {
    result = result.slice(0, maxLines)
    truncated = true
  }
  if (truncated && result.length) {
    let last = result[result.length - 1]
    while (last.length > 1 && ctx.measureText(`${last}…`).width > maxWidth) last = last.slice(0, -1)
    result[result.length - 1] = `${last.replace(/[，。；：、\s]+$/g, '')}…`
  }
  return { lines: result, truncated }
}

interface ParagraphOptions {
  x: number
  y: number
  maxWidth: number
  size: number
  weight?: number
  family?: 'display' | 'sans'
  color: string
  lineHeight?: number
  maxLines?: number
  align?: CanvasTextAlign
}

function drawParagraph(ctx: CanvasRenderingContext2D, text: string, options: ParagraphOptions): number {
  const lineHeight = options.size * (options.lineHeight ?? 1.6)
  ctx.font = font(options.weight ?? 400, options.size, options.family ?? 'sans')
  ctx.fillStyle = options.color
  ctx.textAlign = options.align ?? 'left'
  ctx.textBaseline = 'top'
  const { lines } = wrapCanvasText(ctx, text, options.maxWidth, options.maxLines ?? 99)
  let y = options.y
  for (const line of lines) {
    if (line === '') {
      y += lineHeight * 0.45
      continue
    }
    ctx.fillText(line, options.x, y)
    y += lineHeight
  }
  return y
}

interface FitParagraphOptions {
  x: number
  y: number
  maxWidth: number
  maxHeight: number
  maxSize: number
  minSize: number
  maxLines: number
  weight?: number
  family?: 'display' | 'sans'
  color: string
  lineHeight?: number
  align?: CanvasTextAlign
}

function fitParagraph(ctx: CanvasRenderingContext2D, text: string, options: FitParagraphOptions): number {
  const ratio = options.lineHeight ?? 1.45
  let chosen = options.minSize
  for (let size = options.maxSize; size >= options.minSize; size -= 2) {
    ctx.font = font(options.weight ?? 700, size, options.family ?? 'display')
    const wrapped = wrapCanvasText(ctx, text, options.maxWidth, options.maxLines)
    if (wrapped.lines.length * size * ratio <= options.maxHeight) {
      chosen = size
      break
    }
  }
  return drawParagraph(ctx, text, {
    x: options.x,
    y: options.y,
    maxWidth: options.maxWidth,
    size: chosen,
    weight: options.weight,
    family: options.family,
    color: options.color,
    lineHeight: ratio,
    maxLines: options.maxLines,
    align: options.align,
  })
}

function drawBackground(ctx: CanvasRenderingContext2D, palette: Palette, width: number, height: number): void {
  ctx.fillStyle = palette.bg
  ctx.fillRect(0, 0, width, height)
  ctx.save()
  ctx.globalAlpha = 0.13
  ctx.fillStyle = palette.line
  const step = 34
  for (let y = 20; y < height; y += step) {
    for (let x = 18 + ((Math.floor(y / step) % 2) * 17); x < width; x += step) {
      ctx.beginPath()
      ctx.arc(x, y, 1.25, 0, Math.PI * 2)
      ctx.fill()
    }
  }
  ctx.restore()
  ctx.fillStyle = palette.accent
  ctx.globalAlpha = 0.055
  ctx.beginPath()
  ctx.arc(width * 0.9, height * 0.08, Math.min(width, height) * 0.38, 0, Math.PI * 2)
  ctx.fill()
  ctx.globalAlpha = 1
}

function drawBrandRow(
  ctx: CanvasRenderingContext2D,
  palette: Palette,
  width: number,
  margin: number,
  platform: SocialPlatform | undefined,
  compact = false,
): void {
  const size = compact ? 44 : 54
  const top = compact ? 48 : 68
  roundedRect(ctx, margin, top, size, size, compact ? 12 : 15)
  ctx.fillStyle = palette.accent
  ctx.fill()
  ctx.fillStyle = palette.accentInk
  ctx.font = font(700, compact ? 25 : 31, 'display')
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText('星', margin + size / 2, top + size / 2 + 1)

  ctx.textAlign = 'left'
  ctx.textBaseline = 'middle'
  ctx.fillStyle = palette.ink
  ctx.font = font(700, compact ? 22 : 28, 'sans')
  ctx.fillText('XING', margin + size + (compact ? 14 : 18), top + size / 2 + 1)

  const label = platform === 'xiaohongshu' ? '小红书贴图' : platform === 'wechat' ? '微信贴图' : '文中信息图'
  ctx.textAlign = 'right'
  ctx.fillStyle = palette.sub
  ctx.font = font(500, compact ? 20 : 24, 'sans')
  ctx.fillText(label, width - margin, top + size / 2 + 1)

  const lineY = top + size + (compact ? 28 : 38)
  ctx.strokeStyle = palette.line
  ctx.lineWidth = compact ? 2 : 2.5
  ctx.beginPath()
  ctx.moveTo(margin, lineY)
  ctx.lineTo(width - margin, lineY)
  ctx.stroke()
  ctx.strokeStyle = palette.accent
  ctx.lineWidth = compact ? 4 : 5
  ctx.beginPath()
  ctx.moveTo(margin, lineY)
  ctx.lineTo(margin + (compact ? 72 : 96), lineY)
  ctx.stroke()
}

function drawProgress(
  ctx: CanvasRenderingContext2D,
  palette: Palette,
  width: number,
  height: number,
  margin: number,
  index: number,
  total: number,
  footnote?: string,
): void {
  ctx.textAlign = 'left'
  ctx.textBaseline = 'middle'
  ctx.fillStyle = palette.sub
  ctx.font = font(500, 22, 'sans')
  ctx.fillText(footnote || 'XING 星 · 内容工作台', margin, height - 108)

  const count = Math.max(1, total)
  const active = Math.min(count - 1, Math.max(0, index))
  const gap = 12
  const usable = width - margin * 2
  const segmentWidth = Math.min(58, (usable - gap * (count - 1)) / count)
  const startX = width - margin - (segmentWidth * count + gap * (count - 1))
  for (let i = 0; i < count; i += 1) {
    ctx.fillStyle = i === active ? palette.accent : palette.line
    roundedRect(ctx, startX + i * (segmentWidth + gap), height - 111, segmentWidth, i === active ? 6 : 4, 3)
    ctx.fill()
  }
}

function drawPortraitCover(
  ctx: CanvasRenderingContext2D,
  card: CardRenderData,
  palette: Palette,
  width: number,
  height: number,
  margin: number,
  platform?: SocialPlatform,
): void {
  drawBrandRow(ctx, palette, width, margin, platform)
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  ctx.fillStyle = palette.accent
  ctx.font = font(650, 29, 'sans')
  ctx.fillText(card.eyebrow.toUpperCase(), margin, 222)

  const titleEnd = fitParagraph(ctx, card.title, {
    x: margin,
    y: 304,
    maxWidth: width - margin * 2,
    maxHeight: 520,
    maxSize: 94,
    minSize: 64,
    maxLines: 4,
    weight: 700,
    family: 'display',
    color: palette.ink,
    lineHeight: 1.24,
  })
  ctx.fillStyle = palette.accent
  roundedRect(ctx, margin, titleEnd + 32, 86, 7, 4)
  ctx.fill()

  const bodyY = titleEnd + 82
  fitParagraph(ctx, card.body, {
    x: margin,
    y: bodyY,
    maxWidth: width - margin * 2 - 70,
    maxHeight: Math.max(170, 1200 - bodyY),
    maxSize: 39,
    minSize: 30,
    maxLines: 5,
    weight: 450,
    family: 'sans',
    color: palette.sub,
    lineHeight: 1.62,
  })

  ctx.textAlign = 'right'
  ctx.textBaseline = 'alphabetic'
  ctx.fillStyle = palette.accent
  ctx.font = font(600, 132, 'display')
  ctx.fillText('01', width - margin, height - 152)
}

function drawPortraitPoint(
  ctx: CanvasRenderingContext2D,
  card: CardRenderData,
  palette: Palette,
  width: number,
  margin: number,
  platform?: SocialPlatform,
  index = 1,
): void {
  drawBrandRow(ctx, palette, width, margin, platform)
  ctx.textAlign = 'left'
  ctx.textBaseline = 'alphabetic'
  ctx.fillStyle = palette.accent
  ctx.font = font(600, 178, 'display')
  ctx.fillText(String(Math.max(0, index)).padStart(2, '0'), margin - 4, 418)

  ctx.strokeStyle = palette.line
  ctx.lineWidth = 2.5
  ctx.beginPath()
  ctx.moveTo(margin, 474)
  ctx.lineTo(width - margin, 474)
  ctx.stroke()
  ctx.fillStyle = palette.accent
  ctx.font = font(650, 28, 'sans')
  ctx.textBaseline = 'top'
  ctx.fillText(card.eyebrow.toUpperCase(), margin, 520)

  const titleEnd = fitParagraph(ctx, card.title, {
    x: margin,
    y: 602,
    maxWidth: width - margin * 2,
    maxHeight: 340,
    maxSize: 82,
    minSize: 58,
    maxLines: 3,
    weight: 700,
    family: 'display',
    color: palette.ink,
    lineHeight: 1.3,
  })
  fitParagraph(ctx, card.body, {
    x: margin,
    y: titleEnd + 46,
    maxWidth: width - margin * 2 - 55,
    maxHeight: Math.max(160, 1215 - titleEnd - 46),
    maxSize: 39,
    minSize: 30,
    maxLines: 6,
    weight: 450,
    family: 'sans',
    color: palette.sub,
    lineHeight: 1.64,
  })
}

function drawPortraitQuote(
  ctx: CanvasRenderingContext2D,
  card: CardRenderData,
  palette: Palette,
  width: number,
  margin: number,
  platform?: SocialPlatform,
): void {
  drawBrandRow(ctx, palette, width, margin, platform)
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  ctx.fillStyle = palette.accent
  ctx.globalAlpha = 0.92
  ctx.font = font(700, 226, 'display')
  ctx.fillText('“', margin - 8, 188)
  ctx.globalAlpha = 1

  ctx.fillStyle = palette.accent
  ctx.font = font(650, 28, 'sans')
  ctx.fillText(card.eyebrow.toUpperCase(), margin, 512)
  const titleEnd = fitParagraph(ctx, card.title, {
    x: margin,
    y: 578,
    maxWidth: width - margin * 2,
    maxHeight: 170,
    maxSize: 60,
    minSize: 45,
    maxLines: 2,
    weight: 700,
    family: 'display',
    color: palette.ink,
    lineHeight: 1.35,
  })
  fitParagraph(ctx, card.body, {
    x: margin,
    y: titleEnd + 38,
    maxWidth: width - margin * 2,
    maxHeight: Math.max(260, 1225 - titleEnd - 38),
    maxSize: 58,
    minSize: 40,
    maxLines: 7,
    weight: 550,
    family: 'display',
    color: palette.sub,
    lineHeight: 1.55,
  })
}

function drawPortraitClosing(
  ctx: CanvasRenderingContext2D,
  card: CardRenderData,
  palette: Palette,
  width: number,
  margin: number,
  platform?: SocialPlatform,
): void {
  drawBrandRow(ctx, palette, width, margin, platform)
  const centerX = width / 2
  const maxWidth = width - margin * 2 - 20
  ctx.textAlign = 'center'
  ctx.textBaseline = 'top'
  ctx.fillStyle = palette.accent
  ctx.font = font(650, 28, 'sans')
  ctx.fillText(card.eyebrow.toUpperCase(), centerX, 260)

  ctx.fillStyle = palette.accent
  roundedRect(ctx, centerX - 44, 326, 88, 7, 4)
  ctx.fill()
  const titleEnd = fitParagraph(ctx, card.title, {
    x: centerX,
    y: 418,
    maxWidth,
    maxHeight: 420,
    maxSize: 92,
    minSize: 62,
    maxLines: 4,
    weight: 700,
    family: 'display',
    color: palette.ink,
    lineHeight: 1.32,
    align: 'center',
  })
  fitParagraph(ctx, card.body, {
    x: centerX,
    y: titleEnd + 50,
    maxWidth: maxWidth - 90,
    maxHeight: 300,
    maxSize: 39,
    minSize: 30,
    maxLines: 5,
    weight: 450,
    family: 'sans',
    color: palette.sub,
    lineHeight: 1.65,
    align: 'center',
  })

  const pillW = 530
  const pillH = 88
  roundedRect(ctx, centerX - pillW / 2, 1160, pillW, pillH, pillH / 2)
  ctx.fillStyle = palette.accent
  ctx.fill()
  ctx.fillStyle = palette.accentInk
  ctx.font = font(600, 28, 'sans')
  ctx.textBaseline = 'middle'
  ctx.fillText('保存这张 · 转给需要的人', centerX, 1160 + pillH / 2 + 1)
}

function drawWideCover(
  ctx: CanvasRenderingContext2D,
  card: CardRenderData,
  palette: Palette,
  width: number,
  margin: number,
): void {
  drawBrandRow(ctx, palette, width, margin, undefined, true)
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  ctx.fillStyle = palette.accent
  ctx.font = font(650, 26, 'sans')
  ctx.fillText(card.eyebrow.toUpperCase(), margin, 190)
  const titleEnd = fitParagraph(ctx, card.title, {
    x: margin,
    y: 250,
    maxWidth: width - margin * 2,
    maxHeight: 310,
    maxSize: 86,
    minSize: 58,
    maxLines: 3,
    weight: 700,
    family: 'display',
    color: palette.ink,
    lineHeight: 1.26,
  })
  fitParagraph(ctx, card.body, {
    x: margin,
    y: titleEnd + 32,
    maxWidth: width - margin * 2 - 220,
    maxHeight: 210,
    maxSize: 34,
    minSize: 26,
    maxLines: 3,
    weight: 450,
    family: 'sans',
    color: palette.sub,
    lineHeight: 1.58,
  })
}

function drawWideQuote(
  ctx: CanvasRenderingContext2D,
  card: CardRenderData,
  palette: Palette,
  width: number,
  margin: number,
): void {
  drawBrandRow(ctx, palette, width, margin, undefined, true)
  const centerX = width / 2
  ctx.textAlign = 'center'
  ctx.textBaseline = 'top'
  ctx.fillStyle = palette.accent
  ctx.font = font(700, 150, 'display')
  ctx.fillText('“', centerX, 128)
  ctx.fillStyle = palette.accent
  ctx.font = font(650, 25, 'sans')
  ctx.fillText(card.eyebrow.toUpperCase(), centerX, 268)
  const titleEnd = fitParagraph(ctx, card.title, {
    x: centerX,
    y: 318,
    maxWidth: width - margin * 2,
    maxHeight: 90,
    maxSize: 48,
    minSize: 36,
    maxLines: 1,
    weight: 700,
    family: 'display',
    color: palette.ink,
    lineHeight: 1.3,
    align: 'center',
  })
  fitParagraph(ctx, card.body, {
    x: centerX,
    y: titleEnd + 24,
    maxWidth: width - margin * 2 - 100,
    maxHeight: 330,
    maxSize: 52,
    minSize: 34,
    maxLines: 4,
    weight: 550,
    family: 'display',
    color: palette.sub,
    lineHeight: 1.48,
    align: 'center',
  })
}

function drawWideSummary(
  ctx: CanvasRenderingContext2D,
  card: CardRenderData,
  palette: Palette,
  width: number,
  margin: number,
): void {
  drawBrandRow(ctx, palette, width, margin, undefined, true)
  const panelX = margin
  const panelY = 166
  const panelW = 480
  const panelH = 620
  roundedRect(ctx, panelX, panelY, panelW, panelH, 26)
  ctx.fillStyle = palette.panel
  ctx.fill()

  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  ctx.fillStyle = palette.panelAccent
  ctx.font = font(650, 24, 'sans')
  ctx.fillText(card.eyebrow.toUpperCase(), panelX + 46, panelY + 58)
  const leftTitleEnd = fitParagraph(ctx, card.title, {
    x: panelX + 46,
    y: panelY + 128,
    maxWidth: panelW - 92,
    maxHeight: 270,
    maxSize: 56,
    minSize: 38,
    maxLines: 4,
    weight: 700,
    family: 'display',
    color: palette.panelInk,
    lineHeight: 1.36,
  })
  ctx.strokeStyle = palette.panelAccent
  ctx.lineWidth = 4
  ctx.beginPath()
  ctx.moveTo(panelX + 46, leftTitleEnd + 28)
  ctx.lineTo(panelX + 112, leftTitleEnd + 28)
  ctx.stroke()
  fitParagraph(ctx, card.body, {
    x: panelX + 46,
    y: leftTitleEnd + 62,
    maxWidth: panelW - 92,
    maxHeight: 180,
    maxSize: 28,
    minSize: 21,
    maxLines: 4,
    weight: 450,
    family: 'sans',
    color: palette.panelSub,
    lineHeight: 1.55,
  })

  const listX = panelX + panelW + 62
  const listW = width - margin - listX
  const bullets = (card.bullets ?? []).filter(Boolean).slice(0, 3)
  ctx.textAlign = 'left'
  ctx.textBaseline = 'top'
  ctx.fillStyle = palette.sub
  ctx.font = font(600, 23, 'sans')
  ctx.fillText(`${bullets.length || 1} 个关键判断`, listX, panelY + 26)
  ctx.strokeStyle = palette.line
  ctx.lineWidth = 2
  ctx.beginPath()
  ctx.moveTo(listX, panelY + 66)
  ctx.lineTo(width - margin, panelY + 66)
  ctx.stroke()

  const rows = bullets.length ? bullets : [card.title]
  const rowTop = panelY + 96
  const rowGap = 174
  rows.forEach((item, index) => {
    const y = rowTop + index * rowGap
    ctx.fillStyle = palette.accent
    ctx.font = font(650, 31, 'display')
    ctx.textAlign = 'left'
    ctx.fillText(String(index + 1).padStart(2, '0'), listX, y + 8)
    fitParagraph(ctx, item, {
      x: listX + 76,
      y,
      maxWidth: listW - 76,
      maxHeight: 130,
      maxSize: 44,
      minSize: 31,
      maxLines: 2,
      weight: 650,
      family: 'display',
      color: palette.ink,
      lineHeight: 1.4,
    })
  })
}

function drawWide(ctx: CanvasRenderingContext2D, card: CardRenderData, palette: Palette): void {
  const { width, height } = WIDE_SIZE
  const margin = 68
  drawBackground(ctx, palette, width, height)
  if (card.role === 'summary') drawWideSummary(ctx, card, palette, width, margin)
  else if (card.role === 'quote') drawWideQuote(ctx, card, palette, width, margin)
  else drawWideCover(ctx, card, palette, width, margin)
  ctx.textAlign = 'left'
  ctx.textBaseline = 'middle'
  ctx.fillStyle = palette.sub
  ctx.font = font(500, 20, 'sans')
  ctx.fillText(card.footnote || 'XING 星 · 从正文自动提炼，可继续编辑', margin, height - 50)
}

export function drawCardCanvas(
  canvas: HTMLCanvasElement,
  card: CardRenderData,
  options: CardRenderOptions,
): void {
  const palette = PALETTES[options.template] ?? PALETTES.paper
  if (options.format === 'wide') {
    canvas.width = WIDE_SIZE.width
    canvas.height = WIDE_SIZE.height
  } else {
    canvas.width = PORTRAIT_SIZE.width
    canvas.height = PORTRAIT_SIZE.height
  }
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  if (options.format === 'wide') {
    drawWide(ctx, card, palette)
    return
  }

  const { width, height } = PORTRAIT_SIZE
  const margin = 86
  drawBackground(ctx, palette, width, height)
  const index = options.index ?? 0
  const total = options.total ?? 1
  if (card.role === 'cover') {
    drawPortraitCover(ctx, card, palette, width, height, margin, options.platform)
  } else if (card.role === 'point') {
    drawPortraitPoint(ctx, card, palette, width, margin, options.platform, index + 1)
  } else if (card.role === 'quote') {
    drawPortraitQuote(ctx, card, palette, width, margin, options.platform)
  } else if (card.role === 'closing') {
    drawPortraitClosing(ctx, card, palette, width, margin, options.platform)
  } else {
    drawPortraitCover(ctx, card, palette, width, height, margin, options.platform)
  }
  drawProgress(ctx, palette, width, height, margin, index, total, card.footnote)
}

export async function renderCardBlob(
  card: CardRenderData,
  options: CardRenderOptions,
  quality = 0.96,
): Promise<Blob> {
  const canvas = document.createElement('canvas')
  drawCardCanvas(canvas, card, options)
  return await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob)
      else reject(new Error('贴图导出失败，请重试'))
    }, 'image/png', quality)
  })
}

export async function renderCardDataUrl(card: CardRenderData, options: CardRenderOptions): Promise<string> {
  const canvas = document.createElement('canvas')
  drawCardCanvas(canvas, card, options)
  return canvas.toDataURL('image/png')
}
