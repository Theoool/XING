/** HTTP 客户端。
 *
 * 后端错误是 RFC 9457 problem+json（``{code, detail, status, details}``），
 * 这里统一转成 ApiError，界面只处理 ``err.code`` 与 ``err.message``，
 * 不再各自判断 response.ok。
 */

const BASE = import.meta.env.VITE_API_BASE ?? '/api/v1'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly details: unknown

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

type Body = unknown

/** 401 的统一出口。
 *
 * 认证靠 HttpOnly Cookie，前端拿不到 token，也就不可能「自己判断是否登录」。
 * 唯一可靠的信号是服务端返回 401 —— 由这里统一通知 auth store，避免每个页面
 * 各写一遍 catch。
 *
 * 登录/注册/找回密码这些接口的 401 是业务错误（密码错），不该触发跳转，
 * 所以按路径前缀排除。
 */
let onUnauthorized: (() => void) | null = null

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      // 会话是 Cookie：不带上它，每个请求都等于未登录。
      credentials: 'include',
      headers: {
        Accept: 'application/json',
        ...(init.body && !(init.body instanceof FormData)
          ? { 'Content-Type': 'application/json' }
          : {}),
        ...init.headers,
      },
    })
  } catch (cause) {
    // 网络层失败（后端没起、代理断开）与业务错误必须能区分：
    // 前者提示「检查后端」，后者提示用户改输入。
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端，请确认 API 已在 8000 端口运行', cause)
  }

  if (response.status === 204) return undefined as T

  const text = await response.text()
  let payload: unknown = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = text
    }
  }

  if (!response.ok) {
    const problem = (payload ?? {}) as {
      code?: string
      detail?: string
      title?: string
      details?: unknown
    }
    const code = problem.code ?? `HTTP_${response.status}`
    if (response.status === 401 && !path.startsWith('/auth/')) {
      onUnauthorized?.()
    }
    throw new ApiError(
      response.status,
      code,
      problem.detail ?? problem.title ?? `请求失败（${response.status}）`,
      problem.details,
    )
  }

  return payload as T
}

export const http = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: Body) =>
    request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined }),
  patch: <T>(path: string, body?: Body) =>
    request<T>(path, { method: 'PATCH', body: body ? JSON.stringify(body) : undefined }),
  put: <T>(path: string, body?: Body) =>
    request<T>(path, { method: 'PUT', body: body ? JSON.stringify(body) : undefined }),
  /** 204 在这里返回 undefined，调用方按 `void` 用。 */
  delete: <T = void>(path: string) => request<T>(path, { method: 'DELETE' }),
  upload: <T>(path: string, form: FormData) =>
    request<T>(path, { method: 'POST', body: form }),
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return '未知错误'
}
