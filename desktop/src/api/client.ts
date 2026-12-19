/** HTTP 客户端。
 *
 * 后端错误是 RFC 9457 problem+json（`{code, detail, status, details}`）。
 * 界面只处理 `err.code` 与 `err.message`，不各自判断 response.ok。
 *
 * 桌面端有两种运行方式：主进程内置服务器代理（同源），或浏览器里直连。
 * 两种都是相对路径 `/api/v1`，所以这里不需要知道 base 从哪来。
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

  /** 后端没起、端口不通 —— 与「后端说不行」必须区分开。 */
  get offline(): boolean {
    return this.code === 'NETWORK_ERROR' || this.status === 0
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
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
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务', cause)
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
    throw new ApiError(
      response.status,
      problem.code ?? `HTTP_${response.status}`,
      problem.detail ?? problem.title ?? `请求失败（${response.status}）`,
      problem.details,
    )
  }

  return payload as T
}

export const http = {
  get: <T>(path: string) => request<T>(path),
  text: (path: string) => requestText(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined }),
  patch: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PATCH', body: body ? JSON.stringify(body) : undefined }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PUT', body: body ? JSON.stringify(body) : undefined }),
  delete: <T = void>(path: string) => request<T>(path, { method: 'DELETE' }),
  upload: <T>(path: string, form: FormData) =>
    request<T>(path, { method: 'POST', body: form }),
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return '未知错误'
}

/** 422 校验错误的逐字段说明（`details.fields[].message`）。 */
export function errorFieldMessages(error: unknown): string[] {
  if (!(error instanceof ApiError)) return []
  const details = error.details as { fields?: unknown } | null | undefined
  const fields = details?.fields
  if (!Array.isArray(fields)) return []
  const out: string[] = []
  for (const entry of fields) {
    if (entry && typeof entry === 'object') {
      const message = (entry as { message?: unknown }).message
      if (typeof message === 'string' && message.trim()) out.push(message.trim())
    }
  }
  return out
}

/** 给人看的错误文案：message + 422 的逐字段说明。 */
export function describeError(error: unknown): string {
  const base = errorMessage(error)
  const fields = errorFieldMessages(error)
  return fields.length ? `${base}：${fields.join('；')}` : base
}


/** 读取文本响应（公众号 HTML 预览）。错误仍按 problem+json 解析。 */
async function requestText(path: string): Promise<string> {
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      credentials: 'include',
      headers: { Accept: 'text/html, text/plain;q=0.9, */*;q=0.8' },
    })
  } catch (cause) {
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务', cause)
  }
  const text = await response.text()
  if (!response.ok) {
    let problem: { code?: string; detail?: string; title?: string; details?: unknown } = {}
    try {
      problem = text ? JSON.parse(text) : {}
    } catch {
      problem = { detail: text }
    }
    throw new ApiError(
      response.status,
      problem.code ?? `HTTP_${response.status}`,
      problem.detail ?? problem.title ?? `请求失败（${response.status}）`,
      problem.details,
    )
  }
  return text
}

/** 下载二进制响应（导出 Markdown / ZIP）。错误仍按 problem+json 解析。 */
export async function downloadRequest(
  path: string,
): Promise<{ blob: Blob; filename: string }> {
  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, {
      credentials: 'include',
      headers: { Accept: '*/*' },
    })
  } catch (cause) {
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务', cause)
  }

  if (!response.ok) {
    const text = await response.text()
    let problem: { code?: string; detail?: string; title?: string; details?: unknown } = {}
    try {
      problem = text ? JSON.parse(text) : {}
    } catch {
      problem = { detail: text }
    }
    throw new ApiError(
      response.status,
      problem.code ?? `HTTP_${response.status}`,
      problem.detail ?? problem.title ?? `下载失败（${response.status}）`,
      problem.details,
    )
  }

  const disposition = response.headers.get('content-disposition') ?? ''
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
  const plain = /filename="?([^";]+)"?/i.exec(disposition)
  const filename = utf8
    ? decodeURIComponent(utf8[1])
    : plain?.[1] ?? 'xing-export'

  return { blob: await response.blob(), filename }
}
