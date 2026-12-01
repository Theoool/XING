/** 认证状态。
 *
 * 只有一个真相来源：``GET /auth/me``。前端不解析 token（HttpOnly Cookie 也读不到），
 * 所以「我是不是登录了」只能问服务端。这带来一个好处：改密、被踢、封号这类
 * 服务端事件，下一次请求就会如实反映，不存在前端自以为还在线的状态。
 *
 * 工作区列表也放在这里：``/auth/me`` 一并返回每个工作区里的角色与权限，
 * 让 workspace store 不用再多发一次请求，也不会出现「列表和权限来自两次查询、
 * 中间有人的角色被改了」的错位。
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { authApi, workspacesApi } from '@/api'
import { ApiError } from '@/api/client'
import type { AuthSession, AuthUser, Me, Workspace, WorkspaceMembership } from '@/api/types'

/** unknown = 还没问过服务端；anon = 明确未登录；authed = 有会话。 */
export type AuthStatus = 'unknown' | 'anon' | 'authed'

export const useAuthStore = defineStore('auth', () => {
  const status = ref<AuthStatus>('unknown')
  const user = ref<AuthUser | null>(null)
  const workspaces = ref<WorkspaceMembership[]>([])
  const loading = ref(false)
  const error = ref('')

  const authed = computed(() => status.value === 'authed')
  const verified = computed(() => Boolean(user.value?.email_verified_at))

  let boot: Promise<void> | null = null

  function apply(me: Me): void {
    user.value = me.user
    workspaces.value = me.workspaces
    status.value = 'authed'
    error.value = ''
  }

  function clear(): void {
    user.value = null
    workspaces.value = []
    status.value = 'anon'
  }

  /** 拉一次 /auth/me。401 是「未登录」这个正常结论，不是错误。 */
  async function refresh(): Promise<void> {
    loading.value = true
    try {
      apply(await authApi.me())
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clear()
      } else {
        // 网络故障不能当成「未登录」：那会把用户踢到登录页，而他其实只是断网。
        error.value = err instanceof Error ? err.message : '读取账号失败'
        status.value = 'anon'
      }
    } finally {
      loading.value = false
    }
  }

  /** 首次需要判断登录态时调用。守卫每次导航都会进来，所以必须幂等。 */
  async function ensure(): Promise<void> {
    if (status.value !== 'unknown') return
    if (!boot) boot = refresh().finally(() => (boot = null))
    await boot
  }

  async function login(email: string, password: string, remember = false): Promise<void> {
    apply(await authApi.login(email, password, remember))
  }

  async function register(payload: {
    email: string
    password: string
    display_name: string
    workspace_name?: string
  }): Promise<void> {
    apply(await authApi.register(payload))
  }

  async function logout(): Promise<void> {
    try {
      await authApi.logout()
    } finally {
      // 服务端已经撤销（或者本来就失效）：本地状态无论如何都要清。
      clear()
    }
  }

  async function updateProfile(changes: {
    display_name?: string
    avatar_url?: string
  }): Promise<void> {
    apply(await authApi.updateProfile(changes))
  }

  async function changePassword(current: string | null, next: string): Promise<void> {
    await authApi.changePassword(current, next)
    // 改密会踢掉其他设备，当前会话保留，所以只需要刷新一次确认状态。
    await refresh()
  }

  function sessions(): Promise<AuthSession[]> {
    return authApi.sessions()
  }

  async function revokeSession(id: string): Promise<void> {
    await authApi.revokeSession(id)
    await refresh()
  }

  /** 创建工作区后同步到这里：否则侧栏有、权限判断没有。 */
  async function createWorkspace(name: string): Promise<Workspace> {
    const created = await workspacesApi.create(name)
    await refresh()
    return created
  }

  /** 某个工作区里我有没有这个权限。没有该工作区时一律 false（失败关闭）。 */
  function can(workspaceId: string | null, permission: string): boolean {
    if (!workspaceId) return false
    const membership = workspaces.value.find((item) => item.id === workspaceId)
    return membership?.permissions.includes(permission) ?? false
  }

  function roleOf(workspaceId: string | null): string | null {
    if (!workspaceId) return null
    return workspaces.value.find((item) => item.id === workspaceId)?.role ?? null
  }

  return {
    status,
    user,
    workspaces,
    loading,
    error,
    authed,
    verified,
    ensure,
    refresh,
    clear,
    login,
    register,
    logout,
    updateProfile,
    changePassword,
    sessions,
    revokeSession,
    createWorkspace,
    can,
    roleOf,
  }
})
