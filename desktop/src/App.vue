<script setup lang="ts">
import { useEventListener, useMediaQuery } from '@vueuse/core'
import { computed, nextTick, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue'
import { MotionConfig } from 'motion-v'
import { useRoute, useRouter } from 'vue-router'
import { Toaster } from 'vue-sonner'

import BatchBar from '@/components/BatchBar.vue'
import CommandPalette from '@/components/CommandPalette.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ConversationDrawer from '@/components/ConversationDrawer.vue'
import HelpSheet from '@/components/HelpSheet.vue'
import MarginInspector from '@/components/MarginInspector.vue'
import PromptDialog from '@/components/PromptDialog.vue'
import SelectionToolbar from '@/components/SelectionToolbar.vue'
import SideRail from '@/components/SideRail.vue'
import TaskSlip from '@/components/TaskSlip.vue'
import TitleBar from '@/components/TitleBar.vue'
import { setDataMode } from '@/api'
import {
  activateSelected,
  checkedCount,
  clearChecked,
  clearSelection,
  getDeskHandlers,
  moveSelection,
  selectedRow,
  selectedRowId,
  toggleCheckOnSelection,
} from '@/composables/useDesk'
import { closeInspector, inspector } from '@/composables/useInspector'
import { emit } from '@/lib/bus'
import { KEEP_ALIVE_VIEWS, viewCacheKey } from '@/lib/viewCache'
import { useAppStore } from '@/stores/app'
import LoginView from '@/views/LoginView.vue'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

/* ── 响应式窗口：内容列 < 1024 时侧栏为覆盖式抽屉 ───────────────── */
/* useMediaQuery 自己管 matchMedia 的 change 监听，不必再手写 addEventListener + 卸载清理。 */
const narrow = useMediaQuery('(width < 1024px)')
const railOpen = ref(false)
const railHidden = computed(() => (narrow.value ? !railOpen.value : app.railCollapsed))
let railReturnFocus: HTMLElement | null = null

/* 路由：抽屉深链与纸页滚动位置 */
const viewportEl = ref<HTMLElement | null>(null)
/** 当前位置按完整路径（含 query）记录：筛选变了视为新页面，不沿用旧偏移。 */
const scrollPositions = new Map<string, number>()
let scrollPath = route.fullPath
let scrollRaf = 0
let pendingScroll = 0
let restoreRaf = 0
let restoreTries = 0

function rememberScroll() {
  if (scrollRaf) return
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0
    if (viewportEl.value) scrollPositions.set(scrollPath, viewportEl.value.scrollTop)
  })
}

/* 换页时新内容可能还在过渡或取数：逐帧重试到目标高度出现（最多约 0.8s），
   超出就落到当前可滚动的最大位置。 */
function restoreScroll() {
  restoreRaf = 0
  const el = viewportEl.value
  if (!el || pendingScroll <= 0) return
  const max = Math.max(0, el.scrollHeight - el.clientHeight)
  if (max < pendingScroll && restoreTries++ < 48) {
    restoreRaf = requestAnimationFrame(restoreScroll)
    return
  }
  el.scrollTop = Math.min(pendingScroll, max)
  pendingScroll = 0
}

function afterViewEnter() {
  if (pendingScroll <= 0 || restoreRaf) return
  restoreTries = 0
  restoreRaf = requestAnimationFrame(restoreScroll)
}

watch(
  () => route.fullPath,
  (to) => {
    app.paletteOpen = false
    if (narrow.value && railOpen.value) closeRail(false)
    const drawer = route.meta.drawer as 'ask' | 'agent' | undefined
    if (drawer && app.drawerMode !== drawer) {
      app.drawerMode = drawer
      app.drawerTab = (route.query.tab as 'chat' | 'memory') || 'chat'
    }
    scrollPath = to
    const el = viewportEl.value
    if (!el) return
    if (restoreRaf) cancelAnimationFrame(restoreRaf)
    restoreRaf = 0
    restoreTries = 0
    pendingScroll = scrollPositions.get(to) ?? 0
    // 先归零：离开的旧页还留在过渡里，避免新页先闪一下旧页的偏移。
    el.scrollTop = 0
    if (pendingScroll > 0) restoreRaf = requestAnimationFrame(restoreScroll)
  },
  { immediate: true },
)
watch(
  () => app.drawerMode,
  (m) => {
    if (!m && route.meta.drawer) void router.replace('/')
  },
)

