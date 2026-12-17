import { ApiError, http } from './client'
import * as demo from './demo'
import { dataMode, isDemo, withDemo, ws } from './index'
import { API_BASE, streamDemoText, streamPostSSE } from './stream'
import type { Asset } from './types'

export interface AskCitation {
  n: number
  source_type: 'CONTENT' | 'KNOWLEDGE'
  source_id: string
  title: string
  snippet: string
  chunk_id: string
  score: number
}

export interface AskConversation {
  id: string
  content_id: string | null
  topic_id: string | null
  kind: string
  scope_type: 'WORKSPACE' | 'ASSET' | null
  scope_id: string | null
  title: string | null
  status: string
  current_brief_message_id: string | null
  created_at: string
  updated_at: string
}

export interface AskMessage {
  id: string
  role: 'USER' | 'ASSISTANT' | string
  kind: string
  content: string
  metadata: Record<string, unknown> & { citations?: AskCitation[] }
  task_id: string | null
  created_at: string
}

export interface AskConversationDetail {
  conversation: AskConversation
  messages: AskMessage[]
  has_more: boolean
  current_brief: Record<string, unknown> | null
}

export interface AskSendOut {
  user_message: AskMessage
  assistant_message: AskMessage
}

const now = () => new Date().toISOString()
const demoConversations: AskConversation[] = [
  {
    id: 'ask-demo-1',
    content_id: null,
    topic_id: null,
    kind: 'ASK',
    scope_type: 'WORKSPACE',
    scope_id: null,
    title: '可撤销性与 AI 采用率',
    status: 'OPEN',
    current_brief_message_id: null,
    created_at: now(),
    updated_at: now(),
  },
]
const demoMessages: AskMessage[] = [
  {
    id: 'msg-demo-1',
    role: 'USER',
    kind: 'TEXT',
    content: '我的资产里，关于 AI 功能采用率的主要判断是什么？',
    metadata: {},
    task_id: null,
    created_at: now(),
  },
  {
    id: 'msg-demo-2',
    role: 'ASSISTANT',
    kind: 'ANSWER',
    content:
      '你的资产集中在三个判断：准确率提升并不是采用率的主要瓶颈；用户更在意错误发生后能否挽回；内容系统的建设顺序应当先检索后生成。\n\n[1] 来自《为什么你的 AI 功能没人用》\n[2] 来自《可撤销比准确率更重要》',
    metadata: {
      citations: [
        { n: 1, source_type: 'CONTENT', source_id: demo.demoAssets[0].id, title: demo.demoAssets[0].title, snippet: '周活跃使用率中位数只有 6.8%。', chunk_id: 'demo-chunk-1', score: 0.031 },
        { n: 2, source_type: 'CONTENT', source_id: demo.demoAssets[1].id, title: demo.demoAssets[1].title, snippet: '用户不是不信任模型，是不信任自己无法挽回。', chunk_id: 'demo-chunk-2', score: 0.029 },
      ],
    },
    task_id: null,
    created_at: now(),
  },
]

export async function listAskConversations(workspaceId: string, limit = 50): Promise<AskConversation[]> {
  return withDemo(
    () => http.get<AskConversation[]>(`${ws(workspaceId)}/ask/conversations?limit=${limit}`),
    () => [...demoConversations],
  )
}

export async function createAskConversation(
  workspaceId: string,
  payload: { title?: string; scope_type?: 'WORKSPACE' | 'ASSET'; scope_id?: string | null },
): Promise<AskConversation> {
  return withDemo(
    () => http.post<AskConversation>(`${ws(workspaceId)}/ask/conversations`, {
      title: payload.title || null,
      scope_type: payload.scope_type ?? 'WORKSPACE',
      scope_id: payload.scope_type === 'ASSET' ? payload.scope_id : null,
    }),
    () => {
      const created: AskConversation = {
        ...demoConversations[0],
        id: `ask-local-${Date.now()}`,
        title: payload.title || '新的问答',
        scope_type: payload.scope_type ?? 'WORKSPACE',
        scope_id: payload.scope_id ?? null,
        created_at: now(),
        updated_at: now(),
      }
      demoConversations.unshift(created)
      return created
    },
  )
}

export async function getAskConversation(
  workspaceId: string,
  conversationId: string,
): Promise<AskConversationDetail> {
  return withDemo(
    () => http.get<AskConversationDetail>(`${ws(workspaceId)}/ask/conversations/${conversationId}`),
    () => ({
      conversation: demoConversations.find((c) => c.id === conversationId) ?? demoConversations[0],
      messages: [...demoMessages],
      has_more: false,
      current_brief: null,
    }),
  )
}

