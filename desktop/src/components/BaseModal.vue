<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{ open: boolean; title: string; subtitle?: string; width?: number }>(),
  { subtitle: '', width: 620 },
)
const emit = defineEmits<{ close: [] }>()
const modal = ref<HTMLElement | null>(null)
let previousFocus: HTMLElement | null = null

function focusable(): HTMLElement[] {
  if (!modal.value) return []
  return Array.from(
    modal.value.querySelectorAll<HTMLElement>(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((el) => el.offsetParent !== null)
}

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.stopPropagation()
    emit('close')
    return
  }
  if (event.key !== 'Tab') return
  const items = focusable()
  if (!items.length) return
  const first = items[0]
  const last = items[items.length - 1]
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

watch(
  () => props.open,
  async (open) => {
    if (open) {
      previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
      document.body.style.overflow = 'hidden'
      window.addEventListener('keydown', onKey, true)
      await nextTick()
      ;(focusable()[0] ?? modal.value)?.focus()
    } else {
      window.removeEventListener('keydown', onKey, true)
      document.body.style.overflow = ''
      previousFocus?.focus()
      previousFocus = null
    }
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey, true)
  document.body.style.overflow = ''
})
</script>

<template>
  <Teleport to="body">
    <Transition name="dialog">
      <div v-if="open" class="overlay" @mousedown.self="emit('close')">
        <div
          ref="modal"
          class="modal"
          :style="{ width: `min(${width}px, calc(100vw - 80px))` }"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
          tabindex="-1"
        >
          <div class="modal__head">
            <div class="grow">
              <h2 class="display" style="font-size: var(--text-lg)">{{ title }}</h2>
              <p v-if="subtitle" class="muted" style="font-size: var(--text-xs); margin-top: 4px">{{ subtitle }}</p>
            </div>
            <button class="icon-btn" aria-label="关闭" @click="emit('close')">
              <X :size="15" :stroke-width="1.7" />
            </button>
          </div>
          <div class="modal__body"><slot /></div>
          <div v-if="$slots.footer" class="modal__foot"><slot name="footer" /></div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>
