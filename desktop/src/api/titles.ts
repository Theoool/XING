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
}

export async function fetchTitleCandidates(workspaceId: string, contentId: string) {
  return http.get<TitleCandidateSet>(`${ws(workspaceId)}/contents/${contentId}/titles`)
}

export async function chooseTitle(workspaceId: string, contentId: string, title: string) {
  return http.post<{ id: string; title: string }>(
    `${ws(workspaceId)}/contents/${contentId}/titles/select`,
    { title },
  )
}
