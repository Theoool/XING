/** 极简事件总线。
 *
 * 只用来接主进程菜单（导入、新建、命令面板）和全局快捷键 —— 这些事件
 * 不属于任何一棵组件树。业务状态一律走 store，不要往这里塞。
 */
type Handler = (payload?: unknown) => void

const listeners = new Map<string, Set<Handler>>()

export function on(event: string, handler: Handler): () => void {
  if (!listeners.has(event)) listeners.set(event, new Set())
  listeners.get(event)!.add(handler)
  return () => listeners.get(event)?.delete(handler)
}

export function emit(event: string, payload?: unknown): void {
  listeners.get(event)?.forEach((h) => h(payload))
}
