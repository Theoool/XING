<script setup lang="ts">
import { computed } from 'vue'

import type { EditorialRun } from '@/api/editorial'

const props = defineProps<{ run: EditorialRun }>()

const stages = [
  { key: 'research', label: '研究' },
  { key: 'draft', label: '写作' },
  { key: 'review', label: '评审' },
  { key: 'revise', label: '修订' },
  { key: 'human', label: '终审' },
] as const

const currentIndex = computed(() => {
  if (props.run.status === 'PASSED') return stages.length
  return stages.findIndex((item) => item.key === props.run.stage)
})

function stateOf(index: number): 'done' | 'current' | 'todo' | 'error' {
  if (props.run.status === 'PASSED') return 'done'
  if (index < currentIndex.value) return 'done'
  if (index === currentIndex.value) {
    return props.run.status === 'FAILED' ? 'error' : 'current'
  }
  return 'todo'
}
</script>

<template>
  <ol class="rail">
    <li v-for="(stage, index) in stages" :key="stage.key" class="rail__item" :class="`is-${stateOf(index)}`">
      <span class="rail__dot" />
      <span class="rail__label">{{ stage.label }}</span>
      <span v-if="index < stages.length - 1" class="rail__line" />
    </li>
  </ol>
</template>

<style scoped>
.rail {
  display: flex;
  align-items: center;
  gap: 0;
  list-style: none;
  padding: 0;
  margin: 0;
}
.rail__item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  color: var(--muted);
  font-size: 12px;
}
.rail__dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  border: 1.5px solid currentColor;
  background: transparent;
  flex: none;
}
.rail__line {
  flex: 1;
  height: 1px;
  background: currentColor;
  opacity: 0.35;
  margin: 0 6px;
}
.is-done {
  color: var(--ok, #3f8f5a);
}
.is-done .rail__dot {
  background: currentColor;
}
.is-current {
  color: var(--fg, #1f2328);
  font-weight: 600;
}
.is-current .rail__dot {
  background: currentColor;
  box-shadow: 0 0 0 3px color-mix(in srgb, currentColor 18%, transparent);
}
.is-error {
  color: var(--danger, #b4453c);
  font-weight: 600;
}
.is-error .rail__dot {
  background: currentColor;
}
</style>
