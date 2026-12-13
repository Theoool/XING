/**
 * 公众号 HTML 渲染与样式内联。
 *
 * 走的是「文颜」同一条链路：Markdown -> HTML -> 主题 CSS -> 内联 style。
 * 微信编辑器粘贴时会丢掉 <style> 和 class，所以复制前必须把 CSS 落到元素上。
 */
import { marked } from 'marked'

const HEADING_RE = /<h([1-6])([^>]*)>([\s\S]*?)<\/h\1>/g

export interface ArticleInput {
  title: string
  summary?: string | null
  body: string
  themeId: string
  withTitle?: boolean
  withSummary?: boolean
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

/** Markdown -> HTML。标题内容包一层 <span>，主题里的 h2 span 才能生效。 */
export function renderMarkdown(body: string): string {
  const html = marked.parse(body.replace(/\r\n/g, '\n'), {
    gfm: true,
    breaks: false,
    async: false,
  }) as string
  return html.replace(
    HEADING_RE,
    (_, level: string, attrs: string, inner: string) =>
      `<h${level}${attrs}><span>${inner}</span></h${level}>`,
  )
}

/** 组装文章主体。根节点用 <section>，微信编辑器对 section 的保留度最好。 */
export function buildArticleHtml(input: ArticleInput): string {
  const parts: string[] = []
  const title = input.title?.trim()
  const summary = input.summary?.trim()

  if (input.withTitle !== false && title) parts.push(`<h1>${escapeHtml(title)}</h1>`)
  if (input.withSummary !== false && summary) parts.push(`<p>${escapeHtml(summary)}</p>`)
  parts.push(renderMarkdown(input.body ?? ''))

  return `<section id="wenyan" data-wenyan-theme="${escapeHtml(input.themeId)}">${parts.join('')}</section>`
}

/* ── CSS 变量 ───────────────────────────────────────────────────
 * 主题里有 :root { --x: ... } 再 var(--x) 的写法。微信不认 var()，
 * 必须在应用样式前自己展开。
 */

function collectVars(css: string): Map<string, string> {
  const vars = new Map<string, string>()
  const re = /(--[A-Za-z0-9_-]+)\s*:/g
  let match: RegExpExecArray | null
  while ((match = re.exec(css))) {
    let i = re.lastIndex
    let depth = 0
    let quote = ''
    let value = ''
    for (; i < css.length; i += 1) {
      const ch = css[i]
      if (quote) {
        value += ch
        if (ch === quote && css[i - 1] !== '\\') quote = ''
        continue
      }
      if (ch === '"' || ch === "'") {
        quote = ch
        value += ch
        continue
      }
      if (ch === '(') depth += 1
      if (ch === ')') depth -= 1
      if (ch === ';' && depth === 0) break
      if (ch === '}' && depth === 0) break
      value += ch
    }
    vars.set(match[1], value.trim())
    re.lastIndex = i
  }
  return vars
}

function substituteVars(css: string, vars: Map<string, string>): string {
  let out = css
  for (let pass = 0; pass < 6; pass += 1) {
    const next = out.replace(
      /var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,([^()]*(?:\([^()]*\)[^()]*)*))?\)/g,
      (_full, name: string, fallback?: string) => vars.get(name) ?? fallback ?? `var(${name})`,
    )
    if (next === out) break
    out = next
  }
  return out
}

export function resolveThemeCss(css: string): string {
  return substituteVars(css, collectVars(css))
}

/** 逗号分隔选择器时不能把 :not(a, b) 拆开。 */
function splitSelectors(text: string): string[] {
  const out: string[] = []
  let depth = 0
  let quote = ''
  let current = ''
  for (const ch of text) {
    if (quote) {
      current += ch
      if (ch === quote) quote = ''
      continue
    }
    if (ch === '"' || ch === "'") {
      quote = ch
      current += ch
      continue
    }
    if (ch === '(' || ch === '[') depth += 1
    if (ch === ')' || ch === ']') depth -= 1
    if (ch === ',' && depth === 0) {
      if (current.trim()) out.push(current.trim())
      current = ''
      continue
    }
    current += ch
  }
  if (current.trim()) out.push(current.trim())
  return out
}

function copyDeclarations(el: HTMLElement, decls: CSSStyleDeclaration, skip: string[] = []): void {
  for (let i = 0; i < decls.length; i += 1) {
    const prop = decls.item(i)
    if (!prop || prop.startsWith('--') || skip.includes(prop)) continue
    const value = decls.getPropertyValue(prop)
    if (!value) continue
    el.style.setProperty(prop, value, decls.getPropertyPriority(prop))
  }
}

interface PseudoRule {
  base: string
  position: 'before' | 'after'
  decls: CSSStyleDeclaration
}

