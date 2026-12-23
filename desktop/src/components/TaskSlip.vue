<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { computed } from 'vue'
import { useRouter } from 'vue-router'

import {
  taskElapsed,
  taskProgress,
  taskStage,
  taskTitle,
  useTaskCenter,
} from '@/composables/useTaskCenter'
import { useAppStore } from '@/stores/app'
import type { Task } from '@/api/types'

/** 排字房任务浮纸：跨页唯一进度真相。
 *  运行中可停止；失败给原因；完成可打开。关闭浮纸不暂停任务。 */
const app = useAppStore()
const router = useRouter()
const { tasks, running, failed, done, stop, refresh } = useTaskCenter()

const visible = computed<Task[]>(() => {
  const live = tasks.value.filter((t) => ['PENDING', 'READY', 'RUNNING', 'RETRYING', 'WAITING'].includes(t.status))
  const lastFailed = tasks.value.filter((t) => t.status === 'FAILED').slice(0, 2)
  const lastDone = tasks.value
    .filter((t) => t.status === 'SUCCEEDED')
    .sort((a, b) => Date.parse(b.completed_at ?? b.created_at) - Date.parse(a.completed_at ?? a.created_at))
    .slice(0, 3)
  return [...live, ...lastFailed, ...lastDone]
})

const summary = computed(() => {
  const parts: string[] = []
  if (running.value.length) parts.push(`${running.value.length} 运行中`)
  if (failed.value.length) parts.push(`${failed.value.length} 失败`)
  if (done.value.length) parts.push(`${done.value.length} 完成`)
  return parts.join(' · ') || '空闲'
})

function kindOf(t: Task): 'running' | 'failed' | 'done' | 'stopped' {
  if (['PENDING', 'READY', 'RUNNING', 'RETRYING', 'WAITING'].includes(t.status)) return 'running'
  if (t.status === 'FAILED') return 'failed'
  if (t.status === 'CANCELLED') return 'stopped'
  return 'done'
}

function openTask(t: Task) {
  app.taskSlipOpen = false
  const type = t.task_type.toLowerCase()
  if (type.includes('publish')) void router.push('/publishing')
  else if (type.includes('import') || type.includes('collect')) void router.push('/library')
  else if (type.includes('research') || type.includes('draft') || type.includes('title') || type.includes('review'))
    void router.push('/work')
  else void router.push('/work')
}

function onStop(t: Task) {
  void stop(t)
}
</script>

<template>
  <div v-if="app.taskSlipOpen" class="task-slip" role="dialog" aria-label="排字房">
    <div class="ts-head">
      <span class="t">排字房</span>
      <span class="mono">{{ summary }}</span>
      <button
        class="icon-btn"
        aria-label="关闭排字房"
        style="margin-left: auto; width: 28px; height: 28px"
        @click="app.taskSlipOpen = false"
      >
        <X :size="16" :stroke-width="1.5" />
      </button>
    </div>
    <div>
      <div v-if="!visible.length" class="ts-row">
        <div class="ts-line"><span class="ts-title" style="color: var(--ink-3)">没有正在排的任务</span></div>
        <div class="ts-sub"><span class="mono">起稿、调研、发布与导入都会出现在这里</span></div>
      </div>
      <div v-for="t in visible" :key="t.id" class="ts-row">
        <div class="ts-line">
          <i v-if="kindOf(t) === 'running'" class="ring" />
          <i v-else-if="kindOf(t) === 'failed'" class="dot dot--claret" />
          <i v-else-if="kindOf(t) === 'stopped'" class="dot dot--ink" />
          <i v-else class="dot dot--moss" />
          <span class="ts-title" :title="taskTitle(t)">{{ taskTitle(t) }}</span>
          <span class="ts-actions">
            <button v-if="kindOf(t) === 'running'" @click="onStop(t)">停止</button>
            <template v-else-if="kindOf(t) === 'failed'">
              <button @click="refresh()">刷新</button>
              <button @click="openTask(t)">查看</button>
            </template>
            <button v-else @click="openTask(t)">打开</button>
          </span>
        </div>
        <div class="ts-sub">
          <span v-if="kindOf(t) === 'done' || kindOf(t) === 'stopped'" class="ts-done">{{ taskStage(t) }}</span>
          <span v-else class="mono">{{ taskStage(t) }}</span>
          <span class="meter" :class="{ done: kindOf(t) === 'done', fail: kindOf(t) === 'failed' }">
            <i :style="{ width: taskProgress(t) + '%' }" />
          </span>
          <span class="mono">{{ taskElapsed(t) }}</span>
        </div>
      </div>
    </div>
  </div>
</template>