/* ── G 前缀键（G 然后 T/D/S/W/L/P/I/O） ───────────────────────── */
const gPending = ref(false)
let gTimer: ReturnType<typeof setTimeout> | null = null

function cancelG() {
  gPending.value = false
  if (gTimer) clearTimeout(gTimer)
  gTimer = null
}

const G_MAP: Record<string, string> = {
  t: '/',
  d: '/discover',
  s: '/topics',
  w: '/work',
  l: '/library',
  p: '/publishing',
  i: '/insight',
  o: '/operations',
}

/** 打开覆盖式抽屉时把焦点移进目录；关闭时还给触发它的按钮。 */
function focusRail() {
  void nextTick(() => {
    const target = document.querySelector<HTMLElement>('.rail .nav-item.active, .rail .nav-item')
    target?.focus()
  })
}

function openRail() {
  railReturnFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  railOpen.value = true
  focusRail()
}

function closeRail(restoreFocus = true) {
  if (!railOpen.value) return
  railOpen.value = false
  const el = railReturnFocus
  railReturnFocus = null
  if (restoreFocus && el?.isConnected) void nextTick(() => el.focus())
}

function closeRailOnWide() {
  if (!narrow.value) {
    railOpen.value = false
    railReturnFocus = null
  }
}
watch(narrow, closeRailOnWide)

function toggleRail() {
  if (narrow.value) {
    if (railOpen.value) closeRail()
    else openRail()
  } else {
    app.toggleRail()
  }
}

provide('toggleRail', toggleRail)

function exitDemo() {
  setDataMode('live')
  window.location.reload()
}

