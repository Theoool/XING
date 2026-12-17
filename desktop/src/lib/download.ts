/** 把 Blob 交给系统保存。
 *
 * 桌面端走主进程的保存对话框：浏览器下载在 Electron 里会落到默认下载目录，
 * 用户不知道文件去哪了。没有 bridge 时退回 <a download>，保证浏览器预览可用。
 */
export async function saveBlob(blob: Blob, filename: string): Promise<string | null> {
  const bridge = window.xing
  if (bridge?.saveFile) {
    const buffer = await blob.arrayBuffer()
    const result = await bridge.saveFile(filename, buffer)
    return result?.path ?? null
  }

  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 500)
  return filename
}

/** 把富文本 HTML 写进剪贴板，粘贴到公众号编辑器时保留内联样式。
 *
 * Electron 里优先走主进程的原生 clipboard，浏览器里走 ClipboardItem；
 * 两条都不可用时再用隐藏 contenteditable 的 copy 兜底。绝不退化成把 HTML
 * 源码作为纯文本塞给用户。 */
export async function copyHtmlToClipboard(html: string): Promise<boolean> {
  const plain = htmlToPlainText(html)
  const bridge = window.xing
  if (bridge?.clipboard?.writeHtml) {
    try {
      await bridge.clipboard.writeHtml(html, plain)
      return true
    } catch {
      // 继续走浏览器剪贴板
    }
  }
  try {
    if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
      await navigator.clipboard.write([
        new ClipboardItem({
          'text/html': new Blob([html], { type: 'text/html' }),
          'text/plain': new Blob([plain], { type: 'text/plain' }),
        }),
      ])
      return true
    }
  } catch {
    // 继续走兜底
  }

  return copyEditableSelection(html)
}

/** 复制 PNG 贴图。返回 false 时调用方应提示改用「下载 PNG」。 */
export async function copyPngToClipboard(blob: Blob): Promise<boolean> {
  const bridge = window.xing
  if (bridge?.clipboard?.writeImage) {
    try {
      const dataUrl = await blobToDataUrl(blob)
      if (await bridge.clipboard.writeImage(dataUrl)) return true
    } catch {
      // 继续走浏览器剪贴板
    }
  }
  try {
    if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
      return true
    }
  } catch {
    // 浏览器可能拒绝 image/png 写入，返回 false 让调用方引导下载。
  }
  return false
}

export function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(new Error('读取图片失败'))
    reader.readAsDataURL(blob)
  })
}

function copyEditableSelection(html: string): boolean {
  const host = document.createElement('div')
  host.contentEditable = 'true'
  host.style.position = 'fixed'
  host.style.left = '-9999px'
  host.style.top = '0'
  host.style.width = '677px'
  host.innerHTML = html
  document.body.appendChild(host)
  const range = document.createRange()
  range.selectNodeContents(host)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  selection?.removeAllRanges()
  host.remove()
  return ok
}

function htmlToPlainText(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  doc.querySelectorAll('style,script').forEach((node) => node.remove())
  return (doc.body.textContent ?? '')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}
