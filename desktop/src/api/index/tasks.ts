import { ApiError, http } from '../client'
import * as demo from '../demo'
import type { Task } from '../types'
import { dataMode, withDemo, ws } from './shared'

/* ── 任务 ─────────────────────────────────────────────────────── */

export async function fetchTasks(workspaceId: string): Promise<Task[]> {
  return withDemo(
    () => http.get<Task[]>(`${ws(workspaceId)}/tasks?limit=100`),
    () => demo.demoTasks,
  )
}

export async function getTask(workspaceId: string, taskId: string): Promise<Task> {
  return withDemo(
    () => http.get<Task>(`${ws(workspaceId)}/tasks/${taskId}`),
    () => demo.demoTasks[0],
  )
}

export interface TaskUpdateInput {
  priority?: number
  input?: Record<string, unknown>
  available_at?: string
  max_retries?: number
  assigned_agent?: string | null
}

export async function updateTask(
  workspaceId: string,
  taskId: string,
  payload: TaskUpdateInput,
): Promise<Task> {
  return withDemo(
    () => http.patch<Task>(`${ws(workspaceId)}/tasks/${taskId}`, payload),
    () => ({ ...demo.demoTasks[0], ...payload }),
  )
}

export async function deleteTask(workspaceId: string, taskId: string): Promise<void> {
  return withDemo(
    () => http.delete(`${ws(workspaceId)}/tasks/${taskId}`),
    () => undefined,
  )
}

export async function cancelTask(workspaceId: string, taskId: string): Promise<Task> {
  return withDemo(
    () => http.post<Task>(`${ws(workspaceId)}/tasks/${taskId}/cancel`, {}),
    () => demo.demoTasks[0],
  )
}

/** 按会话里某一版简报排一个写正文任务。
 *  ``brief_message_id`` 必须显式给：让用户确认的是「哪一版」这件事，
 *  不该由后端去猜会话的当前指针。 */
export async function enqueueDraft(
  workspaceId: string,
  conversationId: string,
  payload: { brief_message_id: string; content_type?: string; title?: string },
): Promise<{ task_id: string; dedup_key?: string | null }> {
  return withDemo(
    () =>
      http.post<{ task_id: string; dedup_key?: string | null }>(
        `${ws(workspaceId)}/conversations/${conversationId}/drafts`,
        payload,
      ),
    () => ({ task_id: `demo-task-${Date.now()}` }),
  )
}

/** 轮询一个异步任务直到终态。
 *  只给「用户正在看着的」任务用；后台任务走任务中心，不该在这里空转。
 *
 *  演示模式没有 worker，返回的永远是同一行样例，硬等下去只会超时，
 *  所以直接给一个「跑完了」的结果 —— 演示要展示的是流程，不是排队。 */
export async function waitForTask(
  workspaceId: string,
  taskId: string,
  onTick?: (task: Task) => void,
  intervalMs = 1200,
  timeoutMs = 120_000,
): Promise<Task> {
  if (dataMode.value === 'demo') {
    const fake: Task = { ...demo.demoTasks[0], id: taskId, status: 'SUCCEEDED' }
    onTick?.(fake)
    await new Promise((r) => setTimeout(r, 900))
    return fake
  }
  const started = Date.now()
  for (;;) {
    const task = await getTask(workspaceId, taskId)
    onTick?.(task)
    if (['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(task.status)) return task
    if (Date.now() - started > timeoutMs) {
      throw new ApiError(408, 'TIMEOUT', '任务超时，已停止等待')
    }
    await new Promise((r) => setTimeout(r, intervalMs))
  }
}
