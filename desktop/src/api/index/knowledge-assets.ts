import { ApiError, http } from '../client'
import type { KnowledgeAsset, PresignResult } from '../types'
import { withDemo, ws } from './shared'

const demoKnowledgeRows: KnowledgeAsset[] = []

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
