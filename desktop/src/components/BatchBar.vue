<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { checkedRows, clearChecked, getDeskHandlers } from '@/composables/useDesk'

/** 批量条：勾选 ≥ 1 行时在底部浮出（与批注条互斥出现）。
 *  动作由当前页面通过 setDeskHandlers({ batch }) 注册，保证「只能对看得见的行做看得见的事」。 */
const count = ref(0)
const tick = ref(0)

function refresh() {
  count.value = checkedRows().length
  tick.value++
}

function ids(): string[] {
  return checkedRows()
    .map((el) => el.dataset.rowId ?? '')
    .filter(Boolean)
}

onMounted(() => window.addEventListener('desk:checked-change', refresh))
onBeforeUnmount(() => window.removeEventListener('desk:checked-change', refresh))

const actions = computed(() => {
  void tick.value
  return getDeskHandlers().batch ?? []
})
const done = computed(() => actions.value.length > 0)

function run(index: number) {
  const action = actions.value[index]
  if (!action) return
  action.run(ids())
}
</script>

<template>
  <div v-if="count > 0 && done" class="batch-bar" role="status" aria-live="polite">
    <span class="cnt">已选 {{ count }} 项</span>
    <button v-for="(a, i) in actions" :key="i" class="b-act" @click="run(i)">{{ a.label }}</button>
    <button class="b-act b-cancel" @click="clearChecked()">取消 <span class="kbd">Esc</span></button>
  </div>
</template>
