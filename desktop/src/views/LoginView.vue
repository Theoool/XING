<script setup lang="ts">
import { ArrowRight, Eye, EyeOff, Loader2, ShieldCheck } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { forgotPassword, getAuthProviders, resetPassword, verifyEmail, type AuthProviders } from '@/api/account'
import { useAppStore } from '@/stores/app'

const app = useAppStore()

type Mode = 'login' | 'register' | 'forgot' | 'reset' | 'verify'
const mode = ref<Mode>('login')
const email = ref('designer@xing-demo.com')
const password = ref('XingDemo2026')
const name = ref('')
const workspace = ref('')
const remember = ref(true)
const showPwd = ref(false)
const busy = ref(false)
const error = ref('')
const token = ref('')
const providers = ref<AuthProviders>({ password: true, github: false })
const route = useRoute()

const apiBase = computed(() => app.appInfo?.apiBase ?? window.location.origin)

const heading = computed(() => {
  if (mode.value === 'login') return '登录'
  if (mode.value === 'register') return '注册'
  if (mode.value === 'forgot') return '找回密码'
  if (mode.value === 'reset') return '设置新密码'
  return '验证邮箱'
})
const description = computed(() => {
  if (mode.value === 'register') return '创建后会自动进入你的工作区。'
  if (mode.value === 'forgot') return '我们会把重置链接发到你的邮箱。'
  if (mode.value === 'reset' || mode.value === 'verify') return '粘贴邮件中的验证码。'
  return ''
})

