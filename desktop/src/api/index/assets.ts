import { downloadRequest, http } from '../client'
import * as demo from '../demo'
import type { Asset, Collection, ImportedAsset, TrashedAsset } from '../types'
import { demoVariantRows, withDemo, ws } from './shared'

/** 演示模式下让集合/邀请/回收站也能“记住”操作，否则点完像没发生。 */
const demoCollectionRows: Collection[] = demo.demoCollections.map((c) => ({
  ...c,
  description: null,
  kind: 'SERIES',
  status: 'ACTIVE',
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
}))

const demoTrashRows: TrashedAsset[] = []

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

export function allDemoAssets(): Asset[] {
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
  payload: { title: string; text: string; asset_type?: string; collection_id?: string; summary?: string; source_ref?: string },
): Promise<ImportedAsset> {
  return withDemo(
    () =>
      http.post<ImportedAsset>(`${ws(workspaceId)}/assets/import`, {
        title: payload.title,
        text: payload.text,
        asset_type: payload.asset_type ?? 'NOTE',
        asset_kind: 'SOURCE',
        source_type: 'PASTE',
        source_ref: payload.source_ref ?? null,
        summary: payload.summary ?? null,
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
