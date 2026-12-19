<script setup lang="ts">
import {
  ChevronDown,
  ChevronsLeft,
  ChevronsRight,
  Activity,
  Flame,
  Bot,
  Brain,
  LibraryBig,
  Lightbulb,
  ListChecks,
  LogOut,
  MessageSquare,
  PenLine,
  Radar,
  Send,
  Settings,
  Sparkles,
  Sun,
  Users,
} from 'lucide-vue-next'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { fetchTasks } from '@/api'
import { initials } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

const primaryItems = [
  { to: '/', icon: Sun, label: '今天', hint: '下一步与完成' },
  { to: '/discover', icon: Radar, label: '发现', hint: '线索与写作资格' },
  { to: '/hotlist', icon: Flame, label: '热榜', hint: '各平台实时热搜' },
  { to: '/viral', icon: Sparkles, label: '追爆款', hint: '拆解爆款，一键出稿' },
  { to: '/authors', icon: Users, label: '作者追踪', hint: '拉作品、看快照、追爆款' },
  { to: '/topics', icon: Lightbulb, label: '选题', hint: '判断写不写' },
  { to: '/work', icon: PenLine, label: '创作', hint: '研究、写作、终审' },
  { to: '/library', icon: LibraryBig, label: '资产', hint: '素材、成稿、知识' },
  { to: '/publishing', icon: Send, label: '发布', hint: '设备、审批与分发' },
]

const toolItems = [
  { to: '/ask', icon: MessageSquare, label: '问答', hint: '问资产，引用可回溯' },
  { to: '/agent', icon: Bot, label: '助手', hint: '状态感知与行动' },
  { to: '/memory', icon: Brain, label: '记忆', hint: '今天、摘要与长期事实' },
  { to: '/operations', icon: Activity, label: '运营', hint: '战略、审核、RSS、决策' },
]

const ROLE_LABEL: Record<string, string> = { OWNER: '所有者', ADMIN: '管理员', EDITOR: '编辑', VIEWER: '只读' }
const isActive = (to: string) => (to === '/' ? route.path === '/' : route.path.startsWith(to))

const wsOpen = ref(false)
const userOpen = ref(false)
const signingOut = ref(false)
const runningCount = ref(0)
const root = ref<HTMLElement | null>(null)

function onDocClick(e: MouseEvent) {
  if (root.value && !root.value.contains(e.target as Node)) {
    wsOpen.value = false
    userOpen.value = false
  }
}

/** 切换工作区时，如果当前停在某个详情页（/library/:id 之类），
 *  那个 id 属于旧工作区，URL 指的是一条不存在的记录。
 *  先退回该栏目的列表根，再让 App 按新工作区重挂载页面。 */
function switchWorkspace(id: string) {
  wsOpen.value = false
  userOpen.value = false
  if (id === app.currentWorkspaceId) return
  app.selectWorkspace(id)
  const seg = route.path.split('/').filter(Boolean)
  if (seg.length > 1) void router.push(`/${seg[0]}`)
}

async function signOut() {
  if (signingOut.value) return
  signingOut.value = true
  userOpen.value = false
  try {
    await app.logout()
    void router.push('/')
  } finally {
    signingOut.value = false
  }
}
onMounted(async () => {
  document.addEventListener('mousedown', onDocClick)
  if (app.currentWorkspaceId) {
    const tasks = await fetchTasks(app.currentWorkspaceId).catch(() => [])
    runningCount.value = tasks.filter((t) => ['PENDING', 'READY', 'RUNNING', 'RETRYING', 'WAITING'].includes(t.status)).length
  }
})
onBeforeUnmount(() => document.removeEventListener('mousedown', onDocClick))

const userLabel = computed(() => app.user?.display_name ?? '未登录')
</script>

