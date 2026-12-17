/**
 * 公众号 HTML 渲染与兼容归一化。
 *
 * 约束来自公众号编辑器的真实清洗行为：
 * 1. 预览与复制必须同一份结构；
 * 2. 复制产物只用内联 style，不依赖 class、CSS 变量、伪元素、flex/grid、定位；
 * 3. 列表符号、引用块、表格、代码块都物化成公众号更容易保留的 section 结构；
 * 4. 外部链接在公众号正文不可点击，默认转成文末「参考链接」。
 */
import { marked } from 'marked'

import { getWechatTheme, type WechatTemplate, type WechatThemeTokens } from './themes'

export type ExternalLinkMode = 'footnote' | 'text'

export interface ArticleInput {
  title: string
  summary?: string | null
  body: string
  themeId: string
  withTitle?: boolean
  withSummary?: boolean
  /** 公众号正文里的外部链接会被清洗；默认转成文末参考链接。 */
  externalLinks?: ExternalLinkMode
}

interface MdCell {
  text?: string
  tokens?: MdToken[]
  align?: 'left' | 'center' | 'right' | null
}

interface MdToken {
  type: string
  raw?: string
  text?: string
  tokens?: MdToken[]
  depth?: number
  ordered?: boolean
  start?: number | string
  items?: MdToken[]
  task?: boolean
  checked?: boolean
  href?: string
  title?: string | null
  lang?: string
  header?: MdCell[]
  rows?: MdCell[][]
  align?: Array<'left' | 'center' | 'right' | null>
}

interface Footnote {
  href: string
  label: string
}

interface RenderState {
  footnotes: Footnote[]
  h2Index: number
  externalLinks: ExternalLinkMode
  titleToSkip: string | null
  titleSkipped: boolean
}

interface RenderContext {
  theme: WechatTemplate
  state: RenderState
  inQuote: boolean
  inHeading?: boolean
}

type CssValue = string | number | null | undefined | false

function css(styles: Record<string, CssValue>): string {
  return (
    Object.entries(styles)
      .filter(([, value]) => value !== null && value !== undefined && value !== false && value !== '')
      .map(([name, value]) => `${name}:${value}`)
      .join(';') + ';'
  )
}

