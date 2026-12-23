<script setup lang="ts">
import { computed, ref } from 'vue'

import type { TaskItem, TaskListProps } from '@/lib/uiBlocks'

const props = defineProps<{ title?: string | null; onOpen?: (item: TaskItem) => void } & TaskListProps>()

const VISIBLE = 4
const TONES: Record<string, string> = {
  READY: 'ok',
  RUNNING: 'wait',
  PENDING: 'wait',
  QUEUED: 'wait',
  SUCCEEDED: 'ok',
  COMPLETED: 'ok',
  FAILED: 'bad',
  CANCELLED: 'bad',
  BLOCKED: 'bad',
}

const expanded = ref(false)
const shown = computed(() => (expanded.value ? props.items : props.items.slice(0, VISIBLE)))
const tone = (status: string) => TONES[status] ?? 'neutral'
</script>

<template>
  <section class="ab ab--tasks">
    <header class="ab-kick">
      <span class="ab-kick__name">TASKS</span>
      <span class="ab-kick__count">{{ items.length }}</span>
    </header>
    <ul class="ab-tasks" role="list">
      <li v-for="it in shown" :key="it.id">
        <button
          type="button"
          class="ab-task"
          :aria-label="`打开任务 ${it.task_type}`"
          :title="`${it.task_type} · ${it.status} · ${it.id.slice(0, 8)}`"
          @click="onOpen?.(it)"
        >
          <i class="ab-dot" :class="`ab-dot--${tone(it.status)}`" aria-hidden="true" />
          <span class="ab-task__t">{{ it.task_type }}</span>
          <span class="ab-task__s">{{ it.status }}</span>
        </button>
      </li>
    </ul>
    <button
      v-if="items.length > VISIBLE"
      type="button"
      class="ab-more"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      {{ expanded ? '收起' : `其余 ${items.length - VISIBLE} 个` }}
    </button>
    <p v-if="truncated" class="ab-note">仅显示前 {{ items.length }} 个任务</p>
  </section>
</template>
