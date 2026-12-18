import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'

import {
  dataMode,
  demoIdentity,
  exchangeGithubDesktop,
  fetchMe,
  isDemo,
  login as apiLogin,
  logout as apiLogout,
  probeBackend,
  register as apiRegister,
  setDataMode,
} from '@/api'
import type { Workspace } from '@/api/types'

type Theme = 'light' | 'dark'

const LS_THEME = 'xing.theme'
const LS_WS = 'xing.workspace'
const LS_RAIL = 'xing.rail'

export interface Toast {
  id: number
  text: string
  kind: 'plain' | 'ok' | 'bad'
}

/** 桌面端原生的那部分能力。
 *  浏览器里打开时 `window.xing` 不存在，所有调用都要能安全降级 —— 
 *  这个工程既要能 `npm run dev` 评审，也要能打包成 app。 */
interface DesktopBridge {
  isDesktop: boolean
  info: () => Promise<{ version: string; platform: string; apiBase: string; dev: boolean }>
  window: {
    minimize: () => Promise<void>
    toggleMaximize: () => Promise<boolean>
    close: () => Promise<void>
    isMaximized: () => Promise<boolean>
    onState: (cb: (p: { maximized: boolean }) => void) => () => void
  }
  settings: { get: () => Promise<Record<string, unknown>>; set: (p: unknown) => Promise<unknown> }
  oauth?: {
    github: () => Promise<{ ticket: string }>
  }
  browserWorker?: {
    identity: () => Promise<{ installationId: string }>
    status: () => Promise<{
      available: boolean
      version: string | null
      entry: string
      running: boolean
      pid: number | null
      paired: boolean
      lastEvent: Record<string, unknown> | null
      lastError: string | null
    }>
    pair: (payload: { code: string; deviceName?: string }) => Promise<unknown>
    start: () => Promise<unknown>
    stop: () => Promise<unknown>
    onEvent: (cb: (payload: { type: string; [key: string]: unknown }) => void) => () => void
  }
  openExternal: (url: string) => Promise<void>
  saveFile?: (name: string, data: ArrayBuffer) => Promise<{ saved: boolean; path?: string } | null>
  pickFiles: () => Promise<{ path: string; name: string; size: number }[]>
  clipboard?: {
    writeHtml: (html: string, text: string) => Promise<boolean>
    writeImage: (dataUrl: string) => Promise<boolean>
  }
  menu: Record<string, (cb: () => void) => () => void>
}

declare global {
  interface Window {
    xing?: DesktopBridge
  }
}

