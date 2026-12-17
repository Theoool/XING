import { ApiError } from './client'

export const API_BASE = import.meta.env.VITE_API_BASE ?? '/api/v1'

export type SseEvent = Record<string, unknown>

/** POST 一个 JSON 请求并逐帧消费 SSE（`data: {json}\n\n`）。
 *
 * 不用 EventSource：这些请求是 POST 且有 body。也不自动重连 —— 流对应一次
 * 真实的用户动作（发一条消息），重放请求会重复扣费 / 重复落库。断线由调用方
 * 重新拉详情兜底。
 */
export async function streamPostSSE(
  url: string,
  body: unknown,
  onEvent: (event: SseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify(body),
      signal,
    })
  } catch (cause) {
    if (signal?.aborted) throw cause
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务', cause)
  }

  if (!response.ok || !response.body) {
    const text = await response.text().catch(() => '')
    let problem: { code?: string; detail?: string; title?: string } = {}
    try {
      problem = text ? JSON.parse(text) : {}
    } catch {
      problem = { detail: text }
    }
    throw new ApiError(
      response.status,
      problem.code ?? `HTTP_${response.status}`,
      problem.detail ?? problem.title ?? `流式请求失败（${response.status}）`,
    )
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop() ?? ''
    for (const block of blocks) {
      let payload = ''
      for (const row of block.split('\n')) {
        if (row.startsWith('data:')) payload += row.slice(5).trimStart()
      }
      if (!payload) continue
      try {
        onEvent(JSON.parse(payload) as SseEvent)
      } catch {
        // Ignore keep-alive / malformed frames.
      }
    }
  }
}

/** 演示模式用：把一段完整文本按块「流」给回调，保持与真实流一致的 UI 节奏。 */
export async function streamDemoText(
  text: string,
  onDelta: (chunk: string) => void,
  signal?: AbortSignal,
  chunkSize = 12,
  delayMs = 24,
): Promise<void> {
  for (let start = 0; start < text.length; start += chunkSize) {
    if (signal?.aborted) return
    onDelta(text.slice(start, start + chunkSize))
    await new Promise((resolve) => setTimeout(resolve, delayMs))
  }
}
