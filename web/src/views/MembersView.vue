<script setup lang="ts">
/** 成员与邀请。
 *
 * 这个页面有两个「不能重新读出来」的东西，界面上必须讲清楚，否则用户会以为
 * 功能坏了：
 *   1. 邀请链接只在创建时出现一次（库里只存哈希），关掉就没了，要发就重发。
 *   2. 密码与登录设备同理，只显示状态不显示凭据。
 */
import { Copy, Loader2, MailPlus, UserMinus, Users } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { membersApi } from '@/api'
import { errorMessage } from '@/api/client'
import type { Invite, Member } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const route = useRoute()
const auth = useAuthStore()
const toast = useToastStore()

const wsId = computed(() => String(route.params.wsId ?? ''))
const canManage = computed(() => auth.can(wsId.value, 'member:invite'))
const isOwner = computed(() => auth.roleOf(wsId.value) === 'OWNER')

const members = ref<Member[]>([])
const invites = ref<Invite[]>([])
const loading = ref(true)
const error = ref('')

const email = ref('')
const role = ref<'ADMIN' | 'EDITOR' | 'VIEWER'>('EDITOR')
const inviting = ref(false)
const createdLink = ref('')

const ROLE_LABEL: Record<string, string> = {
  OWNER: '所有者',
  ADMIN: '管理员',
  EDITOR: '编辑',
  VIEWER: '只读',
}

const ROLE_HINT: Record<string, string> = {
  OWNER: '管人和配置，可删除工作区',
  ADMIN: '管内容与成员，不能删工作区',
  EDITOR: '写内容、建选题，不能审批',
  VIEWER: '只能看，不能改',
}

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [list, pending] = await Promise.all([
      membersApi.list(wsId.value),
      canManage.value ? membersApi.invites(wsId.value) : Promise.resolve([]),
    ])
    members.value = list
    invites.value = pending
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

onMounted(load)

async function changeRole(member: Member, next: string): Promise<void> {
  if (next === member.role) return
  try {
    await membersApi.updateRole(wsId.value, member.user_id, next)
    toast.push(`${member.display_name} 现在是${ROLE_LABEL[next] ?? next}`, 'success')
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
    await load()
  }
}

