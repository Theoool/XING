import { http } from '../client'
import * as demo from '../demo'
import type { AssetCandidate, AssetPipeline, EventClue, EventClueResult, EventFeedItem, HotTopic, Lead, LeadBrief, OpinionAnalysis, OpinionPoint, Profile, Recommendation } from '../types'
import { dataMode, isExpected404, withDemo, ws } from './shared'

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
  hours?: number,
): Promise<Lead[]> {
  const params = new URLSearchParams({ kind, limit: String(limit) })
  // 默认窗口属于后端业务规则；未显式覆盖时不把 48/168 再写一遍。
  if (hours !== undefined) params.set('hours', String(hours))
  return withDemo(
    () => http.get<Lead[]>(`${ws(workspaceId)}/leads?${params.toString()}`),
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
  hours?: number,
): Promise<{ judged: number; topic: number; material: number; none: number }> {
  const params = new URLSearchParams({ kind, limit: String(limit) })
  if (hours !== undefined) params.set('hours', String(hours))
  return withDemo(
    () =>
      http.post<{ judged: number; topic: number; material: number; none: number }>(
        `${ws(workspaceId)}/leads/judge?${params.toString()}`,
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
  options: { instruction?: string; changeSummary?: string; preserveIdentity?: boolean } = {},
): Promise<TaskRef> {
  return withDemo(
    () => http.post<TaskRef>(`${ws(workspaceId)}/ip-profiles/derive-evidence`, {
      asset_ids: assetIds.length ? assetIds : null,
      instruction: options.instruction || null,
      change_summary: options.changeSummary || '从资产反推带证据的画像草案',
      preserve_identity: options.preserveIdentity ?? true,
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

export async function fetchOpinionAnalysis(workspaceId: string): Promise<OpinionAnalysis | null> {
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
          trend: 'REFINEMENT' as const,
        },
      ],
      changes: [],
      points: demo.demoOpinionMap,
      warnings: [],
      recipe_run_id: null,
      created_at: new Date().toISOString(),
    }),
  ).catch((error) => {
    if (isExpected404(error, 'OPINION_ANALYSIS_NOT_FOUND')) return null
    throw error
  })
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
