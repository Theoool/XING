<script setup lang="ts">
import { ChevronDown } from 'lucide-vue-next'
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useTaskCenter } from '@/composables/useTaskCenter'
import { useAppStore } from '@/stores/app'

/** overlay 表示窄屏覆盖态（由 App 驱动）；桌面折叠仍由 app.railCollapsed 控制。 */
const props = withDefaults(defineProps<{ overlay?: boolean; open?: boolean }>(), {
  overlay: false,
  open: false,
})

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const { running, failed } = useTaskCenter()
const toggleRail = inject<() => void>('toggleRail', () => app.toggleRail())

const ROLE_LABEL: Record<string, string> = { OWNER: '所有者', ADMIN: '管理员', EDITOR: '编辑', VIEWER: '只读' }

const role = computed(() => app.currentWorkspace?.role ?? '')
const canGovern = computed(() => ['OWNER', 'ADMIN', 'EDITOR'].includes(role.value))
const roleText = computed(() => ROLE_LABEL[role.value] ?? '成员')

/** 八个一级入口：工作 5 / 交付 2 / 治理 1。 */
const groups = computed(() => [
  {
    label: '工作',
    items: [
      { key: 'home', to: '/', label: '今天' },
      { key: 'discover', to: '/discover', label: '发现' },
      { key: 'topics', to: '/topics', label: '选题' },
      { key: 'works', to: '/work', label: '创作' },
      { key: 'library', to: '/library', label: '资产' },
    ],
  },
  {
    label: '交付',
    items: [
      { key: 'publishing', to: '/publishing', label: '发布' },
      { key: 'insight', to: '/insight', label: '洞察' },
    ],
  },
  ...(canGovern.value
    ? [{ label: '治理', items: [{ key: 'operations', to: '/operations', label: '运营' }] }]
    : []),
])

const activeKey = computed(() => {
  const p = route.path
  if (p === '/') return 'home'
  if (p.startsWith('/discover') || p.startsWith('/hotlist') || p.startsWith('/viral') || p.startsWith('/authors'))
    return 'discover'
  if (p.startsWith('/topics')) return 'topics'
  if (p.startsWith('/work') || p.startsWith('/revise')) return 'works'
  if (p.startsWith('/library') || p.startsWith('/knowledge')) return 'library'
  if (p.startsWith('/publishing')) return 'publishing'
  if (p.startsWith('/insight')) return 'insight'
  if (p.startsWith('/operations')) return 'operations'
  return ''
})

const wsOpen = ref(false)
const userOpen = ref(false)
const signingOut = ref(false)
const root = ref<HTMLElement | null>(null)

function onDocClick(e: MouseEvent) {
  if (root.value && !root.value.contains(e.target as Node)) {
    wsOpen.value = false
    userOpen.value = false
  }
}

function onKey(e: KeyboardEvent) {
  if (e.key !== 'Escape' || (!wsOpen.value && !userOpen.value)) return
  e.stopPropagation()
  wsOpen.value = false
  userOpen.value = false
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

function toggleUserPop() {
  userOpen.value = !userOpen.value
  wsOpen.value = false
}

function goSettings() {
  userOpen.value = false
  void router.push('/settings')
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

onMounted(() => {
  document.addEventListener('mousedown', onDocClick)
  window.addEventListener('keydown', onKey, true)
})
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocClick)
  window.removeEventListener('keydown', onKey, true)
})

const userLabel = computed(() => app.user?.display_name ?? '未登录')
const avatarLetter = computed(() => userLabel.value.trim().slice(0, 1) || '星')
</script>

