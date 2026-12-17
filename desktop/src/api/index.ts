import { computed, ref } from 'vue'

import { ApiError, downloadRequest, http } from './client'
import * as demo from './demo'
import type {
  Asset,
  AssetCandidate,
  AssetPipeline,
  Brief,
  Collection,
  CreatedInvite,
  CreativeSignal,
  Draft,
  EventClue,
  EventClueResult,
  EventFeedItem,
  FactCheckItem,
  HotTopic,
  Idea,
  ImportJob,
  ImportJobDetail,
  ImportJobItem,
  ImportSourceKind,
  ImportedAsset,
  KnowledgeAsset,
  Lead,
  LeadBrief,
  Me,
  OpinionAnalysis,
  OpinionPoint,
  PresignResult,
  Profile,
  Recommendation,
  Session,
  Skill,
  Task,
  Tool,
  TrashedAsset,
  Workspace,
  WorkspaceInvite,
  WorkspaceMember,
} from './types'

export { ApiError, errorMessage } from './client'

/** 数据来源。'demo' 表示后端不可达，界面正在用内置样例。
 *  它不是「开发模式」—— 产品评审、离线演示都会用到，所以要在界面上明说。 */
export const dataMode = ref<'live' | 'demo'>('live')
export const isDemo = computed(() => dataMode.value === 'demo')

/** 只吞“资源确实不存在”这一种 404，认证/权限/服务端错误必须继续抛。 */
function isExpected404(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.status === 404 && error.code === code
}

/** 演示模式下简报被改过的样子，以及它现在到第几版。 */
let demoBriefEdit: Brief | null = null
let demoBriefVersion = 1

/** 演示模式下让集合/邀请/回收站也能“记住”操作，否则点完像没发生。 */
const demoCollectionRows: Collection[] = demo.demoCollections.map((c) => ({
  ...c,
  description: null,
  kind: 'SERIES',
  status: 'ACTIVE',
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
}))
const demoInviteRows: WorkspaceInvite[] = []

const demoTrashRows: TrashedAsset[] = []
const demoVariantRows = new Map<string, Asset[]>()
const demoKnowledgeRows: KnowledgeAsset[] = []
const demoMemberRows: WorkspaceMember[] = [
  { user_id: 'u-1', email: 'linshen@example.com', display_name: '林深', avatar_url: null, role: 'OWNER', joined_at: '2025-03-12T00:00:00Z' },
  { user_id: 'u-2', email: 'zhouye@example.com', display_name: '周野', avatar_url: null, role: 'EDITOR', joined_at: '2025-08-02T00:00:00Z' },
  { user_id: 'u-3', email: 'chenmo@example.com', display_name: '陈默', avatar_url: null, role: 'VIEWER', joined_at: '2026-01-18T00:00:00Z' },
]

/** 网络失败 → 降级到样例；业务错误 → 原样抛出。
 *
 * 这条分界很重要：后端返回 422 说明「你的输入不对」，此时给一份漂亮的
 * 假数据会让人以为保存成功了。只有「后端不在」才允许降级。
 */
export async function withDemo<T>(run: () => Promise<T>, fallback: () => T): Promise<T> {
  // 已经确认后端不在，就别再让每个页面各等一次超时。
  if (dataMode.value === 'demo') return fallback()
  try {
    const value = await run()
    dataMode.value = 'live'
    return value
  } catch (error) {
    if (error instanceof ApiError && error.offline) {
      dataMode.value = 'demo'
      return fallback()
    }
    throw error
  }
}

/** 探测后端是否可用。
 *
 * 不能只看 fetch 有没有抛异常：预览服务器会把 `/api/*` 当成普通路径返回
 * 一个 404 HTML，fetch 是成功的。所以判据是「HTTP 层有服务端语义」——
 * 200/401/403 都算活着，404 与 5xx 一律当作不可用。
 */
export async function probeBackend(): Promise<boolean> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 2500)
  try {
    const res = await fetch('/api/v1/ping', {
      credentials: 'include',
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    })
    // 静态服务器可能对任意路径回 200 + HTML（SPA 回退），所以还要看类型。
    const json = (res.headers.get('content-type') ?? '').includes('json')
    const alive = json && res.status === 200
    dataMode.value = alive ? 'live' : 'demo'
    return alive
  } catch {
    dataMode.value = 'demo'
    return false
  } finally {
    clearTimeout(timer)
  }
}

export function setDataMode(mode: 'live' | 'demo'): void {
  dataMode.value = mode
}

export const ws = (id: string) => `/workspaces/${id}`

/* ── 会话 / 工作区 ─────────────────────────────────────────────── */

export async function fetchMe(): Promise<Me> {
  return withDemo(
    () => http.get<Me>('/auth/me'),
    () => ({ user: demo.demoUser, workspaces: demo.demoWorkspaces }),
  )
}

export async function login(email: string, password: string, remember = false): Promise<Me> {
  return http.post<Me>('/auth/login', { email, password, remember })
}

export async function register(payload: {
  email: string
  password: string
  display_name: string
  workspace_name?: string
}): Promise<Me> {
  return http.post<Me>('/auth/register', payload)
}

export async function logout(): Promise<void> {
  await http.post('/auth/logout', {})
}

/** 桌面端：用后端回环回调签发的一次性 ticket 换会话。
 *  请求必须走本地 /api 代理，Cookie 才会落在 Electron 的 origin 上。 */
export async function exchangeGithubDesktop(ticket: string): Promise<Me> {
  return http.post<Me>('/auth/oauth/github/desktop/exchange', { ticket })
}

/* ── 资产 ─────────────────────────────────────────────────────── */

export interface AssetQuery {
  q?: string
  status?: string
  asset_type?: string
  collection_id?: string
  limit?: number
  offset?: number
}

export async function listAssets(workspaceId: string, query: AssetQuery = {}): Promise<Asset[]> {
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== '') params.set(k, String(v))
  }
  const qs = params.toString()
  return withDemo(
    () => http.get<Asset[]>(`${ws(workspaceId)}/assets${qs ? `?${qs}` : ''}`),
    () => filterDemoAssets(query),
  )
}

function allDemoAssets(): Asset[] {
  return [...Array.from(demoVariantRows.values()).flat(), ...demo.demoAssets]
}

function filterDemoAssets(query: AssetQuery): Asset[] {
  let rows = allDemoAssets()
  if (query.status) rows = rows.filter((a) => a.status === query.status)
  if (query.asset_type) rows = rows.filter((a) => a.asset_type === query.asset_type)
  if (query.collection_id) rows = rows.filter((a) => a.collection_id === query.collection_id)
  if (query.q) {
    const q = query.q.toLowerCase()
    rows = rows.filter(
      (a) =>
        a.title.toLowerCase().includes(q) ||
        (a.summary ?? '').toLowerCase().includes(q) ||
        (a.tags ?? []).some((t) => t.toLowerCase().includes(q)),
    )
  }
  const offset = query.offset ?? 0
  return rows.slice(offset, offset + (query.limit ?? 50))
}

export async function getAsset(workspaceId: string, assetId: string): Promise<Asset> {
  return withDemo(
    () => http.get<Asset>(`${ws(workspaceId)}/assets/${assetId}`),
    () => allDemoAssets().find((a) => a.id === assetId) ?? demo.demoAssets[0],
  )
}

