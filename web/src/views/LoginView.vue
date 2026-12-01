<script setup lang="ts">
/** 登录 / 注册 / 忘记密码。
 *
 * 三态放在同一页而不是三个路由：它们之间是「换个方式问同一件事」，
 * 页面切换会让用户重新找输入框。只有「重置密码」是从邮件链接进来的独立页面。
 *
 * 表单只做「能挡住无效提交」的校验（邮箱格式、密码长度）；强度规则的真相
 * 在后端，重复实现一遍只会出现「前端说行、后端说不行」。
 */
import { ArrowRight, Github, Loader2, Mail } from 'lucide-vue-next'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '@/api'
import { errorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useWorkspaceStore } from '@/stores/workspace'

type Mode = 'login' | 'register' | 'forgot'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const ws = useWorkspaceStore()

const mode = ref<Mode>('login')
const busy = ref(false)
const error = ref('')
const notice = ref('')
const githubEnabled = ref(false)

const form = reactive({
  email: '',
  password: '',
  display_name: '',
  remember: true,
})

const next = computed(() => {
  const value = route.query.next
  return typeof value === 'string' && value.startsWith('/') ? value : '/'
})

const submitLabel = computed(() => {
  if (mode.value === 'register') return '创建账号'
  if (mode.value === 'forgot') return '发送重置邮件'
  return '登录'
})

const canSubmit = computed(() => {
  if (!form.email.includes('@')) return false
  if (mode.value === 'forgot') return true
  if (mode.value === 'register' && !form.display_name.trim()) return false
  return form.password.length >= 1
})

onMounted(async () => {
  if (route.query.error) {
    error.value = oauthErrorText(String(route.query.error))
  }
  try {
    const providers = await authApi.providers()
    githubEnabled.value = providers.github
  } catch {
    // 读不到就不显示第三方入口：少一个按钮比多一个坏按钮好。
  }
})

function oauthErrorText(code: string): string {
  switch (code) {
    case 'oauth_state':
      return '登录状态已失效，请重新点击 GitHub 登录'
    case 'oauth_cancelled':
      return '已取消 GitHub 授权'
    case 'oauth_failed':
      return 'GitHub 登录失败，请稍后重试'
    case 'oauth_disabled':
      return '当前环境未启用 GitHub 登录'
    default:
      return '第三方登录未完成，请重试'
  }
}

function switchMode(target: Mode): void {
  mode.value = target
  error.value = ''
  notice.value = ''
}

