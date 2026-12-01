<script setup lang="ts">
/** 重置密码的落地页。
 *
 * 成功之后**不自动登录**：重置密码通常发生在「怀疑账号被人拿到」的场景，
 * 强制走一次登录能让用户确认新密码真的能用，也让所有旧会话彻底失效这件事
 * 有一个明确的动作边界。
 */
import { ArrowRight, Loader2 } from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '@/api'
import { errorMessage } from '@/api/client'

const route = useRoute()
const router = useRouter()

const token = typeof route.query.token === 'string' ? route.query.token : ''
const password = ref('')
const confirm = ref('')
const busy = ref(false)
const error = ref('')
const done = ref(false)

const mismatch = computed(() => confirm.value.length > 0 && confirm.value !== password.value)
const canSubmit = computed(
  () => Boolean(token) && password.value.length >= 10 && password.value === confirm.value,
)

async function submit(): Promise<void> {
  if (busy.value || !canSubmit.value) return
  busy.value = true
  error.value = ''
  try {
    await authApi.resetPassword(token, password.value)
    done.value = true
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="grid min-h-full place-items-center px-6 py-16">
    <div class="w-full max-w-[420px] animate-rise">
      <div class="mb-8 flex items-center gap-2.5">
        <span class="display text-[24px] tracking-[0.2em]">XING</span>
        <span class="h-1.5 w-1.5 rounded-full bg-accent" />
      </div>

      <div v-if="!token" class="surface p-6">
        <h1 class="display text-[20px]">链接不完整</h1>
        <p class="mt-2 text-[13px] leading-relaxed text-ink-2">
          缺少重置令牌。请从邮件里重新打开链接，或在登录页点「忘记密码」重新发送。
        </p>
        <button class="btn-ghost mt-5" @click="router.replace('/login')">回到登录</button>
      </div>

      <div v-else-if="done" class="surface p-6">
        <h1 class="display text-[20px]">密码已重置</h1>
        <p class="mt-2 text-[13px] leading-relaxed text-ink-2">
          所有设备上的旧登录都已失效。用新密码登录一次即可继续。
        </p>
        <button class="btn-primary mt-6 w-full justify-center" @click="router.replace('/login')">
          去登录 <ArrowRight :size="14" />
        </button>
      </div>

      <template v-else>
        <p class="eyebrow mb-3">重置密码</p>
        <h1 class="display text-[25px] leading-snug">设置一个新密码。</h1>

        <form class="surface mt-6 p-5" @submit.prevent="submit">
          <label class="block text-[12px] text-muted">新密码</label>
          <input
            v-model="password"
            type="password"
            autocomplete="new-password"
            placeholder="至少 10 位，不要全是数字"
            class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2.5 text-[13.5px] outline-none focus:border-accent"
          />

          <label class="mt-4 block text-[12px] text-muted">再输一次</label>
          <input
            v-model="confirm"
            type="password"
            autocomplete="new-password"
            class="mt-1.5 w-full rounded-lg border border-line-soft bg-paper px-3 py-2.5 text-[13.5px] outline-none focus:border-accent"
          />
          <p v-if="mismatch" class="mt-2 text-[12px] text-bad">两次输入不一致</p>

          <p v-if="error" class="mt-4 rounded-lg bg-bad-soft px-3 py-2 text-[12.5px] text-bad">
            {{ error }}
          </p>

          <button type="submit" class="btn-primary mt-5 w-full justify-center" :disabled="busy || !canSubmit">
            <Loader2 v-if="busy" :size="14" class="animate-spin" />
            <template v-else>确认重置 <ArrowRight :size="14" /></template>
          </button>
        </form>
      </template>
    </div>
  </div>
</template>
