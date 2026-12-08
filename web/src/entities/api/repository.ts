import { api, unwrap } from './client'

export type Asset = {
  id: string
  title: string
  summary: string | null
  asset_type: string
  asset_kind: string
  status: string
  current_version_number: number
  updated_at: string
  current_version?: { version_number?: number; body: string; metadata: Record<string, unknown> } | null
}

export type Task = {
  id: string
  task_type: string
  status: string
  input: Record<string, unknown>
  output?: Record<string, unknown> | null
  error?: { message?: string } | null
  created_at: string
}

export async function listAssets(workspaceId: string, filters: { q?: string; asset_type?: string } = {}) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/assets', {
      params: {
        path: { workspace_id: workspaceId },
        query: { limit: 100, q: filters.q, asset_type: filters.asset_type },
      },
    }),
  ) as Promise<Asset[]>
}

export async function getAsset(workspaceId: string, assetId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/assets/{asset_id}', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
    }),
  ) as Promise<Asset>
}

export async function createAssetVersion(
  workspaceId: string,
  assetId: string,
  body: { body: string; title?: string; change_summary?: string },
) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
      body: body as never,
    }),
  ) as Promise<Asset>
}

export async function createCreativeSession(workspaceId: string, payload: {
  goal: string
  audience: string
  format: string
  source_asset_ids: string[]
}) {
  const created = await unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/creative/sessions', {
      params: { path: { workspace_id: workspaceId } },
      body: {
        goal: payload.goal,
        audience: payload.audience,
        format: payload.format,
        constraints: {},
        source_scope: { mode: 'ASSET', ids: payload.source_asset_ids },
      } as never,
    }),
  ) as { id: string }
  return created
}

export async function enqueueMine(workspaceId: string, sessionId: string) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/mine', {
      params: { path: { workspace_id: workspaceId, session_id: sessionId } },
      query: { force: false },
    }),
  ) as Promise<{ task_id: string }>
}

export async function enqueueIdeas(workspaceId: string, sessionId: string) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas/generate', {
      params: { path: { workspace_id: workspaceId, session_id: sessionId } },
      query: { force: false },
    }),
  ) as Promise<{ task_id: string }>
}

export async function listIdeas(workspaceId: string, sessionId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/creative/sessions/{session_id}/ideas', {
      params: { path: { workspace_id: workspaceId, session_id: sessionId } },
    }),
  ) as Promise<Array<Record<string, unknown>>>
}

export async function createArticleBrief(workspaceId: string, payload: {
  topic: string
  objective: string
  audience: string
  source_asset_ids: string[]
  instruction?: string
}) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/article-briefs', {
      params: { path: { workspace_id: workspaceId } },
      body: payload as never,
    }),
  ) as Promise<{ task_id: string }>
}

export async function createArticleDraft(
  workspaceId: string,
  payload: { brief_asset_id: string; instruction?: string; target_chars?: number },
) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/article-drafts', {
      params: { path: { workspace_id: workspaceId } },
      body: payload as never,
    }),
  ) as Promise<{ task_id: string }>
}

export async function generateVariant(workspaceId: string, assetId: string, payload: {
  skill_key: string
  asset_type: string
  instruction?: string
}) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants/generate', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
      body: payload as never,
    }),
  ) as Promise<{ task_id: string }>
}

export async function listVariants(workspaceId: string, assetId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/variants', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
    }),
  ) as Promise<Asset[]>
}

export async function listTasks(workspaceId: string, limit = 50) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/tasks', {
      params: { path: { workspace_id: workspaceId }, query: { limit } },
    }),
  ) as Promise<Task[]>
}

export async function getTask(workspaceId: string, taskId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/tasks/{task_id}', {
      params: { path: { workspace_id: workspaceId, task_id: taskId } },
    }),
  ) as Promise<Task>
}

export async function cancelTask(workspaceId: string, taskId: string) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/tasks/{task_id}/cancel', {
      params: { path: { workspace_id: workspaceId, task_id: taskId } },
    }),
  ) as Promise<Task>
}

