<script setup lang="ts">
/** 邮件验证的落地页。
 *
 * 进入即消费 token：用户点链接的意图就是「验证」，再让他点一次按钮是多余的一步。
 * 失败要区分「过期」和「已用过」—— 前者需要重新发信，后者说明其实已经成功了。
 */
import { CheckCircle2, Loader2, XCircle } from 'lucide-vue-next'
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { authApi } from '@/api'
import { ApiError } from '@/api/client'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const state = ref<'working' | 'ok' | 'used' | 'failed'>('working')
const message = ref('')

onMounted(async () => {
  const token = typeof route.query.token === 'string' ? route.query.token : ''
  if (!token) {
    state.value = 'failed'
    message.value = '链接里缺少验证令牌，请从邮件里重新打开'
    return
  }

  try {
    await authApi.verifyEmail(token)
    state.value = 'ok'
    // 已经登录的话顺手刷新一次，让「未验证」的提示消失。
    if (auth.authed) await auth.refresh()
  } catch (err) {
    if (err instanceof ApiError && err.code === 'TOKEN_USED') {
      state.value = 'used'
      message.value = '这个邮箱已经验证过了'
    } else if (err instanceof ApiError && err.code === 'TOKEN_EXPIRED') {
      state.value = 'failed'
      message.value = '链接已过期。登录后可以在设置里重新发送验证邮件'
    } else {
      state.value = 'failed'
      message.value = err instanceof Error ? err.message : '验证失败'
    }
  }
})

function go(): void {
  void router.replace(auth.authed ? '/' : '/login')
}
</script>

<template>
  <div class="grid min-h-full place-items-center px-6 py-16">
    <div class="w-full max-w-[400px] animate-rise text-center">
      <div class="mb-6 flex items-center justify-center gap-2.5">
        <span class="display text-[24px] tracking-[0.2em]">XING</span>
        <span class="h-1.5 w-1.5 rounded-full bg-accent" />
      </div>

      <div class="surface px-6 py-9">
        <Loader2 v-if="state === 'working'" :size="22" class="mx-auto animate-spin text-muted" />
        <CheckCircle2 v-else-if="state === 'ok' || state === 'used'" :size="22" class="mx-auto text-ok" />
        <XCircle v-else :size="22" class="mx-auto text-bad" />

        <h1 class="display mt-4 text-[20px]">
          {{ state === 'working' ? '正在验证…' : state === 'ok' ? '邮箱已验证' : state === 'used' ? '已经验证过了' : '验证失败' }}
        </h1>
        <p v-if="message" class="mt-2 text-[13px] leading-relaxed text-ink-2">{{ message }}</p>
        <p v-else-if="state === 'ok'" class="mt-2 text-[13px] leading-relaxed text-ink-2">
          现在可以邀请成员、创建更多工作区了。
        </p>

        <button v-if="state !== 'working'" class="btn-primary mt-6 w-full justify-center" @click="go">
          {{ auth.authed ? '回到工作台' : '去登录' }}
        </button>
      </div>
    </div>
  </div>
</template>
