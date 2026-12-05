<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Loader2, RotateCw, XCircle } from 'lucide-vue-next'
import { computed, ref } from 'vue'

import { cancelTask, listTasks } from '@/entities/api/repository'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const queryClient = useQueryClient()
const busy = ref<string | null>(null)
const wsId = computed(() => ws.currentId ?? '')

const tasksQuery = useQuery({
  queryKey: computed(() => ['tasks', wsId.value]),
  queryFn: () => listTasks(wsId.value, 80),
  enabled: computed(() => Boolean(wsId.value)),
  refetchInterval: 5000,
})

const tasks = computed(() => (tasksQuery.data.value ?? []) as Array<Record<string, unknown>>)
const running = computed(() => tasks.value.filter((task) => ['RUNNING', 'READY', 'RETRYING', 'PENDING'].includes(String(task.status))).length)

function statusClass(status: string): string {
  if (status === 'SUCCEEDED') return 'border-[#b9decf] bg-[#edf8f2] text-[var(--xing-success)]'
  if (status === 'FAILED' || status === 'CANCELLED') return 'border-[#ebc4bf] bg-[#fdf0ee] text-[var(--xing-danger)]'
  return 'border-[#ead9b4] bg-[#fff8e9] text-[var(--xing-warning)]'
}

async function cancel(id: string): Promise<void> {
  if (!wsId.value) return
  busy.value = id
  try {
    await cancelTask(wsId.value, id)
    await queryClient.invalidateQueries({ queryKey: ['tasks', wsId.value] })
  } finally {
    busy.value = null
  }
}

async function refresh(): Promise<void> {
  await tasksQuery.refetch()
}
</script>

<template>
  <div class="xing-page">
    <header class="mb-7 flex items-end justify-between gap-4">
      <div>
        <p class="xing-eyebrow">Runs · 任务</p>
        <h1 class="xing-title mt-2">看清每一次生成发生了什么。</h1>
        <p class="xing-muted mt-2">任务、Skill 执行、失败原因和重试都留在同一条时间线上。</p>
      </div>
      <div class="flex items-center gap-2">
        <span class="xing-chip">{{ running }} 个进行中</span>
        <button class="xing-button xing-button-ghost" @click="refresh"><RotateCw :size="14" /> 刷新</button>
      </div>
    </header>

    <div v-if="tasksQuery.isLoading.value" class="xing-surface flex items-center gap-2 p-6 text-[13px] text-[var(--xing-muted)]"><Loader2 :size="14" class="animate-spin" /> 读取任务…</div>
    <div v-else-if="!tasks.length" class="xing-surface p-8 text-center xing-muted">还没有任务。开始一次创作后，运行记录会出现在这里。</div>
    <div v-else class="grid gap-2">
      <article v-for="task in tasks" :key="String(task.id)" class="xing-surface flex items-center gap-4 px-4 py-3">
        <span class="xing-chip" :class="statusClass(String(task.status))">{{ task.status }}</span>
        <span class="min-w-0 flex-1">
          <span class="block text-[13px] font-medium">{{ task.task_type }}</span>
          <span class="mt-1 block truncate text-[11.5px] text-[var(--xing-muted)]">{{ task.id }}</span>
        </span>
        <span class="hidden text-[11px] text-[var(--xing-muted)] md:block">{{ new Date(String(task.created_at)).toLocaleString('zh-CN') }}</span>
        <button v-if="['READY','PENDING','RETRYING','RUNNING'].includes(String(task.status))" class="xing-button xing-button-ghost text-[var(--xing-danger)]" :disabled="busy === task.id" @click="cancel(String(task.id))">
          <Loader2 v-if="busy === task.id" :size="13" class="animate-spin" /><XCircle v-else :size="13" /> 取消
        </button>
      </article>
    </div>
  </div>
</template>
