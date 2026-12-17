import { http } from './client'
import { ws } from './index'

export interface TitleCandidate {
  title: string
  style: 'OPINION' | 'NUMBER' | 'CONTRAST' | 'QUESTION' | 'HOWTO'
  promise: string
  risk: string
}

export interface TitleCandidateSet {
  content_id: string
  titles: TitleCandidate[]
  recommended_index: number
  recommended_title: string
  summary: string
  cover_copy: string
  degraded: boolean
  task_id: string | null
  /** ready=完整候选；degraded=只有降级结果；pending=正在生成；failed=上次失败；missing=还没生成 */
  status?: 'ready' | 'degraded' | 'pending' | 'failed' | 'missing'
  task_status?: string | null
  error?: string | null
  /** 标题是对旧版正文生成的，正文此后更新过 */
  stale?: boolean
  can_regenerate?: boolean
}

export async function fetchTitleCandidates(workspaceId: string, contentId: string) {
  return http.get<TitleCandidateSet>(`${ws(workspaceId)}/contents/${contentId}/titles`)
}

export async function generateTitles(workspaceId: string, contentId: string) {
  return http.post<TitleCandidateSet>(
    `${ws(workspaceId)}/contents/${contentId}/titles/generate`,
  )
}

export async function chooseTitle(workspaceId: string, contentId: string, title: string) {
  return http.post<{ id: string; title: string }>(
    `${ws(workspaceId)}/contents/${contentId}/titles/select`,
    { title },
  )
}
