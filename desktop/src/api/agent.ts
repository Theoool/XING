import { http } from './client'
import { ws } from './index'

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

export interface AgentSendOut {
  user_message: AgentMessage
  assistant_message: AgentMessage
  run_id: string | null
  intent: string
  steps: number
  citations: Array<{ type: string; id: string; label?: string }>
}

export type AgentMode = 'read' | 'act'

export async function listAgentConversations(workspaceId: string, limit = 50) {
  return http.get<AgentConversation[]>(`${ws(workspaceId)}/agent/conversations?limit=${limit}`)
}

export async function createAgentConversation(workspaceId: string, title?: string) {
  return http.post<AgentConversation>(`${ws(workspaceId)}/agent/conversations`, {
    title: title || null,
  })
}

export async function getAgentConversation(workspaceId: string, conversationId: string) {
  return http.get<AgentConversationDetail>(
    `${ws(workspaceId)}/agent/conversations/${conversationId}`,
  )
}

export async function sendAgentMessage(
  workspaceId: string,
  conversationId: string,
  content: string,
  mode: AgentMode,
) {
  return http.post<AgentSendOut>(
    `${ws(workspaceId)}/agent/conversations/${conversationId}/messages`,
    { content, mode },
  )
}

const BASE = import.meta.env.VITE_API_BASE ?? '/api/v1'

export async function streamAgentMessage(
  workspaceId: string,
  conversationId: string,
  content: string,
  mode: AgentMode,
  onEvent: (event: Record<string, unknown>) => void,
): Promise<void> {
  const response = await fetch(
    `${BASE}${ws(workspaceId)}/agent/conversations/${conversationId}/messages/stream`,
    {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
      body: JSON.stringify({ content, mode }),
    },
  )
  if (!response.ok || !response.body) {
    throw new Error(`Agent 流式请求失败（${response.status}）`)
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
      const line = block
        .split('\n')
        .find((row) => row.startsWith('data: '))
      if (!line) continue
      try {
        onEvent(JSON.parse(line.slice(6)) as Record<string, unknown>)
      } catch {
        // Ignore malformed keep-alive frames.
      }
    }
  }
}
