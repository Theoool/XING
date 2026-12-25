<script setup lang="ts">
import { Check, Minus } from 'lucide-vue-next'

/** 批量勾选框：行首、表头全选共用。零圆角方框，选中为信号橙底 + 墨色勾。 */
const props = withDefaults(
  defineProps<{
    checked: boolean
    indeterminate?: boolean
    disabled?: boolean
    label: string
  }>(),
  { indeterminate: false, disabled: false },
)

const emit = defineEmits<{ toggle: [] }>()

function toggle() {
  if (props.disabled) return
  emit('toggle')
}
</script>

<template>
  <button
    type="button"
    class="batch-check"
    :class="{ 'is-checked': checked, 'is-indeterminate': indeterminate && !checked }"
    role="checkbox"
    :aria-checked="indeterminate && !checked ? 'mixed' : checked"
    :aria-label="label"
    :disabled="disabled"
    @click.stop="toggle"
  >
    <Check v-if="checked" :size="11" :stroke-width="2.8" />
    <Minus v-else-if="indeterminate" :size="11" :stroke-width="2.8" />
  </button>
</template>

<style scoped>
.batch-check {
  display: inline-grid;
  place-items: center;
  width: 15px;
  height: 15px;
  padding: 0;
  border: 1.5px solid var(--rule-strong);
  border-radius: 0;
  background: var(--paper);
  color: transparent;
  cursor: pointer;
  flex: none;
  transition:
    background var(--dur-1) var(--ease-standard),
    border-color var(--dur-1) var(--ease-standard),
    color var(--dur-1) var(--ease-standard);
}
.batch-check:hover:not(:disabled) {
  border-color: var(--ink-2);
}
.batch-check.is-checked,
.batch-check.is-indeterminate {
  background: var(--cinnabar);
  border-color: var(--cinnabar);
  color: var(--primary-fg);
}
.batch-check:focus-visible {
  outline: 2px solid var(--ink);
  outline-offset: 2px;
}
.batch-check:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
</style>
