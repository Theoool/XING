<script setup lang="ts">
import { ref, watch } from 'vue'

import { useAppStore } from '@/stores/app'

/** 批注条（Annotation Slip）：全站唯一的轻反馈。
 *  内容区底部居中、纸色浮纸、同屏单条；成功类默认静默（除非调用方给了动作），
 *  带动作的停留 6s，普通 4s，鼠标悬停暂停倒计时。 */
const app = useAppStore()
const hover = ref(false)
let timer: ReturnType<typeof setTimeout> | null = null
let startedAt = 0
let remain = 0

function schedule(ms: number) {
  if (timer) clearTimeout(timer)
  startedAt = Date.now()
  remain = ms
  timer = setTimeout(() => app.hideSlip(), ms)
}

watch(
  () => app.slip?.id,
  () => {
    const s = app.slip
    if (!s) return
    hover.value = false
    schedule(s.duration)
  },
)

function onEnter() {
  hover.value = true
  if (timer) {
    clearTimeout(timer)
    timer = null
    remain = Math.max(600, remain - (Date.now() - startedAt))
  }
}

function onLeave() {
  hover.value = false
  if (app.slip) schedule(remain)
}

function runAction() {
  const s = app.slip
  if (!s?.action) return
  const run = s.action.run
  app.hideSlip()
  run()
}
</script>

<template>
  <div
    v-if="app.slip"
    class="slip"
    :role="app.slip.kind === 'bad' ? 'alert' : 'status'"
    aria-live="polite"
    @mouseenter="onEnter"
    @mouseleave="onLeave"
  >
    <span class="txt">{{ app.slip.text }}</span>
    <span class="acts">
      <button v-if="app.slip.action" @click="runAction">
        {{ app.slip.action.label }} <span class="kbd">{{ app.modKey('Z') }}</span>
      </button>
    </span>
  </div>
</template>
