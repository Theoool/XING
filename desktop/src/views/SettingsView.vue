<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  Building2,
  FileText,
  Check,
  Info,
  KeyRound,
  ListChecks,
  Mail,
  Monitor,
  Moon,
  Palette,
  RefreshCw,
  Server,
  Play,
  Sparkles,
  Sun,
  Trash2,
  UserPlus,
  Users,
  Wrench,
} from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  createInvite,
  fetchTasks,
  deleteKnowledgeAsset,
  listInvites,
  listKnowledgeAssets,
  listMembers,
  listRecipes,
  listTools,
  probeBackend,
  removeMember,
  resendInvite,
  revokeInvite,
  transferOwnership,
  updateMemberRole,
  waitForTask,
} from '@/api'
import {
  acceptInvite,
  changePassword,
  createWorkspace,
  deleteWorkspace,
  leaveWorkspace,
  listAuthSessions,
  listWorkspaces,
  resendVerification,
  revokeAuthSession,
  revokeOtherSessions,
  updateProfile,
  updateWorkspace,
  type AuthSession,
} from '@/api/account'
import {
  getQueueStatus,
  getRecipeRun,
  getTaskTrail,
  listTaskRetries,
  runRecipe,
  type QueueStatus,
  type RecipeRun,
  type TaskRetry,
  type TaskTrace,
} from '@/api/recipes-tasks'
import { queryKeys } from '@/api/queryKeys'
import type { KnowledgeAsset, Recipe, Task, Tool, Workspace, WorkspaceInvite, WorkspaceMember } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ModelConnectionsPanel from '@/components/ModelConnectionsPanel.vue'
import { SwitchRoot, SwitchThumb } from 'reka-ui'
import BaseSelect from '@/components/BaseSelect.vue'
import PageHead from '@/components/PageHead.vue'
import StatusChip from '@/components/StatusChip.vue'
import TaskRowActions from '@/components/TaskRowActions.vue'
import { relativeTime, shortDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const wsId = computed(() => app.currentWorkspaceId)

function errorText(error: Record<string, unknown> | null | undefined) {
  if (!error) return ''
  return String(error.message ?? error.code ?? '未知错误')
}

function resetOnboarding() {
  localStorage.removeItem('xing.onboarding.dismissed')
  app.toast('已重置，回到首页就能看到引导', 'ok')
}

type Tab = 'appearance' | 'models' | 'account' | 'workspace' | 'members' | 'tasks' | 'about'
const requestedTab = typeof route.query.tab === 'string' ? route.query.tab : ''
const initialTab: Tab = ['appearance', 'models', 'account', 'workspace', 'members', 'tasks', 'about'].includes(requestedTab)
  ? (requestedTab as Tab)
  : requestedTab === 'api' || requestedTab === 'capabilities'
    ? 'about'
    : 'appearance'
const tab = ref<Tab>(initialTab)
const testing = ref(false)
const testResult = ref<null | { ok: boolean; text: string }>(null)
const inviteForm = ref<{ email: string; role: 'ADMIN' | 'EDITOR' | 'VIEWER' }>({
  email: '',
  role: 'EDITOR',
})
const inviteLink = ref('')
const inviteBusy = ref(false)
const profileForm = ref({ display_name: '', avatar_url: '' })
const passwordForm = ref({ current: '', next: '', confirm: '' })
const accountBusy = ref('')
const actionBusy = ref('')
const workspaceName = ref('')
const newWorkspaceName = ref('')
const workspaceBusy = ref('')
const acceptLink = ref('')
const trailOpen = ref(false)
const trailTaskId = ref('')
const recipeOpen = ref(false)
const recipeForm = ref({ key: '', input: '{}', goal: '', version: 1 })
const recipeRunOpen = ref(false)
const recipeRunDetail = ref<RecipeRun | null>(null)

const tabs = [
  { key: 'appearance', label: '外观', icon: Palette },
  { key: 'models', label: '模型连接', icon: Server },
  { key: 'account', label: '账号', icon: KeyRound },
  { key: 'workspace', label: '工作区', icon: Building2 },
  { key: 'members', label: '成员', icon: Users },
  { key: 'tasks', label: '任务', icon: ListChecks },
  { key: 'about', label: '关于', icon: Info },
] as const

watch(tab, (t) => {
  router.replace({ query: { ...route.query, tab: t } })
})
watch(
  () => route.query.tab,
  (t) => {
    if (typeof t === 'string' && tabs.some((x) => x.key === t)) tab.value = t as Tab
  },
)
watch(
  () => app.currentWorkspace?.name,
  (name) => {
    if (name) workspaceName.value = name
  },
  { immediate: true },
)
watch(
  () => app.user?.display_name,
  (name) => {
    if (name && !profileForm.value.display_name) profileForm.value.display_name = name
  },
  { immediate: true },
)

const tasksQuery = useQuery({
  queryKey: computed(() => queryKeys.settings.tasks(wsId.value)),
  queryFn: () => fetchTasks(wsId.value).catch(() => []),
  enabled: computed(() => !!wsId.value),
})
const queueQuery = useQuery({
  queryKey: computed(() => queryKeys.settings.queue(wsId.value)),
  queryFn: () => getQueueStatus(wsId.value).catch(() => null),
  enabled: computed(() => !!wsId.value),
})
const membersQuery = useQuery({
  queryKey: computed(() => queryKeys.settings.members(wsId.value)),
  queryFn: () => listMembers(wsId.value).catch(() => []),
  enabled: computed(() => !!wsId.value),
})
const invitesQuery = useQuery({
  queryKey: computed(() => queryKeys.settings.invites(wsId.value)),
  queryFn: () => listInvites(wsId.value).catch(() => []),
  enabled: computed(() => !!wsId.value),
})
const archivedQuery = useQuery({
  queryKey: queryKeys.settings.archivedWorkspaces(),
  queryFn: async () => {
    const all = await listWorkspaces(true).catch(() => [])
    return all.filter((workspace) => workspace.status === 'ARCHIVED')
  },
  enabled: computed(() => app.authed),
})
const registryQuery = useQuery({
  queryKey: computed(() => queryKeys.settings.registry(wsId.value)),
  queryFn: async () => {
    const [recipes, tools, knowledgeAssets] = await Promise.all([
      listRecipes(wsId.value).catch(() => []),
      listTools(wsId.value).catch(() => []),
      listKnowledgeAssets(wsId.value).catch(() => []),
    ])
    return { recipes, tools, knowledgeAssets }
  },
  enabled: computed(() => !!wsId.value),
})
const accountQuery = useQuery({
  queryKey: queryKeys.settings.sessions(),
  queryFn: () => listAuthSessions().catch(() => []),
  enabled: computed(() => app.authed),
})
const trailQuery = useQuery({
  queryKey: computed(() => queryKeys.settings.trail(wsId.value, trailTaskId.value)),
  queryFn: async () => {
    const [detail, retries] = await Promise.all([
      getTaskTrail(wsId.value, trailTaskId.value),
      listTaskRetries(wsId.value, trailTaskId.value).catch(() => []),
    ])
    return { detail, retries }
  },
  enabled: computed(() => !!wsId.value && !!trailTaskId.value && trailOpen.value),
})

const tasks = computed<Task[]>(() => tasksQuery.data.value ?? [])
const queueStatus = computed<QueueStatus | null>(() => queueQuery.data.value ?? null)
const members = computed<WorkspaceMember[]>(() => membersQuery.data.value ?? [])
const invites = computed<WorkspaceInvite[]>(() => invitesQuery.data.value ?? [])
const archivedWorkspaces = computed<Workspace[]>(() => archivedQuery.data.value ?? [])
const membersLoading = computed(() => membersQuery.isLoading.value || invitesQuery.isLoading.value)
const recipes = computed<Recipe[]>(() => registryQuery.data.value?.recipes ?? [])
const tools = computed<Tool[]>(() => registryQuery.data.value?.tools ?? [])
const knowledgeAssets = computed<KnowledgeAsset[]>(() => registryQuery.data.value?.knowledgeAssets ?? [])
const registryLoading = computed(() => registryQuery.isFetching.value)
const authSessions = computed<AuthSession[]>(() => accountQuery.data.value ?? [])
const trail = computed<TaskTrace | null>(() => trailQuery.data.value?.detail ?? null)
const trailRetries = computed<TaskRetry[]>(() => trailQuery.data.value?.retries ?? [])
const trailLoading = computed(() => trailQuery.isLoading.value)

const inviteMutation = useMutation({
  mutationFn: async (
    input:
      | { kind: 'create'; email: string; role: 'ADMIN' | 'EDITOR' | 'VIEWER' }
      | { kind: 'resend'; id: string }
      | { kind: 'revoke'; id: string },
  ): Promise<{ link: string } | null> => {
    if (input.kind === 'create') {
      const created = await createInvite(wsId.value, { email: input.email, role: input.role })
      return { link: created.link }
    }
    if (input.kind === 'resend') {
      const out = await resendInvite(wsId.value, input.id)
      return { link: out.link }
    }
    await revokeInvite(wsId.value, input.id)
    return null
  },
})
const memberMutation = useMutation({
  mutationFn: async (
    input:
      | { kind: 'role'; member: WorkspaceMember; role: 'ADMIN' | 'EDITOR' | 'VIEWER' }
      | { kind: 'remove'; member: WorkspaceMember }
      | { kind: 'transfer'; member: WorkspaceMember },
  ) => {
    if (input.kind === 'role') {
      await updateMemberRole(wsId.value, input.member.user_id, input.role)
      return
    }
    if (input.kind === 'remove') {
      await removeMember(wsId.value, input.member.user_id)
      return
    }
    await transferOwnership(wsId.value, input.member.user_id)
  },
})
const accountMutation = useMutation({
  mutationFn: async (
    input:
      | { kind: 'profile'; displayName: string; avatarUrl: string | null }
      | { kind: 'password'; current?: string; next: string }
      | { kind: 'resend' }
      | { kind: 'kick'; sessionId: string }
      | { kind: 'revoke-others' },
  ) => {
    if (input.kind === 'profile') {
      await updateProfile({ display_name: input.displayName, avatar_url: input.avatarUrl })
      return
    }
    if (input.kind === 'password') {
      await changePassword({ current_password: input.current, new_password: input.next })
      return
    }
    if (input.kind === 'resend') {
      await resendVerification()
      return
    }
    if (input.kind === 'kick') {
      await revokeAuthSession(input.sessionId)
      return
    }
    await revokeOtherSessions()
  },
})
const workspaceMutation = useMutation({
  mutationFn: async (
    input:
      | { kind: 'rename'; workspaceId: string; name: string }
      | { kind: 'archive'; workspaceId: string }
      | { kind: 'restore'; workspaceId: string }
      | { kind: 'delete'; workspaceId: string }
      | { kind: 'leave'; workspaceId: string }
      | { kind: 'create'; name: string }
      | { kind: 'accept'; token: string },
  ) => {
    if (input.kind === 'rename') {
      return updateWorkspace(input.workspaceId, { name: input.name })
    }
    if (input.kind === 'archive') {
      return updateWorkspace(input.workspaceId, { status: 'ARCHIVED' })
    }
    if (input.kind === 'restore') {
      return updateWorkspace(input.workspaceId, { status: 'ACTIVE' })
    }
    if (input.kind === 'delete') {
      await deleteWorkspace(input.workspaceId)
      return null
    }
    if (input.kind === 'leave') {
      await leaveWorkspace(input.workspaceId)
      return null
    }
    if (input.kind === 'create') {
      return createWorkspace(input.name)
    }
    return acceptInvite(input.token)
  },
})
const recipeRunMutation = useMutation({
  mutationFn: async (input: { key: string; input: Record<string, unknown>; goal?: string; version?: number }) => {
    const ref = await runRecipe(wsId.value, input.key, input)
    const done = await waitForTask(wsId.value, ref.task_id, () => undefined, 1200, 180000)
    const runId = typeof done.output?.recipe_run_id === 'string' ? done.output.recipe_run_id : ''
    return runId ? getRecipeRun(wsId.value, runId) : null
  },
})
const knowledgeMutation = useMutation({
  mutationFn: async (row: KnowledgeAsset) => {
    await deleteKnowledgeAsset(wsId.value, row.id)
  },
})
const recipeRunBusy = computed(() => recipeRunMutation.isPending.value)

async function invalidateSettings(...prefixes: Array<readonly unknown[]>) {
  const targets = prefixes.length ? prefixes : [queryKeys.settings.all(wsId.value)]
  await Promise.all(targets.map((queryKey) => queryClient.invalidateQueries({ queryKey })))
}

async function loadArchivedWorkspaces() {
  await queryClient.invalidateQueries({ queryKey: queryKeys.settings.archivedWorkspaces() })
}

async function loadMembers() {
  await invalidateSettings(queryKeys.settings.members(wsId.value), queryKeys.settings.invites(wsId.value))
}

function onAdvancedToggle(event: Event) {
  const details = event.currentTarget as HTMLDetailsElement
  if (details.open && !recipes.value.length) void registryQuery.refetch()
}

const TASK_LABELS: Record<string, string> = {
  write_content: '撰写内容',
  fact_check: '事实检查',
  extract_atoms: '提炼要点',
  hot_pool_refresh: '刷新热榜',
}
function taskLabel(type: string) {
  return TASK_LABELS[type] ?? '处理任务'
}

async function loadRegistry() {
  if (!wsId.value) return
  await registryQuery.refetch()
}

async function loadAccount() {
  await accountQuery.refetch()
}

async function saveProfile() {
  if (!profileForm.value.display_name.trim()) return
  accountBusy.value = 'profile'
  try {
    await accountMutation.mutateAsync({
      kind: 'profile',
      displayName: profileForm.value.display_name.trim(),
      avatarUrl: profileForm.value.avatar_url.trim() || null,
    })
    await app.refreshIdentity()
    app.toast('个人资料已更新', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { accountBusy.value = '' }
}

async function savePassword() {
  if (!passwordForm.value.next || passwordForm.value.next !== passwordForm.value.confirm) {
    app.toast('两次输入的新密码不一致', 'bad')
    return
  }
  accountBusy.value = 'password'
  try {
    await accountMutation.mutateAsync({
      kind: 'password',
      current: passwordForm.value.current || undefined,
      next: passwordForm.value.next,
    })
    passwordForm.value = { current: '', next: '', confirm: '' }
    await accountQuery.refetch()
    app.toast('密码已更新，其他设备需要重新登录', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '修改密码失败', 'bad') }
  finally { accountBusy.value = '' }
}

async function resendEmail() {
  if (actionBusy.value) return
  actionBusy.value = 'verify-email'
  try {
    await accountMutation.mutateAsync({ kind: 'resend' })
    app.toast('验证邮件已发送', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '发送失败', 'bad') }
  finally { actionBusy.value = '' }
}

async function kickSession(session: AuthSession) {
  if (session.current || actionBusy.value) return
  actionBusy.value = `session:${session.id}`
  try {
    await accountMutation.mutateAsync({ kind: 'kick', sessionId: session.id })
    await accountQuery.refetch()
    app.toast('设备已退出', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '操作失败', 'bad') }
  finally { actionBusy.value = '' }
}

async function revokeOtherDevices() {
  if (actionBusy.value) return
  actionBusy.value = 'revoke-others'
  try {
    await accountMutation.mutateAsync({ kind: 'revoke-others' })
    await accountQuery.refetch()
    app.toast('其他设备已退出', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '操作失败', 'bad') }
  finally { actionBusy.value = '' }
}

function loadWorkspace() {
  workspaceName.value = app.currentWorkspace?.name ?? ''
}

async function renameWorkspace() {
  if (!app.currentWorkspaceId || !workspaceName.value.trim()) return
  workspaceBusy.value = 'rename'
  try {
    await workspaceMutation.mutateAsync({
      kind: 'rename',
      workspaceId: app.currentWorkspaceId,
      name: workspaceName.value.trim(),
    })
    await app.refreshIdentity()
    loadWorkspace()
    app.toast('工作区已改名', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '改名失败', 'bad') }
  finally { workspaceBusy.value = '' }
}

type DangerAction =
  | 'archive'
  | 'remove-member'
  | 'leave-workspace'
  | 'transfer-ownership'
  | 'delete-workspace'

const pendingDanger = ref<DangerAction | null>(null)
const memberToRemove = ref<WorkspaceMember | null>(null)
const memberToTransfer = ref<WorkspaceMember | null>(null)
const workspaceToDelete = ref<Workspace | null>(null)

const dangerCopy = computed(() => {
  if (pendingDanger.value === 'archive') {
    return {
      title: '归档当前工作区',
      body: '归档后这个工作区不再出现在工作区菜单里。里面的资产、会话与任务都保留，只是不再可进入，之后可在「已归档的工作区」恢复。',
      confirmText: '归档工作区',
    }
  }
  if (pendingDanger.value === 'leave-workspace') {
    return {
      title: '离开当前工作区',
      body: '离开后你将立刻失去这个工作区的访问权限；历史留痕不受影响。最后一个所有者必须先转让所有权或删除工作区。',
      confirmText: '离开工作区',
    }
  }
  if (pendingDanger.value === 'transfer-ownership') {
    return {
      title: '转让所有权',
      body: `转让给 ${memberToTransfer.value?.display_name ?? '该成员'} 后，对方成为所有者，你变为管理员。此操作不可由你单方面撤回。`,
      confirmText: '确认转让',
    }
  }
  if (pendingDanger.value === 'delete-workspace') {
    return {
      title: '永久删除工作区',
      body: `删除「${workspaceToDelete.value?.name ?? '该工作区'}」会移除里面的全部资产、成员与任务，且不可恢复。`,
      confirmText: '永久删除',
    }
  }
  return {
    title: '移除成员',
    body: `移除 ${memberToRemove.value?.display_name ?? '该成员'} 后，他将立刻失去这个工作区的访问权限。历史留痕（谁做过什么）不受影响。`,
    confirmText: '移除成员',
  }
})

function closeDanger() {
  pendingDanger.value = null
  memberToRemove.value = null
  memberToTransfer.value = null
  workspaceToDelete.value = null
}

async function runDanger() {
  if (pendingDanger.value === 'archive') await archiveCurrentWorkspace()
  else if (pendingDanger.value === 'remove-member') await removeOne(memberToRemove.value)
  else if (pendingDanger.value === 'leave-workspace') await leaveCurrentWorkspace()
  else if (pendingDanger.value === 'transfer-ownership') await transferTo(memberToTransfer.value)
  else if (pendingDanger.value === 'delete-workspace') await deleteOne(workspaceToDelete.value)
}

async function archiveCurrentWorkspace() {
  if (!app.currentWorkspaceId) return
  workspaceBusy.value = 'archive'
  try {
    await workspaceMutation.mutateAsync({ kind: 'archive', workspaceId: app.currentWorkspaceId })
    await app.refreshIdentity()
    app.selectWorkspace(app.workspaces[0]?.id ?? '')
    loadWorkspace()
    await loadArchivedWorkspaces()
    app.toast('工作区已归档', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '归档失败', 'bad') }
  finally { workspaceBusy.value = '' }
}

async function restoreArchived(workspace: Workspace) {
  workspaceBusy.value = 'restore'
  try {
    await workspaceMutation.mutateAsync({ kind: 'restore', workspaceId: workspace.id })
    await app.refreshIdentity()
    await loadArchivedWorkspaces()
    app.toast(`已恢复「${workspace.name}」`, 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '恢复失败', 'bad') }
  finally { workspaceBusy.value = '' }
}

async function deleteOne(workspace: Workspace | null) {
  if (!workspace) return
  workspaceBusy.value = 'delete'
  try {
    await workspaceMutation.mutateAsync({ kind: 'delete', workspaceId: workspace.id })
    await app.refreshIdentity()
    await loadArchivedWorkspaces()
    loadWorkspace()
    void loadMembers()
    app.toast('工作区已删除', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '删除失败', 'bad') }
  finally { workspaceBusy.value = '' }
}

async function leaveCurrentWorkspace() {
  if (!app.currentWorkspaceId) return
  workspaceBusy.value = 'leave'
  try {
    await workspaceMutation.mutateAsync({ kind: 'leave', workspaceId: app.currentWorkspaceId })
    await app.refreshIdentity()
    loadWorkspace()
    void loadMembers()
    app.toast('已离开工作区', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '离开失败', 'bad') }
  finally { workspaceBusy.value = '' }
}

async function transferTo(member: WorkspaceMember | null) {
  if (!member) return
  try {
    await memberMutation.mutateAsync({ kind: 'transfer', member })
    await app.refreshIdentity()
    await loadMembers()
    app.toast(`所有权已转让给 ${member.display_name}`, 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '转让失败', 'bad') }
  finally { closeDanger() }
}

async function createNewWorkspace() {
  if (!newWorkspaceName.value.trim()) return
  workspaceBusy.value = 'create'
  try {
    const created = (await workspaceMutation.mutateAsync({
      kind: 'create',
      name: newWorkspaceName.value.trim(),
    })) as Workspace
    await app.refreshIdentity()
    app.selectWorkspace(created.id)
    newWorkspaceName.value = ''
    loadWorkspace()
    app.toast('工作区已创建并切换', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '创建失败', 'bad') }
  finally { workspaceBusy.value = '' }
}

async function acceptInvitation() {
  const raw = acceptLink.value.trim()
  if (!raw || workspaceBusy.value) return
  workspaceBusy.value = 'accept'
  let token = raw
  try {
    const url = new URL(raw)
    token = url.searchParams.get('token') || raw
  } catch { /* 用户可能直接粘贴 token */ }
  try {
    const out = (await workspaceMutation.mutateAsync({ kind: 'accept', token })) as { role: string }
    await app.refreshIdentity()
    acceptLink.value = ''
    app.toast(`已加入工作区（${roleLabel[out.role] ?? '成员'}）`, 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '接受邀请失败', 'bad') }
  finally { workspaceBusy.value = '' }
}

async function refreshTasks() {
  if (!wsId.value) return
  await invalidateSettings(queryKeys.settings.tasks(wsId.value), queryKeys.settings.queue(wsId.value))
}

async function openTrail(taskId: string) {
  trailTaskId.value = taskId
  trailOpen.value = true
  if (wsId.value) {
    await queryClient.invalidateQueries({
      queryKey: queryKeys.settings.trail(wsId.value, taskId),
    })
  }
}

function openRecipeRun(recipe: Recipe) {
  recipeForm.value = {
    key: recipe.key,
    input: '{}',
    goal: '',
    version: recipe.current_version,
  }
  recipeOpen.value = true
}

async function submitRecipeRun() {
  try {
    const parsed = JSON.parse(recipeForm.value.input)
    if (typeof parsed !== 'object' || Array.isArray(parsed) || parsed === null) throw new Error('输入必须是 JSON 对象')
    const detail = await recipeRunMutation.mutateAsync({
      key: recipeForm.value.key,
      input: parsed as Record<string, unknown>,
      goal: recipeForm.value.goal || undefined,
      version: recipeForm.value.version || undefined,
    })
    if (detail) {
      recipeRunDetail.value = detail
      recipeRunOpen.value = true
    }
    recipeOpen.value = false
    app.toast('配方执行完成', 'ok')
    await refreshTasks()
  } catch (e) { app.toast(e instanceof Error ? e.message : '执行失败', 'bad') }
}

const roleLabel: Record<string, string> = {
  OWNER: '所有者',
  ADMIN: '管理员',
  EDITOR: '编辑',
  VIEWER: '只读',
}

const roleOptions = [
  { value: 'ADMIN', label: '管理员' },
  { value: 'EDITOR', label: '编辑' },
  { value: 'VIEWER', label: '只读' },
] as const

const permissions = computed(() => app.currentWorkspace?.permissions ?? [])
const canInvite = computed(
  () => permissions.value.includes('member:invite') || app.currentWorkspace?.role === 'OWNER',
)
const canManage = computed(
  () => permissions.value.includes('member:update_role') || app.currentWorkspace?.role === 'OWNER',
)

async function testConnection() {
  testing.value = true
  testResult.value = null
  const alive = await probeBackend()
  testResult.value = alive
    ? { ok: true, text: '已连接后端' }
    : { ok: false, text: '无法连接；检查后端是否在 8000 端口运行' }
  testing.value = false
}

async function createNewInvite() {
  const email = inviteForm.value.email.trim()
  if (!email || !canInvite.value) return
  inviteBusy.value = true
  try {
    const result = await inviteMutation.mutateAsync({
      kind: 'create',
      email,
      role: inviteForm.value.role,
    })
    if (result?.link) {
      inviteLink.value = result.link
      await navigator.clipboard?.writeText(result.link).catch(() => undefined)
    }
    inviteForm.value = { email: '', role: 'EDITOR' }
    app.toast('邀请链接已创建并复制，7 天内有效', 'ok')
    await loadMembers()
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '邀请失败', 'bad')
  } finally {
    inviteBusy.value = false
  }
}

async function copyInvite() {
  if (!inviteLink.value) return
  await navigator.clipboard?.writeText(inviteLink.value).catch(() => undefined)
  app.toast('邀请链接已复制', 'ok')
}

async function changeRole(member: WorkspaceMember, role: string) {
  if (!canManage.value || member.role === 'OWNER') return
  try {
    await memberMutation.mutateAsync({ kind: 'role', member, role: role as 'ADMIN' | 'EDITOR' | 'VIEWER' })
    app.toast(`已将 ${member.display_name} 改为${roleLabel[role]}`, 'ok')
    await loadMembers()
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '改角色失败', 'bad')
    await loadMembers()
  }
}

function removeOne(member: WorkspaceMember | null) {
  if (!member || !canManage.value || member.role === 'OWNER') return
  return (async () => {
    try {
      await memberMutation.mutateAsync({ kind: 'remove', member })
      app.toast('成员已移除', 'ok')
      await loadMembers()
    } catch (e) {
      app.toast(e instanceof Error ? e.message : '移除失败', 'bad')
    }
  })()
}

async function revokeOne(invite: WorkspaceInvite) {
  if (actionBusy.value) return
  actionBusy.value = `invite-revoke:${invite.id}`
  try {
    await inviteMutation.mutateAsync({ kind: 'revoke', id: invite.id })
    app.toast('邀请已撤销', 'ok')
    await loadMembers()
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '撤销失败', 'bad')
  } finally { actionBusy.value = '' }
}