async function submit() {
  error.value = ''
  busy.value = true
  try {
    if (mode.value === 'login') {
      if (!email.value.trim() || !password.value) throw new Error('邮箱和密码都要填')
      await app.login(email.value.trim(), password.value, remember.value)
    } else if (mode.value === 'register') {
      if (!email.value.trim() || !password.value) throw new Error('邮箱和密码都要填')
      await app.register({
        email: email.value.trim(),
        password: password.value,
        display_name: name.value.trim() || email.value.split('@')[0],
        workspace_name: workspace.value.trim() || undefined,
      })
    } else if (mode.value === 'forgot') {
      if (!email.value.trim()) throw new Error('先填邮箱')
      await forgotPassword(email.value.trim())
      app.toast('重置邮件已发送', 'ok')
      mode.value = 'login'
    } else if (mode.value === 'reset') {
      if (!token.value.trim() || !password.value) throw new Error('验证码和新密码都要填')
      await resetPassword(token.value.trim(), password.value)
      app.toast('密码已重置，请登录', 'ok')
      mode.value = 'login'
    } else {
      if (!token.value.trim()) throw new Error('填写邮箱验证码')
      await verifyEmail(token.value.trim())
      app.toast('邮箱已验证', 'ok')
      mode.value = 'login'
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '操作失败'
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  providers.value = await getAuthProviders().catch(() => ({ password: true, github: false }))
})

watch(
  () => [route.query.reset, route.query.verify, route.query.forgot],
  () => {
    if (typeof route.query.reset === 'string') { token.value = route.query.reset; mode.value = 'reset' }
    else if (typeof route.query.verify === 'string') { token.value = route.query.verify; mode.value = 'verify' }
    else if (route.query.forgot === '1') mode.value = 'forgot'
  },
  { immediate: true },
)

async function githubLogin() {
  if (busy.value) return
  error.value = ''
  busy.value = true
  try {
    if (app.isDesktop) {
      const start = window.xing?.oauth?.github
      if (!start) throw new Error('桌面端 GitHub 登录桥接不可用')
      const { ticket } = await start()
      await app.loginWithGithubDesktop(ticket)
    } else {
      window.open(`${apiBase.value}/api/v1/auth/oauth/github/start`, '_blank')
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'GitHub 登录失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="auth">
    <section class="auth__form-wrap">
      <div class="auth__form">
        <div class="auth__brandline">
          <div class="brand__mark">星</div>
          <div class="col" style="gap: 0">
            <span class="brand__name">XING</span>
            <span class="brand__sub">内容工作台</span>
          </div>
        </div>

        <div class="auth__head">
          <h1 class="display auth__title">{{ heading }}</h1>
          <p v-if="description" class="muted auth__desc">{{ description }}</p>
        </div>

        <form class="col gap-4" @submit.prevent="submit">
          <div v-if="mode === 'register'" class="field">
            <label class="field__label">你的名字</label>
            <input v-model="name" class="input" placeholder="林深" autocomplete="name" />
          </div>

          <div v-if="mode === 'login' || mode === 'register' || mode === 'forgot'" class="field">
            <label class="field__label">邮箱</label>
            <input v-model="email" class="input" type="email" placeholder="you@example.com" autocomplete="email" />
          </div>

          <div v-if="mode === 'reset' || mode === 'verify'" class="field">
            <label class="field__label">验证码</label>
            <input v-model="token" class="input mono" placeholder="粘贴邮件中的验证码" />
          </div>

          <div v-if="mode === 'login' || mode === 'register' || mode === 'reset'" class="field">
            <label class="field__label">{{ mode === 'reset' ? '新密码' : '密码' }}</label>
            <div class="pwd">
              <input
                v-model="password"
                class="input"
                :type="showPwd ? 'text' : 'password'"
                placeholder="至少 8 位"
                :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
              />
              <button type="button" class="pwd__toggle" :aria-label="showPwd ? '隐藏密码' : '显示密码'" @click="showPwd = !showPwd">
                <EyeOff v-if="showPwd" :size="14" />
                <Eye v-else :size="14" />
              </button>
            </div>
          </div>

          <div v-if="mode === 'register'" class="field">
            <label class="field__label">工作区名称<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label>
            <input v-model="workspace" class="input" placeholder="例如：晚风与算法" />
          </div>

          <div v-if="mode === 'login'" class="row" style="justify-content: space-between">
            <label class="row gap-2" style="font-size: var(--text-xs); color: var(--ink-3); cursor: pointer">
              <input v-model="remember" type="checkbox" style="accent-color: var(--accent)" />
              在这台设备上记住我
            </label>
            <button type="button" class="link" @click="mode = 'forgot'; error = ''">忘记密码</button>
          </div>

          <p v-if="error" class="auth__error">{{ error }}</p>

          <button class="btn btn--primary btn--lg btn--block" type="submit" :disabled="busy">
            <Loader2 v-if="busy" :size="15" class="spin" />
            <template v-else>
              {{ mode === 'login' ? '登录' : mode === 'register' ? '创建并进入' : mode === 'forgot' ? '发送重置邮件' : mode === 'reset' ? '设置新密码' : '验证邮箱' }}
              <ArrowRight :size="15" />
            </template>
          </button>
        </form>

        <div class="auth__switch">
          <template v-if="mode === 'login' || mode === 'register'">
            <span class="muted">{{ mode === 'login' ? '还没有账号？' : '已经有账号？' }}</span>
            <button class="link" @click="mode = mode === 'login' ? 'register' : 'login'; error = ''">
              {{ mode === 'login' ? '注册' : '直接登录' }}
            </button>
          </template>
          <template v-else>
            <span class="muted">想起密码了？</span>
            <button class="link" @click="mode = 'login'; error = ''">返回登录</button>
          </template>
        </div>

        <template v-if="mode === 'login' || mode === 'register'">
          <div class="auth__or"><span>或</span></div>
          <button v-if="providers.github" class="btn btn--block" :disabled="busy" @click="githubLogin">
            {{ busy ? '等待 GitHub 授权…' : 'GitHub 登录' }}
          </button>
          <button class="btn btn--block" @click="app.enterDemo()">
            <ShieldCheck :size="14" />
            试用演示数据
          </button>
        </template>
      </div>
    </section>
  </div>
</template>

<style scoped>
.auth {
  height: 100%;
  min-height: 0;
  display: grid;
  place-items: center;
  overflow-y: auto;
  padding: var(--s8);
  background: var(--paper);
}

.auth__form-wrap {
  width: 100%;
  display: flex;
  justify-content: center;
}

.auth__form {
  width: min(420px, 100%);
  display: flex;
  flex-direction: column;
  gap: var(--s5);
  padding: 30px;
  border: 1px solid var(--line);
  border-radius: var(--r-xl);
  background: var(--surface);
  box-shadow: var(--shadow-2);
}

.auth__brandline {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: var(--s4);
  border-bottom: 1px solid var(--line);
}

.auth__brandline .brand__name {
  color: var(--ink);
}

.auth__brandline .brand__sub {
  color: var(--muted);
}

.auth__head {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.auth__title {
  font-size: var(--text-2xl);
  letter-spacing: -0.02em;
}

.auth__desc {
  font-size: var(--text-sm);
  line-height: 1.55;
}

.auth__form .input {
  height: 40px;
  padding: 0 12px;
}

.auth__form .pwd .input {
  padding-right: 38px;
}

.auth__form .btn {
  height: 42px;
}

.auth__form .btn--primary {
  justify-content: center;
  gap: 8px;
}

.pwd {
  position: relative;
}

.pwd__toggle {
  position: absolute;
  right: 8px;
  top: 50%;
  transform: translateY(-50%);
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border-radius: var(--r-xs);
  color: var(--muted);
}

.pwd__toggle:hover {
  background: var(--surface-2);
  color: var(--ink-2);
}

.auth__error {
  padding: 9px 11px;
  border-radius: var(--r-sm);
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-xs);
  line-height: 1.55;
}

.auth__switch {
  display: flex;
  gap: 6px;
  justify-content: center;
  font-size: var(--text-xs);
}

.auth__or {
  display: flex;
  align-items: center;
  gap: var(--s3);
  color: var(--muted);
  font-size: var(--text-2xs);
}

.auth__or::before,
.auth__or::after {
  content: '';
  flex: 1;
  height: 1px;
  background: var(--line);
}

.link {
  color: var(--accent);
  font-size: var(--text-xs);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.spin {
  animation: spin 900ms linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}
</style>
