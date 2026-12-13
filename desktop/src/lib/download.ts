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
  URL.revokeObjectURL(url)
  return filename
}

/** 把富文本 HTML 写进剪贴板，粘贴到公众号编辑器时保留内联样式。
 *
 * 优先 ClipboardItem 的 text/html；旧内核或权限被拒时退回 contenteditable +
 * execCommand。两条路都失败才抛错，由调用方提示改用「下载 HTML」。
 */
export async function copyHtmlToClipboard(html: string): Promise<boolean> {
  const plain = htmlToPlainText(html)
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
    // 继续走兜底，不在这里打扰用户
  }

  const host = document.createElement('div')
  host.contentEditable = 'true'
  host.style.position = 'fixed'
  host.style.left = '-9999px'
  host.style.top = '0'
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
  return (doc.body.textContent ?? '').replace(/\n{3,}/g, '\n\n').trim()
}

