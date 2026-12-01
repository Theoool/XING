<script setup lang="ts">
/** 账号设置。
 *
 * 这一页刻意不属于任何工作区：改密码、看设备、验证邮箱讲的是「账号是谁」，
 * 与租户无关。所以路由没有 wsId 段，侧栏仍然显示 —— 那是导航，不是作用域。
 *
 * 三块内容都是「写操作 + 立刻可见的后果」，所以每块各自持自己的提交状态：
 * 保存显示名不应该让密码表单的按钮跟着转圈。
 */
import { KeyRound, Loader2, MailCheck, MonitorSmartphone, ShieldCheck } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'

import { authApi } from '@/api'
import { errorMessage } from '@/api/client'
import type { AuthSession } from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const auth = useAuthStore()
const toast = useToastStore()

const displayName = ref('')
const savingName = ref(false)

const currentPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const savingPassword = ref(false)

const sessions = ref<AuthSession[]>([])
const loadingSessions = ref(true)
const resending = ref(false)

const mismatch = computed(
  () => confirmPassword.value.length > 0 && confirmPassword.value !== newPassword.value,
)
const canSavePassword = computed(
  () =>
    newPassword.value.length >= 10 &&
    newPassword.value === confirmPassword.value &&
    !savingPassword.value,
)

/** UA 原始串很长，列表里只需要能区分「这是哪台设备」。 */
function deviceLabel(ua: string | null): string {
  if (!ua) return '未知设备'
  const browser = /Edg\//.test(ua)
    ? 'Edge'
    : /Chrome\//.test(ua) && !/Chromium/.test(ua)
      ? 'Chrome'
      : /Safari\//.test(ua) && !/Chrome/.test(ua)
        ? 'Safari'
        : /Firefox\//.test(ua)
          ? 'Firefox'
          : /curl\//.test(ua)
            ? 'curl'
            : '浏览器'
  const system = /Windows/.test(ua)
    ? 'Windows'
    : /Macintosh|Mac OS X/.test(ua)
      ? 'macOS'
      : /Android/.test(ua)
        ? 'Android'
        : /iPhone|iPad/.test(ua)
          ? 'iOS'
          : /Linux/.test(ua)
            ? 'Linux'
            : ''
  return system ? `${browser} · ${system}` : browser
}

