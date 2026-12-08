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
