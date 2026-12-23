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
    event.preventDefault()
    emit('close')
    return
  }
  if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
    const primary = modal.value?.querySelector<HTMLElement>('.btn--primary')
    if (primary) {
      event.preventDefault()
      event.stopPropagation()
      primary.click()
    }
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
      window.addEventListener('keydown', onKey, true)
      await nextTick()
      ;(focusable()[0] ?? modal.value)?.focus()
    } else {
      window.removeEventListener('keydown', onKey, true)
      previousFocus?.focus()
      previousFocus = null
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey, true)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="dialog">
      <div v-if="open" class="modal-scrim" @mousedown.self="emit('close')">
        <div
          ref="modal"
          class="modal"
          :style="{ width: `min(${width}px, calc(100vw - 48px))` }"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
          tabindex="-1"
        >
          <div class="modal-head">
            <div class="mh">
              <h2 class="modal-title">{{ title }}</h2>
              <p v-if="subtitle" class="modal-desc">{{ subtitle }}</p>
            </div>
            <button class="icon-btn" aria-label="关闭" @click="emit('close')">
              <X :size="16" :stroke-width="1.5" />
            </button>
          </div>
          <div class="modal-body"><slot /></div>
          <div v-if="$slots.footer" class="modal-foot"><slot name="footer" /></div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style>
.dialog-enter-active,
.dialog-leave-active {
  transition: opacity var(--dur-2) var(--ease-standard);
}
.dialog-enter-active .modal,
.dialog-leave-active .modal {
  transition: transform var(--dur-2) var(--ease-enter), opacity var(--dur-2) var(--ease-enter);
}
.dialog-enter-from,
.dialog-leave-to {
  opacity: 0;
}
.dialog-enter-from .modal,
.dialog-leave-to .modal {
  transform: translateY(6px);
  opacity: 0;
}
</style>