/* ── 键盘语法 ────────────────────────────────────────────────── */
function onKeyDown(e: KeyboardEvent) {
  const tgt = e.target as HTMLElement | null
  const tag = tgt?.tagName?.toLowerCase() ?? ''
  const typing = tag === 'input' || tag === 'textarea' || tag === 'select' || Boolean(tgt?.isContentEditable)
  const mod = e.metaKey || e.ctrlKey

  if (e.key === 'Escape') {
    if (app.paletteOpen) {
      app.paletteOpen = false
      e.preventDefault()
      return
    }
    // 浮层优先于「输入框失焦」：在抽屉 / 检查器里输入时按 Esc 应当直接关掉浮层，
    // 而不是先失焦再按第二次。
    if (app.helpOpen) {
      app.helpOpen = false
      e.preventDefault()
      return
    }
    if (app.taskSlipOpen) {
      app.taskSlipOpen = false
      e.preventDefault()
      return
    }
    if (narrow.value && railOpen.value) {
      closeRail()
      e.preventDefault()
      return
    }
    if (inspector.value) {
      closeInspector()
      e.preventDefault()
      return
    }
    if (app.drawerMode) {
      app.closeDrawer()
      e.preventDefault()
      return
    }
    if (typing) {
      tgt?.blur()
      return
    }
    if (gPending.value) {
      cancelG()
      e.preventDefault()
      return
    }
    if (checkedCount() > 0) {
      clearChecked()
      e.preventDefault()
      return
    }
    if (app.focusMode) {
      app.toggleFocusMode()
      e.preventDefault()
      return
    }
    if (selectedRow()) {
      clearSelection()
      e.preventDefault()
      return
    }
    return
  }

  // 命令面板打开时：↑↓ / Enter 由面板自己处理，其余按键不穿透
  if (app.paletteOpen) return

  // 全局修饰键（输入态也生效）
  if (mod && (e.key === 'k' || e.key === 'K')) {
    e.preventDefault()
    app.paletteOpen = !app.paletteOpen
    return
  }
  if (mod && e.key === '/') {
    e.preventDefault()
    app.openDrawer('ask')
    return
  }
  if (mod && (e.key === 'j' || e.key === 'J')) {
    e.preventDefault()
    app.openDrawer('agent')
    return
  }
  if (e.altKey && (e.code === 'KeyT' || e.key.toLowerCase() === 't')) {
    e.preventDefault()
    app.taskSlipOpen = !app.taskSlipOpen
    return
  }
  if (mod && (e.key === 'b' || e.key === 'B')) {
    e.preventDefault()
    toggleRail()
    return
  }
  if (mod && e.key === '.') {
    e.preventDefault()
    if (route.name === 'workflow' || route.name === 'asset' || route.name === 'reader' || route.name === 'revise') {
      app.toggleFocusMode()
    }
    return
  }
  if (mod && (e.key === 'z' || e.key === 'Z') && !e.shiftKey && !typing) {
    const action = app.slipAction
    if (action) {
      e.preventDefault()
      app.hideSlip()
      action.run()
      return
    }
    return
  }
  if (mod && e.key === 'Enter') {
    const submit = getDeskHandlers().submit
    if (submit && !typing) {
      e.preventDefault()
      submit()
    }
    return
  }
  if (typing) return

  if (e.key === '?') {
    e.preventDefault()
    app.helpOpen = !app.helpOpen
    return
  }
  if (gPending.value) {
    const k = e.key.toLowerCase()
    cancelG()
    if (G_MAP[k]) {
      e.preventDefault()
      if (k === 'o' && !['OWNER', 'ADMIN', 'EDITOR'].includes(app.currentWorkspace?.role ?? '')) return
      closeInspector()
      void router.push(G_MAP[k])
      return
    }
  }
  if ((e.key === 'g' || e.key === 'G') && !mod && !e.altKey) {
    e.preventDefault()
    gPending.value = true
    if (gTimer) clearTimeout(gTimer)
    gTimer = setTimeout(cancelG, 1600)
    return
  }
  if (e.key === '/') {
    e.preventDefault()
    const input = document.querySelector<HTMLInputElement>(
      '.view.active .tab-panel.active input[data-search], .view.active input[data-search]',
    )
    if (input) {
      input.focus()
      input.select()
    } else {
      app.paletteOpen = true
    }
    return
  }
  if (e.key === 'j' || e.key === 'J') {
    e.preventDefault()
    moveSelection(1)
    return
  }
  if (e.key === 'k' || e.key === 'K') {
    e.preventDefault()
    moveSelection(-1)
    return
  }
  if (e.key === 'Enter') {
    if (selectedRow()) {
      e.preventDefault()
      activateSelected()
    }
    return
  }
  if (e.key === 'x' || e.key === 'X') {
    e.preventDefault()
    toggleCheckOnSelection()
    return
  }
  if (e.key === '1' || e.key === '2') {
    const id = selectedRowId()
    if (!id) return
    const h = getDeskHandlers()
    if (e.key === '1' && h.advance) {
      e.preventDefault()
      h.advance(id)
    } else if (e.key === '2' && h.veto) {
      e.preventDefault()
      h.veto(id)
    }
  }
}

/* ── 修饰键编号跳转（保留旧习惯：Ctrl+1…9） ───────────────────── */
function onModNumber(e: KeyboardEvent) {
  const mod = e.metaKey || e.ctrlKey
  if (!mod || e.shiftKey || e.altKey) return
  const map: Record<string, string> = {
    '1': '/',
    '2': '/discover',
    '3': '/topics',
    '4': '/work',
    '5': '/library',
    '6': '/publishing',
    '7': '/insight',
    '8': '/operations',
  }
  const to = map[e.key]
  if (!to) return
  if (e.key === '8' && !['OWNER', 'ADMIN', 'EDITOR'].includes(app.currentWorkspace?.role ?? '')) return
  e.preventDefault()
  closeInspector()
  void router.push(to)
}