async function remove(member: Member): Promise<void> {
  try {
    await membersApi.remove(wsId.value, member.user_id)
    toast.push(`已移除 ${member.display_name}`, 'success')
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function transfer(member: Member): Promise<void> {
  try {
    await membersApi.transfer(wsId.value, member.user_id)
    toast.push('所有权已转让，你现在的角色是管理员', 'success')
    await auth.refresh()
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function createInvite(): Promise<void> {
  const target = email.value.trim()
  if (!target || inviting.value) return
  inviting.value = true
  createdLink.value = ''
  try {
    const result = await membersApi.invite(wsId.value, target, role.value)
    createdLink.value = result.link
    email.value = ''
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    inviting.value = false
  }
}

async function copyLink(): Promise<void> {
  try {
    await navigator.clipboard.writeText(createdLink.value)
    toast.push('链接已复制', 'success')
  } catch {
    toast.push('复制失败，请手动选中链接', 'error')
  }
}

async function revoke(invite: Invite): Promise<void> {
  try {
    await membersApi.revoke(wsId.value, invite.id)
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}
</script>

<template>
  <div class="mx-auto max-w-[860px] px-8 py-10">
    <div class="mb-8 flex items-start justify-between gap-6">
      <div>
        <p class="eyebrow mb-3">工作区</p>
        <h1 class="display text-[27px] leading-snug">谁在写。</h1>
        <p class="mt-3 text-[13.5px] leading-relaxed text-ink-2">
          角色决定能做什么，不只是能不能看见。编辑可以写、管理员可以审、只读只能看。
        </p>
      </div>
      <div class="flex items-center gap-1.5 rounded-full bg-paper-2 px-3 py-1.5 text-[12px] text-muted">
        <Users :size="13" /> {{ members.length }} 人
      </div>
    </div>

    <p v-if="error" class="surface mb-6 px-4 py-3 text-[13px] text-bad">{{ error }}</p>

    <div v-if="loading" class="flex items-center gap-2 text-[13px] text-muted">
      <Loader2 :size="14" class="animate-spin" /> 正在读取成员…
    </div>

    <template v-else>
      <div class="surface overflow-hidden">
        <div
          class="grid grid-cols-[1fr_150px_88px] items-center gap-3 border-b border-line-soft px-5 py-3 text-[11px] tracking-wide text-muted uppercase"
        >
          <span>成员</span>
          <span>角色</span>
          <span />
        </div>

        <div
          v-for="member in members"
          :key="member.user_id"
          class="grid grid-cols-[1fr_150px_88px] items-center gap-3 border-b border-line-soft px-5 py-3.5 last:border-0"
        >
          <div class="flex min-w-0 items-center gap-2.5">
            <span
              class="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-paper text-[11.5px] text-ink-2"
            >
              {{ member.display_name.slice(0, 1).toUpperCase() }}
            </span>
            <span class="min-w-0">
              <span class="block truncate text-[13px] text-ink">
                {{ member.display_name }}
                <span v-if="member.user_id === auth.user?.id" class="text-[11px] text-muted">· 你</span>
              </span>
              <span class="block truncate text-[11.5px] text-muted">{{ member.email }}</span>
            </span>
          </div>

          <div>
            <select
              v-if="canManage && member.role !== 'OWNER'"
              :value="member.role"
              class="w-full rounded-md border border-line-soft bg-paper px-2 py-1.5 text-[12.5px] outline-none focus:border-accent"
              @change="changeRole(member, ($event.target as HTMLSelectElement).value)"
            >
              <option value="ADMIN">管理员</option>
              <option value="EDITOR">编辑</option>
              <option value="VIEWER">只读</option>
            </select>
            <span v-else class="text-[12.5px] text-ink-2">
              {{ ROLE_LABEL[member.role] ?? member.role }}
            </span>
            <span class="mt-0.5 block text-[10.5px] text-muted">
              {{ ROLE_HINT[member.role] }}
            </span>
          </div>

          <div class="flex justify-end">
            <button
              v-if="canManage && member.role !== 'OWNER' && member.user_id !== auth.user?.id"
              class="rounded p-1.5 text-muted transition hover:bg-bad-soft hover:text-bad"
              title="移除成员"
              @click="remove(member)"
            >
              <UserMinus :size="14" />
            </button>
            <button
              v-else-if="isOwner && member.role !== 'OWNER'"
              class="text-[11.5px] text-muted transition hover:text-ink"
              title="把所有者转给这个人，自己降为管理员"
              @click="transfer(member)"
            >
              转让
            </button>
          </div>
        </div>
      </div>

      <template v-if="canManage">
        <div class="mt-9">
          <p class="eyebrow mb-3">邀请</p>
          <h2 class="display text-[20px]">发一张邀请链接。</h2>
          <p class="mt-2 mb-4 text-[12.5px] leading-relaxed text-muted">
            链接七天有效，且只对填写的邮箱生效。只能发 <span class="text-ink-2">ADMIN / EDITOR / VIEWER</span>
            三种角色 —— 所有权转让是单独动作，不该和邀请共用一个下拉框。
          </p>

          <form class="surface flex flex-wrap items-center gap-2 p-2" @submit.prevent="createInvite">
            <input
              v-model="email"
              type="email"
              placeholder="对方邮箱"
              class="min-w-[200px] flex-1 bg-transparent px-3 py-2 text-[13.5px] outline-none placeholder:text-[#b3ab9e]"
            />
            <select
              v-model="role"
              class="rounded-md border border-line-soft bg-paper px-2 py-1.5 text-[12.5px] outline-none focus:border-accent"
            >
              <option value="EDITOR">编辑</option>
              <option value="ADMIN">管理员</option>
              <option value="VIEWER">只读</option>
            </select>
            <button type="submit" class="btn-primary" :disabled="inviting || !email.trim()">
              <Loader2 v-if="inviting" :size="14" class="animate-spin" />
              <template v-else><MailPlus :size="14" /> 生成链接</template>
            </button>
          </form>

          <div v-if="createdLink" class="mt-3 rounded-lg bg-ok-soft px-4 py-3">
            <p class="text-[12px] text-ok">链接只显示这一次，关掉就取不回来了。</p>
            <div class="mt-2 flex items-center gap-2">
              <input
                :value="createdLink"
                readonly
                class="min-w-0 flex-1 rounded border border-line-soft bg-white/60 px-2 py-1.5 text-[11.5px] text-ink-2"
              />
              <button class="btn-ghost" @click="copyLink"><Copy :size="13" /> 复制</button>
            </div>
          </div>

          <div v-if="invites.length" class="mt-5">
            <div class="mb-2 text-[11px] tracking-wide text-muted uppercase">待接受</div>
            <div
              v-for="invite in invites"
              :key="invite.id"
              class="flex items-center justify-between border-b border-line-soft py-2.5 last:border-0"
            >
              <div class="min-w-0">
                <span class="block truncate text-[12.5px] text-ink-2">{{ invite.email }}</span>
                <span class="text-[11px] text-muted">
                  {{ ROLE_LABEL[invite.role] ?? invite.role }} ·
                  {{ new Date(invite.expires_at).toLocaleDateString() }} 过期
                </span>
              </div>
              <button class="text-[12px] text-muted transition hover:text-bad" @click="revoke(invite)">
                撤销
              </button>
            </div>
          </div>
        </div>
      </template>
    </template>
  </div>
</template>