function escapeHtml(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function escapeAttr(value: unknown): string {
  return escapeHtml(value).replace(/'/g, '&#39;')
}

function safeUrl(value: unknown): string {
  const raw = String(value ?? '').trim()
  if (!raw) return ''
  if (/^(https?:)?\/\//i.test(raw)) return raw
  if (/^mailto:/i.test(raw)) return raw
  return ''
}

function safeImageUrl(value: unknown): string {
  const raw = String(value ?? '').trim()
  if (/^data:image\/(?:png|jpe?g|gif|webp);base64,/i.test(raw)) return raw
  return safeUrl(raw)
}

function isWechatArticleUrl(href: string): boolean {
  return /^https?:\/\/mp\.weixin\.qq\.com\//i.test(href)
}

function plainText(tokens: MdToken[] = []): string {
  return tokens
    .map((token) => {
      if (token.type === 'image') return token.text ?? ''
      if (token.tokens?.length) return plainText(token.tokens)
      return token.text ?? ''
    })
    .join('')
    .replace(/\s+/g, ' ')
    .trim()
}

function registerFootnote(state: RenderState, href: string, label: string): number {
  const existing = state.footnotes.findIndex((item) => item.href === href)
  if (existing >= 0) return existing + 1
  state.footnotes.push({ href, label: label.trim() || href })
  return state.footnotes.length
}

function createState(externalLinks: ExternalLinkMode, titleToSkip: string | null): RenderState {
  return {
    footnotes: [],
    h2Index: 0,
    externalLinks,
    titleToSkip,
    titleSkipped: false,
  }
}

function renderInline(tokens: MdToken[] | undefined, ctx: RenderContext): string {
  return (tokens ?? []).map((token) => renderInlineToken(token, ctx)).join('')
}

function renderInlineToken(token: MdToken, ctx: RenderContext): string {
  const t = ctx.theme.tokens

  switch (token.type) {
    case 'text': {
      if (token.tokens?.length) return renderInline(token.tokens, ctx)
      return escapeHtml(token.text ?? '').replace(/\n+/g, ' ')
    }
    case 'escape':
      return escapeHtml(token.text ?? '')
    case 'strong': {
      const color = ctx.inHeading ? 'inherit' : ctx.inQuote ? t.quoteColor : t.headingColor
      return `<strong style="${css({ 'font-weight': 700, color })}">${renderInline(token.tokens, ctx)}</strong>`
    }
    case 'em': {
      const color = ctx.inHeading ? 'inherit' : t.accent
      return `<em style="${css({ 'font-style': 'italic', color })}">${renderInline(token.tokens, ctx)}</em>`
    }
    case 'del':
      return `<span style="${css({ 'text-decoration': 'line-through', color: t.mutedColor })}">${renderInline(token.tokens, ctx)}</span>`
    case 'codespan':
      return `<code style="${css({
        'font-family': t.monoFont,
        'font-size': '0.9em',
        'line-height': 1.6,
        padding: '2px 5px',
        margin: '0 2px',
        'border-radius': '3px',
        'background-color': t.inlineCodeBg,
        color: t.inlineCodeColor,
        'word-break': 'break-all',
      })}">${escapeHtml(token.text ?? '')}</code>`
    case 'br':
      return '<br>'
    case 'link': {
      const inner = renderInline(token.tokens, ctx)
      const href = safeUrl(token.href)
      if (href && isWechatArticleUrl(href)) {
        return `<a href="${escapeAttr(href)}" style="${css({
          color: t.accent,
          'text-decoration': 'none',
          'border-bottom': `1px solid ${t.accent}`,
          'word-break': 'break-all',
        })}">${inner}</a>`
      }
      if (!href) return inner || escapeHtml(token.text ?? '')
      const children = token.tokens ?? []
      if (children.length === 1 && children[0].type === 'image') return inner
      if (ctx.state.externalLinks === 'text') return inner || escapeHtml(token.text ?? '')
      const n = registerFootnote(ctx.state, href, plainText(children) || token.text || '参考链接')
      return `${inner || escapeHtml(token.text ?? href)}<span style="${css({
        'vertical-align': 'super',
        'font-size': '11px',
        'line-height': '0',
        color: t.accent,
        'font-weight': 600,
        'margin-left': '2px',
      })}">[${n}]</span>`
    }
    case 'image': {
      const src = safeImageUrl(token.href)
      const alt = token.text ?? ''
      if (!src) return alt ? escapeHtml(alt) : ''
      return `<img src="${escapeAttr(src)}" alt="${escapeAttr(alt)}" style="${css({
        display: 'block',
        'max-width': '100%',
        width: 'auto',
        height: 'auto',
        margin: '0 auto',
        'border-radius': `${t.imageRadius}px`,
      })}">`
    }
    case 'html': {
      const raw = (token.text ?? '').trim()
      if (/^<br\s*\/?>$/i.test(raw)) return '<br>'
      return escapeHtml(raw)
    }
    default: {
      if (token.tokens?.length) return renderInline(token.tokens, ctx)
      return escapeHtml(token.text ?? token.raw ?? '')
    }
  }
}

function renderTitle(title: string, theme: WechatTemplate): string {
  const t = theme.tokens
  return `<h1 style="${css({
    margin: '0 0 14px',
    'font-family': t.headingFont === t.bodyFont ? undefined : t.headingFont,
    'font-size': '25px',
    'line-height': 1.45,
    'font-weight': 700,
    'letter-spacing': '0.3px',
    color: t.headingColor,
    'text-align': t.h1Style === 'center' ? 'center' : 'left',
  })}">${escapeHtml(title)}</h1>`
}

function renderSummary(summary: string, theme: WechatTemplate): string {
  const t = theme.tokens
  return `<p style="${css({
    margin: '0 0 24px',
    'font-size': '15px',
    'line-height': 1.75,
    color: t.mutedColor,
    'text-align': t.h1Style === 'center' ? 'center' : 'left',
    'letter-spacing': '0.2px',
  })}">${escapeHtml(summary)}</p>`
}

function renderH2(inner: string, ctx: RenderContext): string {
  const t = ctx.theme.tokens
  ctx.state.h2Index += 1
  const base = {
    'font-family': t.headingFont === t.bodyFont ? undefined : t.headingFont,
    'font-size': '20px',
    'line-height': 1.5,
    'font-weight': 700,
    'letter-spacing': '0.2px',
    color: t.headingColor,
    margin: '32px 0 15px',
    'text-align': 'left',
  }

  switch (t.h2Style) {
    case 'center-rule':
      return `<h2 style="${css({
        ...base,
        'text-align': 'center',
        'padding-bottom': '10px',
        'border-bottom': `1px solid ${t.divider}`,
      })}">${inner}</h2>`
    case 'accent-block':
      return `<h2 style="${css({
        ...base,
        'font-size': '19px',
        color: t.accentOn,
      })}"><span style="${css({
        display: 'inline-block',
        padding: '5px 12px 4px',
        'background-color': t.accent,
        color: t.accentOn,
        'border-radius': '4px',
      })}">${inner}</span></h2>`
    case 'bar':
      return `<h2 style="${css({
        ...base,
        'padding-left': '11px',
        'border-left': `5px solid ${t.accent}`,
      })}">${inner}</h2>`
    case 'soft-block':
      return `<h2 style="${css({
        ...base,
        'font-size': '19px',
        padding: '10px 14px',
        'border-left': `4px solid ${t.accent}`,
        'background-color': t.accentSoft,
        'border-radius': '0 6px 6px 0',
      })}">${inner}</h2>`
    case 'numbered':
      return `<h2 style="${css({
        ...base,
        'padding-top': '11px',
        'border-top': `1px solid ${t.divider}`,
      })}"><span style="${css({
        display: 'inline-block',
        'margin-right': '8px',
        'font-size': '13px',
        'line-height': 1,
        'letter-spacing': '1px',
        color: t.accent,
        'font-weight': 400,
      })}">${String(ctx.state.h2Index).padStart(2, '0')}</span>${inner}</h2>`
  }
}

function renderHeading(token: MdToken, ctx: RenderContext): string {
  const depth = token.depth ?? 2
  if (
    depth === 1 &&
    ctx.state.titleToSkip &&
    !ctx.state.titleSkipped &&
    plainText(token.tokens) === ctx.state.titleToSkip
  ) {
    ctx.state.titleSkipped = true
    return ''
  }

  const headingCtx: RenderContext = { ...ctx, inHeading: true }
  const inner = renderInline(token.tokens, headingCtx)
  const t = ctx.theme.tokens
  const level = depth >= 4 ? 4 : depth === 3 ? 3 : 2

  if (level === 2) return renderH2(inner, ctx)

  if (level === 3) {
    const base = {
      margin: '25px 0 10px',
      'font-family': t.headingFont === t.bodyFont ? undefined : t.headingFont,
      'font-size': '17px',
      'line-height': 1.55,
      'font-weight': 700,
      color: t.headingColor,
    }
    switch (t.h3Style) {
      case 'bar':
        return `<h3 style="${css({ ...base, 'padding-left': '9px', 'border-left': `3px solid ${t.accent}` })}">${inner}</h3>`
      case 'bullet':
        return `<h3 style="${css(base)}"><span style="${css({
          display: 'inline-block',
          'margin-right': '7px',
          color: t.accent,
          'font-size': '13px',
          'line-height': 1,
          'vertical-align': '2px',
        })}">●</span>${inner}</h3>`
      case 'underlined':
        return `<h3 style="${css(base)}"><span style="${css({
          display: 'inline-block',
          'padding-bottom': '3px',
          'border-bottom': `1px solid ${t.accent}`,
        })}">${inner}</span></h3>`
      case 'plain':
        return `<h3 style="${css(base)}">${inner}</h3>`
    }
  }

  return `<h4 style="${css({
    margin: '21px 0 8px',
    'font-family': t.headingFont === t.bodyFont ? undefined : t.headingFont,
    'font-size': '15.5px',
    'line-height': 1.55,
    'font-weight': 700,
    color: t.headingColor,
  })}">${inner}</h4>`
}

function renderParagraph(token: MdToken, ctx: RenderContext, mode: 'root' | 'quote'): string {
  const tokens = token.tokens ?? []
  const meaningful = tokens.filter((item) => !(item.type === 'text' && !(item.text ?? '').trim()))
  if (meaningful.length > 0 && meaningful.every((item) => item.type === 'image')) {
    return `<section style="${css({ margin: '18px 0 20px', 'text-align': 'center' })}">${meaningful
      .map((item) => renderInlineToken(item, ctx))
      .join('')}</section>`
  }

  const inner = tokens.length ? renderInline(tokens, ctx) : escapeHtml(token.text ?? '')
  if (!inner.trim()) return ''
  const t = ctx.theme.tokens
  if (mode === 'quote') {
    return `<p style="${css({
      margin: '0 0 8px',
      'font-size': `${Math.max(14, t.bodySize - 1)}px`,
      'line-height': 1.76,
      color: t.quoteColor,
      'letter-spacing': '0.1px',
    })}">${inner}</p>`
  }
  return `<p style="${css({
    margin: '0 0 18px',
    'font-size': `${t.bodySize}px`,
    'line-height': t.lineHeight,
    color: t.textColor,
    'text-align': 'justify',
  })}">${inner}</p>`
}

function renderBlockquote(token: MdToken, ctx: RenderContext): string {
  const inner = renderBlocks(token.tokens ?? [], { ...ctx, inQuote: true }, 'quote')
  if (!inner.trim()) return ''
  const t = ctx.theme.tokens
  const style =
    t.quoteStyle === 'soft-card'
      ? {
          margin: '22px 0',
          padding: '13px 15px',
          'background-color': t.quoteBg,
          'border-left': `3px solid ${t.quoteBorder}`,
          'border-radius': '0 6px 6px 0',
          color: t.quoteColor,
        }
      : t.quoteStyle === 'minimal'
        ? {
            margin: '22px 0',
            padding: '4px 0 4px 14px',
            'border-left': `2px solid ${t.quoteBorder}`,
            color: t.quoteColor,
          }
        : {
            margin: '22px 0',
            padding: '6px 0 6px 14px',
            'background-color': t.quoteBg,
            'border-left': `3px solid ${t.quoteBorder}`,
            color: t.quoteColor,
          }
  return `<section style="${css(style)}">${inner}</section>`
}

function listMarker(token: MdToken, item: MdToken, index: number, depth: number): string {
  if (item.task) return item.checked ? '☑' : '☐'
  if (token.ordered) return `${(Number(token.start) || 1) + index}.`
  return depth === 0 ? '•' : depth === 1 ? '◦' : '▪'
}

function renderList(token: MdToken, ctx: RenderContext, depth: number): string {
  const items = token.items ?? []
  if (!items.length) return ''
  const t = ctx.theme.tokens
  const ordered = Boolean(token.ordered)
  const rows: string[] = []

  items.forEach((item, index) => {
    const indent = 18 + depth * 18
    const marker = listMarker(token, item, index, depth)
    const leadingParts: string[] = []
    const extraBlocks: string[] = []
    const childLists: MdToken[] = []

    for (const child of item.tokens ?? []) {
      if (child.type === 'list') childLists.push(child)
      else if (child.type === 'space' || child.type === 'def') continue
      else if (child.type === 'paragraph' || child.type === 'text') {
        const inline =
          child.type === 'paragraph'
            ? renderInline(child.tokens, ctx)
            : child.tokens?.length
              ? renderInline(child.tokens, ctx)
              : escapeHtml(child.text ?? '')
        if (!leadingParts.length) leadingParts.push(inline)
        else if (inline.trim()) extraBlocks.push(`<p style="${css({ margin: '6px 0 0' })}">${inline}</p>`)
      } else {
        const html = renderBlockToken(child, ctx, 'list')
        if (html.trim()) extraBlocks.push(html)
      }
    }

    const markerHtml = `<span style="${css({
      display: 'inline-block',
      width: `${indent}px`,
      'text-indent': '0',
      'vertical-align': 'top',
      'font-weight': ordered || item.task ? 600 : 700,
      color: t.accent,
    })}">${escapeHtml(marker)}</span>`

    if (leadingParts.length) {
      rows.push(`<section style="${css({
        margin: index === items.length - 1 ? '0' : '0 0 7px',
        'padding-left': `${indent}px`,
        'text-indent': `-${indent}px`,
        'font-size': `${t.bodySize}px`,
        'line-height': t.lineHeight,
        color: t.textColor,
        'text-align': 'left',
      })}">${markerHtml}<span style="${css({ display: 'inline', 'text-indent': '0' })}">${leadingParts.join('')}</span></section>`)
    }

    for (const block of extraBlocks) {
      rows.push(`<section style="${css({ margin: '0 0 7px', 'padding-left': `${indent}px` })}">${block}</section>`)
    }
    for (const child of childLists) {
      rows.push(renderList(child, ctx, depth + 1))
    }
  })

  return `<section style="${css({ margin: depth === 0 ? '14px 0 18px' : '5px 0 0' })}">${rows.join('')}</section>`
}

function displayWidth(value: string): number {
  let width = 0
  for (const ch of value.trim()) width += /[\u2e80-\uffef]/u.test(ch) ? 2 : 1
  return width
}

function columnWidths(table: MdToken): number[] {
  const header = table.header ?? []
  const columns = header.length
  if (columns === 0) return []
  if (columns === 1) return [100]
  const maximums = Array.from({ length: columns }, (_, index) =>
    Math.max(
      6,
      displayWidth(plainText(header[index]?.tokens)),
      ...(table.rows ?? []).map((row) => displayWidth(plainText(row[index]?.tokens))),
    ),
  )
  const total = maximums.reduce((sum, value) => sum + value, 0)
  const minWidth = columns <= 3 ? 18 : columns === 4 ? 15 : Math.max(10, Math.floor(100 / columns) - 2)
  const remaining = 100 - minWidth * columns
  const widths = maximums.map((value) => Math.round(minWidth + (remaining * value) / total))
  widths[widths.length - 1] += 100 - widths.reduce((sum, value) => sum + value, 0)
  return widths
}

function renderTableCell(
  cell: MdCell | undefined,
  header: boolean,
  align: 'left' | 'center' | 'right',
  width: number | undefined,
  columns: number,
  rowIndex: number,
  ctx: RenderContext,
): string {
  const t = ctx.theme.tokens
  const tag = header ? 'th' : 'td'
  const inner = cell?.tokens?.length ? renderInline(cell.tokens, ctx) : escapeHtml(cell?.text ?? '')
  const compact = columns >= 4
  const background = header ? t.tableHeaderBg : rowIndex % 2 === 1 ? t.tableZebra : '#ffffff'
  return `<${tag} style="${css({
    width: header && width !== undefined ? `${width}%` : undefined,
    padding: compact ? '6px 7px' : '8px 10px',
    border: `1px solid ${t.tableBorder}`,
    'text-align': align,
    'vertical-align': 'top',
    'font-size': columns >= 5 ? '11.5px' : compact ? '12.5px' : '14px',
    'line-height': 1.55,
    'font-weight': header ? 700 : 400,
    color: header ? t.headingColor : t.textColor,
    'background-color': background,
    'word-break': 'break-word',
    'overflow-wrap': 'anywhere',
  })}">${inner}</${tag}>`
}

function renderTable(token: MdToken, ctx: RenderContext): string {
  const header = token.header ?? []
  const rows = token.rows ?? []
  const columns = header.length
  if (!columns) return ''
  const widths = columnWidths(token)
  const aligns = token.align ?? []
  const headHtml = header
    .map((cell, index) =>
      renderTableCell(
        cell,
        true,
        aligns[index] ?? cell.align ?? 'left',
        widths[index],
        columns,
        0,
        ctx,
      ),
    )
    .join('')
  const bodyHtml = rows
    .map((row, rowIndex) => {
      const cells = Array.from({ length: columns }, (_, index) => {
        const cell = row[index]
        return renderTableCell(
          cell,
          false,
          aligns[index] ?? cell?.align ?? 'left',
          undefined,
          columns,
          rowIndex,
          ctx,
        )
      }).join('')
      const rowBackground = rowIndex % 2 === 1 ? ctx.theme.tokens.tableZebra : '#ffffff'
      return `<tr style="${css({ 'background-color': rowBackground })}">${cells}</tr>`
    })
    .join('')

  return `<section style="${css({ margin: '18px 0 22px' })}"><table style="${css({
    width: '100%',
    'max-width': '100%',
    'border-collapse': 'collapse',
    'table-layout': 'fixed',
    margin: '0',
    'text-align': 'left',
    'word-break': 'break-word',
    'overflow-wrap': 'anywhere',
  })}"><colgroup>${widths
    .map((width) => `<col style="${css({ width: `${width}%` })}">`)
    .join('')}</colgroup><thead><tr style="${css({
    'background-color': ctx.theme.tokens.tableHeaderBg,
  })}">${headHtml}</tr></thead><tbody>${bodyHtml}</tbody></table></section>`
}

function renderCode(token: MdToken, ctx: RenderContext): string {
  const t = ctx.theme.tokens
  const raw = (token.text ?? '').replace(/\t/g, '  ').replace(/\n+$/, '')
  const codeLines = escapeHtml(raw)
    .split('\n')
    .map((line) => line.replace(/ /g, '&nbsp;'))
    .join('<br>')
  return `<section style="${css({
    margin: '18px 0 22px',
    padding: '12px 14px',
    'background-color': t.codeBg,
    border: `1px solid ${t.codeBorder}`,
    'border-radius': '6px',
    'word-break': 'break-all',
    'overflow-wrap': 'anywhere',
  })}"><code style="${css({
    display: 'block',
    margin: '0',
    padding: '0',
    'background-color': 'transparent',
    'font-family': t.monoFont,
    'font-size': '13px',
    'line-height': 1.65,
    'letter-spacing': '0',
    color: t.codeColor,
    'white-space': 'normal',
    'word-break': 'break-all',
    'overflow-wrap': 'anywhere',
  })}">${codeLines || '&nbsp;'}</code></section>`
}

function renderDivider(theme: WechatThemeTokens): string {
  return `<section style="${css({
    margin: '28px 0',
    height: '1px',
    'line-height': '1px',
    'font-size': '0',
    'background-color': theme.divider,
  })}">&nbsp;</section>`
}

function renderFootnotes(ctx: RenderContext): string {
  const { footnotes } = ctx.state
  if (!footnotes.length) return ''
  const t = ctx.theme.tokens
  const items = footnotes
    .map((item, index) => {
      const label = item.label && item.label !== item.href ? `${escapeHtml(item.label)}：` : ''
      return `<section style="${css({
        margin: '0 0 8px',
        'font-size': '12.5px',
        'line-height': 1.65,
        color: t.mutedColor,
        'text-align': 'left',
        'word-break': 'break-all',
        'overflow-wrap': 'anywhere',
      })}"><span style="${css({ color: t.accent, 'font-weight': 700 })}">[${index + 1}]</span> ${label}${escapeHtml(item.href)}</section>`
    })
    .join('')
  return `<section style="${css({
    margin: '30px 0 0',
    'padding-top': '14px',
    'border-top': `1px solid ${t.divider}`,
  })}"><p style="${css({
    margin: '0 0 10px',
    color: t.mutedColor,
    'font-size': '13px',
    'line-height': 1.5,
    'font-weight': 700,
    'letter-spacing': '1px',
  })}">参考链接</p>${items}</section>`
}

function renderBlockToken(token: MdToken, ctx: RenderContext, mode: 'root' | 'quote' | 'list'): string {
  switch (token.type) {
    case 'space':
    case 'def':
      return ''
    case 'heading':
      return renderHeading(token, ctx)
    case 'paragraph':
      return renderParagraph(token, ctx, mode === 'quote' ? 'quote' : 'root')
    case 'text': {
      if (token.tokens?.length) {
        return renderParagraph({ ...token, tokens: token.tokens }, ctx, mode === 'quote' ? 'quote' : 'root')
      }
      if (!(token.text ?? '').trim()) return ''
      return renderParagraph(token, ctx, mode === 'quote' ? 'quote' : 'root')
    }
    case 'blockquote':
      return renderBlockquote(token, ctx)
    case 'list':
      return renderList(token, ctx, 0)
    case 'table':
      return renderTable(token, ctx)
    case 'code':
      return renderCode(token, ctx)
    case 'hr':
      return renderDivider(ctx.theme.tokens)
    case 'html': {
      const raw = (token.text ?? '').trim()
      if (!raw) return ''
      if (/^<br\s*\/?>$/i.test(raw)) return '<br>'
      return `<p style="${css({
        margin: '0 0 16px',
        'font-size': `${ctx.theme.tokens.bodySize}px`,
        'line-height': ctx.theme.tokens.lineHeight,
        color: ctx.theme.tokens.mutedColor,
        'word-break': 'break-all',
      })}">${escapeHtml(raw)}</p>`
    }
    default: {
      if (token.tokens?.length) return renderBlocks(token.tokens, ctx, mode === 'quote' ? 'quote' : 'root')
      if (token.text?.trim()) return renderParagraph(token, ctx, mode === 'quote' ? 'quote' : 'root')
      return ''
    }
  }
}

function renderBlocks(tokens: MdToken[], ctx: RenderContext, mode: 'root' | 'quote'): string {
  return tokens.map((token) => renderBlockToken(token, ctx, mode)).join('')
}

function rootStyle(theme: WechatTemplate): string {
  const t = theme.tokens
  return css({
    margin: '0',
    padding: '0',
    'background-color': '#ffffff',
    'font-family': t.bodyFont,
    'font-size': `${t.bodySize}px`,
    'line-height': t.lineHeight,
    color: t.textColor,
    'letter-spacing': t.letterSpacing,
    'word-break': 'break-word',
    'overflow-wrap': 'break-word',
    'box-sizing': 'border-box',
    'max-width': '100%',
  })
}

function lexMarkdown(body: string): MdToken[] {
  return marked.lexer(body.replace(/\r\n/g, '\n'), {
    gfm: true,
    breaks: false,
  }) as unknown as MdToken[]
}

function renderBodyHtml(body: string, ctx: RenderContext): string {
  return renderBlocks(lexMarkdown(body ?? ''), ctx, 'root')
}

/** Markdown -> 安全的默认主题 HTML（只含正文，不包含标题/摘要外壳）。 */
export function renderMarkdown(body: string): string {
  const theme = getWechatTheme('default')
  const state = createState('footnote', null)
  const ctx: RenderContext = { theme, state, inQuote: false }
  return renderBodyHtml(body, ctx) + renderFootnotes(ctx)
}

/** 组装完整文章：主题 token -> 全内联、无伪元素、无 CSS 变量的公众号 HTML。 */
export function buildArticleHtml(input: ArticleInput): string {
  const theme = getWechatTheme(input.themeId)
  const title = (input.title ?? '').trim()
  const summary = (input.summary ?? '').trim()
  const showTitle = input.withTitle !== false && Boolean(title)
  const showSummary = input.withSummary !== false && Boolean(summary)
  const state = createState(input.externalLinks ?? 'footnote', showTitle ? title : null)
  const ctx: RenderContext = { theme, state, inQuote: false }

  const parts: string[] = []
  if (showTitle) parts.push(renderTitle(title, theme))
  if (showSummary) parts.push(renderSummary(summary, theme))
  parts.push(renderBodyHtml(input.body ?? '', ctx))
  parts.push(renderFootnotes(ctx))

  return `<section style="${rootStyle(theme)}">${parts.join('')}</section>`
}

/** 兼容旧调用：把 CSS 变量展开为具体值。新的渲染链路不依赖它。 */
export function resolveThemeCss(cssText: string): string {
  const vars = new Map<string, string>()
  const declarations = /(--[A-Za-z0-9_-]+)\s*:\s*([^;}{]+);/g
  let match: RegExpExecArray | null
  while ((match = declarations.exec(cssText))) vars.set(match[1], match[2].trim())
  let out = cssText
  for (let pass = 0; pass < 6; pass += 1) {
    const next = out.replace(/var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^)]+))?\)/g, (_full, name: string, fallback?: string) => {
      return vars.get(name) ?? fallback?.trim() ?? ''
    })
    if (next === out) break
    out = next
  }
  return out
}