/* ── 专注模式：顶部退出条随鼠标移动淡入，静止 2.4s 淡出 ─────────── */
const focusHintOn = ref(false)
let focusHintTimer: ReturnType<typeof setTimeout> | null = null
function revealFocusHint() {
  if (!app.focusMode) return
  focusHintOn.value = true
  if (focusHintTimer) clearTimeout(focusHintTimer)
  focusHintTimer = setTimeout(() => {
    focusHintOn.value = false
    focusHintTimer = null
  }, 2400)
}
watch(
  () => app.focusMode,
  (on) => {
    if (on) revealFocusHint()
    else {
      focusHintOn.value = false
      if (focusHintTimer) {
        clearTimeout(focusHintTimer)
        focusHintTimer = null
      }
    }
  },
)

const menuOff: (() => void)[] = []

/* 三个全局监听交给 vueuse 的 useEventListener：注册时机是 setup 而不是 onMounted
   （等价于原来的「先挂监听再 boot」），卸载清理也不用手写。 */
useEventListener(window, 'keydown', onKeyDown)
useEventListener(window, 'keydown', onModNumber)
useEventListener(window, 'mousemove', revealFocusHint, { passive: true })

onMounted(() => {
  const bridge = window.xing
  if (bridge) {
    menuOff.push(
      bridge.menu.onPalette(() => (app.paletteOpen = true)),
      bridge.menu.onTheme(() => app.toggleTheme()),
      bridge.menu.onImport(() => void router.push('/library?import=1')),
      bridge.menu.onNewSession(() => void router.push('/topics')),
      bridge.menu.onExport(async () => {
        await router.push('/library')
        setTimeout(() => emit('asset:export'), 120)
      }),
    )
  }
  void app.boot()
})

onBeforeUnmount(() => {
  /* 窗口监听已交给 useEventListener 托管，这里只剩定时器与菜单桥。 */
  menuOff.splice(0).forEach((off) => off?.())
  if (focusHintTimer) clearTimeout(focusHintTimer)
  if (scrollRaf) cancelAnimationFrame(scrollRaf)
  if (restoreRaf) cancelAnimationFrame(restoreRaf)
  cancelG()
})

const appClass = computed(() => ({
  'rail-collapsed': railHidden.value,
  'rail-open': narrow.value && railOpen.value,
  'focus-mode': app.focusMode,
  'focus-hint-on': focusHintOn.value,
}))
</script>

