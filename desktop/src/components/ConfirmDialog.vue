<script setup lang="ts">
/**
 * 统一确认框。
 *
 * 为什么不用 ``window.confirm``：Electron 下它是渲染进程的同步阻塞对话框，
 * 样式由系统绘制、无法随主题变化，而且会挡住整个窗口的合成。多个页面各自
 * 写一个 ``window.confirm`` 还会让「危险操作长什么样」变得不一致。
 *
 * ``danger`` 只影响按钮颜色，不影响文案：红色本身不是理由，文案要说清
 * 「删了之后什么没了、还能不能回来」。
 *
 * 内部按 reka-ui AlertDialog 的语义走（role=alertdialog、点外部不关闭），
 * 壳子仍是 BaseModal，视觉与调用点都不变。
 */
import { ref, watch } from 'vue'

import BaseModal from './BaseModal.vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    body?: string
    confirmText?: string
    cancelText?: string
    danger?: boolean
    /** 由父组件传入的异步动作；返回后自动关闭，抛错则保持打开。 */
    onConfirm?: () => Promise<void> | void
  }>(),
  {
    body: '',
    confirmText: '确认',
    cancelText: '取消',
    danger: false,
    onConfirm: undefined,
  },
)
const emit = defineEmits<{ close: [] }>()

const busy = ref(false)

watch(
  () => props.open,
  (open) => {
    if (open) busy.value = false
  },
)

async function confirm() {
  if (busy.value) return
  busy.value = true
  try {
    await props.onConfirm?.()
    emit('close')
  } finally {
    busy.value = false
  }
}

/** 处理中或异步动作抛错时保持打开（错误由上层通过 toast 报告）。 */
async function onConfirmClick() {
  try {
    await confirm()
  } catch {
    /* 保持打开：onConfirm 抛错不该把浮弹关掉。 */
  }
}
</script>

<template>
  <BaseModal :open="open" :title="title" :width="480" alert @close="emit('close')">
    <p v-if="body" class="dialog-lead">{{ body }}</p>
    <template #footer>
      <button class="btn btn--text" type="button" :disabled="busy" @click="emit('close')">{{ cancelText }}</button>
      <button
        class="btn"
        :class="danger ? 'btn--danger-solid' : 'btn--primary'"
        type="button"
        :disabled="busy"
        @click="onConfirmClick"
      >
        {{ busy ? '正在处理…' : confirmText }}
      </button>
    </template>
  </BaseModal>
</template>