<template>
  <aside ref="root" class="rail" :class="{ 'rail--collapsed': app.railCollapsed }">
    <div class="brand">
      <div class="brand__mark">星</div>
      <div v-if="!app.railCollapsed" class="col" style="min-width: 0">
        <span class="brand__name">XING</span>
        <span class="brand__sub">内容工作台</span>
      </div>
    </div>

    <div v-if="!app.railCollapsed" class="ws-wrap">
      <button class="ws-switch" @click="wsOpen = !wsOpen">
        <i class="ws-switch__dot" />
        <span class="truncate grow" style="text-align: left">{{ app.currentWorkspace?.name ?? '选择工作区' }}</span>
        <ChevronDown :size="13" :stroke-width="1.7" class="text-rail-muted" />
      </button>
      <Transition name="pop">
        <div v-if="wsOpen" class="ws-menu">
          <div class="ws-menu__label">工作区</div>
          <button
            v-for="w in app.workspaces"
            :key="w.id"
            class="ws-menu__item"
            :class="{ 'is-on': w.id === app.currentWorkspaceId }"
            @click="switchWorkspace(w.id)"
          >
            <i class="ws-switch__dot" />
            <span class="truncate">{{ w.name }}</span>
            <span class="mono" style="margin-left: auto; color: var(--muted)">{{ ROLE_LABEL[w.role ?? ''] ?? w.role ?? '—' }}</span>
          </button>
          <div v-if="!app.workspaces.length" class="ws-menu__empty">没有可用的工作区</div>
        </div>
      </Transition>
    </div>

    <nav class="nav">
      <div v-if="!app.railCollapsed" class="nav__label">工作</div>
      <RouterLink
        v-for="item in primaryItems"
        :key="item.to"
        :to="item.to"
        class="nav-item"
        :class="{ 'is-active': isActive(item.to) }"
        :title="app.railCollapsed ? item.label : item.hint"
      >
        <span class="nav-item__icon"><component :is="item.icon" :size="16" :stroke-width="1.7" /></span>
        <template v-if="!app.railCollapsed">
          <span>{{ item.label }}</span>
        </template>
      </RouterLink>

      <div v-if="!app.railCollapsed" class="nav__label nav__label--tools">工具</div>
      <RouterLink
        v-for="item in toolItems"
        :key="item.to"
        :to="item.to"
        class="nav-item nav-item--tool"
        :class="{ 'is-active': isActive(item.to) }"
        :title="app.railCollapsed ? item.label : item.hint"
      >
        <span class="nav-item__icon"><component :is="item.icon" :size="15" :stroke-width="1.7" /></span>
        <template v-if="!app.railCollapsed">
          <span>{{ item.label }}</span>
        </template>
      </RouterLink>

      <div v-if="!app.railCollapsed" class="nav__label">系统</div>
      <button
        class="nav-item"
        :class="{ 'is-active': route.path.startsWith('/settings') }"
        title="设置"
        @click="router.push('/settings')"
      >
        <span class="nav-item__icon"><Settings :size="16" :stroke-width="1.7" /></span>
        <template v-if="!app.railCollapsed"><span>设置</span></template>
      </button>
    </nav>

    <div class="rail__foot">
      <button v-if="!app.railCollapsed" class="rail-task" @click="router.push('/settings?tab=tasks')">
        <ListChecks :size="14" :stroke-width="1.7" class="text-rail-muted" />
        <span class="grow" style="text-align: left">任务队列</span>
        <span v-if="runningCount" class="chip chip--info" style="height: 18px">
          <i class="dot" />{{ runningCount }} 运行中
        </span>
        <span v-else class="mono" style="color: var(--rail-muted); font-size: var(--text-2xs)">空闲</span>
      </button>

      <div class="user-wrap">
        <button class="rail__user" :class="{ 'is-open': userOpen }" :title="userLabel" @click="userOpen = !userOpen">
          <span class="avatar">{{ initials(userLabel) }}</span>
          <span v-if="!app.railCollapsed" class="col" style="min-width: 0; gap: 0; text-align: left">
            <span class="truncate" style="font-size: var(--text-sm); font-weight: 500">{{ userLabel }}</span>
            <span class="truncate text-rail-role">
              {{ ROLE_LABEL[app.currentWorkspace?.role ?? ''] ?? '—' }}
            </span>
          </span>
        </button>

        <Transition name="pop">
          <div v-if="userOpen" class="user-menu">
            <div class="user-menu__head">
            <span class="truncate" style="font-size: var(--text-sm); font-weight: 500">{{ userLabel }}</span>
            <span class="truncate user-menu__mail">{{ app.user?.email ?? '—' }}</span>
          </div>

          <div class="user-menu__label">工作区</div>
          <button
            v-for="w in app.workspaces"
            :key="w.id"
            class="user-menu__item"
            :class="{ 'is-on': w.id === app.currentWorkspaceId }"
            @click="switchWorkspace(w.id)"
          >
            <i class="ws-switch__dot" />
            <span class="truncate">{{ w.name }}</span>
            <span class="mono" style="margin-left: auto; color: var(--muted)">{{ ROLE_LABEL[w.role ?? ''] ?? w.role ?? '—' }}</span>
          </button>
          <div v-if="!app.workspaces.length" class="ws-menu__empty">没有可用的工作区</div>

          <div class="user-menu__sep" />
          <button class="user-menu__item" @click="userOpen = false; router.push('/settings?tab=account')">
            <Settings :size="14" :stroke-width="1.7" />
            <span>账号设置</span>
          </button>
            <button v-if="!app.demoMode" class="user-menu__item is-danger" :disabled="signingOut" @click="signOut">
              <LogOut :size="14" :stroke-width="1.7" />
              <span>{{ signingOut ? '正在退出…' : '退出登录' }}</span>
            </button>
          </div>
        </Transition>
      </div>

      <button class="rail-collapse" :title="app.railCollapsed ? '展开侧栏' : '收起侧栏'" :aria-label="app.railCollapsed ? '展开侧栏' : '收起侧栏'" @click="app.toggleRail()">
        <component :is="app.railCollapsed ? ChevronsRight : ChevronsLeft" :size="14" :stroke-width="1.7" />
        <span v-if="!app.railCollapsed">收起侧栏</span>
      </button>
    </div>
  </aside>
