import { http } from './client'
import * as demo from './demo'
import { withDemo } from './index'
import type { Me, Workspace } from './types'

export interface AuthSession {
  id: string
  auth_method: string
  user_agent: string | null
  ip: string | null
  created_at: string
  last_seen_at: string
  expires_at: string
  current: boolean
}

export interface AuthProviders {
  password: boolean
  github: boolean
}

export async function updateProfile(payload: {
  display_name?: string
  avatar_url?: string | null
}): Promise<Me> {
  return withDemo(
    () => http.patch<Me>('/auth/me', payload),
    () => ({
      user: { ...demo.demoUser, display_name: payload.display_name ?? demo.demoUser.display_name },
      workspaces: demo.demoWorkspaces,
    }),
  )
}

export async function changePassword(payload: {
  current_password?: string
  new_password: string
}): Promise<void> {
  await withDemo(() => http.post('/auth/password', payload), () => undefined)
}

export async function listAuthSessions(): Promise<AuthSession[]> {
  return withDemo(
    () => http.get<AuthSession[]>('/auth/sessions'),
    () => [
      {
        id: 'session-demo-1',
        auth_method: 'PASSWORD',
        user_agent: 'XING Desktop',
        ip: '127.0.0.1',
        created_at: new Date().toISOString(),
        last_seen_at: new Date().toISOString(),
        expires_at: new Date(Date.now() + 86400000).toISOString(),
        current: true,
      },
    ],
  )
}

export async function revokeAuthSession(sessionId: string): Promise<void> {
  await withDemo(() => http.delete(`/auth/sessions/${sessionId}`), () => undefined)
}

export async function revokeOtherSessions(): Promise<void> {
  await withDemo(() => http.post('/auth/sessions/revoke-all', {}), () => undefined)
}

export async function resendVerification(): Promise<void> {
  await withDemo(() => http.post('/auth/resend-verification', {}), () => undefined)
}

export async function verifyEmail(token: string): Promise<void> {
  await withDemo(() => http.post('/auth/verify-email', { token }), () => undefined)
}

export async function forgotPassword(email: string): Promise<void> {
  await withDemo(() => http.post('/auth/forgot-password', { email }), () => undefined)
}

export async function resetPassword(token: string, newPassword: string): Promise<void> {
  await withDemo(() => http.post('/auth/reset-password', { token, new_password: newPassword }), () => undefined)
}

export async function getAuthProviders(): Promise<AuthProviders> {
  return withDemo(
    () => http.get<AuthProviders>('/auth/providers'),
    () => ({ password: true, github: false }),
  )
}

export async function acceptInvite(token: string): Promise<{ workspace_id: string; role: string; outcome: string }> {
  return withDemo(
    () => http.post('/invites/' + encodeURIComponent(token) + '/accept', {}),
    () => ({ workspace_id: 'demo-ws', role: 'EDITOR', outcome: 'ACCEPTED' }),
  )
}

export async function listWorkspaces(includeArchived = false): Promise<Workspace[]> {
  return withDemo(
    () => http.get<Workspace[]>(includeArchived ? '/workspaces?include_archived=true' : '/workspaces'),
    () => demo.demoWorkspaces,
  )
}

export async function createWorkspace(name: string): Promise<Workspace> {
  return withDemo(
    () => http.post<Workspace>('/workspaces', { name }),
    () => ({ id: `ws-local-${Date.now()}`, name, status: 'ACTIVE' }),
  )
}

export async function updateWorkspace(
  workspaceId: string,
  payload: { name?: string; status?: 'ACTIVE' | 'ARCHIVED' },
): Promise<Workspace> {
  return withDemo(
    () => http.patch<Workspace>(`/workspaces/${workspaceId}`, payload),
    () => ({ ...(demo.demoWorkspaces[0] as Workspace), ...payload, id: workspaceId }),
  )
}

export async function deleteWorkspace(workspaceId: string): Promise<void> {
  await withDemo(() => http.delete(`/workspaces/${workspaceId}`), () => undefined)
}

export async function leaveWorkspace(workspaceId: string): Promise<void> {
  await withDemo(() => http.post(`/workspaces/${workspaceId}/leave`, {}), () => undefined)
}
