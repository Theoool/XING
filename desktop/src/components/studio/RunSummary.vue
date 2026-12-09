<script setup lang="ts">
import { computed } from 'vue'

import type { EditorialRun } from '@/api/editorial'

const props = defineProps<{ run: EditorialRun; busy?: boolean }>()
const emit = defineEmits<{ advance: [] }>()

const canAdvance = computed(
  () => !props.busy && props.run.next_action !== 'wait' && props.run.status !== 'PASSED',
)
const statusLabel: Record<string, string> = {
  RUNNING: '进行中',
  WAITING_HUMAN: '等待人工',
  PASSED: '已完成',
  FAILED: '已失败',
}
</script>

<template>
  <section class="summary">
    <header class="summary__head">
      <div class="col" style="gap: 2px">
        <span class="summary__stage">{{ run.stage_label }}</span>
        <span class="summary__meta">
          {{ statusLabel[run.status] ?? run.status }} · 第 {{ run.attempt }}/{{ run.max_rounds }} 轮 ·
          ¥{{ run.cost_total.toFixed(2) }}
        </span>
      </div>
      <button class="btn" :disabled="!canAdvance" @click="emit('advance')">
        {{ busy ? '执行中…' : run.next_action_label }}
      </button>
    </header>

    <p class="summary__reason">{{ run.reason }}</p>

    <div v-if="run.gate" class="summary__gate" :class="{ 'is-fail': !run.gate.passed }">
      <div class="summary__gate-head">
        <b>{{ run.gate.name }}</b>
        <span>{{ run.gate.passed ? '通过' : run.gate.summary }}</span>
      </div>
      <ul v-if="run.gate.findings.length" class="summary__findings">
        <li v-for="item in run.gate.findings" :key="item.code">
          <code>{{ item.code }}</code> {{ item.detail }}
        </li>
      </ul>
    </div>

    <ul v-if="run.tasks.length" class="summary__tasks">
      <li v-for="task in run.tasks" :key="task.id">
        <span class="summary__task-type">{{ task.task_type }}</span>
        <span class="summary__task-status" :data-status="task.status">{{ task.status }}</span>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.summary {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  border: 1px solid var(--line, #e5e5e5);
  border-radius: 10px;
  background: var(--surface, #fff);
}
.summary__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.summary__stage {
  font-size: 15px;
  font-weight: 600;
}
.summary__meta {
  font-size: 12px;
  color: var(--muted);
}
.summary__reason {
  margin: 0;
  font-size: 13px;
  color: var(--muted);
}
.summary__gate {
  padding: 10px 12px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--ok, #3f8f5a) 8%, transparent);
  font-size: 13px;
}
.summary__gate.is-fail {
  background: color-mix(in srgb, var(--danger, #b4453c) 8%, transparent);
}
.summary__gate-head {
  display: flex;
  gap: 10px;
  align-items: baseline;
}
.summary__findings {
  margin: 8px 0 0;
  padding-left: 18px;
  color: var(--muted);
}
.summary__findings code {
  font-size: 11px;
  opacity: 0.8;
}
.summary__tasks {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted);
}
.summary__tasks li {
  display: flex;
  justify-content: space-between;
}
.summary__task-status[data-status='FAILED'] {
  color: var(--danger, #b4453c);
}
.summary__task-status[data-status='SUCCEEDED'] {
  color: var(--ok, #3f8f5a);
}
</style>
