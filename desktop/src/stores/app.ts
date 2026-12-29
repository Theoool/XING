import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { toast as sonner } from 'vue-sonner'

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
type Density = 'comfortable' | 'compact'
export type DrawerMode = 'ask' | 'agent'

const LS_THEME = 'xing.theme'
const LS_WS = 'xing.workspace'
const LS_RAIL = 'xing.rail'
const LS_DENSITY = 'xing.density'
const LS_GRAIN = 'xing.grain'

export interface Toast {
  id: number
  text: string
  kind: 'plain' | 'ok' | 'bad'
}

/** 提示条的动作（撤销 / 查看）。同一时刻只有一条提示，所以只记最近一个动作。 */
export interface SlipAction {
  label: string
  run: () => void
}

export interface ConfirmRequest {
  title: string
  body?: string
  confirmText?: string
  cancelText?: string
  danger?: boolean
}

export interface PromptRequest {
  title: string
  body?: string
  placeholder?: string
  defaultValue?: string
  confirmText?: string
  cancelText?: string
  /** 多行输入（段落改写说明等） */
  multiline?: boolean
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
  const density = ref<Density>((localStorage.getItem(LS_DENSITY) as Density) || 'comfortable')
  const grain = ref<boolean>(localStorage.getItem(LS_GRAIN) === 'on')
  const railCollapsed = ref(localStorage.getItem(LS_RAIL) === '1')
  const paletteOpen = ref(false)
  const helpOpen = ref(false)
  const taskSlipOpen = ref(false)
  const focusMode = ref(false)
  const drawerMode = ref<DrawerMode | null>(null)
  const drawerTab = ref<'chat' | 'memory'>('chat')
  const toasts = ref<Toast[]>([])
  /** 最近一条提示带的动作：Ctrl/Cmd+Z 直接触发它（键位沿用批注条时代的记法）。 */
  const slipAction = ref<SlipAction | null>(null)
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
  /** 侧栏「今天」后的待判断计数，由今天页写入 */
  const todayCount = ref(0)
  const confirmReq = ref<ConfirmRequest | null>(null)
  let confirmResolver: ((ok: boolean) => void) | null = null
  const promptReq = ref<PromptRequest | null>(null)
  let promptResolver: ((value: string | null) => void) | null = null

  const isDesktop = computed(() => Boolean(window.xing?.isDesktop))
  const isMac = computed(() => {
    const platform = appInfo.value?.platform ?? navigator.platform ?? ''
    return platform.toLowerCase().startsWith('mac') || platform.toLowerCase().includes('darwin')
  })
  /** 键帽上的修饰键记法：macOS 用符号，Windows / Linux 用文字。 */
  const mod = computed(() => (isMac.value ? '⌘' : 'Ctrl'))
  const alt = computed(() => (isMac.value ? '⌥' : 'Alt'))
  function modKey(key: string): string {
    return isMac.value ? `⌘${key}` : `Ctrl+${key}`
  }
  function altKey(key: string): string {
    return isMac.value ? `⌥${key}` : `Alt+${key}`
  }
  function modShiftKey(key: string): string {
    return isMac.value ? `⌘⇧${key}` : `Ctrl+Shift+${key}`
  }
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

  function applyDensity(next: Density) {
    density.value = next
    document.documentElement.dataset.density = next
    localStorage.setItem(LS_DENSITY, next)
  }

  function setGrain(on: boolean) {
    grain.value = on
    document.documentElement.dataset.grain = on ? 'on' : 'off'
    localStorage.setItem(LS_GRAIN, on ? 'on' : 'off')
  }

  function toggleRail() {
    railCollapsed.value = !railCollapsed.value
    localStorage.setItem(LS_RAIL, railCollapsed.value ? '1' : '0')
  }

  function setRailCollapsed(v: boolean) {
    railCollapsed.value = v
    localStorage.setItem(LS_RAIL, v ? '1' : '0')
  }

  function openDrawer(mode: DrawerMode) {
    if (drawerMode.value === mode) {
      drawerMode.value = null
      return
    }
    drawerMode.value = mode
    drawerTab.value = 'chat'
    paletteOpen.value = false
  }

  function closeDrawer() {
    drawerMode.value = null
    drawerTab.value = 'chat'
  }

