<script setup lang="ts">
import {
  Boxes,
  Building2,
  FileText,
  Check,
  CircleDashed,
  Info,
  KeyRound,
  ListChecks,
  Mail,
  Monitor,
  Palette,
  Plug,
  RefreshCw,
  Server,
  Play,
  ScrollText,
  Sparkles,
  Sun,
  Trash2,
  UserPlus,
  Users,
  Wrench,
} from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  cancelTask,
  createInvite,
  fetchTasks,
  deleteKnowledgeAsset,
  listInvites,
  listKnowledgeAssets,
  listMembers,
  listSkills,
  listTools,
  probeBackend,
  removeMember,
  resendInvite,
  revokeInvite,
  setDataMode,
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
  getSkillRun,
  getTaskTrail,
  listTaskRetries,
  retryTask,
  runSkill,
  type QueueStatus,
  type SkillRun,
  type TaskRetry,
  type TaskTrace,
} from '@/api/skills-tasks'
import type { KnowledgeAsset, Skill, Task, Tool, Workspace, WorkspaceInvite, WorkspaceMember } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import ModelConnectionsPanel from '@/components/ModelConnectionsPanel.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import PageHead from '@/components/PageHead.vue'
import StatusChip from '@/components/StatusChip.vue'
import { relativeTime, shortDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()

function errorText(error: Record<string, unknown> | null | undefined) {
  if (!error) return ''
  return String(error.message ?? error.code ?? '未知错误')
}

function resetOnboarding() {
  localStorage.removeItem('xing.onboarding.dismissed')
  app.toast('已重置，回到首页就能看到引导', 'ok')
}
const route = useRoute()
const router = useRouter()

type Tab = 'appearance' | 'api' | 'models' | 'account' | 'workspace' | 'members' | 'capabilities' | 'tasks' | 'about'
const tab = ref<Tab>((route.query.tab as Tab) || 'appearance')
const tasks = ref<Task[]>([])
const testing = ref(false)
const testResult = ref<null | { ok: boolean; text: string }>(null)

const members = ref<WorkspaceMember[]>([])
const invites = ref<WorkspaceInvite[]>([])
const archivedWorkspaces = ref<Workspace[]>([])
const membersLoading = ref(false)
const inviteForm = ref<{ email: string; role: 'ADMIN' | 'EDITOR' | 'VIEWER' }>({
  email: '',
  role: 'EDITOR',
})
const inviteLink = ref('')
const inviteBusy = ref(false)

const skills = ref<Skill[]>([])
const tools = ref<Tool[]>([])
const knowledgeAssets = ref<KnowledgeAsset[]>([])
const registryLoading = ref(false)

const profileForm = ref({ display_name: '', avatar_url: '' })
const passwordForm = ref({ current: '', next: '', confirm: '' })
const authSessions = ref<AuthSession[]>([])
const accountBusy = ref('')
const workspaceName = ref('')
const newWorkspaceName = ref('')
const workspaceBusy = ref('')
const acceptLink = ref('')
const queueStatus = ref<QueueStatus | null>(null)
const trailOpen = ref(false)
const trailLoading = ref(false)
const trail = ref<TaskTrace | null>(null)
const trailRetries = ref<TaskRetry[]>([])
const skillOpen = ref(false)
const skillForm = ref({ key: '', input: '{}', goal: '', version: 1 })
const skillRunBusy = ref(false)
const skillRunOpen = ref(false)
const skillRunDetail = ref<SkillRun | null>(null)

const tabs = [
  { key: 'appearance', label: '外观', icon: Palette },
  { key: 'api', label: '接口', icon: Plug },
  { key: 'models', label: '模型与 API', icon: Server },
  { key: 'account', label: '账号', icon: KeyRound },
  { key: 'workspace', label: '工作区', icon: Building2 },
  { key: 'members', label: '成员', icon: Users },
  { key: 'capabilities', label: '能力', icon: Boxes },
  { key: 'tasks', label: '任务', icon: ListChecks },
  { key: 'about', label: '关于', icon: Info },
] as const

watch(tab, (t) => {
  router.replace({ query: { ...route.query, tab: t } })
  if (t === 'capabilities' && !skills.value.length) void loadRegistry()
})

watch(
  () => route.query.tab,
  (t) => {
    if (typeof t === 'string' && tabs.some((x) => x.key === t)) tab.value = t as Tab
  },
)

onMounted(async () => {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  const [t] = await Promise.all([
    fetchTasks(wsId).catch(() => []),
    loadMembers(),
    loadRegistry(),
    loadAccount(),
    loadWorkspace(),
    loadQueue(),
    loadArchivedWorkspaces(),
  ])
  tasks.value = t
})

async function loadArchivedWorkspaces() {
  try {
    const all = await listWorkspaces(true)
    archivedWorkspaces.value = all.filter((w) => w.status === 'ARCHIVED')
  } catch {
    archivedWorkspaces.value = []
  }
}

async function loadMembers() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  membersLoading.value = true
  try {
    const [m, i] = await Promise.all([
      listMembers(wsId).catch(() => []),
      listInvites(wsId).catch(() => []),
    ])
    members.value = m
    invites.value = i
  } finally {
    membersLoading.value = false
  }
}