const ALLOWED_TAGS = new Set([
  'section', 'p', 'h1', 'h2', 'h3', 'h4', 'span', 'strong', 'b', 'em', 'i', 'del', 's',
  'code', 'br', 'a', 'img', 'figure', 'figcaption', 'table', 'thead', 'tbody', 'tr', 'th',
  'td', 'colgroup', 'col', 'sup', 'sub',
])

const REMOVE_TAGS = 'script,style,iframe,object,embed,link,meta,form,input,button,textarea,select,canvas,video,audio,source,svg,math'

const SAFE_STYLE_PROPERTIES = new Set([
  'color', 'background-color',
  'font-family', 'font-size', 'font-weight', 'font-style', 'line-height', 'letter-spacing',
  'word-spacing', 'text-align', 'text-decoration', 'text-indent', 'text-transform',
  'margin', 'margin-top', 'margin-right', 'margin-bottom', 'margin-left',
  'padding', 'padding-top', 'padding-right', 'padding-bottom', 'padding-left',
  'border', 'border-top', 'border-right', 'border-bottom', 'border-left',
  'border-color', 'border-top-color', 'border-right-color', 'border-bottom-color', 'border-left-color',
  'border-width', 'border-top-width', 'border-right-width', 'border-bottom-width', 'border-left-width',
  'border-style', 'border-top-style', 'border-right-style', 'border-bottom-style', 'border-left-style',
  'border-radius', 'border-top-left-radius', 'border-top-right-radius',
  'border-bottom-left-radius', 'border-bottom-right-radius',
  'border-collapse', 'table-layout',
  'display', 'width', 'max-width', 'min-width', 'height', 'max-height', 'min-height',
  'vertical-align', 'white-space', 'word-break', 'overflow-wrap', 'word-wrap',
  'box-sizing', 'opacity',
])

