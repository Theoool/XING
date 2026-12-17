import { http } from './client'
import * as demo from './demo'
import { withDemo, ws } from './index'
import type { KnowledgeAsset } from './types'

export type KnowledgeKind = 'EXPERIENCE' | 'KNOWLEDGE' | 'OPINION' | 'CASE' | 'PRODUCT' | 'BRAND'
/** 用途分区。和 kind 不是一回事：同一条观点可以放观点库，也可以当素材。 */
export type KnowledgeLibrary = 'INBOX' | 'OPINION' | 'MATERIAL' | 'FACT'
export type ItemGranularity = 'ATOM' | 'PASSAGE' | 'DOCUMENT'
export type ItemOrigin = 'UPLOAD' | 'CONTENT' | 'API' | 'MANUAL' | 'RETRO'
export type SourceGrade = 'PRIMARY' | 'AUTHORITY' | 'MEDIA' | 'EXPERIENCE' | 'RUMOR'
export type ItemRights = 'OWNED' | 'LICENSED' | 'PUBLIC_DOMAIN' | 'UNKNOWN'

export interface KnowledgeItemBrief {
  id: string
  asset_id: string | null
  source_asset_id: string | null
  kind: KnowledgeKind
  library: KnowledgeLibrary
  /** 未归档 = null。归档到栏目是「这条素材属于哪个内容方向」的唯一答案。 */
  pillar_id: string | null
  granularity: ItemGranularity
  origin: ItemOrigin
  title: string | null
  excerpt: string
  char_count: number
  confirmed_by_user: boolean
  visibility: string
  created_at: string
}

export interface KnowledgeItem extends Omit<KnowledgeItemBrief, 'excerpt' | 'char_count'> {
  source_version_number: number | null
  body: string
  evidence_quote: string | null
  confidence: number
  source_grade: SourceGrade | null
  /** source_grade 的数值投影（1 = 一手 … 5 = 传闻），由数据库生成，只读。 */
  source_rank: number | null
  rights: ItemRights
  updated_at: string
}

export interface SearchHit {
  chunk_id: string
  score: number
  hit_path: 'VEC' | 'FTS' | 'BOTH'
  content: string
  seq: number
  token_count: number
  item_id: string
  item_kind: KnowledgeKind
  item_title: string | null
  asset_id: string | null
  source_asset_id: string | null
  filename: string
}

export interface LibraryUsage {
  library: KnowledgeLibrary
  items: number
  archived: number
  used: number
  /** 召回次数，仅供参考：召回不等于采用，所以它不进调用率分子。 */
  retrieved: number
}

export interface PillarUsage {
  pillar_id: string
  name: string
  items: number
  used: number
}

export interface PillarOption {
  id: string
  name: string
  weight: number
}

export interface UsageSummary {
  stale_days: number
  total_items: number
  /** 已归栏目的总数。 */
  archived: number
  /** 已归栏目但还没满 stale_days 天的。将来会进分母，现在不算。 */
  maturing: number
  /** 已归档里最老的那条入库几天。null 表示一条都没归档。 */
  oldest_archived_days: number | null
  /** 分母：入库满 stale_days 天且已归栏目的原子。 */
  eligible: number
  /** 分子：其中有过的 INJECTED 或 CITED。 */
  used_eligible: number
  usage_rate: number
  profile_id: string | null
  by_library: LibraryUsage[]
  by_pillar: PillarUsage[]
  /** 零调用清单：已归档、满期、从没进过 prompt。 */
  unused: KnowledgeItemBrief[]
  unused_total: number
  pillars: PillarOption[]
}

export interface BulkArchiveOut {
  updated: number
  /** 传上来但不在本工作区的 id 数。 */
  missing: number
}

const now = () => new Date().toISOString()
const demoItem: KnowledgeItem = {
  id: 'ki-demo-1',
  asset_id: null,
  source_asset_id: demo.demoAssets[1].id,
  source_version_number: 1,
  kind: 'OPINION',
  library: 'OPINION',
  pillar_id: null,
  granularity: 'ATOM',
  origin: 'CONTENT',
  title: '可撤销性比准确率更重要',
  body: '用户不是不信任模型，是不信任自己无法挽回。',
  evidence_quote: '用户不是不信任模型，是不信任自己无法挽回。',
  confidence: 0.9,
  source_grade: 'AUTHORITY',
  source_rank: 2,
  rights: 'OWNED',
  confirmed_by_user: false,
  visibility: 'PRIVATE',
  created_at: now(),
  updated_at: now(),
}

