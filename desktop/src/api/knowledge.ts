import { http } from './client'
import * as demo from './demo'
import { withDemo, ws } from './index'
import type { KnowledgeAsset } from './types'

export type KnowledgeKind = 'EXPERIENCE' | 'KNOWLEDGE' | 'OPINION' | 'CASE' | 'PRODUCT' | 'BRAND'

export interface KnowledgeItemBrief {
  id: string
  asset_id: string | null
  source_asset_id: string | null
  kind: KnowledgeKind
  title: string | null
  excerpt: string
  char_count: number
  confirmed_by_user: boolean
  visibility: string
  created_at: string
}

export interface KnowledgeItem extends KnowledgeItemBrief {
  source_version_number: number | null
  body: string
  evidence_quote: string | null
  confidence: number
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

const now = () => new Date().toISOString()
const demoItem: KnowledgeItem = {
  id: 'ki-demo-1',
  asset_id: null,
  source_asset_id: demo.demoAssets[1].id,
  source_version_number: 1,
  kind: 'OPINION',
  title: '可撤销性比准确率更重要',
  excerpt: '用户不是不信任模型，是不信任自己无法挽回。',
  body: '用户不是不信任模型，是不信任自己无法挽回。',
  evidence_quote: '用户不是不信任模型，是不信任自己无法挽回。',
  char_count: 24,
  confidence: 0.9,
  confirmed_by_user: false,
  visibility: 'PRIVATE',
  created_at: now(),
  updated_at: now(),
}

export async function listKnowledgeItems(
  workspaceId: string,
  params: { kind?: string; confirmed?: boolean; asset_id?: string; limit?: number } = {},
): Promise<KnowledgeItemBrief[]> {
  const qs = new URLSearchParams()
  if (params.kind) qs.set('kind', params.kind)
  if (params.confirmed !== undefined) qs.set('confirmed', String(params.confirmed))
  if (params.asset_id) qs.set('asset_id', params.asset_id)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () => http.get<KnowledgeItemBrief[]>(`${ws(workspaceId)}/knowledge/items${qs.toString() ? `?${qs}` : ''}`),
    () => [demoItem],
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
  payload: { kind?: KnowledgeKind; title?: string; body?: string; visibility?: string; confirmed?: boolean },
): Promise<KnowledgeItem> {
  return withDemo(
    () => http.patch<KnowledgeItem>(`${ws(workspaceId)}/knowledge/items/${itemId}`, payload),
    () => ({ ...demoItem, ...payload, id: itemId, updated_at: now() } as KnowledgeItem),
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
