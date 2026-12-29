<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'

import BaseModal from './BaseModal.vue'

/** 统一输入浮弹：替代 window.prompt。
 *  Electron 下原生 prompt 会同步阻塞整个渲染进程，样式也不随主题变化。
 *  壳子仍是 BaseModal（reka-ui Dialog），键盘与焦点由 reka 的 FocusScope 托管，
 *  这里只负责「打开时全选、非多行 Enter 提交（避开中文输入法组合期）」。 */
const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    body?: string
    placeholder?: string
    defaultValue?: string
    confirmText?: string
    cancelText?: string
    multiline?: boolean
  }>(),
  {
    body: '',
    placeholder: '',
    defaultValue: '',
    confirmText: '确定',
    cancelText: '取消',
    multiline: false,
  },
)
const emit = defineEmits<{ close: []; confirm: [value: string] }>()

const value = ref('')
const field = ref<HTMLInputElement | HTMLTextAreaElement | null>(null)

/** reka 的挂载自动聚焦走的是 nextTick，所以用一帧 rAF 排在它之后再抢焦点。 */
function nextFrame(): Promise<void> {
  return new Promise((resolve) => {
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => resolve())
    else setTimeout(resolve, 0)
  })
}

watch(
  () => props.open,
  async (open) => {
    if (!open) return
    value.value = props.defaultValue ?? ''
    await nextTick()
    await nextFrame()
    field.value?.focus()
    if (field.value && 'select' in field.value) field.value.select()
  },
  { immediate: true },
)

function submit() {
  emit('confirm', value.value)
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !props.multiline && !e.isComposing) {
    e.preventDefault()
    submit()
  }
}
</script>

<template>
  <BaseModal :open="open" :title="title" :width="480" @close="emit('close')">
    <div class="col gap-3">
      <p v-if="body" class="dialog-lead">{{ body }}</p>
      <textarea
        v-if="multiline"
        ref="field"
        v-model="value"
        class="textarea"
        rows="4"
        :placeholder="placeholder"
        @keydown="onKeydown"
      />
      <input
        v-else
        ref="field"
        v-model="value"
        class="input"
        type="text"
        :placeholder="placeholder"
        @keydown="onKeydown"
      />
    </div>
    <template #footer>
      <button type="button" class="btn btn--text" @click="emit('close')">{{ cancelText }}</button>
      <button type="button" class="btn btn--primary" @click="submit">{{ confirmText }}</button>
    </template>
  </BaseModal>
</template>
