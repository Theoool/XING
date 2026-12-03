/** 按域分组的接口。路径参数一律走 workspace_id —— 后端从路径取租户，
 * 不从 header 取，前端照抄这个约定就不会造出「header 与路径不一致」的越权。 */

import { http } from './client'
import type {
  Approval,
  AskSendOut,
  Asset,
  AssetCreate,
  AssetTag,
  AssetVariantCreate,
  Collection,
  ContentTag,
  AssetImportOut,
  AuthProviders,
  AuthSession,
  BriefDoc,
  AssetCommit,
  AssetTicket,
  ChainStatus,
  Content,
  ContentPillar,
  Conversation,
  ConversationDetail,
  ConversationKind,
  ConversationMessage,
  ContentVersion,
  ExternalEvent,
  IpProfile,
  KnowledgeAsset,
  KnowledgeItem,
  KnowledgeItemBrief,
  KnowledgeItemKind,
  IpProfileDetail,
  IpProfileFields,
  IpProfileVersionHistoryItem,
  Invite,
  InviteAccepted,
  InviteCreated,
  Me,
  Member,
  Page,
  QueueStatus,
  Strategy,
  StrategyVersionHistoryItem,
  Task,
  TaskRef,
  TaskTrace,
  Topic,
  TopicStatus,
  Workspace,
} from './types'

export const authApi = {
  me: () => http.get<Me>('/auth/me'),
  providers: () => http.get<AuthProviders>('/auth/providers'),
  register: (payload: {
    email: string
    password: string
    display_name: string
    workspace_name?: string
  }) => http.post<Me>('/auth/register', payload),
  login: (email: string, password: string, remember = false) =>
    http.post<Me>('/auth/login', { email, password, remember }),
  logout: () => http.post<void>('/auth/logout'),
  updateProfile: (changes: { display_name?: string; avatar_url?: string }) =>
    http.patch<Me>('/auth/me', changes),
  changePassword: (currentPassword: string | null, newPassword: string) =>
    http.post<void>('/auth/password', {
      current_password: currentPassword,
      new_password: newPassword,
    }),
  sessions: () => http.get<AuthSession[]>('/auth/sessions'),
  revokeSession: (id: string) => http.delete<void>(`/auth/sessions/${id}`),
  forgotPassword: (email: string) => http.post<void>('/auth/forgot-password', { email }),
  resetPassword: (token: string, newPassword: string) =>
    http.post<void>('/auth/reset-password', { token, new_password: newPassword }),
  verifyEmail: (token: string) => http.post<Me>('/auth/verify-email', { token }),
  resendVerification: () => http.post<void>('/auth/resend-verification'),
  /** GitHub 登录是整页跳转：拿不到 302 之后的事情，只能让浏览器自己走。 */
  githubLogin: () => {
    window.location.href = '/api/v1/auth/oauth/github/start'
  },
}

export const membersApi = {
  list: (ws: string) => http.get<Member[]>(`/workspaces/${ws}/members`),
  updateRole: (ws: string, userId: string, role: string) =>
    http.patch<void>(`/workspaces/${ws}/members/${userId}`, { role }),
  remove: (ws: string, userId: string) => http.delete<void>(`/workspaces/${ws}/members/${userId}`),
  transfer: (ws: string, userId: string) =>
    http.post<void>(`/workspaces/${ws}/members/${userId}/transfer-ownership`),
  invites: (ws: string) => http.get<Invite[]>(`/workspaces/${ws}/invites`),
  invite: (ws: string, email: string, role: string) =>
    http.post<InviteCreated>(`/workspaces/${ws}/invites`, { email, role }),
  revoke: (ws: string, inviteId: string) =>
    http.delete<void>(`/workspaces/${ws}/invites/${inviteId}`),
  accept: (token: string) => http.post<InviteAccepted>(`/invites/${token}/accept`),
}

export const workspacesApi = {
  list: () => http.get<Workspace[]>('/workspaces'),
  create: (name: string) => http.post<Workspace>('/workspaces', { name }),
}

/** 战略是版本化对象：没有「PUT 整条战略」，改配置只能新增一个版本。
 *
 * 所以这里刻意不提供 update —— 界面上「保存」= `addVersion`。 */