function when(iso: string): string {
  return new Date(iso).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

async function loadSessions(): Promise<void> {
  loadingSessions.value = true
  try {
    sessions.value = await auth.sessions()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    loadingSessions.value = false
  }
}

onMounted(() => {
  displayName.value = auth.user?.display_name ?? ''
  void loadSessions()
})

async function saveName(): Promise<void> {
  const name = displayName.value.trim()
  if (!name || savingName.value) return
  savingName.value = true
  try {
    await auth.updateProfile({ display_name: name })
    toast.push('已保存', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    savingName.value = false
  }
}

async function savePassword(): Promise<void> {
  if (!canSavePassword.value) return
  savingPassword.value = true
  try {
    // GitHub 账号没有密码，此时 current_password 传 null；服务端只在
    // password_hash 存在时才要求旧密码。
    await auth.changePassword(currentPassword.value || null, newPassword.value)
    currentPassword.value = ''
    newPassword.value = ''
    confirmPassword.value = ''
    toast.push('密码已更新，其他设备已退出登录', 'success')
    await loadSessions()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    savingPassword.value = false
  }
}

async function revoke(session: AuthSession): Promise<void> {
  try {
    await auth.revokeSession(session.id)
    toast.push('已退出该设备', 'success')
    await loadSessions()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function resend(): Promise<void> {
  resending.value = true
  try {
    await authApi.resendVerification()
    toast.push('验证邮件已发出，请查收', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    resending.value = false
  }
}
</script>

<template>
  <div class="mx-auto max-w-[760px] px-8 py-10">
    <div class="mb-8">
      <p class="eyebrow mb-3">账号</p>
      <h1 class="display text-[27px] leading-snug">你是谁，以及谁能进来。</h1>
      <p class="mt-3 text-[13.5px] leading-relaxed text-ink-2">
        这些设置跨工作区生效。工作区里的角色由工作区管理，不在这里改。
      </p>
    </div>

    <!-- 个人资料 -->
    <section class="mb-9">
      <h2 class="mb-1 text-[13px] text-ink">个人资料</h2>
      <p class="mb-3 text-[12px] text-muted">显示名出现在成员列表和所有内容署名上。</p>

      <div class="surface p-5">
        <div class="flex items-center gap-3 border-b border-line-soft pb-4">
          <span
            class="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-paper-2 text-[13px] text-ink-2"
          >
            {{ (auth.user?.display_name ?? '?').slice(0, 1).toUpperCase() }}
          </span>
          <div class="min-w-0 flex-1">
            <p class="truncate text-[13px] text-ink">{{ auth.user?.email }}</p>
            <p class="mt-0.5 flex items-center gap-1.5 text-[11.5px]">
              <template v-if="auth.verified">
                <ShieldCheck :size="12" class="text-ok" />
                <span class="text-ok">邮箱已验证</span>
              </template>
              <template v-else>
                <MailCheck :size="12" class="text-muted" />
                <span class="text-muted">邮箱未验证</span>
                <button
                  class="ml-1 text-ink-2 underline-offset-2 transition hover:text-ink hover:underline disabled:opacity-50"
                  :disabled="resending"
                  @click="resend"
                >
                  {{ resending ? '发送中…' : '发送验证邮件' }}
                </button>
              </template>
            </p>
          </div>
        </div>

        <form class="mt-4" @submit.prevent="saveName">
          <label class="block text-[12px] text-muted">显示名</label>
          <div class="mt-1.5 flex items-center gap-2">
            <input
              v-model="displayName"
              maxlength="100"
              class="min-w-0 flex-1 rounded-lg border border-line-soft bg-paper px-3 py-2 text-[13px] outline-none focus:border-accent"
            />
            <button
              type="submit"
              class="btn-primary"
              :disabled="savingName || !displayName.trim() || displayName.trim() === auth.user?.display_name"
            >
              <Loader2 v-if="savingName" :size="13" class="animate-spin" />
              <template v-else>保存</template>
            </button>
          </div>
        </form>
      </div>
    </section>

    <!-- 密码 -->
    <section class="mb-9">
      <h2 class="mb-1 flex items-center gap-1.5 text-[13px] text-ink">
        <KeyRound :size="13" class="text-muted" /> 密码
      </h2>
      <p class="mb-3 text-[12px] text-muted">
        改完会踢掉其他设备上的登录，当前这台保留。GitHub 登录的账号第一次设密码可以不填旧密码。
      </p>

      <form class="surface p-5" @submit.prevent="savePassword">
        <label class="block text-[12px] text-muted">当前密码</label>
        <input
          v-model="currentPassword"
          type="password"
          autocomplete="current-password"
          placeholder="没设过密码就留空"
          class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2 text-[13px] outline-none focus:border-accent"
        />

        <label class="mt-3.5 block text-[12px] text-muted">新密码</label>
        <input
          v-model="newPassword"
          type="password"
          autocomplete="new-password"
          placeholder="至少 10 位，不要全是数字"
          class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2 text-[13px] outline-none focus:border-accent"
        />

        <label class="mt-3.5 block text-[12px] text-muted">再输一次</label>
        <input
          v-model="confirmPassword"
          type="password"
          autocomplete="new-password"
          class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2 text-[13px] outline-none focus:border-accent"
        />
        <p v-if="mismatch" class="mt-2 text-[11.5px] text-bad">两次输入不一致</p>

        <button type="submit" class="btn-primary mt-4 justify-center" :disabled="!canSavePassword">
          <Loader2 v-if="savingPassword" :size="13" class="animate-spin" />
          <template v-else>更新密码</template>
        </button>
      </form>
    </section>

    <!-- 设备 -->
    <section>
      <h2 class="mb-1 flex items-center gap-1.5 text-[13px] text-ink">
        <MonitorSmartphone :size="13" class="text-muted" /> 登录设备
      </h2>
      <p class="mb-3 text-[12px] text-muted">
        我们只存会话的哈希，所以这里能看到设备，但看不到凭据本身。
      </p>

      <div v-if="loadingSessions" class="flex items-center gap-2 text-[12.5px] text-muted">
        <Loader2 :size="13" class="animate-spin" /> 正在读取…
      </div>

      <div v-else class="surface divide-y divide-line-soft">
        <div
          v-for="session in sessions"
          :key="session.id"
          class="flex items-center gap-3 px-5 py-3.5"
        >
          <div class="min-w-0 flex-1">
            <p class="flex items-center gap-2 text-[13px] text-ink">
              {{ deviceLabel(session.user_agent) }}
              <span
                v-if="session.current"
                class="rounded-full bg-ok-soft px-2 py-0.5 text-[10.5px] text-ok"
              >
                当前设备
              </span>
              <span
                v-else
                class="rounded-full bg-paper-2 px-2 py-0.5 text-[10.5px] text-muted"
              >
                {{ session.auth_method === 'github' ? 'GitHub' : '密码' }}
              </span>
            </p>
            <p class="mt-0.5 text-[11.5px] text-muted">
              {{ session.ip ?? '未知 IP' }} · 最近活动 {{ when(session.last_seen_at) }}
            </p>
          </div>
          <button
            v-if="!session.current"
            class="shrink-0 text-[12px] text-muted transition hover:text-bad"
            @click="revoke(session)"
          >
            退出
          </button>
        </div>

        <div v-if="!sessions.length" class="px-5 py-6 text-center text-[12.5px] text-muted">
          没有其他登录记录。
        </div>
      </div>
    </section>
  </div>
</template>
