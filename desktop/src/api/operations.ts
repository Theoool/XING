import { http } from './client'
import { withDemo, ws } from './index'
import { ApiError } from './client'

/* ── 战略 ─────────────────────────────────────────────────────── */

export interface StrategyVersion {
  id: string
  version_number: number
  strategy_config: Record<string, unknown>
  change_summary: string | null
  created_by: string
  created_at: string
  is_current?: boolean
}

export interface Strategy {
  id: string
  workspace_id: string
  name: string
  status: 'DRAFT' | 'ACTIVE' | 'PAUSED' | 'ARCHIVED'
  current_version_number: number
  lock_version: number
  created_at: string
  updated_at: string
  current_version: StrategyVersion
}

const now = () => new Date().toISOString()
const defaultConfig = {
  positioning: '面向产品负责人的 AI 产品观察',
  content_directions: ['AI 采用率', '可撤销性', '内容系统'],
  target_audience: ['产品负责人', '独立开发者'],
}
const demoStrategy: Strategy = {
  id: 'strategy-demo-1',
  workspace_id: 'demo',
  name: 'v0.1 内容战略',
  status: 'ACTIVE',
  current_version_number: 2,
  lock_version: 0,
  created_at: now(),
  updated_at: now(),
  current_version: {
    id: 'strategy-version-demo-2',
    version_number: 2,
    strategy_config: defaultConfig,
    change_summary: '细化 AI 采用率方向',
    created_by: 'demo',
    created_at: now(),
    is_current: true,
  },
}

export async function listStrategies(workspaceId: string): Promise<Strategy[]> {
  return withDemo(() => http.get<Strategy[]>(`${ws(workspaceId)}/strategies`), () => [demoStrategy])
}

function isExpected404(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.status === 404 && error.code === code
}

export async function getActiveStrategy(workspaceId: string): Promise<Strategy | null> {
  return withDemo(
    () => http.get<Strategy>(`${ws(workspaceId)}/strategy`),
    () => demoStrategy,
  ).catch((error) => {
    if (isExpected404(error, 'NO_ACTIVE_STRATEGY')) return null
    throw error
  })
}

export async function createStrategy(
  workspaceId: string,
  payload: { name: string; strategy_config: Record<string, unknown>; change_summary?: string },
): Promise<Strategy> {
  return withDemo(
    () => http.post<Strategy>(`${ws(workspaceId)}/strategies`, payload),
    () => ({ ...demoStrategy, id: `strategy-local-${Date.now()}`, name: payload.name, status: 'DRAFT', current_version: { ...demoStrategy.current_version, version_number: 1, strategy_config: payload.strategy_config, change_summary: payload.change_summary ?? null } }),
  )
}

export async function renameStrategy(workspaceId: string, strategyId: string, name: string): Promise<Strategy> {
  return withDemo(
    () => http.patch<Strategy>(`${ws(workspaceId)}/strategies/${strategyId}`, { name }),
    () => ({ ...demoStrategy, id: strategyId, name }),
  )
}

export async function activateStrategy(workspaceId: string, strategyId: string): Promise<Strategy> {
  return withDemo(
    () => http.post<Strategy>(`${ws(workspaceId)}/strategies/${strategyId}/activate`, {}),
    () => ({ ...demoStrategy, id: strategyId, status: 'ACTIVE' }),
  )
}

export async function listStrategyVersions(workspaceId: string, strategyId: string): Promise<StrategyVersion[]> {
  return withDemo(
    () => http.get<StrategyVersion[]>(`${ws(workspaceId)}/strategies/${strategyId}/versions`),
    () => [demoStrategy.current_version],
  )
}

export async function addStrategyVersion(
  workspaceId: string,
  strategyId: string,
  payload: { strategy_config: Record<string, unknown>; change_summary?: string },
): Promise<Strategy> {
  return withDemo(
    () => http.post<Strategy>(`${ws(workspaceId)}/strategies/${strategyId}/versions`, payload),
    () => ({ ...demoStrategy, id: strategyId }),
  )
}

/* ── 内容审核 ─────────────────────────────────────────────────── */

export interface ContentVersion {
  id: string
  version_number: number
  title: string
  body: string
  metadata: Record<string, unknown>
  change_summary: string | null
  created_by: string | null
  created_at: string
}