/** 导入文本。
 *
 * 后端返回的是 `{ asset, chunks }`，不是裸 Asset —— 契约如此，这里必须如实标注。
 * 曾经标成 `Promise<Asset>` 时类型检查不会报错（泛型是断言），但运行时
 * `asset.id` 是 undefined，导入完会跳到 `/library/undefined`。
 */
export async function importAsset(
  workspaceId: string,
  payload: { title: string; text: string; asset_type?: string; collection_id?: string },
): Promise<ImportedAsset> {
  return withDemo(
    () =>
      http.post<ImportedAsset>(`${ws(workspaceId)}/assets/import`, {
        title: payload.title,
        text: payload.text,
        asset_type: payload.asset_type ?? 'NOTE',
        asset_kind: 'SOURCE',
        source_type: 'PASTE',
        collection_id: payload.collection_id ?? null,
      }),
    () => ({
      asset: {
        ...demo.demoAssets[0],
        id: `a-local-${Date.now()}`,
        title: payload.title,
        asset_type: (payload.asset_type as Asset['asset_type']) ?? 'NOTE',
        status: 'DRAFT',
        summary: payload.text.slice(0, 80),
        updated_at: new Date().toISOString(),
        tags: [],
      },
      chunks: 0,
    }),
  )
}

export async function markReady(workspaceId: string, assetId: string): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/assets/${assetId}/ready`, {}),
    () => ({ ...(demo.demoAssets.find((a) => a.id === assetId) ?? demo.demoAssets[0]), status: 'READY' }),
  )
}

export async function trashAsset(workspaceId: string, assetId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/assets/${assetId}?confirm=true`),
    () => {
      const asset = demo.demoAssets.find((row) => row.id === assetId) ?? demo.demoAssets[0]
      const deletedAt = new Date().toISOString()
      demoTrashRows.push({
        ...asset,
        deleted_at: deletedAt,
        deleted_by: null,
        expires_at: new Date(Date.now() + 30 * 86400000).toISOString(),
        days_left: 30,
      })
      return undefined
    },
  )
}

export async function purgeAsset(workspaceId: string, assetId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/assets/${assetId}/purge?confirm=true`),
    () => {
      const index = demoTrashRows.findIndex((row) => row.id === assetId)
      if (index >= 0) demoTrashRows.splice(index, 1)
      return undefined
    },
  )
}

export interface EmptyTrashResult {
  purged: number
  skipped: number
  in_use_ids: string[]
}

export async function emptyTrash(workspaceId: string): Promise<EmptyTrashResult> {
  return withDemo(
    () =>
      http.post<EmptyTrashResult>(`${ws(workspaceId)}/assets/trash/empty?confirm=true`, {}),
    () => {
      const count = demoTrashRows.length
      demoTrashRows.splice(0, demoTrashRows.length)
      return { purged: count, skipped: 0, in_use_ids: [] }
    },
  )
}

export async function deleteCollection(workspaceId: string, collectionId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/collections/${collectionId}`),
    () => undefined,
  )
}

export async function deleteCreativeSession(workspaceId: string, sessionId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/creative/sessions/${sessionId}`),
    () => undefined,
  )
}

export async function deleteCreativeIdea(workspaceId: string, ideaId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/creative/ideas/${ideaId}`),
    () => undefined,
  )
}

export interface AssetTagInfo {
  id: string
  dimension: string
  name: string
  description: string | null
  confidence: number
  source: string
}

export async function fetchAssetTags(workspaceId: string, assetId: string): Promise<AssetTagInfo[]> {
  return withDemo(
    () => http.get<AssetTagInfo[]>(`${ws(workspaceId)}/assets/${assetId}/tags`),
    () => (demo.demoAssets.find((a) => a.id === assetId)?.tags ?? []).map((name, i) => ({
      id: `t-${i}`,
      dimension: 'TOPIC',
      name,
      description: null,
      confidence: 1,
      source: 'MANUAL',
    })),
  )
}

export async function setAssetTags(
  workspaceId: string,
  assetId: string,
  tagIds: string[],
): Promise<AssetTagInfo[]> {
  return withDemo(
    () => http.put<AssetTagInfo[]>(`${ws(workspaceId)}/assets/${assetId}/tags`, { tag_ids: tagIds }),
    () => [],
  )
}

export async function fetchTags(workspaceId: string): Promise<{ id: string; name: string }[]> {
  return withDemo(
    () => http.get<{ id: string; name: string }[]>(`${ws(workspaceId)}/taxonomy/tags`),
    () => demo.demoTags.map((name, i) => ({ id: `t-${i}`, name })),
  )
}

export async function fetchCollections(workspaceId: string): Promise<Collection[]> {
  return withDemo(
    () => http.get<Collection[]>(`${ws(workspaceId)}/collections`),
    () => demoCollectionRows,
  )
}

/* ── 洞察 ─────────────────────────────────────────────────────── */

export async function fetchHotTopics(workspaceId: string, limit = 20): Promise<HotTopic[]> {
  return withDemo(
    () => http.get<HotTopic[]>(`${ws(workspaceId)}/hot-topics?limit=${limit}`),
    () => demo.demoHotTopics,
  )
}

/*
 * 线索是只读的：GET 不会建 topics 行。
 * 旧实现每次刷新都调 POST /topics/recommend，往库里塞一批没有 brief/thesis 的
 * 占位选题，靠前端过滤掉 —— 只读页面不该有这种副作用。
 */
export async function fetchLeads(
  workspaceId: string,
  kind: 'hot' | 'match' = 'hot',
  limit = 30,
  hours = 48,
): Promise<Lead[]> {
  return withDemo(
    () => http.get<Lead[]>(`${ws(workspaceId)}/leads?kind=${kind}&limit=${limit}&hours=${hours}`),
    () => demo.demoLeads.slice(0, limit),
  )
}

export async function fetchLeadBrief(workspaceId: string): Promise<LeadBrief> {
  return withDemo(
    () => http.get<LeadBrief>(`${ws(workspaceId)}/leads/brief`),
    () => demo.demoLeadBrief,
  )
}

/** 主动判定一批。这是唯一会花钱的线索接口，所以只在用户点了才调。 */
export async function judgeLeads(
  workspaceId: string,
  kind: 'hot' | 'match' = 'match',
  limit = 20,
  hours = 48,
): Promise<{ judged: number; topic: number; material: number; none: number }> {
  return withDemo(
    () =>
      http.post<{ judged: number; topic: number; material: number; none: number }>(
        `${ws(workspaceId)}/leads/judge?kind=${kind}&limit=${limit}&hours=${hours}`,
      ),
    () => ({ judged: 0, topic: 0, material: 0, none: 0 }),
  )
}

