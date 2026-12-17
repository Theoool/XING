import { http } from '../client'
import * as demo from '../demo'
import type { Me } from '../types'
import { withDemo } from './shared'

/* ── 会话 / 工作区 ─────────────────────────────────────────────── */

export async function fetchMe(): Promise<Me> {
  return withDemo(
    () => http.get<Me>('/auth/me'),
    () => ({ user: demo.demoUser, workspaces: demo.demoWorkspaces }),
  )
}

export async function login(email: string, password: string, remember = false): Promise<Me> {
  return http.post<Me>('/auth/login', { email, password, remember })
}

export async function register(payload: {
  email: string
  password: string
  display_name: string
  workspace_name?: string
}): Promise<Me> {
  return http.post<Me>('/auth/register', payload)
}

export async function logout(): Promise<void> {
  await http.post('/auth/logout', {})
}

/** 桌面端：用后端回环回调签发的一次性 ticket 换会话。
 *  请求必须走本地 /api 代理，Cookie 才会落在 Electron 的 origin 上。 */
export async function exchangeGithubDesktop(ticket: string): Promise<Me> {
  return http.post<Me>('/auth/oauth/github/desktop/exchange', { ticket })
}