<template>
  <aside
    ref="root"
    class="rail"
    aria-label="主导航"
    :role="props.overlay && props.open ? 'dialog' : undefined"
    :aria-modal="props.overlay && props.open ? 'true' : undefined"
    :inert="props.overlay ? !props.open : app.railCollapsed"
  >
    <div class="rail-brand">
      <div class="brand-row">
        <span class="brand-seal" aria-hidden="true">星</span>
        <span class="brand-word">星</span>
        <span class="brand-latin">XING</span>
      </div>
      <button class="brand-ws" title="切换工作区" :aria-expanded="wsOpen" @click="wsOpen = !wsOpen">
        {{ app.currentWorkspace?.name ?? '选择工作区' }}
        <ChevronDown :size="12" :stroke-width="1.5" />
      </button>
      <div v-if="wsOpen" class="rail-pop rail-pop--ws">
        <div class="rp-label">工作区</div>
        <button
          v-for="w in app.workspaces"
          :key="w.id"
          class="rp-item"
          :class="{ 'is-on': w.id === app.currentWorkspaceId }"
          @click="switchWorkspace(w.id)"
        >
          <span class="ellip">{{ w.name }}</span>
          <span class="rp-opt">{{ ROLE_LABEL[w.role ?? ''] ?? w.role ?? '—' }}</span>
        </button>
      </div>
    </div>

    <nav class="rail-nav">
      <div v-for="g in groups" :key="g.label" class="rail-group">
        <div class="rail-label">{{ g.label }}</div>
        <button
          v-for="it in g.items"
          :key="it.key"
          class="nav-item"
          :class="{ active: activeKey === it.key }"
          :aria-current="activeKey === it.key ? 'page' : undefined"
          @click="router.push(it.to)"
        >
          <span>{{ it.label }}</span>
          <span v-if="it.key === 'home' && app.todayCount > 0" class="nav-cnt">{{ app.todayCount }}</span>
        </button>
      </div>
    </nav>

    <div class="rail-bottom">
      <button class="rail-tool" :title="`问资产（${app.modKey('/')}）`" @click="app.openDrawer('ask')">
        <span>问资产</span><span class="rail-kbd">{{ app.modKey('/') }}</span>
      </button>
      <button class="rail-tool" :title="`助手（${app.modKey('J')}）`" @click="app.openDrawer('agent')">
        <span>助手</span><span class="rail-kbd">{{ app.modKey('J') }}</span>
      </button>
      <button class="rail-tool" :title="`排字房（${app.altKey('T')}）`" @click="app.taskSlipOpen = !app.taskSlipOpen">
        <span>排字</span>
        <span class="rail-task">
          <template v-if="running.length">
            <i class="ring" /><span>{{ running.length }}</span>
          </template>
          <template v-else-if="failed.length">
            <i class="dot dot--claret" /><span>{{ failed.length }}</span>
          </template>
          <template v-else>空闲</template>
        </span>
      </button>

      <button class="rail-user" title="账号与外观" :aria-expanded="userOpen" @click="toggleUserPop">
        <span class="avatar">{{ avatarLetter }}</span>
        <span class="rail-user-info">
          <span class="rail-user-name ellip">{{ userLabel }}</span>
          <span class="rail-user-role ellip">{{ roleText }} · {{ app.currentWorkspace?.name ?? '—' }}</span>
        </span>
      </button>

      <div v-if="userOpen" class="rail-pop rail-pop--user">
        <div class="rp-label">外观</div>
        <button class="rp-item" @click="app.applyTheme('light')">
          <span>留白</span><span class="rp-opt">{{ app.theme === 'light' ? '当前' : '切换' }}</span>
        </button>
        <button class="rp-item" @click="app.applyTheme('dark')">
          <span>墨夜</span><span class="rp-opt">{{ app.theme === 'dark' ? '当前' : '切换' }}</span>
        </button>
        <div class="rp-sep" />
        <div class="rp-label">预览状态</div>
        <button class="rp-item" @click="app.setGrain(!app.grain)">
          <span>背景颗粒</span><span class="rp-opt">{{ app.grain ? '开' : '关' }}</span>
        </button>
        <button
          class="rp-item"
          @click="app.applyDensity(app.density === 'compact' ? 'comfortable' : 'compact')"
        >
          <span>界面密度</span><span class="rp-opt">{{ app.density === 'compact' ? '紧凑' : '舒适' }}</span>
        </button>
        <div class="rp-sep" />
        <button class="rp-item" @click="goSettings"><span>设置</span><span class="rp-opt">打开</span></button>
        <button class="rp-item rp-item--danger" :disabled="signingOut" @click="signOut">
          <span>退出登录</span><span class="rp-opt">↗</span>
        </button>
      </div>

      <button class="rail-tool rail-dir" :title="`收起目录（${app.modKey('B')}）`" @click="toggleRail()">
        <span>目录</span><span class="rail-kbd">{{ app.modKey('B') }}</span>
      </button>
    </div>
  </aside>
</template>

<style scoped>
.rail-pop {
  position: absolute;
  z-index: 60;
  min-width: 208px;
  background: var(--sheet);
  border: 1px solid var(--rule-strong);
  padding: 6px 0;
}
.rail-pop--ws {
  left: 14px;
  right: 14px;
  top: 92px;
}
.rail-pop--user {
  left: 14px;
  right: 14px;
  bottom: 76px;
}
.rp-label {
  padding: 6px 12px 4px;
  font-family: var(--font-mono);
  font-size: 10.5px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--ink-3);
}
.rp-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  height: 32px;
  padding: 0 12px;
  font-size: 13px;
  color: var(--ink-2);
  text-align: left;
}
.rp-item:hover {
  background: var(--sheet-2);
  color: var(--ink);
}
.rp-item.is-on {
  color: var(--ink);
  font-weight: 600;
}
.rp-item--danger {
  color: var(--claret);
}
.rp-opt {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--ink-3);
}
.rp-sep {
  height: 1px;
  margin: 6px 0;
  background: var(--rule);
}
</style>
