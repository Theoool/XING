<script setup lang="ts">
import {
  Activity,
  Check,
  ChevronsUpDown,
  Compass,
  Feather,
  PenLine,
  IdCard,
  Library,
  Layers,
  Loader2,
  LogOut,
  MessageSquare,
  Plus,
  Settings,
  Users,
} from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'

import { useAuthStore } from '@/stores/auth'
import { useChainStore } from '@/stores/chain'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const auth = useAuthStore()
const chain = useChainStore()
const toast = useToastStore()
const route = useRoute()
const router = useRouter()

const open = ref(false)
const creating = ref(false)
const draftName = ref('')
const saving = ref(false)

/** 导航地址跟着工作区走。切换工作区就是换掉地址的第一段，不是改一个全局变量。 */
const nav = computed(() => {
  const base = ws.currentId ? `/w/${ws.currentId}` : ''
  return [
    { key: 'ask', to: `${base}/ask`, label: '对话', icon: MessageSquare, hint: '问资产、看引用' },
    { key: 'library', to: `${base}/library`, label: '内容库', icon: Layers, hint: '资产、分类与对话' },
    { key: 'studio', to: `${base}/studio`, label: '选题台', icon: Feather, hint: '种子 → 候选 → 深入' },
    { key: 'write', to: `${base}/write`, label: '写作台', icon: PenLine, hint: '对话 → 简报 → 成稿' },
    { key: 'tasks', to: `${base}/tasks`, label: '任务流', icon: Activity, hint: '每个 Agent 的执行记录' },
    { key: 'knowledge', to: `${base}/knowledge`, label: '知识库', icon: Library, hint: '材料、条目与待确认' },
    { key: 'profile', to: `${base}/profile`, label: 'IP 档案', icon: IdCard, hint: '我是谁：定位、读者、语气' },
    { key: 'strategy', to: `${base}/strategy`, label: '内容战略', icon: Compass, hint: '方向、平台、频率与禁区' },
    { key: 'members', to: `${base}/members`, label: '成员', icon: Users, hint: '谁能写、谁能审' },
  ].filter((item) => item.key !== 'members' || canInvite.value)
})

const canInvite = computed(() => auth.can(ws.currentId, 'member:invite'))
const initial = computed(() => (ws.current?.name ?? 'X').slice(0, 1).toUpperCase())
const userInitial = computed(
  () => (auth.user?.display_name ?? auth.user?.email ?? '?').slice(0, 1).toUpperCase(),
)

/** 退出后必须重读工作区：列表属于上一个账号，不清就会短暂显示别人的租户。 */
async function signOut(): Promise<void> {
  await auth.logout()
  await ws.refresh()
  await router.replace({ name: 'login' })
}

function isActive(key: string): boolean {
  // 成稿详情属于写作台：它是同一个工作台里的选中态，不是另一个页面。
  if (key === 'write') return route.name === 'write' || route.name === 'content'
  return route.name === key
}

/** 切工作区时保留当前视图，只换租户段。 */
function switchTo(id: string): void {
  const suffix =
    route.name === 'content'
      ? `/contents/${String(route.params.id)}`
      : `/${typeof route.name === 'string' && !route.name.startsWith('legacy') ? route.name : 'studio'}`
  open.value = false
  if (id === ws.currentId) return
  void router.push(`/w/${id}${suffix}`)
}