const demoBrief: KnowledgeItemBrief = {
  ...demoItem,
  excerpt: '用户不是不信任模型，是不信任自己无法挽回。',
  char_count: 24,
}

const demoPillars: PillarOption[] = [
  { id: 'pillar-1', name: 'AI 采用率', weight: 0.4 },
  { id: 'pillar-2', name: '内容系统', weight: 0.35 },
]

const demoUsage: UsageSummary = {
  stale_days: 30,
  total_items: 1,
  archived: 0,
  maturing: 0,
  oldest_archived_days: null,
  eligible: 0,
  used_eligible: 0,
  usage_rate: 0,
  profile_id: 'profile-demo',
  by_library: [{ library: 'OPINION', items: 1, archived: 0, used: 0, retrieved: 0 }],
  by_pillar: [],
  unused: [],
  unused_total: 0,
  pillars: demoPillars,
}

export async function listKnowledgeItems(
  workspaceId: string,
  params: {
    kind?: string
    library?: string
    pillar_id?: string
    unarchived?: boolean
    confirmed?: boolean
    asset_id?: string
    limit?: number
  } = {},
): Promise<KnowledgeItemBrief[]> {
  const qs = new URLSearchParams()
  if (params.kind) qs.set('kind', params.kind)
  if (params.library) qs.set('library', params.library)
  if (params.pillar_id) qs.set('pillar_id', params.pillar_id)
  if (params.unarchived) qs.set('unarchived', 'true')
  if (params.confirmed !== undefined) qs.set('confirmed', String(params.confirmed))
  if (params.asset_id) qs.set('asset_id', params.asset_id)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () => http.get<KnowledgeItemBrief[]>(`${ws(workspaceId)}/knowledge/items${qs.toString() ? `?${qs}` : ''}`),
    () => [demoBrief],
  )
}

export async function getKnowledgeItem(workspaceId: string, itemId: string): Promise<KnowledgeItem> {
  return withDemo(
    () => http.get<KnowledgeItem>(`${ws(workspaceId)}/knowledge/items/${itemId}`),
    () => ({ ...demoItem, id: itemId }),
  )
}

export async function updateKnowledgeItem(
  workspaceId: string,
  itemId: string,
  payload: {
    kind?: KnowledgeKind
    title?: string
    body?: string
    visibility?: string
    confirmed?: boolean
    library?: KnowledgeLibrary
    pillar_id?: string
    granularity?: ItemGranularity
    source_grade?: SourceGrade
    rights?: ItemRights
  },
): Promise<KnowledgeItem> {
  return withDemo(
    () => http.patch<KnowledgeItem>(`${ws(workspaceId)}/knowledge/items/${itemId}`, payload),
    () => ({ ...demoItem, ...payload, id: itemId, updated_at: now() } as KnowledgeItem),
  )
}

export async function bulkArchiveKnowledgeItems(
  workspaceId: string,
  payload: { item_ids: string[]; library?: KnowledgeLibrary; pillar_id?: string },
): Promise<BulkArchiveOut> {
  return withDemo(
    () => http.post<BulkArchiveOut>(`${ws(workspaceId)}/knowledge/items/bulk-archive`, payload),
    () => ({ updated: payload.item_ids.length, missing: 0 }),
  )
}

export async function getKnowledgeUsage(
  workspaceId: string,
  params: { stale_days?: number; limit?: number; offset?: number } = {},
): Promise<UsageSummary> {
  const qs = new URLSearchParams()
  if (params.stale_days) qs.set('stale_days', String(params.stale_days))
  if (params.limit) qs.set('limit', String(params.limit))
  if (params.offset) qs.set('offset', String(params.offset))
  return withDemo(
    () => http.get<UsageSummary>(`${ws(workspaceId)}/knowledge/usage${qs.toString() ? `?${qs}` : ''}`),
    () => demoUsage,
  )
}

export async function searchKnowledge(workspaceId: string, q: string, k = 8): Promise<SearchHit[]> {
  return withDemo(
    () => http.get<SearchHit[]>(`${ws(workspaceId)}/knowledge/search?q=${encodeURIComponent(q)}&k=${k}`),
    () => [],
  )
}

export async function listOriginals(workspaceId: string, limit = 50): Promise<KnowledgeAsset[]> {
  return withDemo(
    () => http.get<KnowledgeAsset[]>(`${ws(workspaceId)}/knowledge/assets?limit=${limit}`),
    () => [],
  )
}

export async function deleteOriginal(workspaceId: string, assetId: string): Promise<void> {
  await withDemo(() => http.delete(`${ws(workspaceId)}/knowledge/assets/${assetId}`), () => undefined)
}