async function submit(): Promise<void> {
  if (busy.value || !canSubmit.value) return
  busy.value = true
  error.value = ''
  notice.value = ''

  try {
    if (mode.value === 'forgot') {
      await authApi.forgotPassword(form.email.trim())
      // 不区分「邮箱存在」与「不存在」：这是账号枚举的主要入口。
      notice.value = '如果这个邮箱注册过，重置邮件已经发出，请查收（开发环境可看 /api/v1/dev/mailbox）。'
      return
    }

    if (mode.value === 'register') {
      await auth.register({
        email: form.email.trim(),
        password: form.password,
        display_name: form.display_name.trim(),
      })
    } else {
      await auth.login(form.email.trim(), form.password, form.remember)
    }

    // 登录态变了，工作区列表必须重读；否则守卫会拿上一个账号的租户做跳转。
    await ws.refresh()
    await router.replace(next.value)
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

function useGithub(): void {
  authApi.githubLogin()
}
</script>

<template>
  <div class="grid min-h-full place-items-center px-6 py-14">
    <div class="w-full max-w-[430px] animate-rise">
      <div class="mb-9 flex items-center gap-2.5">
        <span class="display text-[26px] tracking-[0.2em]">XING</span>
        <span class="h-1.5 w-1.5 rounded-full bg-accent" />
      </div>

      <p class="eyebrow mb-3">
        {{ mode === 'register' ? 'Step 01 / 账号' : mode === 'forgot' ? '找回密码' : '欢迎回来' }}
      </p>
      <h1 class="display text-[27px] leading-snug">
        {{ mode === 'register' ? '先有一个属于自己的账号。' : '继续写你的下一篇。' }}
      </h1>
      <p class="mt-3 mb-7 text-[13.5px] leading-relaxed text-ink-2">
        {{
          mode === 'register'
            ? '注册后会自动为你建一个工作区。选题、素材、成稿都挂在它下面。'
            : mode === 'forgot'
              ? '填入注册邮箱，我们会发一条重置链接。链接一小时有效。'
              : '账号是跨工作区的：同一份身份，可以在不同品牌下写东西。'
        }}
      </p>

      <form class="surface p-5" @submit.prevent="submit">
        <label class="block text-[12px] text-muted">邮箱</label>
        <input
          v-model="form.email"
          type="email"
          autocomplete="email"
          placeholder="you@example.com"
          class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2.5 text-[13.5px] outline-none focus:border-accent"
        />

        <template v-if="mode === 'register'">
          <label class="mt-4 block text-[12px] text-muted">显示名</label>
          <input
            v-model="form.display_name"
            maxlength="100"
            placeholder="别人怎么称呼你"
            class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2.5 text-[13.5px] outline-none focus:border-accent"
          />
        </template>

        <template v-if="mode !== 'forgot'">
          <label class="mt-4 block text-[12px] text-muted">密码</label>
          <input
            v-model="form.password"
            type="password"
            :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
            :placeholder="mode === 'register' ? '至少 10 位，不要全是数字' : '你的密码'"
            class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2.5 text-[13.5px] outline-none focus:border-accent"
          />
        </template>

        <div v-if="mode === 'login'" class="mt-3 flex items-center justify-between">
          <label class="flex items-center gap-1.5 text-[12px] text-ink-2">
            <input v-model="form.remember" type="checkbox" class="accent-accent" />
            记住我（30 天）
          </label>
          <button type="button" class="text-[12px] text-muted hover:text-ink" @click="switchMode('forgot')">
            忘记密码？
          </button>
        </div>

        <p v-if="error" class="mt-4 rounded-lg bg-bad-soft px-3 py-2 text-[12.5px] text-bad">
          {{ error }}
        </p>
        <p v-if="notice" class="mt-4 rounded-lg bg-ok-soft px-3 py-2 text-[12.5px] text-ok">
          {{ notice }}
        </p>

        <button type="submit" class="btn-primary mt-5 w-full justify-center" :disabled="busy || !canSubmit">
          <Loader2 v-if="busy" :size="14" class="animate-spin" />
          <template v-else>
            {{ submitLabel }} <ArrowRight :size="14" />
          </template>
        </button>

        <template v-if="mode === 'login' && githubEnabled">
          <div class="my-4 flex items-center gap-3 text-[11px] text-muted">
            <span class="h-px flex-1 bg-line-soft" /> 或 <span class="h-px flex-1 bg-line-soft" />
          </div>
          <button type="button" class="btn-ghost w-full justify-center" @click="useGithub">
            <Github :size="15" /> 使用 GitHub 继续
          </button>
        </template>
      </form>

      <div class="mt-5 text-[12.5px] text-muted">
        <template v-if="mode === 'login'">
          还没有账号？
          <button class="text-ink underline-offset-2 hover:underline" @click="switchMode('register')">
            注册
          </button>
        </template>
        <template v-else>
          已经有账号？
          <button class="text-ink underline-offset-2 hover:underline" @click="switchMode('login')">
            返回登录
          </button>
        </template>
      </div>

      <p v-if="mode === 'register'" class="mt-6 flex items-start gap-1.5 text-[11.5px] leading-relaxed text-muted">
        <Mail :size="12" class="mt-0.5 shrink-0" />
        注册后会发一封验证邮件。未验证也能用，但邀请成员等功能会提示先验证。
      </p>
    </div>
  </div>
</template>
