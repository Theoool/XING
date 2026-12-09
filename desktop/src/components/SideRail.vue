<script setup lang="ts">
import {
  ChevronDown,
  ChevronsLeft,
  ChevronsRight,
  Activity,
  Bot,
  Brain,
  LibraryBig,
  Lightbulb,
  ListChecks,
  MessageSquare,
  PenLine,
  Radar,
  Settings,
  Sun,
} from 'lucide-vue-next'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { fetchTasks } from '@/api'
import { initials } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

const items = [
  { to: '/', icon: Sun, label: '今天', hint: '待办与下一步' },
  { to: '/library', icon: LibraryBig, label: '资产库', hint: '内容、知识与集合' },
  { to: '/topics', icon: Lightbulb, label: '选题', hint: '推荐与七环链路' },
  { to: '/studio', icon: PenLine, label: '创作台', hint: '简报 → 初稿 → 变体' },
  { to: '/ask', icon: MessageSquare, label: '问答', hint: '问资产，引用可回溯' },
  { to: '/agent', icon: Bot, label: '助手', hint: '状态感知与行动' },
  { to: '/memory', icon: Brain, label: '记忆', hint: '今天、摘要与长期事实' },
  { to: '/insight', icon: Radar, label: '洞察', hint: '热点、画像与观点' },
  { to: '/editorial', icon: ListChecks, label: '流程', hint: '从研究到终审的状态' },
  { to: '/operations', icon: Activity, label: '运营', hint: '战略、审核、RSS、决策' },
]

const isActive = (to: string) => (to === '/' ? route.path === '/' : route.path.startsWith(to))

const wsOpen = ref(false)
const runningCount = ref(0)
const root = ref<HTMLElement | null>(null)

function onDocClick(e: MouseEvent) {
  if (root.value && !root.value.contains(e.target as Node)) wsOpen.value = false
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
        <ChevronDown :size="13" :stroke-width="1.7" style="color: var(--muted)" />
      </button>
      <div v-if="wsOpen" class="ws-menu">
        <div class="ws-menu__label">工作区</div>
        <button
          v-for="w in app.workspaces"
          :key="w.id"
          class="ws-menu__item"
          :class="{ 'is-on': w.id === app.currentWorkspaceId }"
          @click="app.selectWorkspace(w.id); wsOpen = false"
        >
          <i class="ws-switch__dot" />
          <span class="truncate">{{ w.name }}</span>
          <span class="mono" style="margin-left: auto; color: var(--muted)">{{ w.role }}</span>
        </button>
        <div v-if="!app.workspaces.length" class="ws-menu__empty">没有可用的工作区</div>
      </div>
    </div>

    <nav class="nav">
      <div v-if="!app.railCollapsed" class="nav__label">工作</div>
      <RouterLink
        v-for="item in items"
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
        <ListChecks :size="14" :stroke-width="1.7" style="color: var(--ink-3)" />
        <span class="grow" style="text-align: left">任务队列</span>
        <span v-if="runningCount" class="chip chip--info" style="height: 18px">
          <i class="dot" />{{ runningCount }} 运行中
        </span>
        <span v-else class="mono" style="color: var(--muted); font-size: var(--text-2xs)">空闲</span>
      </button>

      <button class="rail__user" :title="userLabel">
        <span class="avatar">{{ initials(userLabel) }}</span>
        <span v-if="!app.railCollapsed" class="col" style="min-width: 0; gap: 0; text-align: left">
          <span class="truncate" style="font-size: var(--text-sm); font-weight: 500">{{ userLabel }}</span>
          <span class="truncate" style="font-size: var(--text-2xs); color: var(--muted)">
            {{ app.currentWorkspace?.role ?? '—' }}
          </span>
        </span>
      </button>

      <button class="rail-collapse" @click="app.toggleRail()">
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
  animation: rise 120ms both;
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

.rail-task {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px;
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.rail-task:hover {
  background: var(--surface-2);
}

.rail-collapse {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 6px;
  border-radius: var(--r-sm);
  font-size: var(--text-2xs);
  color: var(--muted);
}

.rail-collapse:hover {
  color: var(--ink-2);
  background: var(--surface-2);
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
</style>