export const strategiesApi = {
  list: (ws: string) => http.get<Strategy[]>(`/workspaces/${ws}/strategies`),
  active: (ws: string) => http.get<Strategy>(`/workspaces/${ws}/strategy`),
  get: (ws: string, id: string) => http.get<Strategy>(`/workspaces/${ws}/strategies/${id}`),
  create: (ws: string, name: string, config: Record<string, unknown> = {}) =>
    http.post<Strategy>(`/workspaces/${ws}/strategies`, {
      name,
      strategy_config: config,
      change_summary: '界面创建',
    }),
  /** 只改名字。配置必须走 addVersion —— 否则历史版本会指向被改过的内容。 */
  rename: (ws: string, id: string, name: string) =>
    http.patch<Strategy>(`/workspaces/${ws}/strategies/${id}`, { name }),
  addVersion: (ws: string, id: string, config: Record<string, unknown>, summary: string) =>
    http.post<Strategy>(`/workspaces/${ws}/strategies/${id}/versions`, {
      strategy_config: config,
      change_summary: summary,
    }),
  versions: (ws: string, id: string, limit = 20) =>
    http.get<StrategyVersionHistoryItem[]>(
      `/workspaces/${ws}/strategies/${id}/versions?limit=${limit}`,
    ),
  activate: (ws: string, id: string) =>
    http.post<Strategy>(`/workspaces/${ws}/strategies/${id}/activate`),
}

/** IP 档案：一工作区一条，版本化。名字是「我是谁」，所以只有 PATCH 与新增版本。 */
export const ipProfilesApi = {
  current: (ws: string) => http.get<IpProfileDetail>(`/workspaces/${ws}/ip-profiles/current`),
  create: (ws: string, fields: Partial<IpProfileFields> & { display_name: string }) =>
    http.post<IpProfile>(`/workspaces/${ws}/ip-profiles`, fields),
  /** 只传改动的字段。服务端合并进当前快照后写新版本。 */
  patch: (ws: string, id: string, changes: Record<string, unknown>, summary: string) =>
    http.patch<IpProfile>(`/workspaces/${ws}/ip-profiles/${id}`, {
      ...changes,
      change_summary: summary,
    }),
  /** 整体替换成一份完整快照（「以某一版为底稿再提交」走它）。 */
  addVersion: (ws: string, id: string, snapshot: Record<string, unknown>, summary: string) =>
    http.post<IpProfile>(`/workspaces/${ws}/ip-profiles/${id}/versions`, {
      snapshot,
      change_summary: summary,
    }),
  versions: (ws: string, id: string, limit = 20) =>
    http.get<IpProfileVersionHistoryItem[]>(
      `/workspaces/${ws}/ip-profiles/${id}/versions?limit=${limit}`,
    ),
  pillars: (ws: string, id: string) =>
    http.get<ContentPillar[]>(`/workspaces/${ws}/ip-profiles/${id}/pillars`),
  addPillar: (ws: string, id: string, body: { name: string; description?: string | null; weight?: number }) =>
    http.post<ContentPillar>(`/workspaces/${ws}/ip-profiles/${id}/pillars`, body),
  updatePillar: (
    ws: string,
    id: string,
    pillarId: string,
    body: Partial<Pick<ContentPillar, 'name' | 'description' | 'weight' | 'status'>>,
  ) => http.patch<ContentPillar>(`/workspaces/${ws}/ip-profiles/${id}/pillars/${pillarId}`, body),
  /** 归档，不删行：历史选题的 fit_reason 还指着它的名字。 */
  archivePillar: (ws: string, id: string, pillarId: string) =>
    http.delete(`/workspaces/${ws}/ip-profiles/${id}/pillars/${pillarId}`),
}

export const topicsApi = {
  list: (ws: string, status?: TopicStatus, limit = 100) => {
    const query = new URLSearchParams({ limit: String(limit) })
    if (status) query.set('status', status)
    return http.get<Topic[]>(`/workspaces/${ws}/topics?${query}`)
  },
  get: (ws: string, id: string) => http.get<Topic>(`/workspaces/${ws}/topics/${id}`),
  select: (ws: string, id: string, rationale?: string) =>
    http.post<Topic>(`/workspaces/${ws}/topics/${id}/select`, {
      selected_option: null,
      rationale: rationale ?? null,
    }),
  reject: (ws: string, id: string, reason?: string) =>
    http.post<Topic>(`/workspaces/${ws}/topics/${id}/reject`, { reason: reason ?? null }),
}

export interface TaskCreateBody {
  task_type: string
  input?: Record<string, unknown>
  depends_on?: string[]
  assigned_agent?: string | null
  dedup_key?: string | null
  priority?: number
}

/** 链路状态由后端派生，前端只渲染。
 * 以前是拉任务列表再按 task_type + input.topic_id 找，任务一多就漏。 */