export async function sendAskMessage(
  workspaceId: string,
  conversationId: string,
  content: string,
): Promise<AskSendOut> {
  return withDemo(
    () => http.post<AskSendOut>(`${ws(workspaceId)}/ask/conversations/${conversationId}/messages`, { content }),
    () => {
      const user: AskMessage = {
        id: `msg-local-u-${Date.now()}`,
        role: 'USER',
        kind: 'TEXT',
        content,
        metadata: {},
        task_id: null,
        created_at: now(),
      }
      const assistant: AskMessage = {
        id: `msg-local-a-${Date.now()}`,
        role: 'ASSISTANT',
        kind: 'ANSWER',
        content:
          '这是演示回答：正式环境会先检索工作区资产与知识条目，再按引用生成回答。\n\n[1] 来自《为什么你的 AI 功能没人用》',
        metadata: {
          citations: [
            { n: 1, source_type: 'CONTENT', source_id: demo.demoAssets[0].id, title: demo.demoAssets[0].title, snippet: '演示引用片段。', chunk_id: 'demo-chunk-1', score: 0.03 },
          ],
        },
        task_id: null,
        created_at: now(),
      }
      demoMessages.push(user, assistant)
      return { user_message: user, assistant_message: assistant }
    },
  )
}

export interface AskStreamHandlers {
  onCitations?: (citations: AskCitation[]) => void
  onDelta?: (text: string) => void
  onDone?: (out: AskSendOut) => void
  onError?: (message: string) => void
}

function buildDemoAskOut(content: string): AskSendOut {
  const user: AskMessage = {
    id: `msg-local-u-${Date.now()}`,
    role: 'USER',
    kind: 'TEXT',
    content,
    metadata: {},
    task_id: null,
    created_at: now(),
  }
  const assistant: AskMessage = {
    id: `msg-local-a-${Date.now()}`,
    role: 'ASSISTANT',
    kind: 'ANSWER',
    content:
      '这是演示回答：正式环境会先检索工作区资产与知识条目，再按引用生成回答。\n\n[1] 来自《为什么你的 AI 功能没人用》',
    metadata: {
      citations: [
        { n: 1, source_type: 'CONTENT', source_id: demo.demoAssets[0].id, title: demo.demoAssets[0].title, snippet: '演示引用片段。', chunk_id: 'demo-chunk-1', score: 0.03 },
      ],
    },
    task_id: null,
    created_at: now(),
  }
  demoMessages.push(user, assistant)
  return { user_message: user, assistant_message: assistant }
}

async function streamDemoAsk(
  content: string,
  handlers: AskStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const out = buildDemoAskOut(content)
  handlers.onCitations?.(out.assistant_message.metadata.citations ?? [])
  await streamDemoText(out.assistant_message.content, (chunk) => handlers.onDelta?.(chunk), signal)
  if (!signal?.aborted) handlers.onDone?.(out)
}

/** 流式 ASK：SSE 事件为 `citations → delta* → done`（失败时 `error`）。
 *  与 `sendAskMessage` 走同一条后端链路，只是中间结果边生成边回。 */
export async function streamAskMessage(
  workspaceId: string,
  conversationId: string,
  content: string,
  handlers: AskStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  if (isDemo.value) {
    await streamDemoAsk(content, handlers, signal)
    return
  }
  try {
    await streamPostSSE(
      `${API_BASE}${ws(workspaceId)}/ask/conversations/${conversationId}/messages/stream`,
      { content },
      (event) => {
        const type = String(event.type)
        if (type === 'citations') {
          handlers.onCitations?.((event.citations ?? []) as AskCitation[])
        } else if (type === 'delta') {
          handlers.onDelta?.(String(event.text ?? ''))
        } else if (type === 'done') {
          handlers.onDone?.({
            user_message: event.user_message as AskMessage,
            assistant_message: event.assistant_message as AskMessage,
          })
        } else if (type === 'error') {
          handlers.onError?.(String(event.message ?? '问答失败'))
        }
      },
      signal,
    )
  } catch (error) {
    if (error instanceof ApiError && error.offline && !signal?.aborted) {
      dataMode.value = 'demo'
      await streamDemoAsk(content, handlers, signal)
      return
    }
    throw error
  }
}

export async function saveAskAnswerAsAsset(
  workspaceId: string,
  conversationId: string,
  messageId: string,
): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/ask/conversations/${conversationId}/messages/${messageId}/save-as-asset`, {}),
    () => ({ ...demo.demoAssets[0], id: `a-local-ask-${Date.now()}`, title: '问答回答', status: 'DRAFT' }),
  )
}