async function resendOne(invite: WorkspaceInvite) {
  if (actionBusy.value) return
  actionBusy.value = `invite-resend:${invite.id}`
  try {
    const result = await inviteMutation.mutateAsync({ kind: 'resend', id: invite.id })
    if (result?.link) {
      inviteLink.value = result.link
      await navigator.clipboard?.writeText(result.link).catch(() => undefined)
    }
    await loadMembers()
    app.toast('邀请已重发并复制，7 天内有效', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '重发失败', 'bad')
  } finally { actionBusy.value = '' }
}

async function removeKnowledge(row: KnowledgeAsset) {
  try {
    await knowledgeMutation.mutateAsync(row)
    await queryClient.invalidateQueries({ queryKey: queryKeys.settings.registry(wsId.value) })
    app.toast('原件已删除', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '删除失败', 'bad')
  }
}

const apiBase = computed(() => app.appInfo?.apiBase ?? 'http://localhost:8000')
const version = computed(() => app.appInfo?.version ?? '0.1.0-dev')

const toolSideEffectLabel: Record<string, string> = {
  NONE: '只读',
  WRITE_DB: '写库',
  EXTERNAL: '外部调用',
}
</script>

<template>
  <div class="page">
    <div class="page-inner" style="max-width: 960px">
      <PageHead eyebrow="偏好 / 设置" title="设置" sub="外观即时生效；表单类修改需要保存。" />

      <div class="settings">
        <nav class="settings__nav">
          <button
            v-for="t in tabs"
            :key="t.key"
            class="settings__tab"
            :class="{ 'is-on': tab === t.key }"
            @click="tab = t.key"
          >
            {{ t.label }}
          </button>
        </nav>

        <section class="settings__body">
          <!-- 外观 -->
          <template v-if="tab === 'appearance'">
            <div class="block">
              <h2 class="block__title">主题</h2>
              <div class="theme-grid">
                <button
                  class="theme-card"
                  :class="{ 'is-on': app.theme === 'light' }"
                  @click="app.applyTheme('light')"
                >
                  <span class="theme-card__preview theme-card__preview--light">
                    <span class="tp-rail" /><span class="tp-line" /><span class="tp-line tp-line--short" />
                  </span>
                  <span class="row gap-2"><Sun :size="13" />留白<Check v-if="app.theme === 'light'" :size="13" style="margin-left: auto; color: var(--accent)" /></span>
                </button>
                <button
                  class="theme-card"
                  :class="{ 'is-on': app.theme === 'dark' }"
                  @click="app.applyTheme('dark')"
                >
                  <span class="theme-card__preview theme-card__preview--dark">
                    <span class="tp-rail" /><span class="tp-line" /><span class="tp-line tp-line--short" />
                  </span>
                  <span class="row gap-2"><Moon :size="13" />墨夜<Check v-if="app.theme === 'dark'" :size="13" style="margin-left: auto; color: var(--accent)" /></span>
                </button>
              </div>
            </div>

            <div class="block">
              <h2 class="block__title">布局</h2>
              <div class="setting-row">
                <div>
                  <span class="setting-row__label">默认收起侧栏</span>
                  <span class="setting-row__hint">启动时保持侧栏收起。</span>
                </div>
                <SwitchRoot
                  class="toggle"
                  :class="{ 'is-on': app.railCollapsed }"
                  :model-value="app.railCollapsed"
                  aria-label="默认收起侧栏"
                  @update:model-value="app.toggleRail()"
                >
                  <SwitchThumb />
                </SwitchRoot>
              </div>
              <div class="setting-row">
                <div>
                  <span class="setting-row__label">减少动效</span>
                  <span class="setting-row__hint">跟随系统设置。</span>
                </div>
                <span class="mono muted">系统</span>
              </div>
            </div>
          </template>

          <!-- 模型连接 -->
          <template v-else-if="tab === 'models'">
            <ModelConnectionsPanel :workspace-id="app.currentWorkspaceId" />
          </template>

          <!-- 账号 -->
          <template v-else-if="tab === 'account'">
            <div class="block">
              <h2 class="block__title">个人资料</h2>
              <p class="block__sub">显示名会出现在成员列表和内容署名里。</p>
              <div class="grid-2">
                <div class="field"><label class="field__label">显示名</label><input v-model="profileForm.display_name" class="input" /></div>
                <div class="field"><label class="field__label">头像 URL<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（可选）</em></label><input v-model="profileForm.avatar_url" class="input mono" /></div>
              </div>
              <div class="row gap-2" style="margin-top: var(--s2-5)"><span class="mono muted">{{ app.user?.email }}</span><span class="spacer" /><button class="btn btn--sm" :disabled="!!actionBusy" @click="resendEmail">{{ actionBusy === 'verify-email' ? '发送中…' : '重发验证邮件' }}</button><button class="btn btn--sm btn--primary" :disabled="accountBusy === 'profile'" @click="saveProfile">{{ accountBusy === 'profile' ? '保存中…' : '保存资料' }}</button></div>
            </div>

            <div class="block">
              <h2 class="block__title">修改密码</h2>
              <p class="block__sub">修改后其他设备需要重新登录。</p>
              <div class="grid-2">
                <div class="field"><label class="field__label">当前密码</label><input v-model="passwordForm.current" class="input" type="password" /></div>
                <div class="field"><label class="field__label">新密码</label><input v-model="passwordForm.next" class="input" type="password" /></div>
              </div>
              <div class="field" style="margin-top: var(--s2-5)"><label class="field__label">确认新密码</label><input v-model="passwordForm.confirm" class="input" type="password" /></div>
              <div class="row" style="margin-top: var(--s2-5)"><span class="spacer" /><button class="btn btn--primary btn--sm" :disabled="accountBusy === 'password' || !passwordForm.next" @click="savePassword">{{ accountBusy === 'password' ? '更新中…' : '更新密码' }}</button></div>
            </div>

            <div class="block">
              <div class="row"><h2 class="block__title" style="margin: 0">登录设备</h2><span class="spacer" /><button class="btn btn--sm btn--ghost" :disabled="!!actionBusy" @click="revokeOtherDevices">{{ actionBusy === 'revoke-others' ? '退出中…' : '退出其他设备' }}</button><button class="btn btn--sm btn--ghost" @click="loadAccount">刷新</button></div>
              <div class="sessions">
                <div v-for="s in authSessions" :key="s.id" class="session-row">
                  <Monitor :size="14" />
                  <div class="grow"><strong>{{ s.user_agent || s.auth_method }}</strong><span class="mono muted">{{ s.ip || '未知 IP' }} · 最近 {{ relativeTime(s.last_seen_at) }}</span></div>
                  <span v-if="s.current" class="chip chip--ok">本机</span>
                  <button v-else class="link link--danger" :disabled="!!actionBusy" @click="kickSession(s)">{{ actionBusy === `session:${s.id}` ? '退出中…' : '退出' }}</button>
                </div>
                <div v-if="!authSessions.length" class="muted" style="font-size: var(--text-caption)">没有设备记录</div>
              </div>
            </div>

            <div class="block">
              <h2 class="block__title">第三方登录</h2>
              <span class="chip chip--plain">GitHub 登录</span>
            </div>
          </template>

          <!-- 工作区 -->
          <template v-else-if="tab === 'workspace'">
            <div class="block">
              <h2 class="block__title">当前工作区</h2>
              <p class="block__sub">名称可随时修改。</p>
              <div class="row gap-2"><input v-model="workspaceName" class="input grow" /><button class="btn btn--primary btn--sm" :disabled="!!workspaceBusy || !workspaceName.trim()" @click="renameWorkspace">{{ workspaceBusy === 'rename' ? '保存中…' : '保存名称' }}</button><button class="btn btn--sm btn--ghost" :disabled="workspaceBusy === 'archive'" @click="pendingDanger = 'archive'">归档</button></div>
            </div>
            <div class="block">
              <h2 class="block__title">新建工作区</h2>
              <div class="row gap-2"><input v-model="newWorkspaceName" class="input grow" placeholder="例如：新客户项目" /><button class="btn btn--primary btn--sm" :disabled="!!workspaceBusy || !newWorkspaceName.trim()" @click="createNewWorkspace">{{ workspaceBusy === 'create' ? '创建中…' : '创建并切换' }}</button></div>
            </div>
            <div class="block">
              <h2 class="block__title">我参与的工作区</h2>
              <div class="sessions">
                <button v-for="w in app.workspaces" :key="w.id" class="session-row" :class="{ 'is-current': w.id === app.currentWorkspaceId }" @click="app.selectWorkspace(w.id); loadWorkspace()">
                  <Building2 :size="14" /><div class="grow" style="text-align: left"><strong>{{ w.name }}</strong><span class="mono muted">{{ w.role }} · {{ w.status }}</span></div>
                  <span v-if="w.id === app.currentWorkspaceId" class="chip chip--ok">当前</span>
                </button>
              </div>
            </div>
            <div class="block">
              <h2 class="block__title">已归档的工作区</h2>
              <p class="block__sub">删除后不可恢复。</p>
              <div v-if="archivedWorkspaces.length" class="sessions">
                <div v-for="w in archivedWorkspaces" :key="w.id" class="session-row">
                  <Building2 :size="14" />
                  <div class="grow" style="text-align: left"><strong>{{ w.name }}</strong><span class="mono muted">{{ w.status }}</span></div>
                  <button class="btn btn--sm btn--ghost" :disabled="!!workspaceBusy" @click="restoreArchived(w)">恢复</button>
                  <button class="btn btn--sm btn--danger" :disabled="!!workspaceBusy" @click="workspaceToDelete = w; pendingDanger = 'delete-workspace'">删除</button>
                </div>
              </div>
              <p v-else class="muted" style="font-size: var(--text-caption)">没有已归档的工作区。</p>
            </div>
            <div class="block">
              <h2 class="block__title">离开或删除</h2>
              <p class="block__sub">删除会移除工作区及其全部内容。</p>
              <div class="row gap-2">
                <button class="btn btn--sm btn--ghost" :disabled="!!workspaceBusy" @click="pendingDanger = 'leave-workspace'">离开当前工作区</button>
                <button v-if="app.currentWorkspace?.role === 'OWNER'" class="btn btn--sm btn--danger" :disabled="!!workspaceBusy" @click="workspaceToDelete = app.currentWorkspace; pendingDanger = 'delete-workspace'">删除当前工作区</button>
              </div>
            </div>
          </template>

          <!-- 成员 -->
          <template v-else-if="tab === 'members'">
            <div class="block">
              <div class="row" style="margin-bottom: var(--s4)">
                <div>
                  <h2 class="block__title" style="margin: 0">成员与权限</h2>
                  <p class="block__sub" style="margin: var(--s1) 0 0">邀请链接只显示一次。</p>
                </div>
                <span class="spacer" />
                <span class="chip chip--plain">{{ members.length }} 人</span>
                <span v-if="invites.length" class="chip chip--warn">{{ invites.length }} 个待接受</span>
              </div>

              <div v-if="canInvite" class="invite-box">
                <div class="create-row">
                  <input v-model="inviteForm.email" class="input" type="email" placeholder="teammate@example.com" />
                  <BaseSelect v-model="inviteForm.role" :options="roleOptions" width="104px" />
                  <button class="btn btn--primary" :disabled="inviteBusy || !inviteForm.email.trim()" @click="createNewInvite">
                    <UserPlus :size="14" />{{ inviteBusy ? '创建中…' : '创建邀请' }}
                  </button>
                </div>
                <div v-if="inviteLink" class="invite-link">
                  <Mail :size="13" />
                  <span class="mono truncate">{{ inviteLink }}</span>
                  <button class="link" @click="copyInvite">复制</button>
                </div>
              </div>

              <div v-if="membersLoading" class="col gap-2">
                <div v-for="i in 3" :key="i" class="skeleton" style="height: 48px" />
              </div>
              <div v-else class="members">
                <div v-for="m in members" :key="m.user_id" class="member">
                  <span class="avatar">{{ m.display_name.slice(0, 1) }}</span>
                  <div class="grow" style="min-width: 0">
                    <span class="member__name">{{ m.display_name }}</span>
                    <span class="member__mail">{{ m.email }}</span>
                  </div>
                  <BaseSelect
                    v-if="canManage && m.role !== 'OWNER'"
                    class="member-role"
                    :model-value="m.role"
                    :options="roleOptions"
                    @update:model-value="changeRole(m, $event)"
                  />
                  <span v-else class="chip chip--plain">{{ roleLabel[m.role] }}</span>
                  <span class="mono muted" style="width: 84px; text-align: right">{{ shortDate(m.joined_at) }}</span>
                  <button
                    v-if="app.currentWorkspace?.role === 'OWNER' && m.role !== 'OWNER'"
                    class="link"
                    title="转让所有权"
                    @click="memberToTransfer = m; pendingDanger = 'transfer-ownership'"
                  >
                    转让所有权
                  </button>
                  <button
                    v-if="canManage && m.role !== 'OWNER'"
                    class="icon-btn"
                    title="移除成员"
                    @click="memberToRemove = m; pendingDanger = 'remove-member'"
                  >
                    <Trash2 :size="13" />
                  </button>
                </div>
              </div>

              <div v-if="invites.length" class="invite-list">
                <div class="section__head"><span class="section__title">待接受的邀请</span></div>
                <div v-for="i in invites" :key="i.id" class="invite-row">
                  <span class="mono">{{ i.email }}</span>
                  <span class="chip chip--plain">{{ roleLabel[i.role] }}</span>
                  <span class="mono muted">{{ shortDate(i.expires_at) }} 到期</span>
                  <span class="spacer" />
                  <button class="link" :disabled="!!actionBusy" @click="resendOne(i)">{{ actionBusy === `invite-resend:${i.id}` ? '重发中…' : '重发' }}</button>
                  <button class="link link--danger" :disabled="!!actionBusy" @click="revokeOne(i)">{{ actionBusy === `invite-revoke:${i.id}` ? '撤销中…' : '撤销' }}</button>
                </div>
              </div>

              <div class="invite-box" style="margin-top: var(--s4)">
                <div class="section__head"><span class="section__title">接受别人的邀请</span></div>
                <div class="create-row">
                  <input v-model="acceptLink" class="input grow" placeholder="粘贴邀请链接或邀请码" />
                  <button class="btn btn--sm" :disabled="!!workspaceBusy || !acceptLink.trim()" @click="acceptInvitation">{{ workspaceBusy === 'accept' ? '加入中…' : '加入工作区' }}</button>
                </div>
              </div>

            </div>
          </template>

          <!-- 任务 -->
          <template v-else-if="tab === 'tasks'">
            <div class="block">
              <div class="row"><h2 class="block__title" style="margin: 0">任务队列</h2><span class="spacer" /><button class="btn btn--sm btn--ghost" @click="refreshTasks">刷新</button></div>
              <p class="block__sub">失败的任务可以重试；排队中的任务可编辑，已结束的历史任务可删除。</p>
              <div v-if="queueStatus" class="queue-card">
                <div><span class="mono">{{ queueStatus.workers_online ?? '—' }}</span><em>服务在线</em></div>
                <div><span class="mono">{{ queueStatus.queued }}</span><em>排队</em></div>
                <div><span class="mono">{{ queueStatus.running }}</span><em>执行中</em></div>
                <div><span class="mono">{{ queueStatus.oldest_wait_s == null ? '—' : `${queueStatus.oldest_wait_s}s` }}</span><em>最久等待</em></div>
                <span v-if="queueStatus.stalled" class="chip chip--bad">任务卡住了</span>
              </div>
              <div class="tasks">
                <div v-for="t in tasks" :key="t.id" class="task">
                  <span class="task__dot" :class="`is-${t.status.toLowerCase()}`" />
                  <div class="grow" style="min-width: 0">
                    <span class="task__kind">{{ taskLabel(t.task_type) }}</span>
                    <span v-if="t.error" class="task__err">{{ t.error.message ?? t.error.code }}</span>
                    <span v-else class="task__meta">{{ relativeTime(t.completed_at ?? t.started_at ?? t.created_at) }}</span>
                  </div>
                  <StatusChip :status="t.status" />
                  <TaskRowActions :task="t" :workspace-id="app.currentWorkspaceId" @detail="openTrail" @changed="refreshTasks" />
                </div>
                <div v-if="!tasks.length" class="empty" style="padding: var(--s8)">
                  <Server :size="18" />
                  <span style="font-size: var(--text-body-sm)">队列为空</span>
                </div>
              </div>
            </div>
          </template>

          <!-- 关于 -->
          <template v-else>
            <div class="block">
              <h2 class="block__title">XING 桌面端</h2>
              <div class="kv-row"><span class="kv-row__k">版本</span><span class="kv-row__v mono">{{ version }}</span></div>
              <div class="kv-row"><span class="kv-row__k">平台</span><span class="kv-row__v">{{ app.isDesktop ? '桌面端' : '浏览器' }}</span></div>
              <p class="block__note">内容可随时导出。</p>
            </div>
            <div class="block">
              <h2 class="block__title">上手引导</h2>
              <button class="btn btn--sm" @click="resetOnboarding">重新显示上手引导</button>
            </div>
            <div class="block">
              <h2 class="block__title">快捷键</h2>
              <div class="keys">
                <div><kbd class="kbd">{{ app.modKey('K') }}</kbd><span>命令面板 / 搜索资产</span></div>
                <div><kbd class="kbd">{{ app.modKey('N') }}</kbd><span>新建创作</span></div>
                <div><kbd class="kbd">{{ app.modKey('I') }}</kbd><span>导入资产</span></div>
                <div><kbd class="kbd">{{ app.modShiftKey('L') }}</kbd><span>切换主题</span></div>
                <div><kbd class="kbd">{{ app.modKey('1–8') }}</kbd><span>在八个主入口之间跳转</span></div>
              </div>
            </div>

            <details class="advanced-details" @toggle="onAdvancedToggle">
              <summary>高级诊断</summary>
              <div class="advanced-body">
                <div class="row gap-2" style="align-items: center">
                  <span class="chip" :class="app.demoMode ? 'chip--warn' : 'chip--ok'">
                    <i class="dot" />{{ app.demoMode ? '演示数据' : '真实数据' }}
                  </span>
                  <button class="btn btn--sm" :disabled="testing" @click="testConnection">
                    <RefreshCw :size="13" :class="{ spin: testing }" />{{ testing ? '测试中…' : '测试连接' }}
                  </button>
                  <span v-if="testResult" class="chip" :class="testResult.ok ? 'chip--ok' : 'chip--bad'">
                    <i class="dot" />{{ testResult.ok ? '连接正常' : '无法连接' }}
                  </span>
                </div>
                <div class="kv-row"><span class="kv-row__k">服务地址</span><code class="kv-row__v mono">{{ apiBase }}</code></div>
                <div class="row gap-2 wrap" style="margin-top: var(--s4)">
                  <span class="chip chip--plain">{{ recipes.length }} 个流程</span>
                  <span class="chip chip--plain">{{ tools.length }} 个工具</span>
                  <button class="btn btn--sm btn--ghost" :disabled="registryLoading" @click="loadRegistry">
                    <RefreshCw :size="13" :class="{ spin: registryLoading }" />刷新能力
                  </button>
                </div>
                <div v-if="registryLoading && !recipes.length" class="skeleton" style="height: 48px; margin-top: var(--s2-5)" />
                <div v-else class="advanced-list">
                  <div v-for="s in recipes" :key="s.key" class="advanced-row">
                    <Sparkles :size="13" style="color: var(--accent)" />
                    <strong>{{ s.name }}</strong>
                    <span class="muted">{{ s.description }}</span>
                    <button class="btn btn--sm btn--ghost" @click="openRecipeRun(s)"><Play :size="12" />运行</button>
                  </div>
                  <div v-for="t in tools" :key="t.key" class="advanced-row">
                    <Wrench :size="13" style="color: var(--info)" />
                    <strong>{{ t.name }}</strong>
                    <span class="muted">{{ t.description }}</span>
                    <span class="chip chip--plain">{{ toolSideEffectLabel[t.side_effect] ?? t.side_effect }}</span>
                  </div>
                </div>
                <div v-if="knowledgeAssets.length" class="advanced-sources">
                  <span class="section__title">归档原件</span>
                  <div v-for="k in knowledgeAssets" :key="k.id" class="advanced-row">
                    <FileText :size="13" />
                    <strong>{{ k.filename }}</strong>
                    <span class="muted">{{ Math.ceil(k.size_bytes / 1024) }} KB</span>
                    <button class="link link--danger" @click="removeKnowledge(k)">删除</button>
                  </div>
                </div>
                <p class="block__note">仅用于排查问题，日常使用无需调整。</p>
              </div>
            </details>
          </template>
        </section>
      </div>
    </div>
  </div>
  <BaseModal :open="trailOpen" title="任务详情" :width="780" @close="trailOpen = false">
    <div v-if="trailLoading" class="empty" style="padding: var(--s8)"><span>正在读取轨迹…</span></div>
    <div v-else-if="trail" class="col gap-4">
      <div class="queue-card">
        <div><span class="mono">{{ trail.summary.query_count }}</span><em>查询</em></div>
        <div><span class="mono">{{ trail.summary.doc_count }}</span><em>材料</em></div>
        <div><span class="mono">{{ trail.summary.kept_count }}</span><em>保留</em></div>
        <div><span class="mono">{{ trail.summary.stance_count }}</span><em>立场</em></div>
      </div>
      <div class="section"><div class="section__head"><span class="section__title">任务</span><span class="mono muted">{{ trail.task_type }} · {{ trail.status }}</span></div><pre class="trace-json">{{ JSON.stringify({ input: trail.input, output: trail.output, error: trail.error }, null, 2) }}</pre></div>
      <div class="section">
        <div class="section__head"><span class="section__title">重试历史</span><span class="mono muted">{{ trailRetries.length }} 次</span></div>
        <div v-if="trailRetries.length" class="col gap-2">
          <div v-for="r in trailRetries" :key="r.id" class="card card--pad" style="padding: var(--s2-5) var(--s3)">
            <div class="row gap-2"><span class="mono">第 {{ r.attempt }} 次</span><span class="chip chip--plain">{{ r.previous_status }}</span><span class="spacer" /><span class="mono muted">{{ relativeTime(r.created_at) }}</span></div>
            <p v-if="r.previous_error" class="task__err" style="margin-top: var(--s1-5)">{{ errorText(r.previous_error) }}</p>
          </div>
        </div>
        <p v-else class="muted" style="font-size: var(--text-caption)">还没有重试记录。</p>
      </div>
      <div v-for="r in trail.rounds" :key="r.round" class="section"><div class="section__head"><span class="section__title">第 {{ r.round }} 轮</span><span class="mono muted">{{ r.query_count }} 查询 · {{ r.new_count }} 新增</span></div><pre class="trace-json">{{ JSON.stringify(r.queries, null, 2) }}</pre></div>
    </div>
  </BaseModal>

  <BaseModal :open="recipeOpen" title="运行配方" :width="620" @close="recipeOpen = false">
    <div class="col gap-4">
      <div class="field"><label class="field__label">配方</label><input v-model="recipeForm.key" class="input mono" readonly /></div>
      <div class="field"><label class="field__label">Goal<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（可选）</em></label><input v-model="recipeForm.goal" class="input" /></div>
      <div class="field"><label class="field__label">版本</label><input v-model.number="recipeForm.version" class="input" type="number" min="1" /></div>
      <div class="field"><label class="field__label">输入 JSON</label><textarea v-model="recipeForm.input" class="textarea mono" rows="8" /></div>
    </div>
    <template #footer><button class="btn" @click="recipeOpen = false">取消</button><button class="btn btn--primary" :disabled="recipeRunBusy" @click="submitRecipeRun">{{ recipeRunBusy ? '执行中…' : '运行' }}</button></template>
  </BaseModal>

  <ConfirmDialog
    :open="pendingDanger !== null"
    :title="dangerCopy.title"
    :body="dangerCopy.body"
    :confirm-text="dangerCopy.confirmText"
    danger
    :on-confirm="runDanger"
    @close="closeDanger"
  />

  <BaseModal :open="recipeRunOpen" title="配方运行结果" :width="720" @close="recipeRunOpen = false">
    <div v-if="recipeRunDetail" class="col gap-4">
      <div class="row gap-2"><span class="chip chip--plain">{{ recipeRunDetail.recipe_key }}</span><span class="chip" :class="recipeRunDetail.status === 'SUCCEEDED' ? 'chip--ok' : 'chip--warn'">{{ recipeRunDetail.status }}</span><span class="spacer" /><span class="mono muted">成本 {{ recipeRunDetail.cost }} · {{ recipeRunDetail.step_count }} 步</span></div>
      <pre class="trace-json">{{ JSON.stringify({ input: recipeRunDetail.input, output: recipeRunDetail.output, error: recipeRunDetail.error, tool_calls: recipeRunDetail.tool_calls }, null, 2) }}</pre>
    </div>
  </BaseModal>
