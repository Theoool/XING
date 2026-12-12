<script setup lang="ts">
import { computed } from 'vue'

import { FLOW_STEPS, type FlowStepKey } from '@/lib/workflow'

const props = withDefaults(
  defineProps<{ active?: FlowStepKey | ''; counts?: Partial<Record<FlowStepKey, number>> }>(),
  { active: '', counts: () => ({}) },
)

const links: Record<FlowStepKey, string> = {
  discover: '/discover',
  topic: '/topics',
  work: '/work',
  done: '/work?tab=done',
}
const activeIndex = computed(() => FLOW_STEPS.findIndex((step) => step.key === props.active))
</script>

<template>
  <nav class="flowstrip" aria-label="内容工作流">
    <RouterLink
      v-for="(step, index) in FLOW_STEPS"
      :key="step.key"
      :to="links[step.key]"
      class="flowstep"
      :class="{ 'is-on': step.key === active, 'is-past': activeIndex >= 0 && index < activeIndex }"
    >
      <span class="flowstep__no mono">{{ step.no }}</span>
      <span class="flowstep__copy">
        <b>{{ step.label }}</b>
        <small>{{ step.hint }}</small>
      </span>
      <span v-if="counts[step.key] !== undefined" class="flowstep__count mono">{{ counts[step.key] }}</span>
    </RouterLink>
  </nav>
</template>

<style scoped>
.flowstrip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--line);
  margin-bottom: var(--s5);
}

.flowstep {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  padding: 10px 12px;
  background: var(--surface);
  color: var(--ink-3);
  transition: background var(--t-fast), color var(--t-fast);
}

.flowstep:hover {
  background: var(--surface-2);
  color: var(--ink);
}

.flowstep.is-on {
  background: var(--accent-soft);
  color: var(--ink);
}

.flowstep.is-on::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2px;
  background: var(--accent);
}

.flowstep.is-past {
  color: var(--ok);
}

.flowstep__no {
  color: inherit;
  opacity: 0.7;
  flex: none;
}

.flowstep__copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.flowstep__copy b {
  font-size: var(--text-sm);
  font-weight: 600;
}

.flowstep__copy small {
  font-size: var(--text-2xs);
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.flowstep__count {
  margin-left: auto;
  min-width: 20px;
  height: 20px;
  padding: 0 6px;
  display: grid;
  place-items: center;
  border-radius: var(--r-full);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 10px;
}

.flowstep.is-on .flowstep__count {
  background: var(--accent);
  color: var(--accent-ink);
}
</style>