export const useAppStore = defineStore('app', () => {
  const theme = ref<Theme>((localStorage.getItem(LS_THEME) as Theme) || 'light')
  const railCollapsed = ref(localStorage.getItem(LS_RAIL) === '1')
  const paletteOpen = ref(false)
  const toasts = ref<Toast[]>([])
  const workspaces = ref<Workspace[]>([])
  const currentWorkspaceId = ref<string>(localStorage.getItem(LS_WS) || '')
  const user = ref<{ id: string; display_name: string; email: string } | null>(null)
  const booted = ref(false)
  const authed = ref(false)
  const authReady = ref(false)
  const appInfo = ref<{ version: string; platform: string; apiBase: string; dev: boolean } | null>(
    null,
  )
  const maximized = ref(false)

  const isDesktop = computed(() => Boolean(window.xing?.isDesktop))
  const currentWorkspace = computed(
    () => workspaces.value.find((w) => w.id === currentWorkspaceId.value) ?? workspaces.value[0] ?? null,
  )
  const demoMode = computed(() => isDemo.value)
  const dataModeLabel = computed(() => (dataMode.value === 'demo' ? '演示数据' : '已连接'))

  function applyTheme(next: Theme) {
    theme.value = next
    document.documentElement.dataset.theme = next
    localStorage.setItem(LS_THEME, next)
    void window.xing?.settings.set({ theme: next })
  }

  function toggleTheme() {
    applyTheme(theme.value === 'light' ? 'dark' : 'light')
  }

  function toggleRail() {
    railCollapsed.value = !railCollapsed.value
    localStorage.setItem(LS_RAIL, railCollapsed.value ? '1' : '0')
  }

  function toast(text: string, kind: Toast['kind'] = 'plain') {
    const id = Date.now() + Math.random()
    toasts.value.push({ id, text, kind })
    setTimeout(() => {
      toasts.value = toasts.value.filter((t) => t.id !== id)
    }, 3200)
  }

  function selectWorkspace(id: string) {
    currentWorkspaceId.value = id
    localStorage.setItem(LS_WS, id)
  }

  async function boot() {
    if (booted.value) return
    booted.value = true
    document.documentElement.dataset.theme = theme.value

    const bridge = window.xing
    if (bridge) {
      appInfo.value = await bridge.info()
      maximized.value = await bridge.window.isMaximized()
      bridge.window.onState(({ maximized: m }) => {
        maximized.value = m
      })
      const saved = (await bridge.settings.get()) as { theme?: Theme }
      if (saved?.theme && saved.theme !== theme.value) applyTheme(saved.theme)
    }

    // 先探活：后端不在时直接进入演示数据，避免每个页面各超时一次。
    const alive = await probeBackend()
    if (!alive) {
      enterDemo(true)
      return
    }

    try {
      const me = await fetchMe()
      applyIdentity(me.user, me.workspaces)
      authed.value = true
    } catch {
      // 401 是正常的「还没登录」，不是错误。登录页会接管。
      authed.value = false
    } finally {
      authReady.value = true
    }
  }

  function applyIdentity(
    nextUser: { id: string; display_name: string; email: string },
    memberships: (Workspace & { role: string })[],
  ) {
    user.value = nextUser
    workspaces.value = memberships.map((m) => ({ ...m, role: m.role as Workspace['role'] }))
    if (!workspaces.value.some((w) => w.id === currentWorkspaceId.value)) {
      selectWorkspace(workspaces.value[0]?.id ?? '')
    }
  }

  async function refreshIdentity() {
    const me = await fetchMe()
    applyIdentity(me.user, me.workspaces)
    return me
  }

  async function login(email: string, password: string, remember: boolean) {
    const me = await apiLogin(email, password, remember)
    setDataMode('live')
    applyIdentity(me.user, me.workspaces)
    authed.value = true
    authReady.value = true
  }

  async function register(payload: {
    email: string
    password: string
    display_name: string
    workspace_name?: string
  }) {
    const me = await apiRegister(payload)
    setDataMode('live')
    applyIdentity(me.user, me.workspaces)
    authed.value = true
    authReady.value = true
  }

  /** 桌面端 GitHub 登录：主进程用系统浏览器完成授权，renderer 用 ticket 换会话。 */
  async function loginWithGithubDesktop(ticket: string) {
    const me = await exchangeGithubDesktop(ticket)
    setDataMode('live')
    applyIdentity(me.user, me.workspaces)
    authed.value = true
    authReady.value = true
    toast('GitHub 登录成功', 'ok')
  }

  /** 演示模式：不碰后端，用内置样例把产品走一遍。
   *  登录页与「接口」设置里都能进；界面上始终有「演示数据」标记。 */
  function enterDemo(silent = false) {
    setDataMode('demo')
    applyIdentity(demoIdentity.user, demoIdentity.workspaces)
    authed.value = true
    authReady.value = true
    if (!silent) toast('已进入演示模式，数据不会写回后端')
  }

  async function logout() {
    await apiLogout().catch(() => undefined)
    authed.value = false
    user.value = null
    workspaces.value = []
    // 不清掉的话，下次换账号登录会先闪一下上一个人的工作区名。
    currentWorkspaceId.value = ''
    localStorage.removeItem(LS_WS)
    paletteOpen.value = false
  }

  watch(theme, (t) => {
    document.documentElement.dataset.theme = t
  })

  return {
    theme,
    railCollapsed,
    paletteOpen,
    toasts,
    workspaces,
    currentWorkspaceId,
    currentWorkspace,
    user,
    booted,
    authed,
    authReady,
    appInfo,
    isDesktop,
    maximized,
    demoMode,
    dataModeLabel,
    applyTheme,
    toggleTheme,
    toggleRail,
    toast,
    selectWorkspace,
    boot,
    refreshIdentity,
    login,
    register,
    loginWithGithubDesktop,
    enterDemo,
    logout,
  }
})