  function toggleFocusMode() {
    focusMode.value = !focusMode.value
  }

  /** 提示条的时间与单条互斥交给 vue-sonner：它默认悬停暂停、同屏堆叠、自动消退。
   *  这里只保留 XING 的口径 —— 普通 4s、带动作 6s、危险 6s，且同一时刻只有一条。 */
  const SLIP_DURATION = { plain: 4000, ok: 4000, bad: 6000, action: 6000 } as const

  function showSlip(
    text: string,
    opts: { kind?: Toast['kind']; action?: SlipAction; duration?: number } = {},
  ) {
    const kind = opts.kind ?? 'plain'
    const id = Date.now() + Math.random()
    const duration = opts.duration ?? (opts.action ? SLIP_DURATION.action : SLIP_DURATION[kind])
    toasts.value = [{ id, text, kind }]
    slipAction.value = opts.action ?? null
    const data = {
      duration,
      id: String(id),
      action: opts.action
        ? {
            label: opts.action.label,
            onClick: () => {
              const run = opts.action?.run
              slipAction.value = null
              run?.()
            },
          }
        : undefined,
    }
    if (kind === 'ok') sonner.success(text, data)
    else if (kind === 'bad') sonner.error(text, data)
    else sonner(text, data)
  }

  /** 关掉当前提示（动作被执行后清掉待撤销的动作）。 */
  function hideSlip() {
    slipAction.value = null
    sonner.dismiss()
  }

  /** 全站唯一的轻反馈入口：签名保持 (text, kind, action)，渲染交给 vue-sonner。
   *  同一时刻只留一条：先 dismiss 再弹，避免连续调用时叠成一摞。 */
  function toast(text: string, kind: Toast['kind'] = 'plain', action?: SlipAction) {
    sonner.dismiss()
    showSlip(text, { kind, action })
  }

  /** 全局确认：替代 window.confirm —— 480 浮弹、说明后果、危险按钮绛红实心。 */
  function confirm(req: ConfirmRequest): Promise<boolean> {
    confirmReq.value = req
    return new Promise((resolve) => {
      confirmResolver = resolve
    })
  }

  function resolveConfirm(ok: boolean) {
    confirmReq.value = null
    confirmResolver?.(ok)
    confirmResolver = null
  }

  /** 全局输入框（替代 window.prompt —— Electron 里它会阻塞渲染进程且无法随主题变化）。 */
  function prompt(req: PromptRequest): Promise<string | null> {
    promptResolver?.(null)
    promptReq.value = req
    return new Promise((resolve) => {
      promptResolver = resolve
    })
  }

  function resolvePrompt(value: string | null) {
    promptReq.value = null
    promptResolver?.(value)
    promptResolver = null
  }

  function selectWorkspace(id: string) {
    currentWorkspaceId.value = id
    localStorage.setItem(LS_WS, id)
  }

  async function boot() {
    if (booted.value) return
    booted.value = true
    document.documentElement.dataset.theme = theme.value
    document.documentElement.dataset.density = density.value
    document.documentElement.dataset.grain = grain.value ? 'on' : 'off'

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
   *  登录页与「模型与连接」里都能进；界面上始终有「演示数据」细条。 */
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
    drawerMode.value = null
    taskSlipOpen.value = false
    helpOpen.value = false
  }

  watch(theme, (t) => {
    document.documentElement.dataset.theme = t
  })

  return {
    theme,
    density,
    grain,
    railCollapsed,
    paletteOpen,
    helpOpen,
    taskSlipOpen,
    focusMode,
    drawerMode,
    drawerTab,
    toasts,
    slipAction,
    workspaces,
    currentWorkspaceId,
    currentWorkspace,
    user,
    booted,
    authed,
    authReady,
    appInfo,
    isDesktop,
    isMac,
    mod,
    alt,
    modKey,
    altKey,
    modShiftKey,
    maximized,
    demoMode,
    dataModeLabel,
    todayCount,
    confirmReq,
    promptReq,
    applyTheme,
    toggleTheme,
    applyDensity,
    setGrain,
    toggleRail,
    setRailCollapsed,
    openDrawer,
    closeDrawer,
    toggleFocusMode,
    confirm,
    resolveConfirm,
    prompt,
    resolvePrompt,
    showSlip,
    hideSlip,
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
