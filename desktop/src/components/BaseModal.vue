<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { onBeforeUnmount, watch } from 'vue'

const props = withDefaults(
  defineProps<{ open: boolean; title: string; subtitle?: string; width?: number }>(),
  { subtitle: '', width: 620 },
)
const emit = defineEmits<{ close: [] }>()

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') emit('close')
}

watch(
  () => props.open,
  (open) => {
    if (open) window.addEventListener('keydown', onKey)
    else window.removeEventListener('keydown', onKey)
  },
)

onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="overlay" @mousedown.self="emit('close')">
      <div class="modal" :style="{ width: `min(${width}px, calc(100vw - 80px))` }" role="dialog" aria-modal="true">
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
  </Teleport>
</template>