export async function fetchRecommendations(
  workspaceId: string,
  limit = 10,
): Promise<Recommendation[]> {
  return withDemo(
    () => http.get<Recommendation[]>(`${ws(workspaceId)}/recommendations?limit=${limit}`),
    () => [
      ...demo.demoIdeas.slice(0, 2).map((idea, i) => ({
        source: 'ASSET' as const,
        id: idea.id,
        source_id: idea.id,
        title: idea.title,
        summary: idea.one_liner,
        score: 0.82 - i * 0.05,
        tier: 'READY',
        action: 'PROMOTE' as const,
        reasons: ['信号：TENSION', `拟合 ${idea.fit}`, `新颖 ${idea.novelty}`],
        promoted_topic_id: null,
        event_id: null,
      })),
      ...demo.demoLeads.slice(0, 4).map((lead) => ({
        source: 'MATCH' as const,
        id: lead.event_id,
        source_id: lead.event_id,
        title: lead.title,
        summary: lead.summary,
        score: (lead.verdict?.confidence ?? lead.heat),
        tier: lead.verdict?.tier === 'material' ? 'MATERIAL' : 'READY',
        action: 'RESEARCH' as const,
        reasons: lead.match_reasons ?? [],
        promoted_topic_id: null,
        event_id: lead.event_id,
      })),
    ].slice(0, limit),
  )
}

/** 推荐位点击上报（旁路埋点）：离线/演示模式直接跳过，失败不阻塞跳转。 */
export async function recordRecommendationClick(
  workspaceId: string,
  payload: { source: 'ASSET' | 'MATCH' | 'HOT'; item_id: string; event_id?: string | null },
): Promise<void> {
  if (dataMode.value === 'demo') return
  try {
    await http.post(`${ws(workspaceId)}/recommendations/click`, payload)
  } catch {
    // 点击上报失败只丢一条统计，不打扰用户
  }
}

export async function fetchAssetPipeline(workspaceId: string): Promise<AssetPipeline> {
  return http.get<AssetPipeline>(`${ws(workspaceId)}/creative/asset-pipeline`)
}

export async function fetchAssetCandidates(
  workspaceId: string,
  limit = 20,
): Promise<AssetCandidate[]> {
  return withDemo(
    () => http.get<AssetCandidate[]>(`${ws(workspaceId)}/creative/asset-candidates?limit=${limit}`),
    () =>
      demo.demoIdeas.map((idea) => ({
        id: idea.id,
        session_id: idea.session_id ?? 's-demo-1',
        title: idea.title,
        one_liner: idea.one_liner,
        thesis: idea.thesis,
        angle: idea.angle,
        why_now: idea.why_now,
        audience: idea.audience ?? '产品负责人',
        fit_score: idea.fit,
        novelty_score: idea.novelty,
        risk_score: idea.risk,
        effort_score: idea.effort,
        score: Math.round(idea.fit * 0.45 + idea.novelty * 0.25 + (100 - idea.risk) * 0.15 + (100 - idea.effort) * 0.15),
        signal_types: ['TENSION'],
        evidence_count: idea.evidence_refs?.length ?? 1,
        source_assets: idea.source_assets ?? [],
        status: idea.status,
        promoted_topic_id: null,
      })),
  )
}

export async function promoteIdeaToTopic(
  workspaceId: string,
  ideaId: string,
): Promise<{ id: string }> {
  return withDemo(
    () => http.post<{ id: string }>(`${ws(workspaceId)}/creative/ideas/${ideaId}/promote-to-topic`, {}),
    () => ({ id: `topic-from-idea-${ideaId}` }),
  )
}

export async function fetchEventFeed(
  workspaceId: string,
  params: { limit?: number; cursor?: string | null; source_type?: string; q?: string } = {},
): Promise<{ items: EventFeedItem[]; next_cursor: string | null }> {
  const qs = new URLSearchParams()
  qs.set('limit', String(params.limit ?? 100))
  if (params.cursor) qs.set('cursor', params.cursor)
  if (params.source_type) qs.set('source_type', params.source_type)
  if (params.q) qs.set('q', params.q)
  return withDemo(
    () => http.get<{ items: EventFeedItem[]; next_cursor: string | null }>(`${ws(workspaceId)}/events?${qs}`),
    () => ({
      items: demo.demoLeads.slice(0, 24).map((lead) => ({
        id: lead.event_id,
        source_type: 'RSS',
        external_id: lead.event_id,
        title: lead.title,
        summary: lead.summary,
        url: lead.url,
        source_published_at: lead.published_at,
        discovered_at: lead.published_at ?? new Date().toISOString(),
        rss_source_id: null,
        source_platform: lead.source_names[0] ?? 'RSS',
        source_kind: 'MEDIA',
        fetch_status: 'SUMMARY_ONLY',
      })),
      next_cursor: null,
    }),
  )
}

export async function fetchEventText(
  workspaceId: string,
  eventId: string,
): Promise<{ event_id: string; status: string; fetch_status: string; chars: number; skipped: boolean; reason: string | null }> {
  return withDemo(
    () => http.post(`${ws(workspaceId)}/events/${eventId}/fetch`, {}),
    () => ({
      event_id: eventId,
      status: 'SKIPPED',
      fetch_status: 'SUMMARY_ONLY',
      chars: 0,
      skipped: true,
      reason: '演示模式不抓取外部网页',
    }),
  )
}

export async function updateLeadVerdictStatus(
  workspaceId: string,
  verdictId: string,
  status: 'NEW' | 'SAVED' | 'RESEARCHING' | 'TOPIC' | 'IGNORED',
): Promise<EventClue> {
  return withDemo(
    () => http.patch<EventClue>(`${ws(workspaceId)}/leads/verdicts/${verdictId}/status`, { status }),
    () => ({
      id: verdictId,
      event_id: '',
      tier: 'material',
      kind: null,
      status,
      clue_index: 0,
      pillar_id: null,
      pillar_name: null,
      headline: null,
      angle: null,
      evidence: null,
      evidence_field: null,
      confidence: 0,
      reason: null,
    }),
  )
}

export async function generateEventClues(
  workspaceId: string,
  eventId: string,
): Promise<EventClueResult> {
  return withDemo(
    () => http.post<EventClueResult>(`${ws(workspaceId)}/events/${eventId}/clues`, {}),
    () => ({ event_id: eventId, clues: [] }),
  )
}

export async function fetchProfile(workspaceId: string): Promise<Profile | null> {
  return withDemo(
    () => http.get<Profile>(`${ws(workspaceId)}/ip-profiles/current`),
    () => demo.demoProfile,
  ).catch((error) => {
    if (isExpected404(error, 'PROFILE_NOT_FOUND')) return null
    throw error
  })
}

export interface TaskRef {
  task_id: string
  dedup_key?: string | null
}

/** 从资产异步反推带字段证据的 IP 画像。 */
export async function deriveProfileEvidence(
  workspaceId: string,
  assetIds: string[],
  options: { instruction?: string; changeSummary?: string } = {},
): Promise<TaskRef> {
  return withDemo(
    () => http.post<TaskRef>(`${ws(workspaceId)}/ip-profiles/derive-evidence`, {
      asset_ids: assetIds.length ? assetIds : null,
      instruction: options.instruction || null,
      change_summary: options.changeSummary || '从资产反推带证据的画像草案',
    }),
    () => ({ task_id: `demo-profile-${Date.now()}`, dedup_key: null }),
  )
}

export interface StyleProfile {
  asset_ids: string[]
  sample_count: number
  confidence: number
  metrics: Record<string, number>
  top_terms: { term: string; count: number }[]
  traits: string[]
}

