import { http } from './client'
import { withDemo, ws } from './index'

export interface Conversation {
  id: string
  content_id: string | null
  topic_id: string | null
  kind: string
  scope_type: string | null
  scope_id: string | null
  title: string | null
  status: string
  current_brief_message_id: string | null
  created_at: string
  updated_at: string
}

export interface ConversationMessage {
  id: string
  role: string
  kind: string
  content: string
  metadata: Record<string, unknown>
  task_id: string | null
  created_at: string
}

export interface ConversationDetail {
  conversation: Conversation
  messages: ConversationMessage[]
  has_more: boolean
  current_brief: Record<string, unknown> | null
}

export interface TaskRef {
  task_id: string
  dedup_key?: string | null
}

const now = () => new Date().toISOString()
const demoConversation: Conversation = {
  id: 'conv-demo-1',
  content_id: null,
  topic_id: null,
  kind: 'REVISE',
  scope_type: null,
  scope_id: null,
  title: '修订会话',
  status: 'OPEN',
  current_brief_message_id: null,
  created_at: now(),
  updated_at: now(),
}
const demoMessages: ConversationMessage[] = [
  { id: 'cm-demo-1', role: 'USER', kind: 'TEXT', content: '把开头改得更具体，保留所有引用。', metadata: {}, task_id: null, created_at: now() },
  { id: 'cm-demo-2', role: 'ASSISTANT', kind: 'NOTICE', content: '演示模式：正式环境会给出修订建议。', metadata: {}, task_id: null, created_at: now() },
]

export async function listConversations(
  workspaceId: string,
  params: { content_id?: string; limit?: number } = {},
): Promise<Conversation[]> {
  const qs = new URLSearchParams()
  if (params.content_id) qs.set('content_id', params.content_id)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () => http.get<Conversation[]>(`${ws(workspaceId)}/conversations${qs.toString() ? `?${qs}` : ''}`),
    () => [demoConversation],
  )
}

export async function createConversation(
  workspaceId: string,
  payload: { title?: string; content_id?: string | null; topic_id?: string | null; kind?: string },
): Promise<Conversation> {
  return withDemo(
    () => http.post<Conversation>(`${ws(workspaceId)}/conversations`, payload),
    () => ({ ...demoConversation, id: `conv-local-${Date.now()}`, ...payload }),
  )
}

export async function getConversation(workspaceId: string, conversationId: string): Promise<ConversationDetail> {
  return withDemo(
    () => http.get<ConversationDetail>(`${ws(workspaceId)}/conversations/${conversationId}`),
    () => ({ conversation: demoConversation, messages: demoMessages, has_more: false, current_brief: null }),
  )
}

export async function sendConversationMessage(
  workspaceId: string,
  conversationId: string,
  payload: { content: string; segment_index?: number; segment_hash?: string; base_version?: number },
): Promise<ConversationMessage[]> {
  return withDemo(
    () => http.post<ConversationMessage[]>(`${ws(workspaceId)}/conversations/${conversationId}/messages`, payload),
    () => [
      { id: `cm-local-u-${Date.now()}`, role: 'USER', kind: 'TEXT', content: payload.content, metadata: {}, task_id: null, created_at: now() },
      { id: `cm-local-a-${Date.now()}`, role: 'ASSISTANT', kind: 'NOTICE', content: '演示模式：已记录这条修订要求。', metadata: {}, task_id: null, created_at: now() },
    ],
  )
}

export async function rewriteSegment(
  workspaceId: string,
  conversationId: string,
  index: number,
  payload: { base_version: number; segment_index: number; segment_hash: string; instruction: string },
): Promise<TaskRef> {
  return withDemo(
    () => http.post<TaskRef>(`${ws(workspaceId)}/conversations/${conversationId}/segments/${index}/rewrite`, payload),
    () => ({ task_id: `demo-segment-${Date.now()}` }),
  )
}

export async function enqueueConversationBrief(
  workspaceId: string,
  conversationId: string,
  payload: { instruction?: string; content_type?: string },
): Promise<TaskRef> {
  return withDemo(
    () => http.post<TaskRef>(`${ws(workspaceId)}/conversations/${conversationId}/briefs`, payload),
    () => ({ task_id: `demo-brief-${Date.now()}` }),
  )
}

export async function enqueueConversationDraft(
  workspaceId: string,
  conversationId: string,
  payload: { brief_message_id?: string | null; content_type?: string; title?: string },
): Promise<TaskRef> {
  return withDemo(
    () => http.post<TaskRef>(`${ws(workspaceId)}/conversations/${conversationId}/drafts`, payload),
    () => ({ task_id: `demo-draft-${Date.now()}` }),
  )
}

export async function updateConversation(
  workspaceId: string,
  conversationId: string,
  payload: { title?: string; status?: 'OPEN' | 'ARCHIVED' },
): Promise<Conversation> {
  return withDemo(
    () => http.patch<Conversation>(`${ws(workspaceId)}/conversations/${conversationId}`, payload),
    () => ({ ...demoConversation, id: conversationId, ...payload }),
  )
}
