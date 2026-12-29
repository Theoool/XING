<script setup lang="ts">
/**
 * 统一浮弹外壳（reka-ui Dialog 原语 + motion-v 进出动效）。
 *
 * 焦点陷阱 / 焦点还原 / Esc / 点遮罩关闭全部交给 reka-ui 的 Dialog（DismissableLayer +
 * FocusScope），这里只保留 XING 的对外 API（open / title / subtitle / width / close）
 * 与 Signal Print 的类名结构（modal-scrim > modal）。
 *
 * 进出动效由 motion-v 驱动（对齐 reka-ui「Animating with Motion Vue」官方写法）：
 * `forceMount` 让 reka 不再自己卸载，挂载与否交给 `<AnimatePresence>` + `v-if`，
 * 退出时 Motion 播完 exit 才真正 unmount。reduced-motion 由 App.vue 的
 * `<MotionConfig reducedMotion="user">` 统一降级为无动画。
 *
 * alert 为真时按 reka AlertDialog 的语义渲染（role=alertdialog、点外部不关闭），
 * 供 ConfirmDialog 使用；AlertDialog 的三件套本身就是 Dialog 三件套 + 这三个差异
 * （见 node_modules/reka-ui/src/AlertDialog/AlertDialogContent.vue），这样不必把
 * 外壳 DOM 抄一份。
 */
import { X } from 'lucide-vue-next'
import { AnimatePresence, Motion } from 'motion-v'
import {
  DialogContent,
  DialogDescription,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
} from 'reka-ui'
import { ref } from 'vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    subtitle?: string
    width?: number
    /** 危险确认框：role=alertdialog 且点外部不关闭。 */
    alert?: boolean
  }>(),
  { subtitle: '', width: 620, alert: false },
)
const emit = defineEmits<{ close: [] }>()

const modal = ref<HTMLElement | null>(null)

/** 浮弹的进出曲线：进入用 signal.css 的 --ease-enter（cubic-bezier(.16,1,.3,1)），
 *  退出用 --ease-exit 对应的短曲线；幅度只有 6px，不做弹簧回弹。 */
const EASE_ENTER = [0.16, 1, 0.3, 1] as const
const EASE_EXIT = [0.4, 0, 1, 1] as const
const scrimMotion = {
  initial: { opacity: 0 },
  animate: { opacity: 1, transition: { duration: 0.2, ease: EASE_ENTER } },
  exit: { opacity: 0, transition: { duration: 0.16, ease: EASE_EXIT } },
}
const modalMotion = {
  initial: { opacity: 0, y: 6 },
  animate: { opacity: 1, y: 0, transition: { duration: 0.2, ease: EASE_ENTER } },
  exit: { opacity: 0, y: 6, transition: { duration: 0.16, ease: EASE_EXIT } },
}

/** 父组件持有 open，reka 只会因为「用户动作」请求关闭（Esc / 遮罩），这里只转发 close。 */
function onOpenChange(next: boolean) {
  if (!next) emit('close')
}

/** alert 模式：遮罩点击与焦点外移都不算关闭（AlertDialog 的既定行为）。 */
function onOutside(event: Event) {
  if (props.alert) event.preventDefault()
}

/** Ctrl/Cmd+Enter 提交浮弹主操作：点内容区里第一个主按钮。 */
function onKeydown(event: KeyboardEvent) {
  if (!(event.metaKey || event.ctrlKey) || event.key !== 'Enter') return
  const host = event.currentTarget as HTMLElement | null
  const primary = host?.querySelector<HTMLElement>('.btn--primary')
  if (!primary) return
  event.preventDefault()
  event.stopPropagation()
  primary.click()
}
</script>

<template>
  <DialogRoot :open="props.open" @update:open="onOpenChange">
    <DialogPortal>
      <!-- reka 的 DialogOverlay / DialogContent 都带 forceMount：卸载时机交给
           AnimatePresence（v-if），这样退出动画播完才真正移除 DOM。 -->
      <AnimatePresence>
        <DialogOverlay v-if="props.open" key="modal" as-child force-mount class="modal-scrim">
          <Motion v-bind="scrimMotion">
            <DialogContent
              as-child
              force-mount
              :role="props.alert ? 'alertdialog' : 'dialog'"
              aria-modal="true"
              :aria-label="props.title"
              @pointer-down-outside="onOutside"
              @interact-outside="onOutside"
            >
              <Motion
                ref="modal"
                class="modal"
                :class="{ 'modal--620': props.width === 620 }"
                :style="{ width: `${props.width}px` }"
                tabindex="-1"
                v-bind="modalMotion"
                @keydown.capture="onKeydown"
              >
                <div class="modal-head">
                  <div class="mh">
                    <DialogTitle class="modal-title">{{ props.title }}</DialogTitle>
                    <DialogDescription class="modal-desc" :hidden="!props.subtitle">
                      {{ props.subtitle }}
                    </DialogDescription>
                  </div>
                  <button type="button" class="icon-btn" aria-label="关闭" @click="emit('close')">
                    <X :size="16" :stroke-width="1.5" />
                  </button>
                </div>
                <div class="modal-body"><slot /></div>
                <div v-if="$slots.footer" class="modal-foot"><slot name="footer" /></div>
              </Motion>
            </DialogContent>
          </Motion>
        </DialogOverlay>
      </AnimatePresence>
    </DialogPortal>
  </DialogRoot>
</template>