export async function createAskConversation(
  workspaceId: string,
  payload: { scope_type: 'WORKSPACE' | 'ASSET'; scope_id?: string | null },
) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/ask/conversations', {
      params: { path: { workspace_id: workspaceId } },
      body: { title: null, ...payload } as never,
    }),
  ) as Promise<{ id: string }>
}

export async function sendAskMessage(workspaceId: string, conversationId: string, content: string) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages', {
      params: { path: { workspace_id: workspaceId, conversation_id: conversationId } },
      body: { content } as never,
    }),
  ) as Promise<{ assistant_message: { content: string; metadata?: Record<string, unknown> } }>
}

export async function updateBriefAsset(
  workspaceId: string,
  assetId: string,
  brief: Record<string, unknown>,
  changeSummary: string,
) {
  return unwrap(
    await api.PUT('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/brief', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
      body: { brief, change_summary: changeSummary } as never,
    }),
  ) as Promise<Asset>
}

export async function listHotTopics(workspaceId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/hot-topics', {
      params: { path: { workspace_id: workspaceId }, query: { limit: 20 } },
    }),
  ) as Promise<Array<Record<string, unknown>>>
}

export async function getCurrentProfile(workspaceId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/ip-profiles/current', {
      params: { path: { workspace_id: workspaceId } },
    }),
  ) as Promise<Record<string, unknown>>
}

export async function deriveProfile(workspaceId: string, assetIds?: string[]) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/ip-profiles/derive', {
      params: { path: { workspace_id: workspaceId } },
      body: { asset_ids: assetIds, change_summary: '从资产反推的草稿' } as never,
    }),
  ) as Promise<Record<string, unknown>>
}

export async function getOpinionMap(workspaceId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/ip-profiles/opinion-map', {
      params: { path: { workspace_id: workspaceId }, query: { limit: 100 } },
    }),
  ) as Promise<Array<Record<string, unknown>>>
}

export async function getStyleProfile(workspaceId: string, assetIds?: string[]) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/ip-profiles/style-profile', {
      params: { path: { workspace_id: workspaceId } },
      body: { asset_ids: assetIds } as never,
    }),
  ) as Promise<Record<string, unknown>>
}

export async function getFactCheck(workspaceId: string, assetId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/fact-check', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
    }),
  ) as Promise<{ asset_id: string; version: number; fact_check: Record<string, unknown> | null }>
}

export async function listAssetVersions(workspaceId: string, assetId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/versions', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
    }),
  ) as Promise<Array<Record<string, unknown>>>
}

export async function updateAssetMeta(
  workspaceId: string,
  assetId: string,
  body: { title?: string; summary?: string | null },
) {
  return unwrap(
    await api.PATCH('/api/v1/workspaces/{workspace_id}/assets/{asset_id}', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
      body: body as never,
    }),
  ) as Promise<Asset>
}

export async function listCollections(workspaceId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/collections', {
      params: { path: { workspace_id: workspaceId } },
    }),
  ) as Promise<Array<{ id: string; name: string; kind: string }>>
}

export async function addAssetToCollection(workspaceId: string, collectionId: string, assetId: string) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}', {
      params: { path: { workspace_id: workspaceId, collection_id: collectionId, content_id: assetId } },
    }),
  )
}

export async function removeAssetFromCollection(workspaceId: string, collectionId: string, assetId: string) {
  return unwrap(
    await api.DELETE('/api/v1/workspaces/{workspace_id}/collections/{collection_id}/items/{content_id}', {
      params: { path: { workspace_id: workspaceId, collection_id: collectionId, content_id: assetId } },
    }),
  )
}

export async function listAssetTags(workspaceId: string, assetId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
    }),
  ) as Promise<Array<{ id: string; dimension: string; name: string }>>
}

export async function listTags(workspaceId: string) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/taxonomy/tags', {
      params: { path: { workspace_id: workspaceId } },
    }),
  ) as Promise<Array<{ id: string; dimension: string; name: string }>>
}

