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
  gap: 10px;
  margin-bottom: var(--s6);
}

.flowstep {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  padding: 12px 14px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  box-shadow: var(--shadow-1);
  color: var(--ink-3);
  transition: background var(--t-fast), border-color var(--t-fast),
    color var(--t-fast), box-shadow var(--t-fast), transform var(--t-fast);
}

.flowstep:hover {
  background: var(--surface);
  border-color: var(--line-strong);
  color: var(--ink);
  transform: translateY(-1px);
  box-shadow: var(--shadow-2);
}

.flowstep.is-on {
  background: var(--accent-soft);
  border-color: var(--accent-line);
  color: var(--ink);
}

.flowstep.is-on::after {
  content: '';
  position: absolute;
  left: 14px;
  right: 14px;
  bottom: -1px;
  height: 2px;
  border-radius: 2px;
  background: var(--accent);
}

.flowstep.is-past {
  color: var(--ok);
}

.flowstep__no {
  flex: none;
  font-family: var(--font-display);
  font-size: 20px;
  line-height: 1;
  font-weight: 600;
  color: var(--line-strong);
  transition: color var(--t-fast);
}

.flowstep:hover .flowstep__no {
  color: var(--muted);
}

.flowstep.is-on .flowstep__no {
  color: var(--accent);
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
  letter-spacing: -0.005em;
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
  min-width: 22px;
  height: 22px;
  padding: 0 7px;
  display: grid;
  place-items: center;
  border-radius: var(--r-full);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 11px;
}

.flowstep.is-on .flowstep__count {
  background: var(--accent);
  color: var(--accent-ink);
}
</style>
