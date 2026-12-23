/** 把回答正文（受限 Markdown）转成抽屉里可读的文档流 HTML。
 *  只处理模型/后端最常见的几种写法，其余按段落转义输出 —— 不做完整 Markdown。 */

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
      !/^\s*\d+[.)]\s+/.test(lines[i])
    ) {
      buf.push(lines[i])
      i++
    }
    blocks.push(`<p>${inline(buf.join('<br>'))}</p>`)
  }
  return blocks.join('')
}