export interface ContentItem {
  id: string
  topic_id: string | null
  decision_id: string | null
  title: string
  content_type: string
  status: string
  current_version_number: number
  lock_version: number
  created_at: string
  updated_at: string
  pending_approval: boolean
  current_version: ContentVersion | null
}

export interface Approval {
  id: string
  content_id: string
  stage: string
  status: string
  reviewer_id: string | null
  comment: string | null
  decided_at: string | null
  created_at: string
}

const demoContent: ContentItem = {
  id: 'content-demo-1',
  topic_id: null,
  decision_id: null,
  title: '可撤销比准确率更重要',
  content_type: 'ARTICLE',
  status: 'REVIEW',
  current_version_number: 2,
  lock_version: 0,
  created_at: now(),
  updated_at: now(),
  pending_approval: true,
  current_version: {
    id: 'content-version-demo-2',
    version_number: 2,
    title: '可撤销比准确率更重要',
    body: '这是待审核的演示正文。\n\n用户不是不信任模型，是不信任自己无法挽回。',
    metadata: {},
    change_summary: '人工修订',
    created_by: null,
    created_at: now(),
  },
}

export async function createContent(
  workspaceId: string,
  payload: { title: string; content_type?: string; topic_id?: string | null; decision_id?: string | null; body?: string },
): Promise<ContentItem> {
  return withDemo(
    () => http.post<ContentItem>(`${ws(workspaceId)}/contents`, payload),
    () => ({
      ...demoContent,
      id: `content-local-${Date.now()}`,
      title: payload.title,
      content_type: payload.content_type ?? 'ARTICLE',
      status: 'DRAFT',
      pending_approval: false,
      current_version: payload.body ? { ...demoContent.current_version!, id: `cv-local-${Date.now()}`, title: payload.title, body: payload.body } : null,
    }),
  )
}

export async function listContents(
  workspaceId: string,
  params: { status?: string; topic_id?: string; limit?: number } = {},
): Promise<ContentItem[]> {
  const qs = new URLSearchParams()
  if (params.status) qs.set('status', params.status)
  if (params.topic_id) qs.set('topic_id', params.topic_id)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () => http.get<ContentItem[]>(`${ws(workspaceId)}/contents${qs.toString() ? `?${qs}` : ''}`),
    () => [demoContent],
  )
}

export async function getContent(workspaceId: string, contentId: string): Promise<ContentItem> {
  return withDemo(
    () => http.get<ContentItem>(`${ws(workspaceId)}/contents/${contentId}`),
    () => ({ ...demoContent, id: contentId }),
  )
}

export async function listContentVersions(workspaceId: string, contentId: string): Promise<ContentVersion[]> {
  return withDemo(
    () => http.get<ContentVersion[]>(`${ws(workspaceId)}/contents/${contentId}/versions`),
    () => demoContent.current_version ? [demoContent.current_version] : [],
  )
}

export async function addContentVersion(
  workspaceId: string,
  contentId: string,
  payload: { body: string; title?: string; change_summary?: string },
): Promise<ContentItem> {
  return withDemo(
    () => http.post<ContentItem>(`${ws(workspaceId)}/contents/${contentId}/versions`, payload),
    () => ({ ...demoContent, id: contentId, current_version_number: 3 }),
  )
}

export async function reviseContent(
  workspaceId: string,
  contentId: string,
  payload: { instruction: string; base_version?: number },
): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post<{ task_id: string }>(`${ws(workspaceId)}/contents/${contentId}/revise`, payload),
    () => ({ task_id: `demo-revise-${Date.now()}` }),
  )
}

export async function humanizeContent(
  workspaceId: string,
  contentId: string,
  payload: { instruction?: string } = {},
): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post<{ task_id: string }>(`${ws(workspaceId)}/contents/${contentId}/humanize`, payload),
    () => ({ task_id: `demo-humanize-${Date.now()}` }),
  )
}

export async function approveContent(
  workspaceId: string,
  contentId: string,
  comment?: string,
): Promise<ContentItem> {
  return withDemo(
    () => http.post<ContentItem>(`${ws(workspaceId)}/contents/${contentId}/approve`, { comment }),
    () => ({ ...demoContent, id: contentId, status: 'APPROVED', pending_approval: false }),
  )
}

