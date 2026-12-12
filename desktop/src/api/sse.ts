import { fetchEventSource } from '@microsoft/fetch-event-source'

export interface WorkEventHandlers {
  onSnapshot?: (payload: unknown) => void
  onStage?: (payload: unknown) => void
  onDone?: (payload: unknown) => void
  onError?: (message: string) => void
}

/** 订阅作品阶段事件。
 *
 * 当前后端推送的是阶段级事件；token 级流仍走各自的生成接口。
 * 连接断开后由组件决定是否重连，避免这里偷偷无限重试。
 */
export function subscribeWorkEvents(
  workspaceId: string,
  runId: string,
  handlers: WorkEventHandlers,
  signal: AbortSignal,
) {
  return fetchEventSource(`/api/v1/workspaces/${workspaceId}/works/${runId}/events`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'text/event-stream' },
    signal,
    openWhenHidden: true,
    async onopen(response) {
      if (!response.ok) throw new Error(`SSE ${response.status}`)
      if (!(response.headers.get('content-type') ?? '').includes('text/event-stream')) {
        throw new Error('SSE content-type mismatch')
      }
    },
    onmessage(message) {
      if (!message.data) return
      let payload: unknown = message.data
      try {
        payload = JSON.parse(message.data)
      } catch {
        payload = message.data
      }
      if (message.event === 'snapshot') handlers.onSnapshot?.(payload)
      else if (message.event === 'stage') handlers.onStage?.(payload)
      else if (message.event === 'done') handlers.onDone?.(payload)
      else if (message.event === 'error') {
        const text = typeof payload === 'object' && payload && 'message' in payload
          ? String((payload as { message: unknown }).message)
          : '事件流错误'
        handlers.onError?.(text)
      }
    },
    onerror(error) {
      handlers.onError?.(error instanceof Error ? error.message : '事件流中断')
      throw error
    },
  }).catch(() => undefined)
}
