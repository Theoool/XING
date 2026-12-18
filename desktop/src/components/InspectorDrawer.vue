<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { X } from 'lucide-vue-next'

const props = withDefaults(
  defineProps<{ open: boolean; title: string; subtitle?: string; width?: number }>(),
  { subtitle: '', width: 380 },
)
const emit = defineEmits<{ close: [] }>()
const panel = ref<HTMLElement | null>(null)

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <Transition name="drawer">
      <div v-if="open" class="drawer-overlay" @mousedown.self="emit('close')">
        <aside
          ref="panel"
          class="drawer"
          :style="{ width: `min(${props.width}px, calc(100vw - 40px))` }"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
        >
          <header class="drawer__head">
            <div class="grow">
              <span v-if="subtitle" class="eyebrow">{{ subtitle }}</span>
              <h2>{{ title }}</h2>
            </div>
            <button class="icon-btn" aria-label="关闭" @click="emit('close')">
              <X :size="15" :stroke-width="1.7" />
            </button>
          </header>
          <div class="drawer__body"><slot /></div>
          <footer v-if="$slots.footer" class="drawer__foot"><slot name="footer" /></footer>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.drawer-overlay {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  justify-content: flex-end;
  background: rgb(15 12 9 / 0.28);
  backdrop-filter: blur(2px);
}
.drawer {
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--surface);
  border-left: 1px solid var(--line-strong);
  box-shadow: var(--shadow-3);
}

.drawer-enter-active,
.drawer-leave-active {
  transition: opacity 180ms var(--ease);
}

.drawer-enter-active .drawer,
.drawer-leave-active .drawer {
  transition: opacity 160ms var(--ease), transform 200ms var(--ease-out);
}

.drawer-enter-from,
.drawer-leave-to {
  opacity: 0;
}

.drawer-enter-from .drawer,
.drawer-leave-to .drawer {
  opacity: 0;
  transform: translateX(28px);
}
.drawer__head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 18px 20px;
  border-bottom: 1px solid var(--line);
}
.drawer__head h2 { margin: 4px 0 0; font-family: var(--font-display); font-size: var(--text-lg); }
.drawer__body { flex: 1; overflow: auto; padding: 18px 20px; }
.drawer__foot { padding: 14px 20px; border-top: 1px solid var(--line); display: flex; justify-content: flex-end; gap: 8px; }
</style>