const SAFE_DISPLAY_VALUES = new Set([
  'block', 'inline', 'inline-block', 'table', 'table-row', 'table-cell',
  'table-header-group', 'table-row-group',
])

const BLOCK_SELECTOR = 'p,h1,h2,h3,h4,section,figure,figcaption'

function renameTag(element: Element, tag: string): HTMLElement {
  const next = document.createElement(tag)
  Array.from(element.attributes).forEach((attr) => next.setAttribute(attr.name, attr.value))
  while (element.firstChild) next.appendChild(element.firstChild)
  element.replaceWith(next)
  return next
}

function sanitizeStyle(element: HTMLElement): void {
  const original = element.getAttribute('style')
  if (!original) return
  const safe: Array<[string, string]> = []
  for (let i = 0; i < element.style.length; i += 1) {
    const prop = element.style.item(i).toLowerCase()
    const raw = element.style.getPropertyValue(prop).trim()
    if (!prop || !raw || !SAFE_STYLE_PROPERTIES.has(prop)) continue
    const value = raw.toLowerCase()
    if (/(?:var|env|calc|clamp|color-mix|oklch|oklab|lch|lab|expression)\s*\(/i.test(value)) continue
    if (/(?:fit-content|max-content|min-content)/i.test(value)) continue
    if (prop === 'display' && !SAFE_DISPLAY_VALUES.has(value)) continue
    if (prop === 'white-space' && !['normal', 'nowrap', 'pre-wrap', 'pre-line'].includes(value)) continue
    safe.push([prop, raw])
  }
  element.removeAttribute('style')
  safe.forEach(([prop, value]) => element.style.setProperty(prop, value))
}

function sanitizeHref(value: string | null): string | null {
  const href = safeUrl(value)
  return href && isWechatArticleUrl(href) ? href : null
}

function materializeLists(root: HTMLElement): void {
  const depthOf = (el: Element): number => {
    let depth = 0
    let current: Element | null = el.parentElement
    while (current && current !== root) {
      if (current.tagName === 'UL' || current.tagName === 'OL') depth += 1
      current = current.parentElement
    }
    return depth
  }
  const lists = Array.from(root.querySelectorAll('ul, ol')).sort((a, b) => depthOf(b) - depthOf(a))
  for (const list of lists) {
    if (!list.parentElement) continue
    const ordered = list.tagName === 'OL'
    const items = Array.from(list.children).filter((child) => child.tagName === 'LI')
    items.forEach((item, index) => {
      const row = document.createElement('section')
      row.style.margin = '0 0 7px'
      row.style.lineHeight = 'inherit'
      const marker = document.createElement('span')
      marker.textContent = ordered ? `${index + 1}. ` : '• '
      marker.style.fontWeight = '600'
      row.appendChild(marker)
      while (item.firstChild) row.appendChild(item.firstChild)
      list.parentElement?.insertBefore(row, list)
    })
    list.remove()
  }
}

function normalizeBlockBackground(root: HTMLElement): void {
  const blocks = Array.from(root.querySelectorAll<HTMLElement>(BLOCK_SELECTOR))
  const explicit = (el: HTMLElement): boolean => {
    const bg = el.style.getPropertyValue('background-color').trim().toLowerCase()
    return Boolean(bg && bg !== 'transparent' && bg !== 'rgba(0, 0, 0, 0)')
  }
  const hasAncestorBackground = (el: HTMLElement): boolean => {
    let current = el.parentElement
    while (current && current !== root) {
      if (explicit(current)) return true
      current = current.parentElement
    }
    return false
  }
  for (const el of blocks) {
    if (explicit(el) || hasAncestorBackground(el)) continue
    el.style.setProperty('background-color', 'transparent')
  }
}

function materializeTextColor(root: HTMLElement): void {
  const hasDirectText = (el: HTMLElement): boolean =>
    Array.from(el.childNodes).some((node) => node.nodeType === Node.TEXT_NODE && Boolean(node.textContent?.trim()))
  const walk = (el: HTMLElement, inherited: string): void => {
    const own = el.style.getPropertyValue('color').trim()
    const effective = own && own !== 'inherit' ? own : inherited
    if (hasDirectText(el) && !own) el.style.setProperty('color', effective)
    Array.from(el.children).forEach((child) => {
      if (child instanceof HTMLElement) walk(child, effective)
    })
  }
  const rootColor = root.style.getPropertyValue('color').trim()
  walk(root, rootColor && rootColor !== 'inherit' ? rootColor : '#2f3338')
}

function normalizeLineHeight(root: HTMLElement): void {
  const nodes = [root, ...Array.from(root.querySelectorAll<HTMLElement>('[style]'))]
  for (const el of nodes) {
    const lineHeight = el.style.getPropertyValue('line-height').trim()
    const fontSize = el.style.getPropertyValue('font-size').trim()
    if (!/^(?:\d+(?:\.\d+)?|\.\d+)$/.test(lineHeight) || !fontSize.endsWith('px')) continue
    const size = Number.parseFloat(fontSize)
    const line = Number.parseFloat(lineHeight)
    if (Number.isFinite(size) && Number.isFinite(line) && size > 0) {
      el.style.setProperty('line-height', `${Math.round(size * line * 1000) / 1000}px`)
    }
  }
}

function ensureResponsiveMedia(root: HTMLElement): void {
  root.querySelectorAll<HTMLImageElement>('img').forEach((img) => {
    if (!img.getAttribute('src')) {
      img.remove()
      return
    }
    if (!img.style.getPropertyValue('max-width')) img.style.setProperty('max-width', '100%')
    img.style.setProperty('height', 'auto')
    if (!img.style.getPropertyValue('display')) img.style.setProperty('display', 'block')
    if (!img.style.getPropertyValue('margin')) img.style.setProperty('margin', '0 auto')
  })
  root.querySelectorAll<HTMLElement>('table').forEach((table) => {
    table.style.setProperty('width', '100%')
    table.style.setProperty('max-width', '100%')
    table.style.setProperty('border-collapse', 'collapse')
    table.style.setProperty('table-layout', 'fixed')
    table.querySelectorAll<HTMLElement>('th, td').forEach((cell) => {
      if (!cell.style.getPropertyValue('word-break')) cell.style.setProperty('word-break', 'break-word')
      if (!cell.style.getPropertyValue('overflow-wrap')) cell.style.setProperty('overflow-wrap', 'anywhere')
    })
  })
}

/**
 * 公众号复制前归一化：去掉编辑器用不到的元数据与危险样式，保留全部内容视觉。
 * 幂等；样式只按公众号安全白名单重建，不会残留 flex/grid/position/伪元素依赖。
 */
export function inlineWechatHtml(html: string, _themeCss = ''): string {
  const host = document.createElement('div')
  host.innerHTML = html

  host.querySelectorAll(REMOVE_TAGS).forEach((node) => node.remove())

  // 公众号会给原生 blockquote 叠加宿主竖线；统一转成 section 后由内联样式接管。
  host.querySelectorAll('blockquote').forEach((node) => renameTag(node, 'section'))
  host.querySelectorAll('div,article,main,header,footer,aside').forEach((node) => renameTag(node, 'section'))
  host.querySelectorAll('hr').forEach((node) => {
    const section = document.createElement('section')
    section.setAttribute('style', 'margin:28px 0;height:1px;line-height:1px;font-size:0;background-color:#e5e7eb;')
    section.innerHTML = '&nbsp;'
    node.replaceWith(section)
  })
  materializeLists(host)

  // mark/u 等语义标签降级为 span；其余未知标签只保留子节点。
  host.querySelectorAll('mark,u').forEach((node) => renameTag(node, 'span'))
  for (let pass = 0; pass < 4; pass += 1) {
    const unknown = Array.from(host.querySelectorAll('*')).filter(
      (node) => !ALLOWED_TAGS.has(node.tagName.toLowerCase()),
    )
    if (!unknown.length) break
    unknown.forEach((node) => node.replaceWith(...Array.from(node.childNodes)))
  }

  // 属性白名单：去掉 id/class/data-*/事件等；只保留内容与样式所需属性。
  host.querySelectorAll<HTMLElement>('*').forEach((el) => {
    const tag = el.tagName.toLowerCase()
    const oldStyle = el.getAttribute('style')
    const keepHref = tag === 'a' ? sanitizeHref(el.getAttribute('href')) : null
    const keepSrc = tag === 'img' ? safeImageUrl(el.getAttribute('src')) : null
    const alt = tag === 'img' ? el.getAttribute('alt') : null
    const title = tag === 'img' || tag === 'a' ? el.getAttribute('title') : null
    const colSpan = (tag === 'th' || tag === 'td') && /^\d+$/.test(el.getAttribute('colspan') ?? '') ? el.getAttribute('colspan') : null
    const rowSpan = (tag === 'th' || tag === 'td') && /^\d+$/.test(el.getAttribute('rowspan') ?? '') ? el.getAttribute('rowspan') : null

    Array.from(el.attributes).forEach((attr) => el.removeAttribute(attr.name))
    if (oldStyle) el.setAttribute('style', oldStyle)
    if (keepHref) el.setAttribute('href', keepHref)
    if (keepSrc) el.setAttribute('src', keepSrc)
    if (alt !== null) el.setAttribute('alt', alt)
    if (title) el.setAttribute('title', title)
    if (colSpan) el.setAttribute('colspan', colSpan)
    if (rowSpan) el.setAttribute('rowspan', rowSpan)
  })

  host.querySelectorAll<HTMLElement>('[style]').forEach((el) => sanitizeStyle(el))

  // 公众号正文只允许跳公众号文章；其他外链已经在上游转成文末参考。
  host.querySelectorAll('a').forEach((anchor) => {
    if (!anchor.getAttribute('href')) renameTag(anchor, 'span')
  })

  let root: HTMLElement
  const onlyElement = host.children.length === 1 ? host.firstElementChild : null
  if (onlyElement instanceof HTMLElement && onlyElement.tagName === 'SECTION') {
    root = onlyElement
  } else {
    root = document.createElement('section')
    while (host.firstChild) root.appendChild(host.firstChild)
  }

  ensureResponsiveMedia(root)
  normalizeBlockBackground(root)
  materializeTextColor(root)
  normalizeLineHeight(root)
  Array.from(root.querySelectorAll<HTMLElement>('[style]')).forEach((el) => {
    if (!el.getAttribute('style')?.trim()) el.removeAttribute('style')
  })
  return root.outerHTML
}

/** 预览 iframe：只给基础重置，不注入主题 CSS，保证预览就是最终内联结果。 */
export function buildPreviewDocument(html: string, _themeCss = ''): string {
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
html,body{margin:0;padding:0;background:#ffffff;box-sizing:border-box;}
body{padding:20px 16px 28px;}
*,*::before,*::after{box-sizing:border-box;}
img{max-width:100%;height:auto;}
figure{margin:0;}
</style></head><body>${html}</body></html>`
}

/** 下载用的完整 HTML 文件。 */
export function buildExportDocument(html: string, title: string): string {
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>${escapeHtml(title)}</title><meta name="viewport" content="width=device-width,initial-scale=1"></head><body style="margin:0;background:#ffffff;"><div style="max-width:677px;margin:0 auto;padding:24px 18px;">${html}</div></body></html>`
}
