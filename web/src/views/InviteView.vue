<script setup lang="ts">
/** 接受邀请的落地页。
 *
 * 未登录的人会先被守卫送到登录页（next 带着 token），登录回来再自动接受 ——
 * 「先登录再接受」不能靠用户记得回头点一次链接。
 */
import { ArrowRight, Loader2 } from 'lucide-vue-next'
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { membersApi } from '@/api'
import { errorMessage } from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { useWorkspaceStore } from '@/stores/workspace'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const ws = useWorkspaceStore()

const state = ref<'working' | 'ok' | 'failed'>('working')
const message = ref('')
const workspaceId = ref('')

onMounted(async () => {
  const token = typeof route.query.token === 'string' ? route.query.token : ''
  if (!token) {
    state.value = 'failed'
    message.value = '链接不完整，请让管理员重新发一张邀请'
    return
  }

  try {
    const result = await membersApi.accept(token)
    workspaceId.value = result.workspace_id
    state.value = 'ok'
  } catch (err) {
    state.value = 'failed'
    message.value = errorMessage(err)
  }
})

async function enter(): Promise<void> {
  // 刚加入的工作区不在本地列表里：必须重读，否则侧栏看不到它。
  await auth.refresh()
  await ws.refresh()
  await router.replace(workspaceId.value ? `/w/${workspaceId.value}/write` : '/')
}
</script>

<template>
  <div class="grid min-h-full place-items-center px-6 py-16">
    <div class="w-full max-w-[420px] animate-rise text-center">
      <div class="mb-7 flex items-center justify-center gap-2.5">
        <span class="display text-[24px] tracking-[0.2em]">XING</span>
        <span class="h-1.5 w-1.5 rounded-full bg-accent" />
      </div>

      <div class="surface px-6 py-9">
        <Loader2 v-if="state === 'working'" :size="22" class="mx-auto animate-spin text-muted" />

        <template v-if="state === 'working'">
          <h1 class="display mt-4 text-[20px]">正在加入…</h1>
        </template>

        <template v-else-if="state === 'ok'">
          <h1 class="display text-[20px]">已经加入</h1>
          <p class="mt-2 text-[13px] leading-relaxed text-ink-2">
            你现在是这个世界区的一员了。角色决定你能做什么 —— 写、审、还是只能看。
          </p>
          <button class="btn-primary mt-6 w-full justify-center" @click="enter">
            进入工作区 <ArrowRight :size="14" />
          </button>
        </template>

        <template v-else>
          <h1 class="display text-[20px]">没能加入</h1>
          <p class="mt-2 text-[13px] leading-relaxed text-ink-2">{{ message }}</p>
          <button class="btn-ghost mt-6 w-full justify-center" @click="router.replace('/')">
            回到我的工作区
          </button>
        </template>
      </div>
    </div>
  </div>
</template>
