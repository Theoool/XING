import { http } from './client'
import * as demo from './demo'
import { withDemo, ws } from './index'
import type { Profile } from './types'

export interface ProfileVersion {
  id: string
  version_number: number
  display_name: string
  headline: string | null
  bio: string | null
  domain: string | null
  positioning: string | null
  differentiation: string | null
  target_audience: string | null
  audience_pain: string | null
  business_goal: string | null
  voice: Record<string, unknown>
  change_summary: string | null
  created_by: string
  created_at: string
  is_current?: boolean
}

export interface Pillar {
  id: string
  profile_id: string
  name: string
  description: string | null
  weight: number
  status: 'ACTIVE' | 'ARCHIVED'
  created_at: string
  updated_at: string
}

const now = () => new Date().toISOString()
const demoProfile = demo.demoProfile
const demoPillars: Pillar[] = [
  { id: 'pillar-1', profile_id: demoProfile.id, name: 'AI 采用率', description: '准确率之外的信任成本', weight: 0.4, status: 'ACTIVE', created_at: now(), updated_at: now() },
  { id: 'pillar-2', profile_id: demoProfile.id, name: '内容系统', description: '先检索后生成', weight: 0.35, status: 'ACTIVE', created_at: now(), updated_at: now() },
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
    () => ({ id: `pillar-${Date.now()}`, profile_id: profileId, name: payload.name, description: payload.description ?? null, weight: payload.weight ?? 0.25, status: 'ACTIVE', created_at: now(), updated_at: now() }),
  )
}

export async function updatePillar(
  workspaceId: string,
  profileId: string,
  pillarId: string,
  payload: { name?: string; description?: string | null; weight?: number; status?: 'ACTIVE' | 'ARCHIVED' },
): Promise<Pillar> {
  return withDemo(
    () => http.patch<Pillar>(`${ws(workspaceId)}/ip-profiles/${profileId}/pillars/${pillarId}`, payload),
    () => ({ ...demoPillars[0], ...payload, id: pillarId }),
  )
}

export async function archivePillar(workspaceId: string, profileId: string, pillarId: string): Promise<void> {
  await withDemo(() => http.delete(`${ws(workspaceId)}/ip-profiles/${profileId}/pillars/${pillarId}`), () => undefined)
}
