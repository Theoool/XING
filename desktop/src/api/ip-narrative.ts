import { http } from './client'
import { ws } from './index'

/** IP 叙事卡 v4：「我怎么看」——母题 / 立场 / 评价姿态 / 冲突类型 / 证据偏好 / 禁用。 */

export interface IpNarrativeCard {
  motifs: string[]
  positions: string[]
  evaluation_posture: string | null
  conflict_types: string[]
  evidence_pref: string[]
  opening_pref: string[]
  structure_pref: string[]
  rhythm_pref: string | null
  forbidden: string[]
}

export interface IpNarrativeVersion {
  version_number: number
  card: IpNarrativeCard
  evidence: Record<string, unknown>
  change_summary: string | null
  created_by: string | null
  created_at: string
}

export interface IpNarrativeCurrent {
  current: IpNarrativeVersion | null
}

export function getIpNarrative(workspaceId: string): Promise<IpNarrativeCurrent> {
  return http.get<IpNarrativeCurrent>(`${ws(workspaceId)}/ip-narrative`)
}

export function createIpNarrative(
  workspaceId: string,
  payload: { card: IpNarrativeCard; change_summary?: string | null },
): Promise<IpNarrativeVersion> {
  return http.post<IpNarrativeVersion>(`${ws(workspaceId)}/ip-narrative`, payload)
}