</template>


<style scoped>
.settings { display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: var(--s10); align-items: start; }
.settings__nav { display: flex; flex-direction: column; border-top: 1px solid var(--rule); position: sticky; top: 0; }
.settings__tab {
  position: relative; display: flex; align-items: center; height: 38px; padding: 0 var(--s3);
  font-size: var(--text-body); font-weight: var(--fw-medium); color: var(--ink-3); text-align: left; border-bottom: 1px solid var(--rule);
  transition: color var(--dur-1), background var(--dur-1);
}
.settings__tab:hover { color: var(--ink); background: var(--sheet-2); }
.settings__tab.is-on { color: var(--ink); font-weight: var(--fw-bold); }
.settings__tab.is-on::before { content: ''; position: absolute; left: 0; top: 8px; bottom: 8px; width: 3px; background: var(--cinnabar); }
.settings__tab svg { display: none; }
.settings__body { max-width: 680px; min-width: 0; }

.block { margin-bottom: var(--s10); }
.block:last-child { margin-bottom: 0; }
.block__title {
  font-family: var(--font-mono); font-size: var(--text-label); font-weight: var(--fw-medium); letter-spacing: 0.16em; text-transform: uppercase;
  color: var(--ink-3); margin-bottom: var(--s3-5);
}
.block__sub { font-size: var(--text-sub); color: var(--ink-3); margin-top: var(--s1); }
.block__note { font-size: var(--text-sub); line-height: 1.6; color: var(--ink-3); margin-top: var(--s2-5); }

