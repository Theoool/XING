<script setup lang="ts">
/**
 * 勾选框薄封装（reka-ui Checkbox）。
 *
 * 两种用法，都是既有调用点的原样语义：
 *  - 布尔：`v-model="flag"`；
 *  - 数组多选：`v-model="ids" :value="row.id"` —— reka 的 Checkbox 没有数组 v-model，
 *    这里按 `modelValue.includes(value)` 折算成 checked，再回写新数组。
 *
 * 根元素是 reka 的 `<button role="checkbox">`；`<button>` 属于可标注元素，
 * 外层 `<label>` 的文字仍然能点中它，所以原有 label 结构不用改。
 * 视觉在 signal.css「勾选框 bx」一节（页面内容区零圆角）。
 */
import { CheckboxIndicator, CheckboxRoot } from 'reka-ui'
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    modelValue: boolean | string[]
    /** 数组多选用法里的当前选项值 */
    value?: string
    disabled?: boolean
    ariaLabel?: string
    /** 追加到勾选框根元素上的类名（个别调用点有自己的间距/尺寸） */
    boxClass?: string
  }>(),
  { value: undefined, disabled: false, ariaLabel: undefined, boxClass: '' },
)
const emit = defineEmits<{ 'update:modelValue': [boolean | string[]] }>()

const checked = computed(() =>
  Array.isArray(props.modelValue) ? props.modelValue.includes(props.value ?? '') : Boolean(props.modelValue),
)

function onUpdate(next: boolean | 'indeterminate') {
  if (next === 'indeterminate') return
  if (!Array.isArray(props.modelValue)) {
    emit('update:modelValue', next)
    return
  }
  const id = props.value ?? ''
  const set = new Set(props.modelValue)
  if (next) set.add(id)
  else set.delete(id)
  emit('update:modelValue', [...set])
}
</script>

<template>
  <CheckboxRoot
    :model-value="checked"
    :disabled="props.disabled"
    :aria-label="props.ariaLabel"
    class="bx"
    :class="[props.boxClass, { 'is-checked': checked }]"
    @update:model-value="onUpdate"
  >
    <CheckboxIndicator class="bx__mark">
      <svg viewBox="0 0 12 12" aria-hidden="true">
        <path d="M2 6.2 4.8 9 10 3.2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
    </CheckboxIndicator>
  </CheckboxRoot>
</template>
