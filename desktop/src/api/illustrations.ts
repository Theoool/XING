import { downloadRequest, http } from './client'
import { ws } from './index'

export interface MediaAsset {
  id: string
  provider: string
  source_type: string
  source_domain: string | null
  source_page_url: string | null
  author: string | null
  license_type: string
  license_url: string | null
  attribution_text: string | null
  caption: string | null
  alt_text: string | null
  tags: string[]
  width: number
  height: number
  ai_generated: boolean
  created_at: string
  url: string | null
  thumb_url: string | null
}

export interface IllustrationCandidate {
  id: string
  media_asset_id: string
  source_type: 'LIBRARY' | 'WEB' | 'AI'
  score: number
  reason: string
  rank: number
  status: string
  vision_score: number | null
  vision_reason: string | null
  media: MediaAsset
}

export interface IllustrationSlot {
  id: string
  content_id: string
  content_version_id: string
  slot_key: string
  role: 'COVER' | 'INLINE'
  anchor_segment_index: number | null
  anchor_segment_hash: string | null
  anchor_text: string | null
  purpose: string
  search_brief: string
  visual_brief: string
  search_queries: string[]
  source_preference: string
  style_key: string
  aspect_ratio: string
  status: string
  selected_candidate_id: string | null
  candidates: IllustrationCandidate[]
}

export interface IllustrationList {
  content_id: string
  version_number: number
  version_id: string
  plan_id: string | null
  slots: IllustrationSlot[]
}

export interface TaskRef {
  task_id: string
  dedup_key: string | null
}

export async function fetchIllustrations(
  workspaceId: string,
  contentId: string,
  versionNumber?: number,
): Promise<IllustrationList> {
  const query = versionNumber ? `?version_number=${versionNumber}` : ''
  return http.get<IllustrationList>(
    `${ws(workspaceId)}/contents/${contentId}/illustrations${query}`,
  )
}

export async function runIllustrations(
  workspaceId: string,
  contentId: string,
  payload: { max_inline?: number; auto_attach?: boolean; style_key?: string; force?: boolean } = {},
): Promise<TaskRef> {
  return http.post<TaskRef>(`${ws(workspaceId)}/contents/${contentId}/illustrations/run`, {
    max_inline: payload.max_inline ?? 3,
    auto_attach: payload.auto_attach ?? true,
    style_key: payload.style_key ?? 'editorial_film',
    force: payload.force ?? false,
  })
}

export async function rerunSlot(
  workspaceId: string,
  slotId: string,
  instruction?: string,
): Promise<TaskRef> {
  const query = instruction ? `?instruction=${encodeURIComponent(instruction)}` : ''
  return http.post<TaskRef>(`${ws(workspaceId)}/illustration-slots/${slotId}/rerun${query}`)
}

export async function selectCandidate(
  workspaceId: string,
  candidateId: string,
): Promise<{ slot_id: string; candidate_id: string; status: string }> {
  return http.post(`${ws(workspaceId)}/illustration-candidates/${candidateId}/select`)
}

export async function rejectCandidate(
  workspaceId: string,
  candidateId: string,
): Promise<{ slot_id: string; candidate_id: string; status: string }> {
  return http.post(`${ws(workspaceId)}/illustration-candidates/${candidateId}/reject`)
}


export async function exportIllustrations(
  workspaceId: string,
  contentId: string,
  versionNumber?: number,
): Promise<{ blob: Blob; filename: string }> {
  const query = versionNumber ? `?version_number=${versionNumber}` : ''
  return downloadRequest(
    `${ws(workspaceId)}/contents/${contentId}/illustrations/export${query}`,
  )
}