<template>
  <!-- reducedMotion="user"：系统开了「减少动态效果」时 motion-v 把所有动效降级为瞬时，
       全站的浮层 / 列表动效不必各自判断。 -->
  <MotionConfig reduced-motion="user">
  <div class="app" :class="appClass">
    <button
      v-if="narrow && railOpen"
      type="button"
      class="rail-scrim"
      aria-label="关闭目录"
      tabindex="-1"
      @click="closeRail()"
    />
    <SideRail v-if="app.authed" :overlay="narrow" :open="railOpen" />
    <div class="work">
      <TitleBar @toggle-rail="toggleRail" />
      <div v-if="app.demoMode && app.authed" class="demo-strip">
        <span>演示数据 · 不写入后端</span>
        <button @click="exitDemo">退出</button>
      </div>
      <main ref="viewportEl" class="viewport" @scroll.passive="rememberScroll">
        <div v-if="!app.authReady" class="boot">
          <span class="brand-seal" aria-hidden="true">星</span>
          <span class="mono">正在连接工作区…</span>
        </div>
        <LoginView v-else-if="!app.authed" />
        <RouterView v-else v-slot="{ Component }">
          <Transition name="vfade" mode="out-in" @after-enter="afterViewEnter">
            <!-- 列表型主视图按「视图名 + 工作区」缓存：返回时保留筛选与滚动位置，
                 切换工作区得到新键，天然重挂载并重新取数。 -->
            <KeepAlive :include="KEEP_ALIVE_VIEWS" :max="8">
              <component :is="Component" :key="viewCacheKey(Component, app.currentWorkspaceId)" />
            </KeepAlive>
          </Transition>
        </RouterView>
      </main>
    </div>

    <div v-if="app.focusMode" class="focus-drag" aria-hidden="true" />
    <button v-if="app.focusMode" type="button" class="focus-exit" @click="app.toggleFocusMode()">
      <span>专注模式</span>
      <span>退出专注 · {{ app.modKey('.') }}</span>
    </button>

    <CommandPalette v-if="app.authed" />
    <MarginInspector v-if="app.authed" />
    <ConversationDrawer v-if="app.authed" />
    <TaskSlip v-if="app.authed" />
    <!-- 全站唯一的轻反馈：底部居中的纸色提示条（样式见 signal.css「提示条 sonner」）。
         hotkey 必须是「永远不会匹配的键」：sonner 的判断是 hotkey.every(k => event[k] || event.code === k)，
         空数组的 every 恒为 true —— 传 [] 会让每次按键都当成热键，把焦点抢去提示条（再被 reka FocusScope
         拉回并全选输入框），导致所有输入框打字即被覆盖、输入法被中断。 -->
    <Toaster
      class="xing-toaster"
      position="bottom-center"
      :theme="app.theme"
      :duration="4000"
      :gap="8"
      :visible-toasts="1"
      :offset="24"
      :hotkey="['__xing_never__']"
      :toast-options="{ class: 'xing-toast' }"
    />
    <BatchBar v-if="app.authed" />
    <SelectionToolbar v-if="app.authed" />
    <ConfirmDialog
      :open="Boolean(app.confirmReq)"
      :title="app.confirmReq?.title ?? ''"
      :body="app.confirmReq?.body ?? ''"
      :confirm-text="app.confirmReq?.confirmText ?? '确认'"
      :cancel-text="app.confirmReq?.cancelText ?? '取消'"
      :danger="app.confirmReq?.danger ?? false"
      :on-confirm="() => app.resolveConfirm(true)"
      @close="app.resolveConfirm(false)"
    />
    <PromptDialog
      :open="Boolean(app.promptReq)"
      :title="app.promptReq?.title ?? ''"
      :body="app.promptReq?.body ?? ''"
      :placeholder="app.promptReq?.placeholder ?? ''"
      :default-value="app.promptReq?.defaultValue ?? ''"
      :confirm-text="app.promptReq?.confirmText ?? '确定'"
      :cancel-text="app.promptReq?.cancelText ?? '取消'"
      :multiline="app.promptReq?.multiline ?? false"
      @confirm="(value) => app.resolvePrompt(value)"
      @close="app.resolvePrompt(null)"
    />

    <div v-if="gPending" class="g-hint" role="status">
      <b>G</b><span>前往</span>
      <span><span class="kbd">T</span> 今天</span>
      <span><span class="kbd">D</span> 发现</span>
      <span><span class="kbd">S</span> 选题</span>
      <span><span class="kbd">W</span> 创作</span>
      <span><span class="kbd">L</span> 资产</span>
      <span><span class="kbd">P</span> 发布</span>
      <span><span class="kbd">I</span> 洞察</span>
      <span><span class="kbd">O</span> 运营</span>
      <span><span class="kbd">Esc</span> 取消</span>
    </div>
    <HelpSheet v-model:open="app.helpOpen" />
  </div>
  </MotionConfig>
</template>

<style>
.boot {
  flex: 1;
  min-height: 60vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--s3-5);
}
/* 视图切换只淡入（与 design.md 的 pageFade 一致），离开不占时间。 */
.vfade-enter-active {
  transition: opacity var(--dur-1) var(--ease-standard);
}
.vfade-enter-from {
  opacity: 0;
}
</style>