export async function fetchStyleProfile(workspaceId: string): Promise<StyleProfile> {
  return withDemo(
    () => http.post<StyleProfile>(`${ws(workspaceId)}/ip-profiles/style-profile`, { asset_ids: null }),
    () => ({
      asset_ids: demo.demoAssets.map((a) => a.id),
      sample_count: demo.demoAssets.length,
      confidence: 0.8,
      metrics: {
        avg_sentence_chars: 24.6,
        avg_paragraph_chars: 86,
        first_person_rate: 0.62,
        question_rate: 0.08,
      },
      top_terms: [
        { term: '资产', count: 12 },
        { term: '判断', count: 9 },
        { term: '生成', count: 7 },
      ],
      traits: ['第一人称明显', '中长句'],
    }),
  )
}

export async function fetchOpinionMap(workspaceId: string, limit = 100): Promise<OpinionPoint[]> {
  return withDemo(
    () => http.get<OpinionPoint[]>(`${ws(workspaceId)}/ip-profiles/opinion-map?limit=${limit}`),
    () => demo.demoOpinionMap,
  )
}

export async function fetchOpinionAnalysis(workspaceId: string): Promise<OpinionAnalysis> {
  return withDemo(
    () => http.get<OpinionAnalysis>(`${ws(workspaceId)}/ip-profiles/opinion-analysis`),
    () => ({
      asset_ids: [...new Set(demo.demoOpinionMap.map((p) => p.content_id))],
      clusters: [
        {
          cluster_key: 'demo-tooling',
          label: '工具与判断',
          summary: '从工具热度转向可验证的判断',
          point_count: demo.demoOpinionMap.length,
          first_seen_at: demo.demoOpinionMap[0]?.observed_at ?? new Date().toISOString(),
          last_seen_at: demo.demoOpinionMap.at(-1)?.observed_at ?? new Date().toISOString(),
          current_statement: demo.demoOpinionMap.at(-1)?.statement ?? '',
          trend: 'REFINEMENT',
        },
      ],
      changes: [],
      points: demo.demoOpinionMap,
      warnings: [],
      skill_run_id: null,
      created_at: new Date().toISOString(),
    }),
  )
}

/** 触发观点聚类与变化分析。 */
export async function analyzeOpinionMap(workspaceId: string, assetIds: string[] = []): Promise<TaskRef> {
  return withDemo(
    () => http.post<TaskRef>(`${ws(workspaceId)}/ip-profiles/opinion-analysis`, {
      asset_ids: assetIds.length ? assetIds : null,
    }),
    () => ({ task_id: `demo-opinion-${Date.now()}`, dedup_key: null }),
  )
}


/* ── 创作 ─────────────────────────────────────────────────────── */

interface SessionApi {
  id: string
  goal: string
  audience: string
  format: string
  status: string
  resolved_count: number
  signal_count: number
  updated_at: string
  topic_id?: string | null
  research_mode?: string
}

interface IdeaApi {
  id: string
  session_id: string
  idea_type: string
  rank: number
  title: string
  one_liner: string
  thesis: string
  angle: string
  why_now: string
  why_you: string
  audience: string
  format: string
  evidence_refs: { signal_id: string; asset_id: string; asset_version: number; quote: string; title: string | null }[]
  source_asset_ids: string[]
  asset_gap: Record<string, unknown> | null
  fit_score: number
  novelty_score: number
  risk_score: number
  effort_score: number
  basis: Record<string, unknown>
  status: 'PROPOSED' | 'SELECTED' | 'REJECTED'
}

function mapSession(row: SessionApi): Session {
  return {
    id: row.id,
    goal: row.goal,
    audience: row.audience,
    format: row.format,
    status: row.status,
    idea_count: row.signal_count ?? 0,
    accepted_count: 0,
    updated_at: row.updated_at,
    resolved_asset_count: row.resolved_count ?? 0,
    topic_id: row.topic_id ?? null,
    research_mode: row.research_mode ?? 'ASSET',
  }
}

function mapIdea(row: IdeaApi): Idea {
  const sources = new Map<string, string>()
  for (const ref of row.evidence_refs ?? []) {
    if (!sources.has(ref.asset_id)) sources.set(ref.asset_id, ref.title || ref.asset_id)
  }
  for (const id of row.source_asset_ids ?? []) {
    if (!sources.has(id)) sources.set(id, id)
  }
  return {
    id: row.id,
    session_id: row.session_id,
    rank: row.rank,
    title: row.title,
    one_liner: row.one_liner,
    thesis: row.thesis,
    angle: row.angle,
    why_now: row.why_now,
    why_you: row.why_you,
    audience: row.audience,
    format: row.format,
    type: row.idea_type,
    fit: row.fit_score,
    novelty: row.novelty_score,
    risk: row.risk_score,
    effort: row.effort_score,
    status: row.status,
    source_assets: [...sources.entries()].map(([id, title]) => ({ id, title })),
    source_asset_ids: row.source_asset_ids,
    evidence_refs: row.evidence_refs ?? [],
    basis: row.basis,
    asset_gap: row.asset_gap,
  }
}

export async function fetchSessions(workspaceId: string): Promise<Session[]> {
  return withDemo(
    async () => (await http.get<SessionApi[]>(`${ws(workspaceId)}/creative/sessions`)).map(mapSession),
    () => demo.demoSessions,
  )
}

export async function fetchIdeas(workspaceId: string, sessionId: string): Promise<Idea[]> {
  return withDemo(
    async () =>
      (await http.get<IdeaApi[]>(`${ws(workspaceId)}/creative/sessions/${sessionId}/ideas`)).map(mapIdea),
    () => demo.demoIdeas,
  )
}

/** 创建创作会话。来源可以是全部、集合、标签或明确的一批资产。 */
export async function createCreativeSession(
  workspaceId: string,
  payload: {
    goal: string
    audience: string
    format: string
    constraints?: Record<string, unknown>
    source_scope?: { mode: 'ALL' | 'COLLECTION' | 'TAG' | 'ASSET' | 'TOPIC'; ids?: string[] }
    topic_id?: string | null
    research_mode?: 'ASSET' | 'TOPIC' | 'HYBRID'
  },
): Promise<Session> {
  return withDemo(
    async () => mapSession(await http.post<SessionApi>(`${ws(workspaceId)}/creative/sessions`, payload)),
    () => ({
      ...demo.demoSessions[0],
      id: `s-local-${Date.now()}`,
      goal: payload.goal,
      audience: payload.audience,
      format: payload.format,
      status: 'DRAFT',
      resolved_asset_count: payload.source_scope?.ids?.length ?? 0,
      topic_id: payload.topic_id ?? null,
      research_mode: payload.research_mode ?? 'ASSET',
    }),
  )
}

export async function mineSession(workspaceId: string, sessionId: string): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post(`${ws(workspaceId)}/creative/sessions/${sessionId}/mine`, {}),
    () => ({ task_id: `demo-mine-${Date.now()}` }),
  )
}

export async function generateIdeas(workspaceId: string, sessionId: string): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post(`${ws(workspaceId)}/creative/sessions/${sessionId}/ideas/generate`, {}),
    () => ({ task_id: `demo-ideas-${Date.now()}` }),
  )
}

/** 创意挖掘的前置步骤：先把资产正文抽成可引用的原子。 */
export async function extractAtoms(
  workspaceId: string,
  assetId: string,
  force = false,
): Promise<{ task_id: string }> {
  return withDemo(
    () =>
      http.post<{ task_id: string }>(
        `${ws(workspaceId)}/contents/${assetId}/atoms/extract${force ? '?force=true' : ''}`,
        {},
      ),
    () => ({ task_id: `demo-atoms-${Date.now()}` }),
  )
}

