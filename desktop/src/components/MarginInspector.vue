<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { AnimatePresence, Motion } from 'motion-v'

import { closeInspector, inspector } from '@/composables/useInspector'

/** 旁批检查器：右侧 400px 浮纸，覆盖纸页不挤压列表。
 *  读与轻判断都在这里完成，不丢滚动位置、不丢筛选条件。
 *  进出动效由 motion-v 驱动：原来是 v-if + CSS 进场动画，退出没有动画；
 *  现在退出也滑回去（16px、160ms、--ease-exit）。 */
const EASE_ENTER = [0.16, 1, 0.3, 1] as const
const EASE_EXIT = [0.4, 0, 1, 1] as const
const panelMotion = {
  initial: { opacity: 0, x: 16 },
  animate: { opacity: 1, x: 0, transition: { duration: 0.2, ease: EASE_ENTER } },
  exit: { opacity: 0, x: 16, transition: { duration: 0.16, ease: EASE_EXIT } },
}

function cls(c?: string) {
  return `sm sm--${c ?? 'neutral'}`
}
</script>

<template>
  <AnimatePresence>
    <Motion
      v-if="inspector"
      key="inspector"
      as="aside"
      class="inspector"
      role="dialog"
      aria-modal="true"
      :aria-label="inspector.kicker ?? '检查器'"
      v-bind="panelMotion"
    >
      <div class="insp-head">
        <div class="ih-main">
          <div class="insp-kicker">{{ inspector.kicker ?? '检查器' }}</div>
          <h2 class="insp-title">{{ inspector.title }}</h2>
          <div class="insp-meta">
            <span v-if="inspector.statusWord" :class="cls(inspector.statusCls)">
              <i />{{ inspector.statusWord }}
            </span>
            <span v-if="inspector.meta" class="mono">{{ inspector.meta }}</span>
          </div>
        </div>
        <button class="icon-btn" aria-label="关闭检查器" @click="closeInspector()">
          <X :size="16" :stroke-width="1.5" />
        </button>
      </div>

      <div class="insp-body">
        <div v-for="(sec, i) in inspector.sections ?? []" :key="i" class="insp-sec">
          <div class="label">{{ sec.label }}</div>
          <p v-if="sec.text">{{ sec.text }}</p>
          <template v-if="sec.quotes">
            <div v-for="(q, j) in sec.quotes" :key="j" class="insp-quote">
              <div class="q">
                {{ q.quote }}<span v-if="q.ref" class="fn">[{{ q.ref }}]</span>
              </div>
              <div v-if="q.src" class="src">{{ q.src }}</div>
            </div>
          </template>
          <template v-if="sec.logs">
            <div v-for="(l, j) in sec.logs" :key="j" class="insp-log">
              <span class="mono">{{ l.time }}</span><span>{{ l.text }}</span>
            </div>
          </template>
        </div>
      </div>

      <div class="insp-foot">
        <template v-for="(a, i) in inspector.actions ?? []" :key="i">
          <button
            v-if="a.kind === 'text'"
            class="btn btn--text btn--sm"
            @click="a.run()"
          >
            {{ a.label }} <span v-if="a.kbd" class="kbd">{{ a.kbd }}</span>
          </button>
          <button v-else class="btn btn--inline" @click="a.run()">
            {{ a.label }} <span v-if="a.kbd" class="kbd">{{ a.kbd }}</span>
          </button>
        </template>
      </div>
    </Motion>
  </AnimatePresence>
</template>