export async function rejectContent(
  workspaceId: string,
  contentId: string,
  comment?: string,
): Promise<ContentItem> {
  return withDemo(
    () => http.post<ContentItem>(`${ws(workspaceId)}/contents/${contentId}/reject`, { comment }),
    () => ({ ...demoContent, id: contentId, status: 'REJECTED', pending_approval: false }),
  )
}

export async function listApprovals(workspaceId: string, contentId: string): Promise<Approval[]> {
  return withDemo(
    () => http.get<Approval[]>(`${ws(workspaceId)}/contents/${contentId}/approvals`),
    () => [],
  )
}

/* ── RSS ──────────────────────────────────────────────────────── */

export type RssSourceState = 'ACTIVE' | 'PAUSED' | 'FAILING' | 'INVALID'
export type RssBatchAction = 'PAUSE' | 'RESUME' | 'DELETE' | 'COLLECT'

export interface RssSource {
  id: string
  share_group_id: string
  name: string
  url: string
  site_url: string | null
  feed_title: string | null
  category: string | null
  status: 'ACTIVE' | 'PAUSED'
  state: RssSourceState
  fetch_interval_minutes: number
  include_keywords: string[]
  exclude_keywords: string[]
  next_run_at: string
  last_run_at: string | null
  last_success_at: string | null
  last_item_at: string | null
  last_http_status: number | null
  last_error: string | null
  consecutive_failures: number
  auto_paused: boolean
  created_at: string
  updated_at: string
}

export interface RssSourceUpdate {
  name?: string
  url?: string
  site_url?: string | null
  category?: string | null
  source_platform?: string
  feed_kind?: 'ARTICLE' | 'HOT_LIST'
  status?: 'ACTIVE' | 'PAUSED'
  fetch_interval_minutes?: number
  include_keywords?: string[]
  exclude_keywords?: string[]
}

export interface RssRun {
  id: string
  source_id: string
  source_name: string
  task_id: string | null
  trigger_type: string
  status: 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'SKIPPED'
  started_at: string
  finished_at: string | null
  duration_ms: number | null
  http_status: number | null
  item_count: number
  inserted_count: number
  updated_count: number
  skipped_count: number
  error_code: string | null
  error_message: string | null
  detail: Record<string, unknown> | null
}

export interface RssStats {
  sources_total: number
  sources_active: number
  sources_paused: number
  sources_due: number
  sources_failing: number
  sources_invalid?: number
  queued_runs?: number
  running_runs?: number
}

export interface RssItem {
  id: string
  source_id: string | null
  source_name: string | null
  title: string
  summary: string | null
  url: string | null
  published_at: string | null
  discovered_at: string
  imported_content_id: string | null
}

export interface RssItemPage {
  items: RssItem[]
  total: number
}

const demoRssItems: RssItem[] = [
  {
    id: 'rss-item-demo-1',
    source_id: 'rss-demo-1',
    source_name: 'AI 产品观察',
    title: '小团队把模型成本压到三分之一的三次尝试',
    summary:
      '一家六人团队在三个月里换了三种推理架构：先做缓存，再做路由，最后把批处理挪到夜间。作者给出了每一步的实际账单。',
    url: 'https://example.com/posts/cost',
    published_at: new Date(Date.now() - 6 * 3600_000).toISOString(),
    discovered_at: new Date(Date.now() - 5 * 3600_000).toISOString(),
    imported_content_id: null,
  },
  {
    id: 'rss-item-demo-2',
    source_id: 'rss-demo-1',
    source_name: 'AI 产品观察',
    title: '为什么订阅制定价在工具类产品里越来越难做',
    summary: '作者统计了 42 个工具类产品的定价页变化，发现按席位收费正在被按结果收费替代。',
    url: 'https://example.com/posts/pricing',
    published_at: new Date(Date.now() - 30 * 3600_000).toISOString(),
    discovered_at: new Date(Date.now() - 29 * 3600_000).toISOString(),
    imported_content_id: 'asset-demo-1',
  },
]