export async function setAssetTags(workspaceId: string, assetId: string, tagIds: string[]) {
  return unwrap(
    await api.PUT('/api/v1/workspaces/{workspace_id}/assets/{asset_id}/tags', {
      params: { path: { workspace_id: workspaceId, asset_id: assetId } },
      body: { tag_ids: tagIds } as never,
    }),
  ) as Promise<Array<{ id: string; dimension: string; name: string }>>
}

// ---------------------------------------------------------------- 风格档案
// voice 是版本化对象：GET 返回当前指针，POST rebuild 只排任务；PENDING
// 反馈要人确认后才算「学进去」。这里的类型故意不跟 fingerprint 逐字段对齐，
// 形状由后端 `_meta.schema` 决定，前端只按需读取展示字段。

export type VoiceExemplar = { role: string; text: string; char_count: number }

export type VoiceDetail = {
  exists: boolean
  kind: string
  content_type: string
  version_number: number
  confidence: number
  sample_count: number
  fingerprint: Record<string, unknown>
  rules: Record<string, unknown>
  exemplars: VoiceExemplar[]
  locked_fields: string[]
  pending_feedback: number
}

export type VoicePreview = {
  text: string | null
  version_number: number
  confidence: number
}

export type VoiceFeedbackEvent = {
  id: string
  origin: string
  edit_type: string
  scope: string
  signal: string
  before_text: string | null
  after_text: string | null
  confidence: number
  status: string
  created_at: string
}

export type VoiceEvaluateResult = {
  verdict: 'IN_ENVELOPE' | 'DRIFTED' | 'UNKNOWN'
  reason?: string | null
  distance?: number | null
  percentile?: number | null
  envelope?: { p50: number | null; p90: number | null; docs: number | null } | null
  issues: Array<{ type: string; severity: string; description: string }>
  version_number?: number
  reference_docs?: number
}

export async function getVoice(
  workspaceId: string,
  kind: 'BODY' | 'TITLE' = 'BODY',
  contentType = 'GENERAL',
) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/voice', {
      params: {
        path: { workspace_id: workspaceId },
        query: { kind, content_type: contentType },
      },
    }),
  ) as Promise<VoiceDetail>
}

export async function getVoicePreview(
  workspaceId: string,
  kind: 'BODY' | 'TITLE' = 'BODY',
  contentType = 'GENERAL',
) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/voice/preview', {
      params: {
        path: { workspace_id: workspaceId },
        query: { kind, content_type: contentType },
      },
    }),
  ) as Promise<VoicePreview>
}

export async function rebuildVoice(
  workspaceId: string,
  payload: { kind?: 'BODY' | 'TITLE'; content_type?: string } = {},
) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/voice/rebuild', {
      params: { path: { workspace_id: workspaceId } },
      body: payload as never,
    }),
  ) as Promise<{ task_id: string; dedup_key: string | null }>
}

export async function listVoiceFeedback(
  workspaceId: string,
  status = 'PENDING',
  limit = 50,
) {
  return unwrap(
    await api.GET('/api/v1/workspaces/{workspace_id}/voice/feedback', {
      params: {
        path: { workspace_id: workspaceId },
        query: { status, limit },
      },
    }),
  ) as Promise<VoiceFeedbackEvent[]>
}

export async function resolveVoiceFeedback(
  workspaceId: string,
  eventId: string,
  action: 'CONSUME' | 'REJECT',
) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/voice/feedback/{event_id}/resolve', {
      params: { path: { workspace_id: workspaceId, event_id: eventId } },
      body: { action } as never,
    }),
  ) as Promise<VoiceFeedbackEvent>
}

export async function evaluateVoice(
  workspaceId: string,
  payload: { text?: string; content_id?: string; version_number?: number; content_type?: string },
) {
  return unwrap(
    await api.POST('/api/v1/workspaces/{workspace_id}/voice/evaluate', {
      params: { path: { workspace_id: workspaceId } },
      body: payload as never,
    }),
  ) as unknown as Promise<VoiceEvaluateResult>
}