export const chainApi = {
  status: (ws: string, topicId: string) =>
    http.get<ChainStatus>(`/workspaces/${ws}/topics/${topicId}/chain`),
  retry: (ws: string, topicId: string, step: 'deepen' | 'write' | 'review') =>
    http.post<ChainStatus>(`/workspaces/${ws}/topics/${topicId}/chain/retry`, { step }),
}

export const tasksApi = {
  create: (ws: string, body: TaskCreateBody) => http.post<Task>(`/workspaces/${ws}/tasks`, body),
  list: (ws: string, limit = 50) =>
    http.get<Task[]>(`/workspaces/${ws}/tasks?limit=${limit}`),
  get: (ws: string, id: string) => http.get<Task>(`/workspaces/${ws}/tasks/${id}`),
  cancel: (ws: string, id: string, reason?: string) =>
    http.post<Task>(
      `/workspaces/${ws}/tasks/${id}/cancel${reason ? `?reason=${encodeURIComponent(reason)}` : ''}`,
    ),
  /** 取证轨迹：检索参数、回来的材料、模型每一步的原文。按需拉，不进轮询。 */
  trail: (ws: string, id: string) => http.get<TaskTrace>(`/workspaces/${ws}/tasks/${id}/trail`),
}

/** 队列状态：任务列表答不了「为什么它一直不动」，这条能。 */
export const queueApi = {
  status: (ws: string) => http.get<QueueStatus>(`/workspaces/${ws}/queue/status`),
}

/** 资产工作台接口。与旧 contents API 并存，服务新的内容库页面。 */
export const assetsApi = {
  list: (
    ws: string,
    params: {
      asset_type?: string
      asset_kind?: string
      status?: string
      collection_id?: string
      q?: string
      limit?: number
    } = {},
  ) => {
    const query = new URLSearchParams()
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== '') query.set(key, String(value))
    }
    const suffix = query.toString() ? `?${query.toString()}` : ''
    return http.get<Asset[]>(`/workspaces/${ws}/assets${suffix}`)
  },
  get: (ws: string, id: string) => http.get<Asset>(`/workspaces/${ws}/assets/${id}`),
  create: (ws: string, payload: AssetCreate) =>
    http.post<Asset>(`/workspaces/${ws}/assets`, payload),
  importText: (ws: string, payload: AssetCreate & { text: string }) =>
    http.post<AssetImportOut>(`/workspaces/${ws}/assets/import`, payload),
  importUrl: (ws: string, url: string) =>
    http.post<AssetImportOut>(`/workspaces/${ws}/assets/import-url`, { url }),
  importFile: (ws: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return http.upload<AssetImportOut>(`/workspaces/${ws}/assets/import-file`, form)
  },
  update: (ws: string, id: string, payload: Partial<AssetCreate>) =>
    http.patch<Asset>(`/workspaces/${ws}/assets/${id}`, payload),
  addVersion: (ws: string, id: string, body: string, changeSummary?: string) =>
    http.post<Asset>(`/workspaces/${ws}/assets/${id}/versions`, {
      body,
      change_summary: changeSummary ?? null,
    }),
  versions: (ws: string, id: string) =>
    http.get<ContentVersion[]>(`/workspaces/${ws}/assets/${id}/versions`),
  ready: (ws: string, id: string, note?: string) =>
    http.post<Asset>(`/workspaces/${ws}/assets/${id}/ready`, { note: note ?? null }),
  archive: (ws: string, id: string) =>
    http.post<Asset>(`/workspaces/${ws}/assets/${id}/archive`),
  restore: (ws: string, id: string) =>
    http.post<Asset>(`/workspaces/${ws}/assets/${id}/restore`),
  variants: (ws: string, id: string) =>
    http.get<Asset[]>(`/workspaces/${ws}/assets/${id}/variants`),
  createVariant: (ws: string, id: string, payload: AssetVariantCreate) =>
    http.post<Asset>(`/workspaces/${ws}/assets/${id}/variants`, payload),
}

/** ASK 对话：问内容、引用、保存为资产。 */
/** 标签词表与资产标签。 */
export const taxonomyApi = {
  list: (ws: string, dimension?: string) => {
    const suffix = dimension ? `?dimension=${encodeURIComponent(dimension)}` : ''
    return http.get<ContentTag[]>(`/workspaces/${ws}/taxonomy/tags${suffix}`)
  },
  create: (ws: string, payload: { dimension: string; name: string; description?: string | null }) =>
    http.post<ContentTag>(`/workspaces/${ws}/taxonomy/tags`, payload),
  assetTags: (ws: string, assetId: string) =>
    http.get<AssetTag[]>(`/workspaces/${ws}/assets/${assetId}/tags`),
  setAssetTags: (ws: string, assetId: string, tagIds: string[]) =>
    http.put<AssetTag[]>(`/workspaces/${ws}/assets/${assetId}/tags`, { tag_ids: tagIds }),
}