export async function fetchSignals(workspaceId: string, sessionId: string): Promise<CreativeSignal[]> {
  return withDemo(
    () => http.get<CreativeSignal[]>(`${ws(workspaceId)}/creative/sessions/${sessionId}/signals`),
    () => [
      {
        id: `signal-local-${sessionId}`,
        signal_type: 'TENSION',
        text: '准确率与采用率并不总是同向：用户更在意错误发生后能否挽回。',
        confidence: 0.9,
        evidences: demo.demoEvidence.map((e) => ({
          asset_id: e.asset_id,
          asset_version: 1,
          quote: e.quote,
          title: e.asset_title,
        })),
        created_at: new Date().toISOString(),
      },
    ],
  )
}

export async function selectIdea(
  workspaceId: string,
  ideaId: string,
): Promise<Idea> {
  return withDemo(
    async () => mapIdea(await http.post<IdeaApi>(`${ws(workspaceId)}/creative/ideas/${ideaId}/select`, {})),
    () => ({ ...demo.demoIdeas[0], status: 'SELECTED' }),
  )
}

/** 从已采纳创意生成简报；后端同时会排一个写初稿任务。 */
export async function createCreativeBrief(
  workspaceId: string,
  ideaId: string,
  contentType = 'ARTICLE',
): Promise<BriefRecord> {
  return withDemo(
    () => http.post<BriefRecord>(`${ws(workspaceId)}/creative/ideas/${ideaId}/brief?content_type=${contentType}`, {}),
    () => ({
      id: 'b-1',
      idea_id: ideaId,
      content_id: 'a-draft-1',
      brief: demoBriefEdit ?? demo.demoBrief,
      version: demoBriefVersion,
      draft_is_stale: false,
    }),
  )
}

export interface BriefRecord {
  id: string
  idea_id: string
  content_id: string | null
  /** 简报所属会话。写正文的任务挂在会话上，没有它就排不出稿子。 */
  conversation_id?: string | null
  /** 当前这一版简报对应的消息 id——写稿要照着「用户确认的那一版」写。 */
  brief_message_id?: string | null
  brief: Brief
  /** 最后一次改动时间。改过之后才晚于 created_at。 */
  created_at?: string
  updated_at?: string
  /** 这份简报产生过几个版本（含模型给的第一版）。 */
  version?: number
  /** 已有初稿是不是按旧版简报写的——为真就得提示重写。 */
  draft_is_stale?: boolean
}

/** 简报挂在创意上，不是独立资源：`GET /creative/ideas/{id}/brief`。 */
export async function fetchBriefForIdea(
  workspaceId: string,
  ideaId: string,
): Promise<BriefRecord | null> {
  return withDemo(
    () => http.get<BriefRecord>(`${ws(workspaceId)}/creative/ideas/${ideaId}/brief`),
    () => ({
      id: 'b-1',
      idea_id: ideaId,
      content_id: 'a-draft-1',
      brief: demoBriefEdit ?? demo.demoBrief,
      version: demoBriefVersion,
      draft_is_stale: false,
    }),
  ).catch(() => null)
}

/**
 * 改简报。只提交动过的字段，后端合并后按整体契约校验，通过才写新版本。
 *
 * 业务错误（422/409）必须原样抛出，不能像读接口那样降级成示例数据 ——
 * 那会让「改坏了被挡住」表现成「保存成功但内容没变」。
 */
export async function updateBrief(
  workspaceId: string,
  ideaId: string,
  patch: Partial<Brief> & { change_summary?: string },
): Promise<BriefRecord> {
  return withDemo(
    () =>
      http.patch<BriefRecord>(`${ws(workspaceId)}/creative/ideas/${ideaId}/brief`, patch),
    () => {
      // 演示模式在本地合并，行为跟后端对齐：提交什么就是什么，版本号照加。
      demoBriefEdit = { ...(demoBriefEdit ?? demo.demoBrief), ...patch } as Brief
      demoBriefVersion += 1
      return {
        id: 'b-1',
        idea_id: ideaId,
        content_id: 'a-draft-1',
        brief: demoBriefEdit,
        version: demoBriefVersion,
        draft_is_stale: false,
      }
    },
  )
}

export async function fetchVariants(workspaceId: string, assetId: string): Promise<Asset[]> {
  return withDemo(
    () => http.get<Asset[]>(`${ws(workspaceId)}/assets/${assetId}/variants`),
    () => demoVariantRows.get(assetId) ?? [],
  )
}

export async function createVariant(
  workspaceId: string,
  assetId: string,
  payload: {
    title?: string
    asset_type?: 'POST' | 'NOTE' | 'SUMMARY' | 'SCRIPT'
    body?: string
    collection_id?: string | null
  },
): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/assets/${assetId}/variants`, payload),
    () => {
      const parent = allDemoAssets().find((item) => item.id === assetId) ?? demo.demoAssets[0]
      const now = new Date().toISOString()
      const child: Asset = {
        ...parent,
        id: `demo-variant-${Date.now()}`,
        title: payload.title || `${parent.title} · 分发包`,
        asset_type: payload.asset_type ?? 'POST',
        asset_kind: 'DERIVED',
        status: 'DRAFT',
        summary: `从《${parent.title}》生成的可发布分发包`,
        source_type: 'GENERATED',
        source_ref: `variant_of:${assetId}`,
        parent_asset_id: assetId,
        variant_group_id: parent.variant_group_id ?? assetId,
        collection_id: payload.collection_id ?? parent.collection_id,
        current_version_number: 1,
        created_at: now,
        updated_at: now,
        ready_at: null,
        current_version: {
          id: `demo-variant-version-${Date.now()}`,
          version_number: 1,
          body: payload.body ?? parent.current_version?.body ?? '',
          created_at: now,
          created_by: null,
        },
      }
      demoVariantRows.set(assetId, [child, ...(demoVariantRows.get(assetId) ?? [])])
      return child
    },
  )
}

export async function detachVariant(workspaceId: string, assetId: string): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/assets/${assetId}/detach`, {}),
    () => ({ ...demo.demoAssets[0], id: assetId, parent_asset_id: null }),
  )
}

/** 初稿是一个资产；事实检查挂在资产上。 */
export async function fetchDraftByAsset(
  workspaceId: string,
  assetId: string,
): Promise<Draft | null> {
  if (dataMode.value === 'demo') return demo.demoDraft
  const asset = await getAsset(workspaceId, assetId).catch(() => null)
  if (!asset) return null
  const checks = await fetchFactCheck(workspaceId, assetId).catch(() => [])
  const body = asset.current_version?.body ?? ''
  return {
    asset_id: asset.id,
    brief_id: '',
    title: asset.title,
    body,
    chars: body.replace(/\s/g, '').length,
    fact_check: checks,
  }
}

export async function fetchFactCheck(
  workspaceId: string,
  assetId: string,
): Promise<FactCheckItem[]> {
  return withDemo(
    async () => {
      const out = await http.get<{
        asset_id: string
        version: number
        fact_check: FactCheckItem[] | { claims?: FactCheckItem[] } | null
      }>(`${ws(workspaceId)}/assets/${assetId}/fact-check`)
      if (Array.isArray(out.fact_check)) return out.fact_check
      if (out.fact_check && Array.isArray(out.fact_check.claims)) return out.fact_check.claims
      return []
    },
    () => demo.demoDraft.fact_check,
  )
}

