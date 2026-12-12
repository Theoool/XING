import { http } from './client'
import { withDemo, ws } from './index'

export type ResourceVisibility = 'PRIVATE' | 'WORKSPACE' | 'SHARED'
export type ResourceCapability = 'READ' | 'WRITE' | 'MANAGE'
export type AclRole = 'OWNER' | 'ADMIN' | 'EDITOR' | 'VIEWER'

export interface PermissionGrantIn {
  subject_type: 'USER' | 'ROLE'
  user_id?: string | null
  role?: AclRole | null
  capability: ResourceCapability
}

export interface PermissionGrantOut extends PermissionGrantIn {
  id: string
  display_name?: string | null
}

export interface ResourcePermissions {
  resource_type: 'CONTENT' | 'COLLECTION'
  resource_id: string
  visibility: ResourceVisibility
  effective_capabilities: ResourceCapability[]
  grants: PermissionGrantOut[]
}

const fallback = (resourceType: 'CONTENT' | 'COLLECTION', resourceId: string): ResourcePermissions => ({
  resource_type: resourceType,
  resource_id: resourceId,
  visibility: 'WORKSPACE',
  effective_capabilities: ['READ', 'WRITE', 'MANAGE'],
  grants: [],
})

export async function getAssetPermissions(workspaceId: string, assetId: string): Promise<ResourcePermissions> {
  return withDemo(
    () => http.get<ResourcePermissions>(`${ws(workspaceId)}/assets/${assetId}/permissions`),
    () => fallback('CONTENT', assetId),
  )
}

export async function setAssetPermissions(
  workspaceId: string,
  assetId: string,
  payload: { visibility: ResourceVisibility; grants: PermissionGrantIn[] },
): Promise<ResourcePermissions> {
  return withDemo(
    () => http.put<ResourcePermissions>(`${ws(workspaceId)}/assets/${assetId}/permissions`, payload),
    () => ({ ...fallback('CONTENT', assetId), ...payload, grants: payload.grants.map((g, i) => ({ ...g, id: `demo-${i}` })) }),
  )
}

export async function getCollectionPermissions(
  workspaceId: string,
  collectionId: string,
): Promise<ResourcePermissions> {
  return withDemo(
    () => http.get<ResourcePermissions>(`${ws(workspaceId)}/collections/${collectionId}/permissions`),
    () => fallback('COLLECTION', collectionId),
  )
}

export async function setCollectionPermissions(
  workspaceId: string,
  collectionId: string,
  payload: { visibility: ResourceVisibility; grants: PermissionGrantIn[] },
): Promise<ResourcePermissions> {
  return withDemo(
    () => http.put<ResourcePermissions>(`${ws(workspaceId)}/collections/${collectionId}/permissions`, payload),
    () => ({ ...fallback('COLLECTION', collectionId), ...payload, grants: payload.grants.map((g, i) => ({ ...g, id: `demo-${i}` })) }),
  )
}