/** 集合。 */
export const collectionsApi = {
  list: (ws: string) => http.get<Collection[]>(`/workspaces/${ws}/collections`),
  create: (ws: string, payload: { name: string; description?: string | null; kind?: string }) =>
    http.post<Collection>(`/workspaces/${ws}/collections`, payload),
}

export const askApi = {
  create: (
    ws: string,
    payload: { title?: string; scope_type: 'WORKSPACE' | 'ASSET'; scope_id?: string | null },
  ) => http.post<Conversation>(`/workspaces/${ws}/ask/conversations`, payload),
  list: (ws: string) => http.get<Conversation[]>(`/workspaces/${ws}/ask/conversations`),
  get: (ws: string, id: string) =>
    http.get<ConversationDetail>(`/workspaces/${ws}/ask/conversations/${id}`),
  send: (ws: string, id: string, content: string) =>
    http.post<AskSendOut>(`/workspaces/${ws}/ask/conversations/${id}/messages`, { content }),
  saveAsAsset: (ws: string, conversationId: string, messageId: string) =>
    http.post<Asset>(
      `/workspaces/${ws}/ask/conversations/${conversationId}/messages/${messageId}/save-as-asset`,
    ),
}

export const contentsApi = {
  list: (ws: string, params: { topicId?: string; status?: string; limit?: number } = {}) => {
    const query = new URLSearchParams({ limit: String(params.limit ?? 50) })
    if (params.topicId) query.set('topic_id', params.topicId)
    if (params.status) query.set('status', params.status)
    return http.get<Content[]>(`/workspaces/${ws}/contents?${query}`)
  },
  get: (ws: string, id: string) => http.get<Content>(`/workspaces/${ws}/contents/${id}`),
  versions: (ws: string, id: string) =>
    http.get<ContentVersion[]>(`/workspaces/${ws}/contents/${id}/versions`),
  addVersion: (ws: string, id: string, body: string, changeSummary?: string) =>
    http.post<Content>(`/workspaces/${ws}/contents/${id}/versions`, {
      body,
      change_summary: changeSummary ?? null,
    }),
  approve: (ws: string, id: string, comment?: string) =>
    http.post<Content>(`/workspaces/${ws}/contents/${id}/approve`, { comment: comment ?? null }),
  reject: (ws: string, id: string, comment?: string) =>
    http.post<Content>(`/workspaces/${ws}/contents/${id}/reject`, { comment: comment ?? null }),
  /** 整篇改写：排任务，返回 task_id。产出新版本，旧版保留。 */
  revise: (ws: string, id: string, body: { instruction: string; base_version?: number }) =>
    http.post<{ task_id: string; dedup_key: string | null }>(
      `/workspaces/${ws}/contents/${id}/revise`,
      body,
    ),
  approvals: (ws: string, id: string) =>
    http.get<Approval[]>(`/workspaces/${ws}/contents/${id}/approvals`),
}

/** 知识库：上传是两段式（presign → PUT → commit），解析在后台。
 *
 * 这里刻意不封装「一步上传」：PUT 要带进度事件，而进度只有 XHR 有，
 * fetch 没有。上传动作留在页面里，这里只给三段各自的请求。 */
export const knowledgeApi = {
  assets: (ws: string) =>
    http.get<KnowledgeAsset[]>(`/workspaces/${ws}/knowledge/assets`),
  presign: (ws: string, body: { filename: string; size_bytes: number; mime: string }) =>
    http.post<AssetTicket>(`/workspaces/${ws}/knowledge/assets/presign`, body),
  commit: (ws: string, assetId: string) =>
    http.post<AssetCommit>(`/workspaces/${ws}/knowledge/assets/${assetId}/commit`),
  remove: (ws: string, assetId: string) =>
    http.delete(`/workspaces/${ws}/knowledge/assets/${assetId}`),
  importUrl: (ws: string, url: string) =>
    http.post<KnowledgeAsset>(`/workspaces/${ws}/knowledge/url`, { url }),
  items: (
    ws: string,
    params: { kind?: KnowledgeItemKind; confirmed?: boolean; assetId?: string; limit?: number } = {},
  ) => {
    const query = new URLSearchParams({ limit: String(params.limit ?? 50) })
    if (params.kind) query.set('kind', params.kind)
    if (params.confirmed !== undefined) query.set('confirmed', String(params.confirmed))
    if (params.assetId) query.set('asset_id', params.assetId)
    return http.get<KnowledgeItemBrief[]>(`/workspaces/${ws}/knowledge/items?${query}`)
  },
  item: (ws: string, itemId: string) =>
    http.get<KnowledgeItem>(`/workspaces/${ws}/knowledge/items/${itemId}`),
  updateItem: (
    ws: string,
    itemId: string,
    body: { kind?: KnowledgeItemKind; title?: string | null; confirmed?: boolean },
  ) => http.patch<KnowledgeItem>(`/workspaces/${ws}/knowledge/items/${itemId}`, body),
}