export const demoEvidence = demo.demoEvidence
export const demoIdentity = { user: demo.demoUser, workspaces: demo.demoWorkspaces }

/* ── 任务 ─────────────────────────────────────────────────────── */

export async function fetchTasks(workspaceId: string): Promise<Task[]> {
  return withDemo(
    () => http.get<Task[]>(`${ws(workspaceId)}/tasks`),
    () => demo.demoTasks,
  )
}

export async function getTask(workspaceId: string, taskId: string): Promise<Task> {
  return withDemo(
    () => http.get<Task>(`${ws(workspaceId)}/tasks/${taskId}`),
    () => demo.demoTasks[0],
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
): Promise<{ task_id: string; dedup_key?: string }> {
  return withDemo(
    () =>
      http.post<{ task_id: string; dedup_key?: string }>(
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

export type { Asset, Brief, Draft, HotTopic, Idea, Lead, LeadBrief, OpinionPoint, Profile, Session, Task, Workspace }


/* ── 导入：文本 / 文件 / URL / 预签名原件 ─────────────────────── */

/** 直接上传文件，由后端解析 PDF / DOCX / Markdown / 纯文本并建索引。 */
export async function importFile(
  workspaceId: string,
  file: File,
  collectionId?: string,
  title?: string,
): Promise<ImportedAsset> {
  return withDemo(
    async () => {
      const form = new FormData()
      form.append('file', file, file.name)
      // collection_id 与 title 一起随表单提交，由后端一次事务写入；
      // 不再导入后再 PATCH：第二步失败会留下未归集合的资产并让用户误以为导入失败。
      if (collectionId) form.append('collection_id', collectionId)
      if (title?.trim()) form.append('title', title.trim())
      return http.upload<ImportedAsset>(`${ws(workspaceId)}/assets/import-file`, form)
    },
    () => ({
      asset: {
        ...demo.demoAssets[0],
        id: `a-local-${Date.now()}`,
        title: title?.trim() || file.name.replace(/\.[^.]+$/, ''),
        asset_type: 'ARTICLE',
        status: 'DRAFT',
        summary: `${file.name} · ${Math.ceil(file.size / 1024)} KB`,
        collection_id: collectionId ?? null,
        updated_at: new Date().toISOString(),
        tags: [],
      },
      chunks: 1,
    }),
  )
}

export async function importUrl(
  workspaceId: string,
  url: string,
  collectionId?: string,
  title?: string,
): Promise<ImportedAsset> {
  return withDemo(
    async () => {
      const payload: { url: string; collection_id?: string; title?: string } = { url }
      if (collectionId) payload.collection_id = collectionId
      if (title?.trim()) payload.title = title.trim()
      return http.post<ImportedAsset>(`${ws(workspaceId)}/assets/import-url`, payload)
    },
    () => ({
      asset: {
        ...demo.demoAssets[0],
        id: `a-local-${Date.now()}`,
        title: title?.trim() || '网页导入',
        asset_type: 'ARTICLE',
        status: 'DRAFT',
        summary: url,
        collection_id: collectionId ?? null,
        updated_at: new Date().toISOString(),
        tags: [],
      },
      chunks: 1,
    }),
  )
}

/* ── 批量导入：批次进度 / URL / 文件 / ZIP / OPML / RSS ─────────── */

export interface ImportBatchOptions {
  collection_id?: string
  parent_asset_id?: string
  visibility?: string
  language?: string
  asset_type?: string
  asset_kind?: string
}

const demoImportJobs = new Map<string, ImportJobDetail>()

function demoImportJob(
  workspaceId: string,
  kind: ImportJobDetail['kind'],
  refs: { ref: string; title?: string; kind?: ImportSourceKind }[],
  sourceName?: string,
): ImportJobDetail {
  const now = new Date().toISOString()
  const id = `import-local-${Date.now()}`
  const items: ImportJobItem[] = refs.map((entry, index) => ({
    id: `${id}-item-${index}`,
    job_id: id,
    source_kind: entry.kind ?? 'URL',
    source_ref: entry.ref,
    title: entry.title ?? null,
    status: 'SUCCEEDED',
    content_id: `asset-local-${Date.now()}-${index}`,
    mime: null,
    size_bytes: null,
    sha256: null,
    meta: {},
    result: { asset_id: `asset-local-${Date.now()}-${index}` },
    error_code: null,
    error_message: null,
    attempt: 1,
    task_id: null,
    created_at: now,
    started_at: now,
    finished_at: now,
  }))
  const job: ImportJobDetail = {
    id,
    workspace_id: workspaceId,
    kind,
    status: 'COMPLETED',
    created_by: 'demo',
    source_name: sourceName ?? null,
    options: {},
    total_items: items.length,
    succeeded_items: items.length,
    skipped_items: 0,
    failed_items: 0,
    cancelled_items: 0,
    started_at: now,
    finished_at: now,
    cancelled_at: null,
    created_at: now,
    updated_at: now,
    items,
  }
  demoImportJobs.set(id, job)
  return job
}

function appendBatchOptions(form: FormData, options: ImportBatchOptions): void {
  if (options.collection_id) form.append('collection_id', options.collection_id)
  if (options.parent_asset_id) form.append('parent_asset_id', options.parent_asset_id)
  if (options.visibility) form.append('visibility', options.visibility)
  if (options.language) form.append('language', options.language)
  if (options.asset_type) form.append('asset_type', options.asset_type)
  if (options.asset_kind) form.append('asset_kind', options.asset_kind)
}

export async function importUrlBatch(
  workspaceId: string,
  urls: string[],
  options: ImportBatchOptions = {},
): Promise<ImportJobDetail> {
  return withDemo(
    () =>
      http.post<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/urls`, {
        urls,
        ...options,
      }),
    () => demoImportJob(workspaceId, 'URL_BATCH', urls.map((url) => ({ ref: url }))),
  )
}

export async function importFilesBatch(
  workspaceId: string,
  files: File[],
  options: ImportBatchOptions = {},
): Promise<ImportJobDetail> {
  return withDemo(
    async () => {
      const form = new FormData()
      for (const file of files) form.append('files', file, file.name)
      appendBatchOptions(form, options)
      return http.upload<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/files`, form)
    },
    () =>
      demoImportJob(
        workspaceId,
        'FILE_BATCH',
        files.map((file) => ({ ref: file.name, title: file.name, kind: 'FILE' as const })),
      ),
  )
}

export async function importZipBatch(
  workspaceId: string,
  file: File,
  options: ImportBatchOptions = {},
): Promise<ImportJobDetail> {
  return withDemo(
    async () => {
      const form = new FormData()
      form.append('file', file, file.name)
      appendBatchOptions(form, options)
      return http.upload<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/zip`, form)
    },
    () => demoImportJob(workspaceId, 'ZIP', [{ ref: file.name, title: file.name, kind: 'FILE' }], file.name),
  )
}

export async function importOpmlBatch(
  workspaceId: string,
  file: File,
): Promise<ImportJobDetail> {
  return withDemo(
    async () => {
      const form = new FormData()
      form.append('file', file, file.name)
      return http.upload<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/opml`, form)
    },
    () =>
      demoImportJob(
        workspaceId,
        'OPML',
        [{ ref: file.name, title: file.name, kind: 'RSS_FEED' }],
        file.name,
      ),
  )
}

export async function importRssItemsBatch(
  workspaceId: string,
  eventIds: string[],
  titles: string[] = [],
): Promise<ImportJobDetail> {
  return withDemo(
    () =>
      http.post<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/rss-items`, {
        event_ids: eventIds,
      }),
    () =>
      demoImportJob(
        workspaceId,
        'RSS_ITEMS',
        eventIds.map((id, index) => ({
          ref: id,
          title: titles[index],
          kind: 'RSS_ITEM' as const,
        })),
      ),
  )
}

export async function listImportJobs(
  workspaceId: string,
  params: { kind?: string; status?: string; limit?: number; offset?: number } = {},
): Promise<ImportJob[]> {
  const qs = new URLSearchParams()
  if (params.kind) qs.set('kind', params.kind)
  if (params.status) qs.set('status', params.status)
  qs.set('limit', String(params.limit ?? 20))
  qs.set('offset', String(params.offset ?? 0))
  return withDemo(
    () => http.get<ImportJob[]>(`${ws(workspaceId)}/import-jobs?${qs.toString()}`),
    () => Array.from(demoImportJobs.values()).slice(0, params.limit ?? 20),
  )
}

export async function getImportJob(
  workspaceId: string,
  jobId: string,
): Promise<ImportJobDetail> {
  return withDemo(
    () => http.get<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/${jobId}`),
    () =>
      demoImportJobs.get(jobId) ??
      demoImportJob(workspaceId, 'URL_BATCH', [{ ref: jobId }]),
  )
}

