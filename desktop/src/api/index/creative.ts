import { http } from '../client'
import * as demo from '../demo'
import type { Asset, Brief, CreativeSignal, Draft, FactCheckItem, Idea, Session } from '../types'
import { allDemoAssets, getAsset } from './assets'
import { dataMode, demoVariantRows, withDemo, ws } from './shared'

/** 演示模式下简报被改过的样子，以及它现在到第几版。 */
let demoBriefEdit: Brief | null = null

let demoBriefVersion = 1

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
