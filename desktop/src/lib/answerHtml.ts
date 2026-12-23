/** 把回答正文（受限 Markdown）转成抽屉里可读的文档流 HTML。
 *  只处理模型/后端最常见的几种写法（标题 / 引用 / 列表 / 表格 / 段落），
 *  其余按段落转义输出 —— 不做完整 Markdown。 */

export function escapeHtml(s: string): string {
  return String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c] as string)
}

function inline(raw: string): string {
  let s = escapeHtml(raw).replace(/&lt;br\s*\/?&gt;/gi, '<br>')
  s = s.replace(/`([^`]+)`/g, '<code>$1</code>')
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  s = s.replace(/\[(\d{1,2})\]/g, '<span class="cite" data-cite="$1">[$1]</span>')
  return s
}

const PIPE_PLACEHOLDER = '\u0001'

/** 拆一行表格：容忍模型写成 `\| … \|`、行尾带 `\`（转义换行）以及 `\|` 当字面竖线。 */
function splitRow(line: string): string[] {
  let s = line.trim().replace(/\\+\s*$/, '').trim()
  if (s.startsWith('\\|')) s = s.slice(1) // 行首被转义的竖线仍是列分隔符
  s = s.replace(/\\\|/g, PIPE_PLACEHOLDER)
  if (s.startsWith('|')) s = s.slice(1)
  if (s.endsWith('|')) s = s.slice(0, -1)
  return s.split('|').map((c) => c.split(PIPE_PLACEHOLDER).join('|').trim())
}

function hasPipe(line: string): boolean {
  return line.includes('|') || line.includes('\\|')
}

/** 分隔行：`|---|---|`、`| :--- | ---: |`、`\|---|---|\` 都算。 */
function isTableSeparator(line: string): boolean {
  if (!hasPipe(line)) return false
  const cells = splitRow(line)
  return cells.length >= 2 && cells.every((c) => /^:?-{1,}:?$/.test(c))
}

function isTableStart(lines: string[], i: number): boolean {
  const head = lines[i]
  const next = lines[i + 1]
  return Boolean(head && next && hasPipe(head) && isTableSeparator(next))
}

export function answerToHtml(text: string): string {
  const src = String(text ?? '').replace(/\r\n/g, '\n').trim()
  if (!src) return ''
  const blocks: string[] = []
  const lines = src.split('\n')
  let i = 0
  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i++
      continue
    }
    // 标题
    const h = /^(#{1,4})\s+(.*)$/.exec(line)
    if (h) {
      blocks.push(`<p class="ah">${inline(h[2])}</p>`)
      i++
      continue
    }
    // 表格（GFM：表头 + 分隔行 + 数据行）
    if (isTableStart(lines, i)) {
      const header = splitRow(lines[i])
      i += 2
      const rows: string[][] = []
      while (i < lines.length) {
        const row = lines[i]
        if (!row.trim() || !hasPipe(row)) break
        if (/^(#{1,4})\s+/.test(row) || /^>\s?/.test(row)) break
        rows.push(splitRow(row))
        i++
      }
      const th = header.map((c) => `<th>${inline(c)}</th>`).join('')
      const body = rows
        .map((r) => {
          const cells = header.map((_, k) => `<td>${inline(r[k] ?? '')}</td>`).join('')
          return `<tr>${cells}</tr>`
        })
        .join('')
      blocks.push(
        `<div class="ah-table-wrap"><table class="ah-table"><thead><tr>${th}</tr></thead><tbody>${body}</tbody></table></div>`,
      )
      continue
    }
    // 引用
    if (/^>\s?/.test(line)) {
      const buf: string[] = []
      while (i < lines.length && /^>\s?/.test(lines[i])) buf.push(lines[i].replace(/^>\s?/, ''))
      blocks.push(`<blockquote>${inline(buf.join(' '))}</blockquote>`)
      continue
    }
    // 无序列表
    if (/^\s*[-*•]\s+/.test(line)) {
      const buf: string[] = []
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        buf.push(`<li>${inline(lines[i].replace(/^\s*[-*•]\s+/, ''))}</li>`)
        i++
      }
      blocks.push(`<ul>${buf.join('')}</ul>`)
      continue
    }
    // 有序列表
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const buf: string[] = []
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        buf.push(`<li>${inline(lines[i].replace(/^\s*\d+[.)]\s+/, ''))}</li>`)
        i++
      }
      blocks.push(`<ol class="steps">${buf.join('')}</ol>`)
      continue
    }
    // 段落
    const buf: string[] = []
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,4})\s+/.test(lines[i]) &&
      !/^>\s?/.test(lines[i]) &&
      !/^\s*[-*•]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i]) &&
      !isTableStart(lines, i)
    ) {
      buf.push(lines[i])
      i++
    }
    blocks.push(`<p>${inline(buf.join('<br>'))}</p>`)
  }
  return blocks.join('')
}
