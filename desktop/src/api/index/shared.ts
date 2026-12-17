import { computed, ref } from 'vue'
import { ApiError } from '../client'
import * as demo from '../demo'
import type { Asset } from '../types'

/** 数据来源。'demo' 表示后端不可达，界面正在用内置样例。
 *  它不是「开发模式」—— 产品评审、离线演示都会用到，所以要在界面上明说。 */
export const dataMode = ref<'live' | 'demo'>('live')

export const isDemo = computed(() => dataMode.value === 'demo')

/** 只吞“资源确实不存在”这一种 404，认证/权限/服务端错误必须继续抛。 */
export function isExpected404(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.status === 404 && error.code === code
}

export const demoVariantRows = new Map<string, Asset[]>()

/** 显式演示模式才使用样例；真实模式下的网络错误必须原样抛出。
 *
 * 不能因为一次请求断网就把全局切到 demo：那会让后续写接口直接返回本地
 * 假对象，界面看起来「保存成功」，实际既没写库也没有把失败告诉用户。
 * 是否进入演示模式只能由用户选择或启动时探活决定，不能由单次请求触发。
 */
export async function withDemo<T>(run: () => Promise<T>, fallback: () => T): Promise<T> {
  if (dataMode.value === 'demo') return fallback()
  return run()
}

/** 探测后端是否可用。
 *
 * 不能只看 fetch 有没有抛异常：预览服务器会把 `/api/*` 当成普通路径返回
 * 一个 404 HTML，fetch 是成功的。所以判据是「HTTP 层有服务端语义」——
 * 200/401/403 都算活着，404 与 5xx 一律当作不可用。
 */
export async function probeBackend(): Promise<boolean> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 2500)
  try {
    const res = await fetch('/api/v1/ping', {
      credentials: 'include',
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    })
    // 静态服务器可能对任意路径回 200 + HTML（SPA 回退），所以还要看类型。
    const json = (res.headers.get('content-type') ?? '').includes('json')
    return json && res.status === 200
  } catch {
    return false
  } finally {
    clearTimeout(timer)
  }
}

export function setDataMode(mode: 'live' | 'demo'): void {
  dataMode.value = mode
}

export const ws = (id: string) => `/workspaces/${id}`

export const demoEvidence = demo.demoEvidence

export const demoIdentity = { user: demo.demoUser, workspaces: demo.demoWorkspaces }
