<script setup lang="ts">
import { Loader2 } from 'lucide-vue-next'

import type { BatchActionItem } from '@/lib/batch'

/** 内容列表共用的批量操作条：已选计数、全选当前、动作、取消选择。
 *
 *  只负责呈现与分发动作；确认弹窗、权限判断、失效统计由各列表自己处理。
 *  动作按钮全部是文字按钮，危险动作单独用 claret，不抢每屏唯一的主按钮。 */
const props = withDefaults(
  defineProps<{
    selectedCount: number
    visibleCount: number
    allSelected: boolean
    actions: BatchActionItem[]
    disabled?: boolean
    unit?: string
    label?: string
  }>(),
  { disabled: false, unit: '项', label: '批量操作' },
)

const emit = defineEmits<{
  action: [key: string]
  'toggle-all': []
  clear: []
}>()

function run(key: string, action: BatchActionItem) {
  if (props.disabled || action.disabled || action.busy) return
  emit('action', key)
}
</script>

<template>
  <div v-if="selectedCount > 0" class="batch-action-bar" role="toolbar" :aria-label="label">
    <span class="batch-action-bar__count">
      已选 <strong class="mono">{{ selectedCount }}</strong> {{ unit }}
    </span>
    <button
      type="button"
      class="batch-action-bar__select"
      :disabled="disabled || visibleCount === 0"
      @click="emit('toggle-all')"
    >
      {{ allSelected ? '取消全选' : `全选当前 ${visibleCount} ${unit}` }}
    </button>
    <span class="batch-action-bar__spacer" />
    <div class="batch-action-bar__actions">
      <button
        v-for="action in actions"
        :key="action.key"
        type="button"
        class="batch-action-bar__act"
        :class="{ 'is-danger': action.danger }"
        :disabled="disabled || action.disabled || action.busy"
        @click="run(action.key, action)"
      >
        <Loader2 v-if="action.busy" :size="13" :stroke-width="1.8" class="spin" />
        <component :is="action.icon" v-else-if="action.icon" :size="13" :stroke-width="1.7" />
        <span>{{ action.label }}</span>
      </button>
    </div>
    <button type="button" class="batch-action-bar__clear" @click="emit('clear')">取消选择</button>
  </div>
</template>

<style scoped>
.batch-action-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--s1-5) var(--s3);
  padding: var(--s2) var(--s3);
  border: 1px solid var(--ink);
  border-radius: 0;
  background: var(--paper);
  color: var(--ink);
  font-size: var(--text-caption);
}
.batch-action-bar__count {
  display: inline-flex;
  align-items: baseline;
  gap: var(--s1);
  white-space: nowrap;
  color: var(--ink-2);
}
.batch-action-bar__count strong {
  font-size: var(--text-body-sm);
  font-weight: var(--fw-semibold);
  color: var(--ink);
  font-variant-numeric: tabular-nums;
}
.batch-action-bar__select,
.batch-action-bar__clear {
  padding: var(--s-half) 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--ink-3);
  font: inherit;
  font-size: var(--text-caption);
  cursor: pointer;
  white-space: nowrap;
}
.batch-action-bar__select:hover:not(:disabled),
.batch-action-bar__clear:hover {
  color: var(--ink);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.batch-action-bar__select:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.batch-action-bar__spacer {
  flex: 1 1 auto;
}
.batch-action-bar__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--s-half) var(--s2-5);
}
.batch-action-bar__act {
  display: inline-flex;
  align-items: center;
  gap: var(--s1-5);
  padding: var(--s1) var(--s-half);
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--ink-2);
  font: inherit;
  font-size: var(--text-caption);
  cursor: pointer;
  white-space: nowrap;
  transition: color var(--dur-1) var(--ease-standard);
}
.batch-action-bar__act:hover:not(:disabled) {
  color: var(--cinnabar-text);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.batch-action-bar__act.is-danger {
  color: var(--claret);
}
.batch-action-bar__act:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.batch-action-bar__act:focus-visible,
.batch-action-bar__select:focus-visible,
.batch-action-bar__clear:focus-visible {
  outline: 2px solid var(--ink);
  outline-offset: 2px;
}
</style>