async function loadRegistry() {
  const wsId = app.currentWorkspaceId
  if (!wsId || registryLoading.value) return
  registryLoading.value = true
  try {
    const [s, t, k] = await Promise.all([
      listSkills(wsId).catch(() => []),
      listTools(wsId).catch(() => []),
      listKnowledgeAssets(wsId).catch(() => []),
    ])
    skills.value = s
    tools.value = t
    knowledgeAssets.value = k
  } finally {
    registryLoading.value = false
  }
}

async function loadAccount() {
  profileForm.value = {
    display_name: app.user?.display_name ?? '',
    avatar_url: '',
  }
  authSessions.value = await listAuthSessions().catch(() => [])
}

async function saveProfile() {
  if (!profileForm.value.display_name.trim()) return
  accountBusy.value = 'profile'
  try {
    await updateProfile({
      display_name: profileForm.value.display_name.trim(),
      avatar_url: profileForm.value.avatar_url.trim() || null,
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
    await changePassword({
      current_password: passwordForm.value.current || undefined,
      new_password: passwordForm.value.next,
    })
    passwordForm.value = { current: '', next: '', confirm: '' }
    await loadAccount()
    app.toast('密码已更新，其他设备已退出', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '修改密码失败', 'bad') }
  finally { accountBusy.value = '' }
}

async function resendEmail() {
  try { await resendVerification(); app.toast('验证邮件已发送', 'ok') }
  catch (e) { app.toast(e instanceof Error ? e.message : '发送失败', 'bad') }
}

async function kickSession(session: AuthSession) {
  if (session.current) return
  try { await revokeAuthSession(session.id); await loadAccount(); app.toast('设备已退出', 'ok') }
  catch (e) { app.toast(e instanceof Error ? e.message : '操作失败', 'bad') }
}

async function revokeOtherDevices() {
  try { await revokeOtherSessions(); await loadAccount(); app.toast('其他设备已退出', 'ok') }
  catch (e) { app.toast(e instanceof Error ? e.message : '操作失败', 'bad') }
}

function loadWorkspace() {
  workspaceName.value = app.currentWorkspace?.name ?? ''
}

async function renameWorkspace() {
  if (!app.currentWorkspaceId || !workspaceName.value.trim()) return
  workspaceBusy.value = 'rename'
  try {
    await updateWorkspace(app.currentWorkspaceId, { name: workspaceName.value.trim() })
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
    await updateWorkspace(app.currentWorkspaceId, { status: 'ARCHIVED' })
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
    await updateWorkspace(workspace.id, { status: 'ACTIVE' })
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
    await deleteWorkspace(workspace.id)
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
    await leaveWorkspace(app.currentWorkspaceId)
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
    await transferOwnership(app.currentWorkspaceId, member.user_id)
    await app.refreshIdentity()
    await loadMembers()
    app.toast(`所有权已转让给 ${member.display_name}`, 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '转让失败', 'bad') }
}

async function createNewWorkspace() {
  if (!newWorkspaceName.value.trim()) return
  workspaceBusy.value = 'create'
  try {
    const created = await createWorkspace(newWorkspaceName.value.trim())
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
  if (!raw) return
  let token = raw
  try {
    const url = new URL(raw)
    token = url.searchParams.get('token') || raw
  } catch { /* 用户可能直接粘贴 token */ }
  try {
    const out = await acceptInvite(token)
    await app.refreshIdentity()
    acceptLink.value = ''
    app.toast(`已加入工作区（${out.role}）`, 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '接受邀请失败', 'bad') }
}

async function loadQueue() {
  const wsId = app.currentWorkspaceId
  if (wsId) queueStatus.value = await getQueueStatus(wsId).catch(() => null)
}

async function refreshTasks() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  tasks.value = await fetchTasks(wsId).catch(() => [])
  await loadQueue()
}

async function openTrail(taskId: string) {
  trailOpen.value = true
  trailLoading.value = true
  trail.value = null
  trailRetries.value = []
  try {
    const [detail, retries] = await Promise.all([
      getTaskTrail(app.currentWorkspaceId, taskId),
      listTaskRetries(app.currentWorkspaceId, taskId).catch(() => []),
    ])
    trail.value = detail
    trailRetries.value = retries
  } finally { trailLoading.value = false }
}

async function retryOne(taskId: string) {
  try {
    await retryTask(app.currentWorkspaceId, taskId, '设置页手动重试')
    await refreshTasks()
    app.toast('任务已重新入队', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '重试失败', 'bad') }
}

async function cancelOne(taskId: string) {
  try { await cancelTask(app.currentWorkspaceId, taskId); await refreshTasks(); app.toast('已请求取消', 'ok') }
  catch (e) { app.toast(e instanceof Error ? e.message : '取消失败', 'bad') }
}

function openSkillRun(skill: Skill) {
  skillForm.value = {
    key: skill.key,
    input: '{}',
    goal: '',
    version: skill.current_version,
  }
  skillOpen.value = true
}

async function submitSkillRun() {
  skillRunBusy.value = true
  try {
    const parsed = JSON.parse(skillForm.value.input)
    if (typeof parsed !== 'object' || Array.isArray(parsed) || parsed === null) throw new Error('输入必须是 JSON 对象')
    const ref = await runSkill(app.currentWorkspaceId, skillForm.value.key, {
      input: parsed,
      goal: skillForm.value.goal || undefined,
      version: skillForm.value.version || undefined,
    })
    const done = await waitForTask(app.currentWorkspaceId, ref.task_id, () => undefined, 1200, 180000)
    const runId = typeof done.output?.skill_run_id === 'string' ? done.output.skill_run_id : ''
    if (runId) {
      skillRunDetail.value = await getSkillRun(app.currentWorkspaceId, runId)
      skillRunOpen.value = true
    }
    skillOpen.value = false
    app.toast('Skill 执行完成', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '执行失败', 'bad') }
  finally { skillRunBusy.value = false }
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
  if (!alive) setDataMode('demo')
  testing.value = false
}

async function createNewInvite() {
  const email = inviteForm.value.email.trim()
  if (!email || !canInvite.value) return
  inviteBusy.value = true
  try {
    const created = await createInvite(app.currentWorkspaceId, {
      email,
      role: inviteForm.value.role,
    })
    inviteLink.value = created.link
    inviteForm.value = { email: '', role: 'EDITOR' }
    await navigator.clipboard?.writeText(created.link).catch(() => undefined)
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
    await updateMemberRole(app.currentWorkspaceId, member.user_id, role as 'ADMIN' | 'EDITOR' | 'VIEWER')
    member.role = role as WorkspaceMember['role']
    app.toast(`已将 ${member.display_name} 改为${roleLabel[role]}`, 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '改角色失败', 'bad')
    await loadMembers()
  }
}

function removeOne(member: WorkspaceMember | null) {
  if (!member || !canManage.value || member.role === 'OWNER') return
  return (async () => {
  try {
    await removeMember(app.currentWorkspaceId, member.user_id)
    members.value = members.value.filter((m) => m.user_id !== member.user_id)
    app.toast('成员已移除', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '移除失败', 'bad')
  }
  })()
}

async function revokeOne(invite: WorkspaceInvite) {
  try {
    await revokeInvite(app.currentWorkspaceId, invite.id)
    invites.value = invites.value.filter((i) => i.id !== invite.id)
    app.toast('邀请已撤销', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '撤销失败', 'bad')
  }
}

async function resendOne(invite: WorkspaceInvite) {
  try {
    const out = await resendInvite(app.currentWorkspaceId, invite.id)
    inviteLink.value = out.link
    await navigator.clipboard?.writeText(out.link).catch(() => undefined)
    await loadMembers()
    app.toast('邀请已重发并复制，7 天内有效', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '重发失败', 'bad')
  }
}

async function removeKnowledge(row: KnowledgeAsset) {
  try {
    await deleteKnowledgeAsset(app.currentWorkspaceId, row.id)
    knowledgeAssets.value = knowledgeAssets.value.filter((x) => x.id !== row.id)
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
      <PageHead title="设置" sub="外观、连接、成员、能力与后台任务。这里没有「保存」按钮：改动即时生效。" />

      <div class="settings">
        <nav class="settings__nav">
          <button
            v-for="t in tabs"
            :key="t.key"
            class="settings__tab"
            :class="{ 'is-on': tab === t.key }"
            @click="tab = t.key"
          >
            <component :is="t.icon" :size="14" :stroke-width="1.7" />
            {{ t.label }}
          </button>
        </nav>

        <section class="settings__body">
          <!-- 外观 -->
          <template v-if="tab === 'appearance'">
            <div class="block">
              <h2 class="block__title">主题</h2>
              <p class="block__sub">浅色是纸面，深色是墨面。两套都是同一套令牌，对比度均 ≥ 4.5:1。</p>
              <div class="theme-grid">
                <button
                  class="theme-card"
                  :class="{ 'is-on': app.theme === 'light' }"
                  @click="app.applyTheme('light')"
                >
                  <span class="theme-card__preview theme-card__preview--light">
                    <span class="tp-rail" /><span class="tp-line" /><span class="tp-line tp-line--short" />
                  </span>
                  <span class="row gap-2"><Sun :size="13" />纸面<Check v-if="app.theme === 'light'" :size="13" style="margin-left: auto; color: var(--accent)" /></span>
                </button>
                <button
                  class="theme-card"
                  :class="{ 'is-on': app.theme === 'dark' }"
                  @click="app.applyTheme('dark')"
                >
                  <span class="theme-card__preview theme-card__preview--dark">
                    <span class="tp-rail" /><span class="tp-line" /><span class="tp-line tp-line--short" />
                  </span>
                  <span class="row gap-2"><Moon :size="13" />墨面<Check v-if="app.theme === 'dark'" :size="13" style="margin-left: auto; color: var(--accent)" /></span>
                </button>
              </div>
            </div>

            <div class="block">
              <h2 class="block__title">布局</h2>
              <div class="setting-row">
                <div>
                  <span class="setting-row__label">默认收起侧栏</span>
                  <span class="setting-row__hint">适合只在两个页面之间切换的使用方式。</span>
                </div>
                <button
                  class="toggle"
                  :class="{ 'is-on': app.railCollapsed }"
                  role="switch"
                  :aria-checked="app.railCollapsed"
                  @click="app.toggleRail()"
                >
                  <span />
                </button>
              </div>
              <div class="setting-row">
                <div>
                  <span class="setting-row__label">减少动效</span>
                  <span class="setting-row__hint">跟随系统「减少动态效果」设置，无需单独开关。</span>
                </div>
                <span class="mono muted">系统</span>
              </div>
            </div>
          </template>

          <!-- 接口 -->
          <template v-else-if="tab === 'api'">
            <div class="block">
              <h2 class="block__title">后端连接</h2>
              <p class="block__sub">
                渲染层通过内置服务器以同源方式访问后端，因此不需要配置 CORS；Cookie 会话可直接使用。
              </p>
              <div class="kv-row">
                <span class="kv-row__k">API 地址</span>
                <code class="kv-row__v mono">{{ apiBase }}</code>
              </div>
              <div class="kv-row">
                <span class="kv-row__k">当前数据</span>
                <span class="kv-row__v">
                  <span class="chip" :class="app.demoMode ? 'chip--warn' : 'chip--ok'">
                    <i class="dot" />{{ app.demoMode ? '演示数据（后端不可达）' : '真实数据' }}
                  </span>
                </span>
              </div>
              <div class="row gap-2" style="margin-top: var(--s4)">
                <button class="btn btn--sm" :disabled="testing" @click="testConnection">
                  <RefreshCw :size="13" :class="{ spin: testing }" />测试连接
                </button>
                <span v-if="testResult" class="chip" :class="testResult.ok ? 'chip--ok' : 'chip--bad'">
                  <i class="dot" />{{ testResult.text }}
                </span>
              </div>
              <p class="block__note">
                地址在打包后由主进程读取用户设置；开发期由 Vite 代理到 <code>localhost:8000</code>。
              </p>
            </div>

            <div class="block">
              <h2 class="block__title">后端仍未提供的能力</h2>
              <p class="block__sub">前端已显式占位，不会用假数据冒充：</p>
              <ul class="todo">
                <li><CircleDashed :size="12" />观点聚类与「过去 / 现在」自动对照</li>
                <li><CircleDashed :size="12" />导入后自动生成六维分类候选</li>
              </ul>
            </div>
          </template>

          <!-- 模型与 API -->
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
                <div class="field"><label class="field__label">头像 URL<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label><input v-model="profileForm.avatar_url" class="input mono" /></div>
              </div>
              <div class="row gap-2" style="margin-top: 10px"><span class="mono muted">{{ app.user?.email }}</span><span class="spacer" /><button class="btn btn--sm" @click="resendEmail">重发验证邮件</button><button class="btn btn--sm btn--primary" :disabled="accountBusy === 'profile'" @click="saveProfile">保存资料</button></div>
            </div>

            <div class="block">
              <h2 class="block__title">修改密码</h2>
              <p class="block__sub">修改后其他设备会被踢出。</p>
              <div class="grid-2">
                <div class="field"><label class="field__label">当前密码</label><input v-model="passwordForm.current" class="input" type="password" /></div>
                <div class="field"><label class="field__label">新密码</label><input v-model="passwordForm.next" class="input" type="password" /></div>
              </div>
              <div class="field" style="margin-top: 10px"><label class="field__label">确认新密码</label><input v-model="passwordForm.confirm" class="input" type="password" /></div>
              <div class="row" style="margin-top: 10px"><span class="spacer" /><button class="btn btn--primary btn--sm" :disabled="accountBusy === 'password' || !passwordForm.next" @click="savePassword">更新密码</button></div>
            </div>

            <div class="block">
              <div class="row"><h2 class="block__title" style="margin: 0">登录设备</h2><span class="spacer" /><button class="btn btn--sm btn--ghost" @click="revokeOtherDevices">退出其他设备</button><button class="btn btn--sm btn--ghost" @click="loadAccount">刷新</button></div>
              <div class="sessions">
                <div v-for="s in authSessions" :key="s.id" class="session-row">
                  <Monitor :size="14" />
                  <div class="grow"><strong>{{ s.user_agent || s.auth_method }}</strong><span class="mono muted">{{ s.ip || '未知 IP' }} · 最近 {{ relativeTime(s.last_seen_at) }}</span></div>
                  <span v-if="s.current" class="chip chip--ok">本机</span>
                  <button v-else class="link link--danger" @click="kickSession(s)">退出</button>
                </div>
                <div v-if="!authSessions.length" class="muted" style="font-size: var(--text-xs)">没有设备记录</div>
              </div>
            </div>

            <div class="block">
              <h2 class="block__title">第三方登录</h2>
              <p class="block__sub">桌面端会打开系统浏览器，通过本机回环地址完成 GitHub 授权。</p>
              <span class="chip chip--plain">GitHub：{{ app.isDesktop ? '系统浏览器 + 回环回调' : '取决于后端配置' }}</span>
            </div>
          </template>

          <!-- 工作区 -->
          <template v-else-if="tab === 'workspace'">
            <div class="block">
              <h2 class="block__title">当前工作区</h2>
              <p class="block__sub">改名不影响资产与成员；切换工作区会改变所有页面的数据范围。</p>
              <div class="row gap-2"><input v-model="workspaceName" class="input grow" /><button class="btn btn--primary btn--sm" :disabled="workspaceBusy === 'rename' || !workspaceName.trim()" @click="renameWorkspace">保存名称</button><button class="btn btn--sm btn--ghost" :disabled="workspaceBusy === 'archive'" @click="pendingDanger = 'archive'">归档</button></div>
            </div>
            <div class="block">
              <h2 class="block__title">新建工作区</h2>
              <div class="row gap-2"><input v-model="newWorkspaceName" class="input grow" placeholder="例如：新客户项目" /><button class="btn btn--primary btn--sm" :disabled="workspaceBusy === 'create' || !newWorkspaceName.trim()" @click="createNewWorkspace">创建并切换</button></div>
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
              <p class="block__sub">归档工作区不会出现在工作区菜单里；恢复后才能继续进入，删除后不可恢复。</p>
              <div v-if="archivedWorkspaces.length" class="sessions">
                <div v-for="w in archivedWorkspaces" :key="w.id" class="session-row">
                  <Building2 :size="14" />
                  <div class="grow" style="text-align: left"><strong>{{ w.name }}</strong><span class="mono muted">{{ w.status }}</span></div>
                  <button class="btn btn--sm btn--ghost" :disabled="!!workspaceBusy" @click="restoreArchived(w)">恢复</button>
                  <button class="btn btn--sm btn--danger" :disabled="!!workspaceBusy" @click="workspaceToDelete = w; pendingDanger = 'delete-workspace'">删除</button>
                </div>
              </div>
              <p v-else class="muted" style="font-size: var(--text-xs)">没有已归档的工作区。</p>
            </div>
            <div class="block">
              <h2 class="block__title">离开或删除</h2>
              <p class="block__sub">离开后立刻失去访问权；删除会移除工作区及其全部内容，无法恢复。最后一个所有者需先转让所有权。</p>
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
                  <p class="block__sub" style="margin: 4px 0 0">角色与权限点由后端下发；邀请链接只显示一次。</p>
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
                  <button class="link" @click="resendOne(i)">重发</button>
                  <button class="link link--danger" @click="revokeOne(i)">撤销</button>
                </div>
              </div>

              <div class="invite-box" style="margin-top: var(--s4)">
                <div class="section__head"><span class="section__title">接受别人的邀请</span></div>
                <div class="create-row">
                  <input v-model="acceptLink" class="input grow mono" placeholder="粘贴邀请链接或 token" />
                  <button class="btn btn--sm" :disabled="!acceptLink.trim()" @click="acceptInvitation">加入工作区</button>
                </div>
              </div>

              <div class="permission-box">
                <div class="section__head"><span class="section__title">当前账号权限点</span></div>
                <div class="row gap-2" style="flex-wrap: wrap">
                  <span v-for="p in permissions" :key="p" class="chip chip--plain mono">{{ p }}</span>
                  <span v-if="!permissions.length" class="muted" style="font-size: var(--text-xs)">后端未下发权限点</span>
                </div>
              </div>

              <p class="block__note">
                权限以工作区角色为基础（OWNER / ADMIN / EDITOR / VIEWER）；资产与集合还可通过各自的权限面板配置内容级 / 集合级访问控制。
              </p>
            </div>
          </template>

          <!-- 能力注册表 -->
          <template v-else-if="tab === 'capabilities'">
            <div class="block">
              <div class="row" style="margin-bottom: var(--s4)">
                <div>
                  <h2 class="block__title" style="margin: 0">Skill / Tool 注册表</h2>
                  <p class="block__sub" style="margin: 4px 0 0">只读能力目录；版本由服务端管理，桌面端不直接改写定义。</p>
                </div>
                <span class="spacer" />
                <span class="chip chip--plain">{{ skills.length }} Skill</span>
                <span class="chip chip--plain">{{ tools.length }} Tool</span>
                <button class="btn btn--sm btn--ghost" :disabled="registryLoading" @click="loadRegistry">
                  <RefreshCw :size="13" :class="{ spin: registryLoading }" />刷新
                </button>
              </div>

              <div v-if="registryLoading && !skills.length" class="col gap-2">
                <div v-for="i in 4" :key="i" class="skeleton" style="height: 60px" />
              </div>
              <template v-else>
                <div class="section__head"><span class="section__title">Skills</span></div>
                <div class="registry">
                  <div v-for="s in skills" :key="s.key" class="registry-card">
                    <div class="row gap-2">
                      <Sparkles :size="14" style="color: var(--accent)" />
                      <strong>{{ s.name }}</strong>
                      <span class="mono muted">{{ s.key }}</span>
                      <span class="spacer" />
                      <span class="chip chip--plain">v{{ s.current_version }}</span>
                      <span class="chip" :class="s.status === 'ACTIVE' ? 'chip--ok' : 'chip--warn'">{{ s.status }}</span>
                      <button class="btn btn--sm btn--ghost" @click="openSkillRun(s)"><Play :size="12" />运行</button>
                    </div>
                    <p>{{ s.description }}</p>
                    <span v-if="s.version.tool_allowlist.length" class="registry-meta">
                      工具白名单：{{ s.version.tool_allowlist.join(' · ') }}
                    </span>
                  </div>
                </div>

                <div class="section__head" style="margin-top: var(--s5)"><span class="section__title">Tools</span></div>
                <div class="registry">
                  <div v-for="t in tools" :key="t.key" class="registry-card">
                    <div class="row gap-2">
                      <Wrench :size="14" style="color: var(--info)" />
                      <strong>{{ t.name }}</strong>
                      <span class="mono muted">{{ t.key }}</span>
                      <span class="spacer" />
                      <span class="chip chip--plain">{{ t.kind }}</span>
                      <span class="chip" :class="t.side_effect === 'NONE' ? 'chip--ok' : 'chip--warn'">
                        {{ toolSideEffectLabel[t.side_effect] ?? t.side_effect }}
                      </span>
                    </div>
                    <p>{{ t.description }}</p>
                    <span class="registry-meta">
                      handler {{ t.version.handler_key }} · timeout {{ t.version.timeout_ms }}ms
                    </span>
                  </div>
                </div>

                <div class="section__head" style="margin-top: var(--s5)"><span class="section__title">知识库原件</span></div>
                <div class="registry">
                  <div v-for="k in knowledgeAssets" :key="k.id" class="registry-card">
                    <div class="row gap-2">
                      <FileText :size="14" style="color: var(--ink-2)" />
                      <strong>{{ k.filename }}</strong>
                      <span class="spacer" />
                      <span class="mono muted">{{ Math.ceil(k.size_bytes / 1024) }} KB</span>
                      <span class="chip" :class="k.status === 'READY' ? 'chip--ok' : k.status === 'FAILED' ? 'chip--bad' : 'chip--warn'">{{ k.status }}</span>
                      <button class="link link--danger" @click="removeKnowledge(k)">删除</button>
                    </div>
                    <span v-if="k.error" class="registry-meta" style="color: var(--bad)">{{ k.error }}</span>
                    <span v-else class="registry-meta">解析字符 {{ k.char_count }} · 入库 {{ shortDate(k.created_at) }}</span>
                  </div>
                  <div v-if="!knowledgeAssets.length" class="empty" style="padding: var(--s6)">
                    <FileText :size="18" />
                    <span style="font-size: var(--text-sm)">还没有归档原件</span>
                    <span class="empty__body">在资产库导入文件时勾选「同时归档原件到知识库」。</span>
                  </div>
                </div>
              </template>
            </div>
          </template>

          <!-- 任务 -->
          <template v-else-if="tab === 'tasks'">
            <div class="block">
              <div class="row"><h2 class="block__title" style="margin: 0">任务队列</h2><span class="spacer" /><button class="btn btn--sm btn--ghost" @click="refreshTasks">刷新</button></div>
              <p class="block__sub">异步任务失败会自动重试；仍失败时保留输入，可原地重试。</p>
              <div v-if="queueStatus" class="queue-card">
                <div><span class="mono">{{ queueStatus.workers_online ?? '—' }}</span><em>Worker</em></div>
                <div><span class="mono">{{ queueStatus.queued }}</span><em>排队</em></div>
                <div><span class="mono">{{ queueStatus.running }}</span><em>执行中</em></div>
                <div><span class="mono">{{ queueStatus.oldest_wait_s == null ? '—' : `${queueStatus.oldest_wait_s}s` }}</span><em>最久等待</em></div>
                <span v-if="queueStatus.stalled" class="chip chip--bad">队列停滞</span>
              </div>
              <div class="tasks">
                <div v-for="t in tasks" :key="t.id" class="task">
                  <span class="task__dot" :class="`is-${t.status.toLowerCase()}`" />
                  <div class="grow" style="min-width: 0">
                    <span class="task__kind mono">{{ t.task_type }}</span>
                    <span v-if="t.error" class="task__err">{{ t.error.message ?? t.error.code }}</span>
                    <span v-else class="task__meta">{{ relativeTime(t.completed_at ?? t.started_at ?? t.created_at) }} · {{ t.id }}</span>
                  </div>
                  <StatusChip :status="t.status" />
                  <button class="btn btn--sm btn--ghost" @click="openTrail(t.id)"><ScrollText :size="12" />取证</button>
                  <button v-if="t.status === 'FAILED'" class="btn btn--sm" @click="retryOne(t.id)">重试</button>
                  <button v-if="['PENDING','READY','RUNNING','RETRYING','WAITING'].includes(t.status)" class="btn btn--sm" @click="cancelOne(t.id)">取消</button>
                </div>
                <div v-if="!tasks.length" class="empty" style="padding: var(--s8)">
                  <Server :size="18" />
                  <span style="font-size: var(--text-sm)">队列为空</span>
                </div>
              </div>
            </div>
          </template>

          <!-- 关于 -->
          <template v-else>
            <div class="block">
              <h2 class="block__title">XING 桌面端</h2>
              <div class="kv-row"><span class="kv-row__k">版本</span><span class="kv-row__v mono">{{ version }}</span></div>
              <div class="kv-row"><span class="kv-row__k">平台</span><span class="kv-row__v mono">{{ app.appInfo?.platform ?? '浏览器' }}</span></div>
              <div class="kv-row"><span class="kv-row__k">外壳</span><span class="kv-row__v">{{ app.isDesktop ? 'Electron（自绘标题栏）' : '浏览器预览' }}</span></div>
              <div class="kv-row"><span class="kv-row__k">渲染</span><span class="kv-row__v mono">Vue 3 · Vite</span></div>
              <p class="block__note">
                数据默认留在你的工作区。导出格式为 Markdown + manifest，离开本产品也能读。
              </p>
            </div>
            <div class="block">
              <h2 class="block__title">上手引导</h2>
              <p class="block__note" style="margin-bottom: 10px">
                首页的四步引导可以随时重新打开。它按库里真实的数据判断进度，不会替你打勾。
              </p>
              <button class="btn btn--sm" @click="resetOnboarding">重新显示上手引导</button>
            </div>
            <div class="block">
              <h2 class="block__title">快捷键</h2>
              <div class="keys">
                <div><kbd class="kbd">⌘K</kbd><span>命令面板 / 搜索资产</span></div>
                <div><kbd class="kbd">⌘N</kbd><span>新建创作</span></div>
                <div><kbd class="kbd">⌘I</kbd><span>导入资产</span></div>
                <div><kbd class="kbd">⌘⇧L</kbd><span>切换主题</span></div>
                <div><kbd class="kbd">⌘1–8</kbd><span>在八个主入口之间跳转</span></div>
              </div>
            </div>
          </template>
        </section>
      </div>
    </div>
  </div>
  <BaseModal :open="trailOpen" title="任务取证" subtitle="输入、检索、模型步骤与花费。" :width="780" @close="trailOpen = false">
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
          <div v-for="r in trailRetries" :key="r.id" class="card card--pad" style="padding: 10px 12px">
            <div class="row gap-2"><span class="mono">第 {{ r.attempt }} 次</span><span class="chip chip--plain">{{ r.previous_status }}</span><span class="spacer" /><span class="mono muted">{{ relativeTime(r.created_at) }}</span></div>
            <p v-if="r.previous_error" class="task__err" style="margin-top: 6px">{{ errorText(r.previous_error) }}</p>
          </div>
        </div>
        <p v-else class="muted" style="font-size: var(--text-xs)">还没有重试记录。</p>
      </div>
      <div v-for="r in trail.rounds" :key="r.round" class="section"><div class="section__head"><span class="section__title">第 {{ r.round }} 轮</span><span class="mono muted">{{ r.query_count }} 查询 · {{ r.new_count }} 新增</span></div><pre class="trace-json">{{ JSON.stringify(r.queries, null, 2) }}</pre></div>
    </div>
  </BaseModal>

  <BaseModal :open="skillOpen" title="运行 Skill" :width="620" @close="skillOpen = false">
    <div class="col gap-4">
      <div class="field"><label class="field__label">Skill</label><input v-model="skillForm.key" class="input mono" readonly /></div>
      <div class="field"><label class="field__label">Goal<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label><input v-model="skillForm.goal" class="input" /></div>
      <div class="field"><label class="field__label">版本</label><input v-model.number="skillForm.version" class="input" type="number" min="1" /></div>
      <div class="field"><label class="field__label">输入 JSON</label><textarea v-model="skillForm.input" class="textarea mono" rows="8" /></div>
    </div>
    <template #footer><button class="btn" @click="skillOpen = false">取消</button><button class="btn btn--primary" :disabled="skillRunBusy" @click="submitSkillRun">{{ skillRunBusy ? '执行中…' : '运行' }}</button></template>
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

  <BaseModal :open="skillRunOpen" title="Skill 运行结果" :width="720" @close="skillRunOpen = false">
    <div v-if="skillRunDetail" class="col gap-4">
      <div class="row gap-2"><span class="chip chip--plain">{{ skillRunDetail.skill_key }}</span><span class="chip" :class="skillRunDetail.status === 'SUCCEEDED' ? 'chip--ok' : 'chip--warn'">{{ skillRunDetail.status }}</span><span class="spacer" /><span class="mono muted">成本 {{ skillRunDetail.cost }} · {{ skillRunDetail.step_count }} 步</span></div>
      <pre class="trace-json">{{ JSON.stringify({ input: skillRunDetail.input, output: skillRunDetail.output, error: skillRunDetail.error, tool_calls: skillRunDetail.tool_calls }, null, 2) }}</pre>
    </div>
  </BaseModal>
</template>

<style scoped>
.settings {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: var(--s8);
  align-items: start;
}

.settings__nav {
  display: flex;
  flex-direction: column;
  gap: 1px;
  position: sticky;
  top: 0;
}

.settings__tab {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 9px;
  border-radius: var(--r-sm);
  font-size: var(--text-sm);
  color: var(--ink-3);
  text-align: left;
}

.settings__tab:hover {
  background: var(--surface-2);
  color: var(--ink);
}

.settings__tab.is-on {
  background: var(--surface-3);
  color: var(--ink);
  font-weight: 500;
}

.settings__tab.is-on svg {
  color: var(--accent);
}

.settings__body {
  min-width: 0;
}

.block {
  padding-bottom: var(--s6);
  margin-bottom: var(--s6);
  border-bottom: 1px solid var(--line);
}

.block:last-child {
  border-bottom: none;
}

.block__title {
  font-family: var(--font-display);
  font-size: var(--text-md);
  margin-bottom: 4px;
}

.block__sub {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.65;
  margin-bottom: var(--s4);
  max-width: 62ch;
}

.block__note {
  margin-top: var(--s4);
  font-size: var(--text-2xs);
  color: var(--muted);
  line-height: 1.65;
}

.block__note code {
  font-family: var(--font-mono);
  background: var(--surface-2);
  padding: 1px 4px;
  border-radius: 3px;
}

.theme-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s3);
  max-width: 520px;
}

.theme-card {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  padding: 8px;
  background: var(--surface);
  text-align: left;
  font-size: var(--text-xs);
}

.theme-card.is-on {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

.theme-card__preview {
  display: block;
  height: 78px;
  border-radius: var(--r-sm);
  margin-bottom: 8px;
  padding: 10px;
  border: 1px solid var(--line);
  position: relative;
  overflow: hidden;
}

.theme-card__preview--light {
  background: #f6f4ee;
}

.theme-card__preview--dark {
  background: #12100d;
  border-color: #2c2620;
}

.tp-rail {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 26%;
  background: rgba(120, 110, 95, 0.12);
  border-right: 1px solid rgba(120, 110, 95, 0.2);
}

.tp-line {
  display: block;
  height: 5px;
  width: 54%;
  margin-left: 34%;
  margin-bottom: 7px;
  border-radius: 2px;
  background: rgba(120, 110, 95, 0.32);
}

.tp-line:first-of-type {
  margin-top: 4px;
  height: 9px;
  width: 44%;
}

.tp-line--short {
  width: 38%;
}

.setting-row {
  display: flex;
  align-items: center;
  gap: var(--s4);
  padding: var(--s3) 0;
  border-top: 1px solid var(--line);
}

.setting-row__label {
  display: block;
  font-size: var(--text-sm);
}

.setting-row__hint {
  display: block;
  font-size: var(--text-2xs);
  color: var(--muted);
  margin-top: 2px;
}

.toggle {
  margin-left: auto;
  width: 34px;
  height: 19px;
  border-radius: var(--r-full);
  background: var(--surface-3);
  border: 1px solid var(--line-strong);
  padding: 2px;
  transition: background var(--t-fast);
}

.toggle span {
  display: block;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: var(--surface);
  box-shadow: var(--shadow-1);
  transition: transform var(--t-fast);
}

.toggle.is-on {
  background: var(--accent);
  border-color: var(--accent);
}

.toggle.is-on span {
  transform: translateX(15px);
  background: #fff;
}

.kv-row {
  display: flex;
  gap: var(--s4);
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-sm);
}

.kv-row__k {
  width: 92px;
  flex: none;
  color: var(--muted);
  font-size: var(--text-xs);
}

.kv-row__v {
  color: var(--ink-2);
  word-break: break-all;
}

.todo {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.todo li {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.todo svg {
  color: var(--muted);
}

.members {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}

.member {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: 10px var(--s4);
  border-bottom: 1px solid var(--line);
}

.member:last-child {
  border-bottom: none;
}

.member__name {
  display: block;
  font-size: var(--text-sm);
}

.member__mail {
  display: block;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.tasks {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}

.task {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: 10px var(--s4);
  border-bottom: 1px solid var(--line);
}

.task:last-child {
  border-bottom: none;
}

.task__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--muted);
  flex: none;
}

.task__dot.is-running { background: var(--info); }
.task__dot.is-succeeded { background: var(--ok); }
.task__dot.is-failed { background: var(--bad); }

.task__kind {
  display: block;
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.task__meta {
  display: block;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.task__err {
  display: block;
  font-size: var(--text-2xs);
  color: var(--bad);
}

.keys {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px 24px;
  max-width: 560px;
}

.keys > div {
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.spin {
  animation: spin 900ms linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}


.invite-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: var(--s4);
  margin-bottom: var(--s4);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}

.invite-link {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 7px 9px;
  border-radius: var(--r-sm);
  background: var(--surface);
  border: 1px solid var(--line);
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.invite-link .truncate {
  flex: 1;
  min-width: 0;
}

.member-role {
  width: 96px;
  height: 28px;
  padding-top: 0;
  padding-bottom: 0;
}

.invite-list {
  margin-top: var(--s5);
  padding-top: var(--s4);
  border-top: 1px solid var(--line);
}

.invite-row {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-xs);
}

.link--danger {
  color: var(--bad);
}

.registry {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.registry-card {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.registry-card p {
  margin: 7px 0 0;
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--ink-2);
}

.registry-meta {
  display: block;
  margin-top: 7px;
  font-family: var(--font-mono);
  font-size: var(--text-2xs);
  color: var(--muted);
}

.create-row {
  display: flex;
  align-items: center;
  gap: var(--s2);
}



.permission-box {
  margin-top: var(--s5);
  padding-top: var(--s4);
  border-top: 1px solid var(--line);
}



.queue-card {
  display: flex;
  align-items: center;
  gap: var(--s4);
  padding: 10px 12px;
  margin-bottom: var(--s3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.queue-card > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.queue-card span {
  font-size: var(--text-sm);
}

.queue-card em {
  font-style: normal;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.trace-json {
  white-space: pre-wrap;
  font-family: var(--font-mono);
  font-size: var(--text-2xs);
  line-height: 1.55;
  color: var(--ink-2);
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  padding: 10px;
  max-height: 300px;
  overflow: auto;
}

.session-row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
  background: var(--surface);
}

.session-row strong {
  display: block;
  font-size: var(--text-xs);
}

.session-row .mono {
  display: block;
  margin-top: 2px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.session-row.is-current {
  border-color: color-mix(in srgb, var(--accent) 35%, var(--line));
}

.sessions {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}

</style>
