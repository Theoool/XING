import { http } from './client'
import * as demo from './demo'
import { withDemo, ws } from './index'
import type { Asset, AssetVersion } from './types'

export interface Tag {
  id: string
  dimension: string
  name: string
  description: string | null
  parent_id: string | null
  status: string
  created_at: string
  updated_at: string
}

export interface AssetTag {
  id: string
  dimension: string
  name: string
  description: string | null
  confidence: number
  source: string
}

export async function listAssetVersions(workspaceId: string, assetId: string): Promise<AssetVersion[]> {
  return withDemo(
    () => http.get<AssetVersion[]>(`${ws(workspaceId)}/assets/${assetId}/versions`),
    () => [
      {
        id: 'version-demo-1',
        version_number: 1,
        body: demo.demoAssets[0].current_version?.body ?? '',
        created_at: new Date().toISOString(),
        created_by: null,
      },
    ],
  )
}

export async function addAssetVersion(
  workspaceId: string,
  assetId: string,
  payload: { body: string; title?: string; change_summary?: string; source?: string },
): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/assets/${assetId}/versions`, payload),
    () => ({ ...demo.demoAssets[0], id: assetId, current_version_number: 2 }),
  )
}

export async function archiveAsset(workspaceId: string, assetId: string): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/assets/${assetId}/archive`, {}),
    () => ({ ...demo.demoAssets[0], id: assetId, status: 'ARCHIVED' }),
  )
}

export async function restoreArchivedAsset(workspaceId: string, assetId: string): Promise<Asset> {
  return withDemo(
    () => http.post<Asset>(`${ws(workspaceId)}/assets/${assetId}/restore`, {}),
    () => ({ ...demo.demoAssets[0], id: assetId, status: 'DRAFT' }),
  )
}

export async function reindexAsset(workspaceId: string, assetId: string): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post<{ task_id: string }>(`${ws(workspaceId)}/assets/${assetId}/reindex`, {}),
    () => ({ task_id: `demo-reindex-${Date.now()}` }),
  )
}

export async function generateVariant(
  workspaceId: string,
  assetId: string,
  payload: {
    asset_type: string
    skill_key?: string
    instruction?: string
    audience?: string
    collection_id?: string | null
  },
): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post<{ task_id: string }>(`${ws(workspaceId)}/assets/${assetId}/variants/generate`, payload),
    () => ({ task_id: `demo-variant-${Date.now()}` }),
  )
}

export async function listTags(workspaceId: string): Promise<Tag[]> {
  return withDemo(
    () => http.get<Tag[]>(`${ws(workspaceId)}/taxonomy/tags`),
    () => demo.demoTags.map((name, i) => ({
      id: `tag-local-${i}`,
      dimension: 'TOPIC',
      name,
      description: null,
      parent_id: null,
      status: 'ACTIVE',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    })),
  )
}

export async function createTag(
  workspaceId: string,
  payload: { dimension: string; name: string; description?: string },
): Promise<Tag> {
  return withDemo(
    () => http.post<Tag>(`${ws(workspaceId)}/taxonomy/tags`, payload),
    () => ({
      id: `tag-local-${Date.now()}`,
      dimension: payload.dimension,
      name: payload.name,
      description: payload.description ?? null,
      parent_id: null,
      status: 'ACTIVE',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }),
  )
}

export async function updateTag(
  workspaceId: string,
  tagId: string,
  payload: { name?: string; description?: string | null },
): Promise<Tag> {
  return withDemo(
    () => http.patch<Tag>(`${ws(workspaceId)}/taxonomy/tags/${tagId}`, payload),
    () => ({
      id: tagId,
      dimension: 'TOPIC',
      name: payload.name ?? '标签',
      description: payload.description ?? null,
      parent_id: null,
      status: 'ACTIVE',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }),
  )
}

export async function archiveTag(workspaceId: string, tagId: string): Promise<Tag> {
  return withDemo(
    () => http.post<Tag>(`${ws(workspaceId)}/taxonomy/tags/${tagId}/archive`, {}),
    () => ({
      id: tagId,
      dimension: 'TOPIC',
      name: '标签',
      description: null,
      parent_id: null,
      status: 'ARCHIVED',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }),
  )
}

export async function listAssetTags(workspaceId: string, assetId: string): Promise<AssetTag[]> {
  return withDemo(
    () => http.get<AssetTag[]>(`${ws(workspaceId)}/assets/${assetId}/tags`),
    () => [],
  )
}

export async function setAssetTags(workspaceId: string, assetId: string, tagIds: string[]): Promise<AssetTag[]> {
  return withDemo(
    () => http.put<AssetTag[]>(`${ws(workspaceId)}/assets/${assetId}/tags`, { tag_ids: tagIds }),
    () => [],
  )
}