export async function listRssItems(
  workspaceId: string,
  params: { source_id?: string; q?: string; only_unimported?: boolean; limit?: number; offset?: number } = {},
): Promise<RssItemPage> {
  const qs = new URLSearchParams()
  if (params.source_id) qs.set('source_id', params.source_id)
  if (params.q) qs.set('q', params.q)
  if (params.only_unimported) qs.set('only_unimported', 'true')
  if (params.limit) qs.set('limit', String(params.limit))
  if (params.offset) qs.set('offset', String(params.offset))
  return withDemo(
    () => http.get<RssItemPage>(`${ws(workspaceId)}/rss/items${qs.toString() ? `?${qs}` : ''}`),
    () => ({
      items: demoRssItems.filter((row) => {
        if (params.only_unimported && row.imported_content_id) return false
        if (params.source_id && row.source_id !== params.source_id) return false
        const q = params.q?.trim().toLowerCase()
        if (!q) return true
        return row.title.toLowerCase().includes(q) || (row.summary ?? '').toLowerCase().includes(q)
      }),
      total: demoRssItems.length,
    }),
  )
}

export async function importRssItem(
  workspaceId: string,
  itemId: string,
): Promise<{ asset: { id: string; title: string }; chunks: number }> {
  return withDemo(
    () => http.post(`${ws(workspaceId)}/rss/items/${itemId}/import`, {}),
    () => {
      const row = demoRssItems.find((item) => item.id === itemId)
      if (row) row.imported_content_id = `asset-local-${Date.now()}`
      return { asset: { id: `asset-local-${Date.now()}`, title: row?.title ?? 'RSS 导入' }, chunks: 1 }
    },
  )
}

export interface Page<T> {
  items: T[]
  next_cursor: string | null
}

const demoRss: RssSource = {
  id: 'rss-demo-1',
  share_group_id: 'rss-group-demo-1',
  name: 'AI 产品观察',
  url: 'https://example.com/feed.xml',
  site_url: 'https://example.com',
  feed_title: 'AI Product Watch',
  category: 'AI',
  status: 'ACTIVE',
  state: 'ACTIVE',
  fetch_interval_minutes: 60,
  include_keywords: ['AI', '产品'],
  exclude_keywords: [],
  next_run_at: now(),
  last_run_at: now(),
  last_success_at: now(),
  last_item_at: now(),
  last_http_status: 200,
  last_error: null,
  consecutive_failures: 0,
  auto_paused: false,
  created_at: now(),
  updated_at: now(),
}

export async function listRssSources(
  workspaceId: string,
  params: { status?: string; state?: RssSourceState; q?: string; limit?: number } = {},
): Promise<RssSource[]> {
  const qs = new URLSearchParams()
  if (params.status) qs.set('status', params.status)
  if (params.state) qs.set('state', params.state)
  if (params.q) qs.set('q', params.q)
  qs.set('limit', String(params.limit ?? 500))
  return withDemo(
    () => http.get<RssSource[]>(`${ws(workspaceId)}/rss/sources${qs.toString() ? `?${qs}` : ''}`),
    () => [demoRss],
  )
}

export async function createRssSource(
  workspaceId: string,
  payload: Partial<RssSource> & { name: string; url: string },
): Promise<RssSource> {
  return withDemo(
    () => http.post<RssSource>(`${ws(workspaceId)}/rss/sources`, payload),
    () => ({ ...demoRss, ...payload, id: `rss-local-${Date.now()}` } as RssSource),
  )
}

export async function updateRssSource(
  workspaceId: string,
  sourceId: string,
  payload: RssSourceUpdate,
): Promise<RssSource> {
  return withDemo(
    () => http.patch<RssSource>(`${ws(workspaceId)}/rss/sources/${sourceId}`, payload),
    () => ({ ...demoRss, ...payload, id: sourceId } as RssSource),
  )
}

export async function deleteRssSource(workspaceId: string, sourceId: string): Promise<void> {
  await withDemo(() => http.delete(`${ws(workspaceId)}/rss/sources/${sourceId}`), () => undefined)
}

export async function collectRssSource(workspaceId: string, sourceId: string): Promise<{ id: string }> {
  return withDemo(
    () => http.post<{ id: string }>(`${ws(workspaceId)}/rss/sources/${sourceId}/collect`, {}),
    () => ({ id: `demo-rss-task-${Date.now()}` }),
  )
}