export const eventsApi = {
  get: (ws: string, id: string) => http.get<ExternalEvent>(`/workspaces/${ws}/events/${id}`),
}

/** 选题展开：真正的入口是一次任务创建。任务体自带评分排产，
 * 所以前端只提交这一个请求，后面的环节由后端接力。 */
export function expandTopics(
  ws: string,
  seed: { direction: string; count: number },
): Promise<Task> {
  return tasksApi.create(ws, {
    task_type: 'expand_topics',
    input: { seed_type: 'direction', direction: seed.direction, count: seed.count },
  })
}

export { http }
export type { Page }

/** 对话成稿：先谈清楚写什么，再写。
 *
 * 三条写路径都是「新增」而不是「更新」—— 改简报 = 插一条新的 BRIEF 消息
 * 并移动指针。所以这里没有 `updateBrief(id)`，只有 `editBrief(ws, id, brief)`。
 *
 * 除 `sendMessage` 外全部返回 `TaskRef`：它们要落库、计费、可能跑几十秒，
 * 前端订阅任务的阶段事件来画进度，而不是等一个长请求。
 */
export const conversationsApi = {
  list: (ws: string, params: { contentId?: string; limit?: number } = {}) => {
    const query = new URLSearchParams({ limit: String(params.limit ?? 30) })
    if (params.contentId) query.set('content_id', params.contentId)
    return http.get<Conversation[]>(`/workspaces/${ws}/conversations?${query}`)
  },
  create: (
    ws: string,
    body: { title?: string | null; content_id?: string; topic_id?: string; kind?: ConversationKind } = {},
  ) => http.post<Conversation>(`/workspaces/${ws}/conversations`, body),
  get: (ws: string, id: string, before?: string) => {
    const query = before ? `?before=${before}` : ''
    return http.get<ConversationDetail>(`/workspaces/${ws}/conversations/${id}${query}`)
  },
  rename: (ws: string, id: string, title: string) =>
    http.patch<Conversation>(`/workspaces/${ws}/conversations/${id}`, { title }),
  archive: (ws: string, id: string) =>
    http.patch<Conversation>(`/workspaces/${ws}/conversations/${id}`, { status: 'ARCHIVED' }),
  /** 同步返回 [用户消息, 助手消息]。助手失败时第二条是 NOTICE，不是异常。 */
  sendMessage: (
    ws: string,
    id: string,
    content: string,
    target?: { segmentIndex?: number; segmentHash?: string; baseVersion?: number },
  ) =>
    http.post<ConversationMessage[]>(`/workspaces/${ws}/conversations/${id}/messages`, {
      content,
      segment_index: target?.segmentIndex ?? null,
      segment_hash: target?.segmentHash ?? null,
      base_version: target?.baseVersion ?? null,
    }),
  generateBrief: (ws: string, id: string, body: { instruction?: string; content_type?: string } = {}) =>
    http.post<TaskRef>(`/workspaces/${ws}/conversations/${id}/briefs`, body),
  editBrief: (ws: string, id: string, brief: BriefDoc, changeSummary?: string) =>
    http.patch<ConversationMessage>(`/workspaces/${ws}/conversations/${id}/brief`, {
      brief,
      change_summary: changeSummary,
    }),
  /** 重写第 index 段。``segment_hash`` 必须来自当前版本，否则服务端会拒绝（漂移）。 */
  rewriteSegment: (
    ws: string,
    id: string,
    index: number,
    baseVersion: number,
    segmentHash: string,
    instruction: string,
  ) =>
    http.post<TaskRef>(`/workspaces/${ws}/conversations/${id}/segments/${index}/rewrite`, {
      base_version: baseVersion,
      segment_index: index,
      segment_hash: segmentHash,
      instruction,
    }),
  requestDraft: (
    ws: string,
    id: string,
    body: { brief_message_id?: string; content_type?: string; title?: string } = {},
  ) => http.post<TaskRef>(`/workspaces/${ws}/conversations/${id}/drafts`, body),
}