/** 把 CSS 规则逐条落到 DOM 元素上，返回内联后的根节点。 */
function applyThemeStyles(host: HTMLElement, css: string): HTMLElement | null {
  const style = document.createElement('style')
  style.textContent = css
  document.head.appendChild(style)

  try {
    const sheet = style.sheet
    const pseudoRules: PseudoRule[] = []
    if (sheet) {
      for (const rule of Array.from(sheet.cssRules)) {
        if (typeof CSSStyleRule === 'undefined' || !(rule instanceof CSSStyleRule)) continue
        for (const selector of splitSelectors(rule.selectorText)) {
          const pseudo = selector.match(/^(.*?)::?(before|after)$/i)
          if (pseudo) {
            pseudoRules.push({
              base: pseudo[1].trim(),
              position: pseudo[2].toLowerCase() as 'before' | 'after',
              decls: rule.style,
            })
            continue
          }
          if (selector.startsWith(':root')) continue
          host.querySelectorAll<HTMLElement>(selector).forEach((el) => copyDeclarations(el, rule.style))
        }
      }

      // ::before / ::after 微信不支持，物化成真实 <section>。
      for (const pseudo of pseudoRules) {
        if (!pseudo.base) continue
        host.querySelectorAll<HTMLElement>(pseudo.base).forEach((el) => {
          const node = document.createElement('section')
          const content = pseudo.decls.getPropertyValue('content').trim()
          if (content && content !== 'none' && content !== 'normal') {
            node.textContent = content.replace(/^['"]|['"]$/g, '')
          }
          copyDeclarations(node, pseudo.decls, ['content'])
          if (!node.textContent && !node.getAttribute('style')) return
          if (pseudo.position === 'before') el.insertBefore(node, el.firstChild)
          else el.appendChild(node)
        })
      }
    }
    return host.firstElementChild as HTMLElement | null
  } finally {
    style.remove()
  }
}

/** 复制前的微信兼容处理：li 包 section、拍平嵌套列表、代码换行转 <br>。 */
function prepareForWechat(root: HTMLElement): void {
  root.querySelectorAll('li').forEach((li) => {
    const section = document.createElement('section')
    while (li.firstChild) section.appendChild(li.firstChild)
    li.appendChild(section)
  })

  for (let pass = 0; pass < 3; pass += 1) {
    const nested = root.querySelectorAll<HTMLElement>('li > section > ul, li > section > ol')
    if (!nested.length) break
    nested.forEach((list) => {
      const ordered = list.tagName === 'OL'
      const wrapper = document.createElement('section')
      wrapper.style.marginLeft = '1em'
      Array.from(list.children)
        .filter((child) => child.tagName === 'LI')
        .forEach((item, index) => {
          const content = (item.querySelector('section')?.innerHTML ?? item.innerHTML)
          const row = document.createElement('section')
          row.innerHTML = `${ordered ? `${index + 1}. ` : '• '}${content}`
          wrapper.appendChild(row)
        })
      list.replaceWith(wrapper)
    })
  }

  root.querySelectorAll('pre code').forEach((code) => {
    code.innerHTML = code.innerHTML
      .replace(/\n/g, '<br>')
      .replace(/(>[^<]+)|(^[^<]+)/g, (text) => text.replace(/\s/g, '&nbsp;'))
  })

  root.querySelectorAll('img').forEach((img) => {
    img.style.maxWidth = '100%'
    img.style.height = 'auto'
  })
}

/** 生成可粘贴进公众号的内联样式 HTML。 */
export function inlineWechatHtml(html: string, themeCss: string): string {
  const host = document.createElement('div')
  host.style.cssText =
    'position:fixed;left:-100000px;top:0;width:677px;opacity:0;pointer-events:none;'
  host.innerHTML = html
  document.body.appendChild(host)

  try {
    const root = applyThemeStyles(host, resolveThemeCss(themeCss))
    if (!root) return host.innerHTML
    prepareForWechat(root)
    return root.outerHTML
  } finally {
    host.remove()
  }
}

/** 预览 iframe 文档：直接带 <style>，和最终内联结果视觉一致。 */
export function buildPreviewDocument(html: string, themeCss: string): string {
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
html,body{margin:0;padding:0;background:#fff;box-sizing:border-box;}
body{padding:22px 18px 28px;}
*,*::before,*::after{box-sizing:border-box;}
img{max-width:100%;height:auto;}
${resolveThemeCss(themeCss)}
</style></head><body>${html}</body></html>`
}

/** 下载用的完整 HTML 文件。 */
export function buildExportDocument(html: string, title: string): string {
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>${escapeHtml(title)}</title><meta name="viewport" content="width=device-width,initial-scale=1"></head><body style="margin:0;background:#fff;"><div style="max-width:677px;margin:0 auto;padding:24px 18px;">${html}</div></body></html>`
}
