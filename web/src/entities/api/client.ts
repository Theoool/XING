import createClient from 'openapi-fetch'

import { ApiError } from '@/api/client'
import type { paths } from './schema'

/** Typed client for the FastAPI OpenAPI surface.
 * Generated paths already include `/api/v1`, so the browser origin is the base.
 */
export const api = createClient<paths>({
  baseUrl: '',
  credentials: 'include',
})

export async function unwrap<T>(
  result: { data?: T; error?: unknown; response: Response },
): Promise<T> {
  if (result.error) {
    const error = result.error as { code?: string; detail?: string; title?: string; details?: unknown }
    throw new ApiError(
      result.response.status,
      error.code ?? `HTTP_${result.response.status}`,
      error.detail ?? error.title ?? `请求失败（${result.response.status}）`,
      error.details,
    )
  }
  return result.data as T
}

export async function waitForTask(
  workspaceId: string,
  taskId: string,
  timeoutMs = 15 * 60 * 1000,
): Promise<Record<string, unknown>> {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    const task = await unwrap(
      await api.GET('/api/v1/workspaces/{workspace_id}/tasks/{task_id}', {
        params: { path: { workspace_id: workspaceId, task_id: taskId } },
      }),
    )
    if (task.status === 'SUCCEEDED') return (task.output ?? {}) as Record<string, unknown>
    if (task.status === 'FAILED' || task.status === 'CANCELLED') {
      const error = task.error as { message?: string } | null
      throw new ApiError(409, 'TASK_FAILED', error?.message ?? '任务失败')
    }
    await new Promise((resolve) => setTimeout(resolve, 1200))
  }
  throw new ApiError(408, 'TASK_TIMEOUT', '任务等待超时')
}