export async function cancelImportJob(
  workspaceId: string,
  jobId: string,
): Promise<ImportJobDetail> {
  return withDemo(
    () => http.post<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/${jobId}/cancel`, {}),
    () => {
      const job = demoImportJobs.get(jobId)
      if (!job) return demoImportJob(workspaceId, 'URL_BATCH', [{ ref: jobId }])
      job.status = 'CANCELLED'
      job.cancelled_at = new Date().toISOString()
      job.cancelled_items = job.items.filter((item) => item.status !== 'SUCCEEDED').length
      return job
    },
  )
}

export async function retryFailedImportItems(
  workspaceId: string,
  jobId: string,
): Promise<ImportJobDetail> {
  return withDemo(
    () =>
      http.post<ImportJobDetail>(
        `${ws(workspaceId)}/import-jobs/${jobId}/retry-failed`,
        {},
      ),
    () => demoImportJobs.get(jobId) ?? demoImportJob(workspaceId, 'URL_BATCH', [{ ref: jobId }]),
  )
}

export async function updateAsset(
  workspaceId: string,
  assetId: string,
  patch: { collection_id?: string | null; title?: string; summary?: string | null },
): Promise<Asset> {
  return withDemo(
    () => http.patch<Asset>(`${ws(workspaceId)}/assets/${assetId}`, patch),
    () => ({
      ...(demo.demoAssets.find((a) => a.id === assetId) ?? demo.demoAssets[0]),
      ...patch,
      updated_at: new Date().toISOString(),
    }) as Asset,
  )
}

/** 第一步：拿对象存储直传 URL。 */
export async function presignKnowledge(
  workspaceId: string,
  file: File,
): Promise<PresignResult> {
  return withDemo(
    () =>
      http.post<PresignResult>(`${ws(workspaceId)}/knowledge/assets/presign`, {
        filename: file.name,
        size_bytes: file.size,
        mime: file.type || 'application/octet-stream',
      }),
    () => ({
      asset_id: `k-local-${Date.now()}`,
      upload_url: '',
      headers: { 'Content-Type': file.type || 'application/octet-stream' },
      expires_in: 900,
      storage_key: `local/${file.name}`,
    }),
  )
}

/** 第二步：浏览器直传对象存储。不能带 Cookie，签名只看 Host/Content-Type。 */
export async function uploadToPresigned(
  uploadUrl: string,
  file: File,
  headers: Record<string, string>,
): Promise<void> {
  if (!uploadUrl) {
    await new Promise((r) => setTimeout(r, 350))
    return
  }
  let response: Response
  try {
    response = await fetch(uploadUrl, {
      method: 'PUT',
      headers,
      body: file,
    })
  } catch (cause) {
    throw new ApiError(0, 'UPLOAD_NETWORK_ERROR', '对象存储不可达，原件归档失败', cause)
  }
  if (!response.ok) {
    throw new ApiError(
      response.status,
      'UPLOAD_FAILED',
      `对象存储拒绝了上传（${response.status}）`,
    )
  }
}

/** 第三步：告诉服务端上传完成，排解析任务。 */
export async function commitKnowledge(
  workspaceId: string,
  assetId: string,
): Promise<{ asset: KnowledgeAsset; duplicate: boolean }> {
  return withDemo(
    () =>
      http.post<{ asset: KnowledgeAsset; duplicate: boolean }>(
        `${ws(workspaceId)}/knowledge/assets/${assetId}/commit`,
        {},
      ),
    () => {
      const asset: KnowledgeAsset = {
        id: assetId,
        filename: 'demo.txt',
        mime: 'text/plain',
        size_bytes: 0,
        sha256: null,
        status: 'READY',
        error: null,
        char_count: 0,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      }
      if (!demoKnowledgeRows.some((row) => row.id === assetId)) demoKnowledgeRows.push(asset)
      return { asset, duplicate: false }
    },
  )
}

export async function listKnowledgeAssets(
  workspaceId: string,
  limit = 50,
): Promise<KnowledgeAsset[]> {
  return withDemo(
    () => http.get<KnowledgeAsset[]>(`${ws(workspaceId)}/knowledge/assets?limit=${limit}`),
    () => demoKnowledgeRows.slice(0, limit),
  )
}

export async function deleteKnowledgeAsset(workspaceId: string, assetId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/knowledge/assets/${assetId}`),
    () => {
      const index = demoKnowledgeRows.findIndex((row) => row.id === assetId)
      if (index >= 0) demoKnowledgeRows.splice(index, 1)
      return undefined
    },
  )
}

/* ── 导出 ─────────────────────────────────────────────────────── */

export function exportAssetMarkdown(workspaceId: string, assetId: string) {
  return downloadRequest(`${ws(workspaceId)}/assets/${assetId}/export`)
}

export function exportWorkspaceZip(workspaceId: string) {
  return downloadRequest(`${ws(workspaceId)}/assets/export`)
}

/* ── 回收站 ───────────────────────────────────────────────────── */

export async function listTrash(workspaceId: string, limit = 100): Promise<TrashedAsset[]> {
  return withDemo(
    () => http.get<TrashedAsset[]>(`${ws(workspaceId)}/assets/trash?limit=${limit}`),
    () => demoTrashRows.slice(0, limit),
  )
}

