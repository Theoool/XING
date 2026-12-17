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
  if (mode.value === 'login') return ['欢迎回来', '回到你的资产']
  if (mode.value === 'register') return ['新建工作区', '先给自己一间屋子']
  if (mode.value === 'forgot') return ['找回密码', '把重置链接发到邮箱']
  if (mode.value === 'reset') return ['设置新密码', '粘贴邮件里的令牌']
  return ['验证邮箱', '粘贴验证令牌']
})
const description = computed(() => {
  if (mode.value === 'login') return '登录后，所有内容按工作区隔离，别人看不到。'
  if (mode.value === 'register') return '注册即创建一个工作区，之后可邀请成员。'
  if (mode.value === 'forgot') return '开发环境可在后端邮箱日志里取链接。'
  return '把邮件里的 token 粘贴到下面。'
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
      app.toast('重置邮件已发送（开发环境看后端邮箱日志）', 'ok')
      mode.value = 'login'
    } else if (mode.value === 'reset') {
      if (!token.value.trim() || !password.value) throw new Error('令牌和新密码都要填')
      await resetPassword(token.value.trim(), password.value)
      app.toast('密码已重置，请登录', 'ok')
      mode.value = 'login'
    } else {
      if (!token.value.trim()) throw new Error('先填验证令牌')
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
    <section class="auth__brand">
      <div class="auth__brand-top">
        <div class="brand__mark">星</div>
        <div class="col" style="gap: 0">
          <span class="brand__name">XING</span>
          <span class="brand__sub">内容工作台</span>
        </div>
      </div>

      <div class="auth__statement">
        <span class="eyebrow" style="color: var(--accent)">可托付的内容资产与创作平台</span>
        <h1 class="display auth__quote">
          让十年的东西<br />放得进来，<br />也用得出去。
        </h1>
        <p class="auth__desc">
          把散落的内容变成可检索、可引用的资产；从资产与热点的交集中找出值得写的选题；再生成多形态的内容。
        </p>
      </div>

      <ul class="auth__points">
        <li><span class="mono">T1</span><div><strong>不丢</strong>版本不可变，删除可恢复，整库可导出。</div></li>
        <li><span class="mono">T2</span><div><strong>不假</strong>每句结论带来源，引用可点回原文。</div></li>
        <li><span class="mono">T3</span><div><strong>不锁</strong>Markdown + manifest，离开平台也能读。</div></li>
      </ul>

      <div class="auth__foot mono">v{{ app.appInfo?.version ?? '0.1.0' }} · {{ app.isDesktop ? 'Desktop' : 'Web preview' }}</div>
    </section>

    <section class="auth__form-wrap">
      <div class="auth__form">
        <div class="auth__head">
          <span class="eyebrow">{{ heading[0] }}</span>
          <h2 class="display auth__title">{{ heading[1] }}</h2>
          <p class="muted" style="font-size: var(--text-sm); margin-top: 6px">{{ description }}</p>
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
            <label class="field__label">邮件令牌</label>
            <input v-model="token" class="input mono" placeholder="粘贴邮件里的 token" />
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
              {{ mode === 'login' ? '注册一个工作区' : '直接登录' }}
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
            用演示数据看看（不写入后端）
          </button>
        </template>

        <p class="auth__hint mono">
          后端 {{ apiBase }} · 会话通过 HttpOnly Cookie 维持
        </p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.auth {
  display: grid;
  grid-template-columns: minmax(360px, 0.92fr) minmax(400px, 1.08fr);
  height: 100%;
  min-height: 0;
  background: var(--surface);
}

.auth__brand {
  background: var(--invert-bg);
  color: var(--invert-fg);
  border-right: 1px solid var(--line);
  padding: var(--s10) var(--s10) var(--s8);
  display: flex;
  flex-direction: column;
  gap: var(--s8);
  position: relative;
  overflow: hidden;
}

.auth__brand::after {
  content: '';
  position: absolute;
  right: -120px;
  bottom: -160px;
  width: 420px;
  height: 420px;
  border-radius: 50%;
  background: radial-gradient(circle, var(--accent) 0%, transparent 65%);
  opacity: 0.3;
  pointer-events: none;
}

.auth__brand-top {
  display: flex;
  align-items: center;
  gap: 10px;
}

.auth__statement {
  margin-top: auto;
  display: flex;
  flex-direction: column;
  gap: var(--s4);
  max-width: 30ch;
}

.auth__quote {
  font-size: clamp(28px, 3vw, 40px);
  line-height: 1.32;
  letter-spacing: -0.02em;
}

.auth__desc {
  font-size: var(--text-sm);
  line-height: 1.8;
  color: color-mix(in srgb, var(--invert-fg) 68%, transparent);
  max-width: 34ch;
}

.auth__points {
  list-style: none;
  margin: 0;
  padding: var(--s5) 0 0;
  border-top: 1px solid color-mix(in srgb, var(--invert-line), transparent);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.auth__points li {
  display: flex;
  gap: 12px;
  font-size: var(--text-xs);
  line-height: 1.6;
  color: color-mix(in srgb, var(--invert-fg) 60%, transparent);
}

.auth__points .mono {
  color: var(--accent);
  padding-top: 1px;
}

.auth__points strong {
  color: var(--invert-fg);
  font-weight: 600;
  margin-right: 6px;
}

.auth__foot {
  font-size: 10px;
  color: color-mix(in srgb, var(--invert-fg) 35%, transparent);
}

.auth__form-wrap {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--s8);
  overflow-y: auto;
}

.auth__form {
  width: min(360px, 100%);
  display: flex;
  flex-direction: column;
  gap: var(--s5);
}

.auth__head {
  margin-bottom: var(--s2);
}

.auth__title {
  font-size: var(--text-2xl);
  margin-top: 8px;
}

.pwd {
  position: relative;
}

.pwd .input {
  padding-right: 34px;
}

.pwd__toggle {
  position: absolute;
  right: 6px;
  top: 50%;
  transform: translateY(-50%);
  width: 24px;
  height: 24px;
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
  font-size: var(--text-xs);
  color: var(--bad);
  background: var(--bad-soft);
  padding: 8px 10px;
  border-radius: var(--r-sm);
  line-height: 1.55;
}

.auth__switch {
  display: flex;
  gap: 6px;
  font-size: var(--text-xs);
  justify-content: center;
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

.auth__hint {
  text-align: center;
  color: var(--muted);
  font-size: 9.5px;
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

@media (max-width: 900px) {
  .auth {
    grid-template-columns: 1fr;
  }
  .auth__brand {
    display: none;
  }
}

/* ── v2 视觉与交互升级 ──────────────────────────────────────── */
.auth {
  grid-template-columns: minmax(380px, 0.96fr) minmax(420px, 1.04fr);
  background: var(--surface);
}

.auth__brand {
  isolation: isolate;
  background:
    radial-gradient(520px 520px at 96% 100%, rgb(240 124 91 / 0.28), transparent 66%),
    linear-gradient(158deg, var(--rail-bg-2) 0%, var(--rail-bg) 58%);
  color: var(--rail-fg);
  border-right: 1px solid var(--rail-line);
  padding: 42px 48px 34px;
  gap: 34px;
}

.auth__brand::before {
  content: '';
  position: absolute;
  inset: 0;
  z-index: -1;
  background-image: radial-gradient(rgb(255 248 236 / 0.09) 1px, transparent 1px);
  background-size: 22px 22px;
  -webkit-mask-image: linear-gradient(180deg, transparent 0%, #000 28%, transparent 88%);
  mask-image: linear-gradient(180deg, transparent 0%, #000 28%, transparent 88%);
  pointer-events: none;
}

.auth__brand::after {
  right: -160px;
  bottom: -190px;
  width: 520px;
  height: 520px;
  opacity: 0.26;
  filter: blur(6px);
}

.auth__brand-top { position: relative; z-index: 1; }

.auth__statement {
  position: relative;
  z-index: 1;
  gap: 16px;
  max-width: 32ch;
}

.auth__statement .eyebrow {
  color: var(--rail-accent);
  letter-spacing: 0.18em;
}

.auth__quote {
  font-size: clamp(32px, 3.3vw, 46px);
  font-weight: 600;
  line-height: 1.26;
  letter-spacing: -0.02em;
}

.auth__desc {
  font-size: var(--text-sm);
  line-height: 1.85;
  color: color-mix(in srgb, var(--rail-fg) 68%, transparent);
}

.auth__points {
  position: relative;
  z-index: 1;
  gap: 12px;
  border-top-color: var(--rail-line);
}

.auth__points li {
  font-size: var(--text-xs);
  color: color-mix(in srgb, var(--rail-fg) 60%, transparent);
  line-height: 1.65;
}

.auth__points strong { color: var(--rail-fg); }
.auth__points .mono { color: var(--rail-accent); }

.auth__foot {
  position: relative;
  z-index: 1;
  font-size: 10px;
  color: var(--rail-muted);
}

.auth__form-wrap {
  background:
    radial-gradient(680px 420px at 88% 0%, color-mix(in srgb, var(--accent) 7%, transparent), transparent 64%),
    var(--surface);
  padding: 36px;
}

.auth__form {
  width: min(400px, 100%);
  gap: 20px;
  padding: 30px 30px 24px;
  border: 1px solid var(--line);
  border-radius: var(--r-xl);
  background: color-mix(in srgb, var(--surface) 94%, transparent);
  box-shadow: 0 30px 64px -36px rgb(23 20 16 / 0.38), var(--shadow-1);
}

.auth__head .eyebrow {
  color: var(--accent);
  letter-spacing: 0.18em;
}

.auth__title {
  font-size: var(--text-2xl);
  letter-spacing: -0.02em;
  margin-top: 8px;
}

.auth__form .input { height: 40px; padding: 0 12px; }
.auth__form .pwd .input { padding-right: 38px; }
.auth__form .pwd__toggle { right: 8px; width: 28px; height: 28px; }
.auth__form .btn { height: 42px; }
.auth__form .btn--primary { justify-content: center; gap: 8px; }
.auth__hint { font-size: 10px; margin-top: 2px; }
.auth__error { border-radius: var(--r-sm); padding: 9px 11px; }

</style>
