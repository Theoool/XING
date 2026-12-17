import { http } from '../client'
import type { CreatedInvite, Recipe, Tool, WorkspaceInvite, WorkspaceMember } from '../types'
import { withDemo, ws } from './shared'

const demoInviteRows: WorkspaceInvite[] = []

const demoMemberRows: WorkspaceMember[] = [
  { user_id: 'u-1', email: 'linshen@example.com', display_name: '林深', avatar_url: null, role: 'OWNER', joined_at: '2025-03-12T00:00:00Z' },
  { user_id: 'u-2', email: 'zhouye@example.com', display_name: '周野', avatar_url: null, role: 'EDITOR', joined_at: '2025-08-02T00:00:00Z' },
  { user_id: 'u-3', email: 'chenmo@example.com', display_name: '陈默', avatar_url: null, role: 'VIEWER', joined_at: '2026-01-18T00:00:00Z' },
]

/* ── 成员与邀请 ───────────────────────────────────────────────── */

export async function listMembers(workspaceId: string): Promise<WorkspaceMember[]> {
  return withDemo(
    () => http.get<WorkspaceMember[]>(`${ws(workspaceId)}/members`),
    () => demoMemberRows,
  )
}

export async function listInvites(workspaceId: string): Promise<WorkspaceInvite[]> {
  return withDemo(
    () => http.get<WorkspaceInvite[]>(`${ws(workspaceId)}/invites`),
    () => demoInviteRows,
  )
}

export async function createInvite(
  workspaceId: string,
  payload: { email: string; role: 'ADMIN' | 'EDITOR' | 'VIEWER' },
): Promise<CreatedInvite> {
  return withDemo(
    () => http.post<CreatedInvite>(`${ws(workspaceId)}/invites`, payload),
    () => {
      const invite: WorkspaceInvite = {
        id: `i-local-${Date.now()}`,
        email: payload.email,
        role: payload.role,
        created_at: new Date().toISOString(),
        expires_at: new Date(Date.now() + 7 * 86400000).toISOString(),
      }
      demoInviteRows.push(invite)
      return { invite, link: `https://xing.local/invite/demo-${Date.now()}` }
    },
  )
}

export async function resendInvite(workspaceId: string, inviteId: string): Promise<CreatedInvite> {
  return withDemo(
    () => http.post<CreatedInvite>(`${ws(workspaceId)}/invites/${inviteId}/resend`, {}),
    () => {
      const invite = demoInviteRows.find((row) => row.id === inviteId)
      if (!invite) throw new Error('邀请不存在或已被处理')
      invite.expires_at = new Date(Date.now() + 7 * 86400000).toISOString()
      return { invite: { ...invite }, link: `https://xing.local/invite/demo-${Date.now()}` }
    },
  )
}

export async function revokeInvite(workspaceId: string, inviteId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/invites/${inviteId}`),
    () => {
      const index = demoInviteRows.findIndex((row) => row.id === inviteId)
      if (index >= 0) demoInviteRows.splice(index, 1)
      return undefined
    },
  )
}

export async function updateMemberRole(
  workspaceId: string,
  userId: string,
  role: 'ADMIN' | 'EDITOR' | 'VIEWER',
): Promise<void> {
  await withDemo(
    () => http.patch(`${ws(workspaceId)}/members/${userId}`, { role }),
    () => {
      const row = demoMemberRows.find((m) => m.user_id === userId)
      if (row) row.role = role
      return undefined
    },
  )
}

export async function removeMember(workspaceId: string, userId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/members/${userId}`),
    () => {
      const index = demoMemberRows.findIndex((m) => m.user_id === userId)
      if (index >= 0) demoMemberRows.splice(index, 1)
      return undefined
    },
  )
}

export async function transferOwnership(workspaceId: string, userId: string): Promise<void> {
  await withDemo(
    () => http.post(`${ws(workspaceId)}/members/${userId}/transfer-ownership`, {}),
    () => {
      for (const row of demoMemberRows) {
        if (row.user_id === userId) row.role = 'OWNER'
      }
      return undefined
    },
  )
}

/* ── Recipe / Tool 注册表 ──────────────────────────────────────── */

export async function listRecipes(workspaceId: string): Promise<Recipe[]> {
  return withDemo(
    () => http.get<Recipe[]>(`${ws(workspaceId)}/recipes`),
    () => [
      { key: 'variant.post', name: '帖子变体', description: '把长文压成可直接发布的帖子', status: 'ACTIVE', current_version: 3, workspace_id: null, version: { version: 3, definition: {}, input_schema: {}, output_schema: {}, prompt_fragments: {}, tool_allowlist: [], model_policy: {}, budget: {}, created_at: new Date().toISOString() } },
      { key: 'article_brief', name: '文章简报', description: '从资产生成可编辑简报', status: 'ACTIVE', current_version: 1, workspace_id: null, version: { version: 1, definition: {}, input_schema: {}, output_schema: {}, prompt_fragments: {}, tool_allowlist: [], model_policy: {}, budget: {}, created_at: new Date().toISOString() } },
    ],
  )
}

export async function listTools(workspaceId: string): Promise<Tool[]> {
  return withDemo(
    () => http.get<Tool[]>(`${ws(workspaceId)}/tools`),
    () => [
      { key: 'retrieval.search', name: '混合检索', description: '向量 + 全文 RRF 融合', kind: 'READ', side_effect: 'NONE', status: 'ACTIVE', current_version: 1, workspace_id: null, version: { version: 1, input_schema: {}, output_schema: {}, handler_key: 'retrieval.search', timeout_ms: 15000, cost_policy: {}, created_at: new Date().toISOString() } },
      { key: 'asset.import', name: '资产导入', description: '文本/文件/URL 入库并切片', kind: 'WRITE', side_effect: 'WRITE_DB', status: 'ACTIVE', current_version: 1, workspace_id: null, version: { version: 1, input_schema: {}, output_schema: {}, handler_key: 'asset.import', timeout_ms: 60000, cost_policy: {}, created_at: new Date().toISOString() } },
    ],
  )
}