</template>

<style scoped>
.ws-wrap {
  position: relative;
}

.ws-menu {
  position: absolute;
  left: var(--s3);
  right: var(--s3);
  top: calc(100% + 4px);
  z-index: 30;
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-2);
  padding: 4px;
}

.pop-enter-active,
.pop-leave-active {
  transition: opacity 120ms var(--ease), transform 120ms var(--ease);
}

.pop-enter-from,
.pop-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

.user-wrap .pop-enter-from,
.user-wrap .pop-leave-to {
  transform: translateY(4px);
}

.ws-menu__label {
  padding: 6px 8px 4px;
  font-size: var(--text-2xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
}

.ws-menu__item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 8px;
  border-radius: var(--r-xs);
  font-size: var(--text-sm);
  color: var(--ink-2);
  text-align: left;
}

.ws-menu,
.user-menu {
  color: var(--ink);
}

.ws-menu__item:hover {
  background: var(--surface-2);
}

.ws-menu__item.is-on {
  background: var(--accent-soft);
  color: var(--ink);
}

.ws-menu__empty {
  padding: 10px 8px;
  font-size: var(--text-xs);
  color: var(--muted);
}

.user-wrap {
  position: relative;
}

.user-menu {
  position: absolute;
  left: 0;
  right: 0;
  bottom: calc(100% + 6px);
  z-index: 30;
  min-width: 200px;
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-2);
  padding: 4px;
}

.user-menu__head {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 8px 6px;
}

.user-menu__mail {
  font-size: var(--text-2xs);
  color: var(--muted);
}

.user-menu__label {
  padding: 6px 8px 4px;
  font-size: var(--text-2xs);
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--muted);
}

.user-menu__item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 8px;
  border-radius: var(--r-xs);
  font-size: var(--text-sm);
  color: var(--ink-2);
  text-align: left;
}

.user-menu__item:hover:not(:disabled) {
  background: var(--surface-2);
}

.user-menu__item.is-on {
  background: var(--accent-soft);
  color: var(--ink);
}

.user-menu__item.is-danger {
  color: var(--bad);
}

.user-menu__item:disabled {
  opacity: 0.6;
  cursor: default;
}

.user-menu__sep {
  height: 1px;
  margin: 4px 6px;
  background: var(--line);
}

.rail__user.is-open {
  background: var(--rail-active);
}

.rail-task {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
  color: var(--rail-fg-2);
  transition: background var(--t-fast), color var(--t-fast);
}

.rail-task:hover {
  background: var(--rail-hover);
  color: var(--rail-fg);
}

.rail-task .chip {
  background: var(--rail-accent-soft);
  border-color: transparent;
  color: var(--rail-accent);
}

.rail-collapse {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 6px;
  border-radius: var(--r-sm);
  font-size: var(--text-2xs);
  color: var(--rail-muted);
  transition: background var(--t-fast), color var(--t-fast);
}

.rail-collapse:hover {
  color: var(--rail-fg);
  background: var(--rail-hover);
}

.rail--collapsed .brand {
  justify-content: center;
  padding-left: 0;
  padding-right: 0;
}

.rail--collapsed .nav {
  padding-left: 10px;
  padding-right: 10px;
}

.rail--collapsed .nav-item {
  justify-content: center;
  padding: 0;
}

.rail--collapsed .nav-item.is-active::before {
  left: -10px;
}

.rail--collapsed .rail__foot {
  align-items: center;
}

.rail--collapsed .rail__user {
  justify-content: center;
  padding: 4px;
}

.nav__label--tools {
  margin-top: 8px;
}

.nav-item--tool {
  height: 34px;
  font-size: var(--text-sm);
  color: var(--rail-fg-2);
}

.nav-item--tool:hover {
  color: var(--rail-fg);
}

</style>
