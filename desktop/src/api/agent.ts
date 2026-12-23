import { http } from './client'
import { isDemo, withDemo, ws } from './index'
import { API_BASE, streamDemoText, streamPostSSE } from './stream'

export interface AgentConversation {
  id: string
  kind: string
  title: string | null
  status: string
  created_at: string
  updated_at: string
}

export interface AgentMessage {
  id: string
  role: string
  kind: string
  content: string
  metadata: Record<string, unknown>
  task_id: string | null
  created_at: string
}

export interface AgentConversationDetail {
  conversation: AgentConversation
  messages: AgentMessage[]
  has_more: boolean
}

export type AgentMode = 'read' | 'act'

/** 审批载荷：图挂在写工具闸门时的待确认调用（`approval_request` 事件 / 恢复返回的 pending）。 */
export interface AgentApprovalPending {
  run_id?: string
  calls?: { tool: string; args?: Record<string, unknown> }[]
  question?: string
}

export interface AgentResumeResult {
  run_id: string
  approved: boolean
  status: 'COMPLETED' | 'PENDING'
  answer: string | null
  citations: Record<string, string>[]
  pending: AgentApprovalPending | null
}

const now = () => new Date().toISOString()
const demoConversations: AgentConversation[] = []
const demoMessages: Record<string, AgentMessage[]> = {}

export async function listAgentConversations(workspaceId: string, limit = 50) {
  return withDemo(
    () => http.get<AgentConversation[]>(`${ws(workspaceId)}/agent/conversations?limit=${limit}`),
    // 返回副本：视图会把它当本地列表改（unshift / 替换），共享同一个数组
    // 会让「新建对话」既进 store 又被视图再插一遍。
    () => [...demoConversations],
  )
}

export async function createAgentConversation(workspaceId: string, title?: string) {
  return withDemo(
    () =>
      http.post<AgentConversation>(`${ws(workspaceId)}/agent/conversations`, {
        title: title || null,
      }),
    () => {
      const created: AgentConversation = {
        id: `agent-local-${Date.now()}`,
        kind: 'AGENT',
        title: title || null,
        status: 'OPEN',
        created_at: now(),
        updated_at: now(),
      }
      demoConversations.unshift(created)
      demoMessages[created.id] = []
      return created
    },
  )
}

export async function getAgentConversation(workspaceId: string, conversationId: string) {
  return withDemo(
    () =>
      http.get<AgentConversationDetail>(
        `${ws(workspaceId)}/agent/conversations/${conversationId}`,
      ),
    () => ({
      conversation:
        demoConversations.find((c) => c.id === conversationId) ?? demoConversations[0],
      messages: [...(demoMessages[conversationId] ?? [])],
      has_more: false,
    }),
  )
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

async function streamDemoAgentMessage(
  conversationId: string,
  content: string,
  onEvent: (event: Record<string, unknown>) => void,
  signal?: AbortSignal,
): Promise<void> {
  onEvent({ type: 'intent', intent: 'LOOKUP', confidence: 0.9 })
  await sleep(140)
  if (signal?.aborted) return
  onEvent({ type: 'tool', tool: 'content.search', status: 'running' })
  await sleep(420)
  if (signal?.aborted) return
  onEvent({ type: 'tool_result', tool: 'content.search', ok: true, citations: 1 })

  const answer =
    '（演示模式）正式环境里，我会先读今天的工作、任务、审批与记忆，再决定要不要调用工具。\n\n' +
    '这条回答是模拟流式输出，不会写入后端，也不会产生费用。'
  await streamDemoText(answer, (chunk) => onEvent({ type: 'delta', text: chunk }), signal)
  if (signal?.aborted) return
  onEvent({ type: 'answer', text: answer, citations: [] })

  const msgs = demoMessages[conversationId] ?? (demoMessages[conversationId] = [])
  const user: AgentMessage = {
    id: `agent-u-${Date.now()}`,
    role: 'user',
    kind: 'TEXT',
    content,
    metadata: {},
    task_id: null,
    created_at: now(),
  }
  const assistant: AgentMessage = {
    id: `agent-a-${Date.now()}`,
    role: 'assistant',
    kind: 'TEXT',
    content: answer,
    metadata: { citations: [] },
    task_id: null,
    created_at: now(),
  }
  msgs.push(user, assistant)
  const conv = demoConversations.find((c) => c.id === conversationId)
  if (conv) {
    conv.updated_at = now()
    if (!conv.title) conv.title = content.slice(0, 30)
  }
  onEvent({ type: 'done', run_id: null, intent: 'LOOKUP', steps: 1, message: assistant })
}

/** 批准 / 拒绝一次挂起的写操作（`POST /agent/runs/{run_id}/resume`）。
 *  `COMPLETED` → 这一轮落库（刷新会话即可看到答案与块）；`PENDING` → 又停在下一个闸门，`pending` 带新载荷。 */
export async function resumeAgentRun(workspaceId: string, runId: string, approved: boolean) {
  return withDemo(
    () => http.post<AgentResumeResult>(`${ws(workspaceId)}/agent/runs/${runId}/resume`, { approved }),
    () =>
      ({
        run_id: runId,
        approved,
        status: 'COMPLETED',
        answer: null,
        citations: [],
        pending: null,
      }) as AgentResumeResult,
  )
}

export async function streamAgentMessage(
  workspaceId: string,
  conversationId: string,
  content: string,
  mode: AgentMode,
  onEvent: (event: Record<string, unknown>) => void,
  signal?: AbortSignal,
): Promise<void> {
  if (isDemo.value) {
    await streamDemoAgentMessage(conversationId, content, onEvent, signal)
    return
  }
  await streamPostSSE(
    `${API_BASE}${ws(workspaceId)}/agent/conversations/${conversationId}/messages/stream`,
    { content, mode },
    onEvent,
    signal,
  )
}