export async function restoreTrash(workspaceId: string, assetId: string): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/assets/${assetId}/trash/restore`, {}),
    () => {
      const index = demoTrashRows.findIndex((row) => row.id === assetId)
      if (index >= 0) demoTrashRows.splice(index, 1)
      return { ...demo.demoAssets[0], id: assetId, status: 'DRAFT' }
    },
  )
}

/* ── 集合 ─────────────────────────────────────────────────────── */

export async function createCollection(
  workspaceId: string,
  payload: { name: string; description?: string; kind?: Collection['kind'] },
): Promise<Collection> {
  return withDemo(
    () => http.post<Collection>(`${ws(workspaceId)}/collections`, payload),
    () => {
      const created: Collection = {
        id: `c-local-${Date.now()}`,
        name: payload.name,
        description: payload.description ?? null,
        kind: payload.kind ?? 'SERIES',
        status: 'ACTIVE',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      }
      demoCollectionRows.push(created)
      return created
    },
  )
}

export async function updateCollection(
  workspaceId: string,
  collectionId: string,
  payload: { name?: string; description?: string | null; kind?: Collection['kind'] },
): Promise<Collection> {
  return withDemo(
    () => http.patch<Collection>(`${ws(workspaceId)}/collections/${collectionId}`, payload),
    () => {
      const row = demoCollectionRows.find((c) => c.id === collectionId)
      const next: Collection = {
        ...(row ?? {
          id: collectionId,
          name: '演示集合',
          description: null,
          kind: 'SERIES',
          status: 'ACTIVE',
          created_at: new Date().toISOString(),
        }),
        name: payload.name ?? row?.name ?? '演示集合',
        description: payload.description ?? row?.description ?? null,
        kind: payload.kind ?? row?.kind ?? 'SERIES',
        updated_at: new Date().toISOString(),
      }
      if (row) Object.assign(row, next)
      else demoCollectionRows.push(next)
      return next
    },
  )
}

export async function archiveCollection(
  workspaceId: string,
  collectionId: string,
): Promise<Collection> {
  return withDemo(
    () => http.post<Collection>(`${ws(workspaceId)}/collections/${collectionId}/archive`, {}),
    () => {
      const row = demoCollectionRows.find((c) => c.id === collectionId)
      if (row) {
        row.status = 'ARCHIVED'
        row.updated_at = new Date().toISOString()
        return row
      }
      return {
        id: collectionId,
        name: '演示集合',
        description: null,
        kind: 'SERIES',
        status: 'ARCHIVED',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      }
    },
  )
}

/* ── 成员与邀请 ───────────────────────────────────────────────── */

export async function listMembers(workspaceId: string): Promise<WorkspaceMember[]> {
  return withDemo(
    () => http.get<WorkspaceMember[]>(`${ws(workspaceId)}/members`),
    () => demoMemberRows,
  )
}

export async function listInvites(workspaceId: string): Promise<WorkspaceInvite[]> {
  return withDemo(
    () => http.get<WorkspaceInvite[]>(`${ws(workspaceId)}/invites`),
    () => demoInviteRows,
  )
}

export async function createInvite(
  workspaceId: string,
  payload: { email: string; role: 'ADMIN' | 'EDITOR' | 'VIEWER' },
): Promise<CreatedInvite> {
  return withDemo(
    () => http.post<CreatedInvite>(`${ws(workspaceId)}/invites`, payload),
    () => {
      const invite: WorkspaceInvite = {
        id: `i-local-${Date.now()}`,
        email: payload.email,
        role: payload.role,
        created_at: new Date().toISOString(),
        expires_at: new Date(Date.now() + 7 * 86400000).toISOString(),
      }
      demoInviteRows.push(invite)
      return { invite, link: `https://xing.local/invite/demo-${Date.now()}` }
    },
  )
}

export async function resendInvite(workspaceId: string, inviteId: string): Promise<CreatedInvite> {
  return withDemo(
    () => http.post<CreatedInvite>(`${ws(workspaceId)}/invites/${inviteId}/resend`, {}),
    () => {
      const invite = demoInviteRows.find((row) => row.id === inviteId)
      if (!invite) throw new Error('邀请不存在或已被处理')
      invite.expires_at = new Date(Date.now() + 7 * 86400000).toISOString()
      return { invite: { ...invite }, link: `https://xing.local/invite/demo-${Date.now()}` }
    },
  )
}

export async function revokeInvite(workspaceId: string, inviteId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/invites/${inviteId}`),
    () => {
      const index = demoInviteRows.findIndex((row) => row.id === inviteId)
      if (index >= 0) demoInviteRows.splice(index, 1)
      return undefined
    },
  )
}

export async function updateMemberRole(
  workspaceId: string,
  userId: string,
  role: 'ADMIN' | 'EDITOR' | 'VIEWER',
): Promise<void> {
  await withDemo(
    () => http.patch(`${ws(workspaceId)}/members/${userId}`, { role }),
    () => {
      const row = demoMemberRows.find((m) => m.user_id === userId)
      if (row) row.role = role
      return undefined
    },
  )
}

export async function removeMember(workspaceId: string, userId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/members/${userId}`),
    () => {
      const index = demoMemberRows.findIndex((m) => m.user_id === userId)
      if (index >= 0) demoMemberRows.splice(index, 1)
      return undefined
    },
  )
}

export async function transferOwnership(workspaceId: string, userId: string): Promise<void> {
  await withDemo(
    () => http.post(`${ws(workspaceId)}/members/${userId}/transfer-ownership`, {}),
    () => {
      for (const row of demoMemberRows) {
        if (row.user_id === userId) row.role = 'OWNER'
      }
      return undefined
    },
  )
}

/* ── Skill / Tool 注册表 ──────────────────────────────────────── */

export async function listSkills(workspaceId: string): Promise<Skill[]> {
  return withDemo(
    () => http.get<Skill[]>(`${ws(workspaceId)}/skills`),
    () => [
      { key: 'variant.post', name: '帖子变体', description: '把长文压成可直接发布的帖子', status: 'ACTIVE', current_version: 3, workspace_id: null, version: { version: 3, definition: {}, input_schema: {}, output_schema: {}, prompt_fragments: {}, tool_allowlist: [], model_policy: {}, budget: {}, created_at: new Date().toISOString() } },
      { key: 'article_brief', name: '文章简报', description: '从资产生成可编辑简报', status: 'ACTIVE', current_version: 1, workspace_id: null, version: { version: 1, definition: {}, input_schema: {}, output_schema: {}, prompt_fragments: {}, tool_allowlist: [], model_policy: {}, budget: {}, created_at: new Date().toISOString() } },
    ],
  )
}

export async function listTools(workspaceId: string): Promise<Tool[]> {
  return withDemo(
    () => http.get<Tool[]>(`${ws(workspaceId)}/tools`),
    () => [
      { key: 'retrieval.search', name: '混合检索', description: '向量 + 全文 RRF 融合', kind: 'READ', side_effect: 'NONE', status: 'ACTIVE', current_version: 1, workspace_id: null, version: { version: 1, input_schema: {}, output_schema: {}, handler_key: 'retrieval.search', timeout_ms: 15000, cost_policy: {}, created_at: new Date().toISOString() } },
      { key: 'asset.import', name: '资产导入', description: '文本/文件/URL 入库并切片', kind: 'WRITE', side_effect: 'WRITE_DB', status: 'ACTIVE', current_version: 1, workspace_id: null, version: { version: 1, input_schema: {}, output_schema: {}, handler_key: 'asset.import', timeout_ms: 60000, cost_policy: {}, created_at: new Date().toISOString() } },
    ],
  )
}