async function createWorkspace(): Promise<void> {
  const name = draftName.value.trim()
  if (!name) return
  saving.value = true
  try {
    const created = await ws.create(name)
    toast.push(`工作区「${name}」已创建`, 'success')
    creating.value = false
    draftName.value = ''
    open.value = false
    await router.push(`/w/${created.id}/studio`)
  } catch (err) {
    toast.push(err instanceof Error ? err.message : '创建失败', 'error')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <aside class="flex w-[236px] shrink-0 flex-col bg-ink text-[#ece6dc]">
    <div class="px-5 pt-6 pb-7">
      <div class="flex items-baseline gap-2">
        <span class="display text-[23px] leading-none tracking-[0.18em] text-[#f6f1e8]">XING</span>
        <span class="h-1.5 w-1.5 rounded-full bg-accent" />
      </div>
      <p class="mt-2 text-[10.5px] tracking-[0.16em] text-[#857b6d] uppercase">
        Content Studio
      </p>
    </div>

    <nav class="flex flex-col gap-0.5 px-2.5">
      <RouterLink
        v-for="item in nav"
        :key="item.key"
        :to="item.to"
        class="group relative flex items-center gap-2.5 rounded-md px-2.5 py-2.5 transition-colors"
        :class="
          isActive(item.key)
            ? 'bg-white/[0.07] text-[#f6f1e8]'
            : 'text-[#a99f90] hover:bg-white/[0.04] hover:text-[#e6dfd3]'
        "
      >
        <span
          v-if="isActive(item.key)"
          class="absolute top-1/2 left-0 h-4 w-[2px] -translate-y-1/2 bg-accent"
        />
        <component :is="item.icon" :size="15" :stroke-width="1.7" class="shrink-0" />
        <span class="flex-1 text-[13px]">{{ item.label }}</span>
        <Loader2
          v-if="item.key === 'studio' && chain.busy"
          :size="12"
          class="animate-spin text-accent"
        />
      </RouterLink>
    </nav>

    <div class="mt-auto px-2.5 pb-4">
      <div class="mb-2 px-1 text-[10px] tracking-[0.16em] text-[#6f665a] uppercase">工作区</div>

      <div class="relative">
        <button
          class="flex w-full items-center gap-2.5 rounded-md border border-white/[0.08] px-2 py-2 text-left transition hover:border-white/20 hover:bg-white/[0.04]"
          @click="open = !open"
        >
          <span
            class="grid h-7 w-7 shrink-0 place-items-center rounded bg-[#2b241c] text-[12px] font-medium text-[#e8dfd0]"
          >
            {{ initial }}
          </span>
          <span class="min-w-0 flex-1">
            <span class="block truncate text-[12.5px] text-[#e8e1d5]">
              {{ ws.current?.name ?? '未选择' }}
            </span>
            <span class="block text-[10.5px] text-[#7c7265]">
              {{ ws.list.length }} 个可访问
            </span>
          </span>
          <ChevronsUpDown :size="13" class="shrink-0 text-[#7c7265]" />
        </button>

        <div v-if="open" class="fixed inset-0 z-40" @click="open = false" />

        <div
          v-if="open"
          class="absolute bottom-full left-0 z-50 mb-2 w-full overflow-hidden rounded-lg border border-white/10 bg-[#211b15] shadow-[0_18px_40px_rgba(0,0,0,0.45)]"
        >
          <div class="max-h-56 overflow-y-auto p-1.5">
            <button
              v-for="item in ws.list"
              :key="item.id"
              class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-[12.5px] transition hover:bg-white/[0.06]"
              :class="item.id === ws.currentId ? 'text-[#f4eee2]' : 'text-[#a99f90]'"
              @click="switchTo(item.id)"
            >
              <span class="min-w-0 flex-1 truncate">{{ item.name }}</span>
              <Check v-if="item.id === ws.currentId" :size="13" class="text-accent" />
            </button>
          </div>

          <div class="border-t border-white/10 p-1.5">
            <div v-if="creating" class="flex items-center gap-1.5 px-1 py-1">
              <input
                v-model="draftName"
                autofocus
                placeholder="工作区名称"
                class="min-w-0 flex-1 rounded border border-white/15 bg-[#171310] px-2 py-1.5 text-[12.5px] text-[#eee7da] outline-none placeholder:text-[#6f665a] focus:border-accent/60"
                @keydown.enter="createWorkspace"
                @keydown.esc="creating = false"
              />
              <button
                class="rounded px-2 py-1.5 text-[12px] text-accent disabled:opacity-40"
                :disabled="saving || !draftName.trim()"
                @click="createWorkspace"
              >
                {{ saving ? '…' : '建' }}
              </button>
            </div>
            <button
              v-else
              class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-[12.5px] text-[#a99f90] transition hover:bg-white/[0.06] hover:text-[#e8e1d5]"
              @click="creating = true"
            >
              <Plus :size="13" />
              新建工作区
            </button>
          </div>
        </div>
      </div>

      <!-- 账号是跨工作区的：它不属于任何一个租户，所以放在工作区选择器下面、
           而不是塞进某个工作区的设置里。 -->
      <div class="mt-3 flex items-center gap-2 border-t border-white/[0.07] pt-3">
        <span
          class="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-[#2b241c] text-[10.5px] text-[#e8dfd0]"
        >
          {{ userInitial }}
        </span>
        <span class="min-w-0 flex-1">
          <span class="block truncate text-[11.5px] text-[#d8cfc1]">
            {{ auth.user?.display_name ?? '未登录' }}
          </span>
          <span class="block truncate text-[10px] text-[#6f665a]">{{ auth.user?.email }}</span>
        </span>
        <RouterLink
          to="/settings"
          class="shrink-0 rounded p-1 transition hover:bg-white/[0.06] hover:text-[#e8e1d5]"
          :class="route.name === 'settings' ? 'text-accent' : 'text-[#7c7265]'"
          title="账号设置"
        >
          <Settings :size="13" />
        </RouterLink>
        <button
          class="shrink-0 rounded p-1 text-[#7c7265] transition hover:bg-white/[0.06] hover:text-[#e8e1d5]"
          title="退出登录"
          @click="signOut"
        >
          <LogOut :size="13" />
        </button>
      </div>

      <p class="mt-3 px-1 text-[10px] leading-relaxed text-[#5f574c]">
        每次展开都会真实调用模型<br />并产生可核算的成本
      </p>
    </div>
  </aside>
</template>