export interface RssBatchResult {
  action: RssBatchAction
  requested: number
  affected: number
  skipped: number
  task_id?: string | null
}

export async function batchRssSources(
  workspaceId: string,
  payload: { action: RssBatchAction; source_ids: string[] },
): Promise<RssBatchResult> {
  return withDemo(
    () => http.post<RssBatchResult>(`${ws(workspaceId)}/rss/sources/batch`, payload),
    () => ({ action: payload.action, requested: payload.source_ids.length, affected: payload.source_ids.length, skipped: 0 }),
  )
}

export async function collectDueRss(workspaceId: string): Promise<{ enqueued: number; due: number }> {
  return withDemo(
    () => http.post<{ enqueued: number; due: number }>(`${ws(workspaceId)}/rss/collect-due`, {}),
    () => ({ enqueued: 1, due: 1 }),
  )
}

export async function listRssRuns(workspaceId: string, limit = 50): Promise<Page<RssRun>> {
  return withDemo(
    () => http.get<Page<RssRun>>(`${ws(workspaceId)}/rss/runs?limit=${limit}`),
    () => ({ items: [], next_cursor: null }),
  )
}

export async function getRssStats(workspaceId: string): Promise<RssStats> {
  return withDemo(
    () => http.get<RssStats>(`${ws(workspaceId)}/rss/stats`),
    () => ({ sources_total: 1, sources_active: 1, sources_paused: 0, sources_due: 0, sources_failing: 0, sources_invalid: 0 }),
  )
}

/* ── 决策 ─────────────────────────────────────────────────────── */

export interface Decision {
  id: string
  strategy_version_id: string | null
  topic_id: string | null
  decision_type: string
  status: string
  selected_option: string | null
  rationale: string | null
  score: number | null
  decided_by: string | null
  decided_at: string | null
  created_at: string
  traces: Record<string, unknown>[]
}

const demoDecision: Decision = {
  id: 'decision-demo-1',
  strategy_version_id: demoStrategy.current_version.id,
  topic_id: null,
  decision_type: 'TOPIC_SELECTION',
  status: 'PENDING',
  selected_option: '可撤销性比准确率更重要',
  rationale: '资产里反复出现信任成本，且与当前战略方向一致。',
  score: 0.87,
  decided_by: null,
  decided_at: null,
  created_at: now(),
  traces: [
    { trace_type: 'EVIDENCE', source_type: 'CONTENT', source_id: 'demo', data: { quote: '用户不是不信任模型，是不信任自己无法挽回。' } },
  ],
}

export async function listDecisions(workspaceId: string, params: { decision_type?: string; limit?: number } = {}): Promise<Decision[]> {
  const qs = new URLSearchParams()
  if (params.decision_type) qs.set('decision_type', params.decision_type)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () => http.get<Decision[]>(`${ws(workspaceId)}/decisions${qs.toString() ? `?${qs}` : ''}`),
    () => [demoDecision],
  )
}

export async function getDecision(workspaceId: string, decisionId: string): Promise<Decision> {
  return withDemo(
    () => http.get<Decision>(`${ws(workspaceId)}/decisions/${decisionId}`),
    () => ({ ...demoDecision, id: decisionId }),
  )
}

export async function createDecision(
  workspaceId: string,
  payload: {
    decision_type: string
    topic_id?: string | null
    selected_option?: string
    rationale?: string
    score?: number
    traces?: Record<string, unknown>[]
  },
): Promise<Decision> {
  return withDemo(
    () => http.post<Decision>(`${ws(workspaceId)}/decisions`, payload),
    () => ({ ...demoDecision, id: `decision-local-${Date.now()}`, ...payload } as Decision),
  )
}

export async function reviewDecision(
  workspaceId: string,
  decisionId: string,
  approve: boolean,
  comment?: string,
): Promise<Decision> {
  return withDemo(
    () => http.post<Decision>(`${ws(workspaceId)}/decisions/${decisionId}/${approve ? 'approve' : 'reject'}`, { comment }),
    () => ({ ...demoDecision, id: decisionId, status: approve ? 'APPROVED' : 'REJECTED' }),
  )
}
