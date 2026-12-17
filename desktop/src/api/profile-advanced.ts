import { http } from './client'
import * as demo from './demo'
import { withDemo, ws } from './index'
import type { Profile, ProfileEvidence } from './types'

export interface ProfileVersion {
  id: string
  version_number: number
  snapshot: Record<string, unknown>
  evidence: Record<string, ProfileEvidence[]>
  evidence_gaps: string[]
  change_summary: string | null
  created_by: string
  created_at: string
  is_current?: boolean
}

export interface Pillar {
  id: string
  name: string
  description: string | null
  /** 后端 Decimal 在 JSON 中序列化为字符串。 */
  weight: string
  status: 'ACTIVE' | 'ARCHIVED'
  created_at: string
}

const now = () => new Date().toISOString()
const demoProfile = demo.demoProfile
const demoPillars: Pillar[] = [
  { id: 'pillar-1', name: 'AI 采用率', description: '准确率之外的信任成本', weight: '0.4', status: 'ACTIVE', created_at: now() },
  { id: 'pillar-2', name: '内容系统', description: '先检索后生成', weight: '0.35', status: 'ACTIVE', created_at: now() },
]

export async function createProfile(
  workspaceId: string,
  payload: Record<string, unknown> & { display_name: string; change_summary?: string },
): Promise<Profile> {
  return withDemo(
    () => http.post<Profile>(`${ws(workspaceId)}/ip-profiles`, payload),
    () => ({ ...demoProfile, ...payload } as Profile),
  )
}

export async function patchProfile(
  workspaceId: string,
  profileId: string,
  payload: Record<string, unknown> & { change_summary: string },
): Promise<Profile> {
  return withDemo(
    () => http.patch<Profile>(`${ws(workspaceId)}/ip-profiles/${profileId}`, payload),
    () => ({ ...demoProfile, ...payload, id: profileId } as Profile),
  )
}

export async function listProfileVersions(workspaceId: string, profileId: string): Promise<ProfileVersion[]> {
  return withDemo(
    () => http.get<ProfileVersion[]>(`${ws(workspaceId)}/ip-profiles/${profileId}/versions`),
    () => [],
  )
}

export async function listPillars(workspaceId: string, profileId: string): Promise<Pillar[]> {
  return withDemo(
    () => http.get<Pillar[]>(`${ws(workspaceId)}/ip-profiles/${profileId}/pillars`),
    () => demoPillars,
  )
}

export async function createPillar(
  workspaceId: string,
  profileId: string,
  payload: { name: string; description?: string; weight?: number },
): Promise<Pillar> {
  return withDemo(
    () => http.post<Pillar>(`${ws(workspaceId)}/ip-profiles/${profileId}/pillars`, payload),
    () => ({ id: `pillar-${Date.now()}`, name: payload.name, description: payload.description ?? null, weight: String(payload.weight ?? 0.25), status: 'ACTIVE', created_at: now() }),
  )
}

export async function archivePillar(workspaceId: string, profileId: string, pillarId: string): Promise<void> {
  await withDemo(() => http.delete(`${ws(workspaceId)}/ip-profiles/${profileId}/pillars/${pillarId}`), () => undefined)
}