/* 主题：两块纸样 200×120，当前项右下角 6px 朱砂圈点 */
.theme-grid { display: flex; gap: var(--s4); }
.theme-card {
  width: 200px; border: 1px solid var(--rule-strong); background: var(--paper); padding: 0; text-align: left;
  display: flex; flex-direction: column; transition: border-color var(--dur-1);
}
.theme-card:hover { border-color: var(--ink); }
.theme-card.is-on { border-color: var(--ink); box-shadow: inset 0 0 0 1px var(--ink); }
.theme-card__preview { position: relative; display: block; height: 104px; padding: var(--s3-5) var(--s3-5) 0 var(--s14); border-bottom: 1px solid var(--rule); }
.theme-card__preview--light { background: #ffffff; }
.theme-card__preview--dark { background: #0b0b0c; }
.theme-card__preview .tp-rail { position: absolute; left: 0; top: 0; bottom: 0; width: 38px; background: #0a0a0a; }
.theme-card__preview--dark .tp-rail { background: #050505; border-right: 1px solid #1c1c1f; }
.theme-card__preview .tp-line { display: block; height: 6px; background: #e4e4e4; margin-bottom: var(--s2); }
.theme-card__preview--dark .tp-line { background: #232326; }
.theme-card__preview .tp-line--short { width: 52%; }
.theme-card > .row { padding: var(--s2-5) var(--s3); font-size: var(--text-body-sm); font-weight: var(--fw-semibold); color: var(--ink); }
.theme-card.is-on > .row::after { content: ''; width: 8px; height: 8px; margin-left: auto; border: 1.5px solid var(--cinnabar); border-radius: 50%; }

/* 开关：方轨 38×22，开 = 朱砂 */
.toggle {
  width: 38px; height: 24px; border: 1px solid var(--ink-3); background: var(--sheet-2); position: relative; flex: none;
  transition: background var(--dur-1), border-color var(--dur-1);
}
/* 视觉 38×24，点击热区扩到 34px 高，避免太小难点。 */
.toggle::after { content: ''; position: absolute; inset: -5px -4px; }
.toggle span { position: absolute; left: 3px; top: 4px; width: 14px; height: 14px; background: var(--ink-3); transition: transform var(--dur-1), background var(--dur-1); }
.toggle.is-on { background: var(--cinnabar); border-color: var(--cinnabar); }
.toggle.is-on span { transform: translateX(16px); background: #fff; }

.setting-row { display: flex; align-items: center; justify-content: space-between; gap: var(--s5); padding: var(--s3-5) 0; border-top: 1px solid var(--rule); }
.setting-row:last-of-type { border-bottom: 1px solid var(--rule); }
.setting-row__label { display: block; font-size: var(--text-body); color: var(--ink); }
.setting-row__hint { display: block; margin-top: var(--s1); font-size: var(--text-sub); color: var(--ink-3); line-height: 1.5; }

.kv-row { display: flex; gap: var(--s4); padding: var(--s2-5) 0; border-top: 1px solid var(--rule); font-size: var(--text-body-sm); }
.kv-row__k { width: 96px; flex: none; font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.kv-row__v { flex: 1; min-width: 0; color: var(--ink-2); }
.setting-row + .kv-row { margin-top: var(--s1); }

.members, .sessions, .tasks { display: flex; flex-direction: column; }
.member, .session-row, .task, .member-role, .invite-row, .advanced-row, .recipe-row {
  display: flex; align-items: center; gap: var(--s3); padding: var(--s2-5) 0; border-top: 1px solid var(--rule);
}
.member:last-child, .session-row:last-child, .task:last-child, .invite-row:last-child, .advanced-row:last-child { border-bottom: 1px solid var(--rule); }
.member .avatar { width: 28px; height: 28px; border-radius: 0; display: grid; place-items: center; background: var(--ink); color: var(--paper); font-family: var(--font-serif); font-weight: var(--fw-black); font-size: var(--text-caption); flex: none; }
.member__name { font-size: var(--text-body); font-weight: var(--fw-semibold); color: var(--ink); }
.member__mail { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.task__kind { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); width: 108px; flex: none; }
.task__meta { margin-left: auto; font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.task__err { font-size: var(--text-caption); color: var(--claret); }
.task__dot { width: 6px; height: 6px; border-radius: 50%; background: var(--ink-3); flex: none; }
.invite-box { border-left: 2px solid var(--ochre); padding: var(--s1-5) 0 var(--s1-5) var(--s3-5); margin-top: var(--s3); }
.invite-link { display: block; margin-top: var(--s1-5); font-family: var(--font-mono); font-size: var(--text-caption); color: var(--indigo); word-break: break-all; }
.invite-list { margin-top: var(--s2-5); }
.create-row { display: flex; gap: var(--s2); align-items: center; flex-wrap: wrap; margin-top: var(--s3); }
.advanced-details { border: 1px solid var(--rule); padding: 0 var(--s4); margin-bottom: var(--s4); }
.advanced-details summary { cursor: pointer; padding: var(--s3) 0; font-size: var(--text-body-sm); font-weight: var(--fw-semibold); color: var(--ink); }
.advanced-body { padding-bottom: var(--s3-5); }
.advanced-list { display: flex; flex-direction: column; }
.advanced-sources { font-family: var(--font-mono); font-size: var(--text-label); color: var(--ink-3); }
.registry-card, .queue-card { border-top: 1px solid var(--rule); padding: var(--s3) 0; }
.trace-json { font-family: var(--font-mono); font-size: var(--text-label); line-height: 1.6; color: var(--ink-2); white-space: pre-wrap; word-break: break-word; max-height: 320px; overflow: auto; }
.testResult { font-size: var(--text-sub); margin-top: var(--s2); }
.recipeRunDetail { margin-top: var(--s2-5); }
.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: var(--s3-5); }
@container viewport (width < 960px) {
  .settings { grid-template-columns: 1fr; gap: var(--s5); }
  .settings__nav { flex-direction: row; flex-wrap: wrap; border: 0; position: static; }
  .settings__tab { border-bottom: 1px solid var(--rule); }
}
</style>
