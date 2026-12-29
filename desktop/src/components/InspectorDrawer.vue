<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { onBeforeUnmount, watch } from 'vue'

/** 旁批抽屉（插槽版）：工作流步骤详情、创意简报、资产派生会话用。
 *  与全局的旁批检查器（MarginInspector / useInspector）共用一套纸面规格：
 *  右侧 480–600px、左侧 2px 墨线、自身滚动、Esc 关闭、点遮罩关闭。 */
const props = withDefaults(
  defineProps<{ open: boolean; title?: string; subtitle?: string; width?: number }>(),
  { title: '', subtitle: '', width: 520 },
)
const emit = defineEmits<{ close: [] }>()

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && props.open) {
    e.stopPropagation()
    e.preventDefault()
    emit('close')
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) window.addEventListener('keydown', onKey, true)
    else window.removeEventListener('keydown', onKey, true)
  },
  { immediate: true },
)
onBeforeUnmount(() => window.removeEventListener('keydown', onKey, true))
</script>

<template>
  <Teleport to="body">
    <Transition name="dialog">
      <div v-if="open" class="drawer-scrim" @mousedown.self="emit('close')">
        <aside
          class="side-drawer"
          :style="{ '--drawer-w': `${width}px` }"
          role="dialog"
          aria-modal="true"
          :aria-label="title || '详情'"
        >
          <div class="side-drawer__head">
            <div class="grow" style="min-width: 0">
              <h2 class="modal-title">{{ title }}</h2>
              <p v-if="subtitle" class="modal-desc">{{ subtitle }}</p>
            </div>
            <button class="icon-btn" aria-label="关闭" @click="emit('close')">
              <X :size="16" :stroke-width="1.5" />
            </button>
          </div>
          <div class="side-drawer__body"><slot /></div>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

<style>
.drawer-scrim {
  position: fixed;
  inset: 0;
  z-index:var(--z-inspector);
  background: rgb(10 10 10 / 0.32);
  display: flex;
  justify-content: flex-end;
  animation: pageFade var(--dur-2) var(--ease-standard);
}
.drawer-scrim .side-drawer {
  width: min(var(--drawer-w, 520px), 100vw);
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--paper);
  border-left: 2px solid var(--ink);
  animation: drawerIn var(--dur-2) var(--ease-enter);
}
@media (width < 720px) {
  .drawer-scrim .side-drawer {
    width: 100vw;
    border-left: 0;
  }
  .side-drawer__head { padding: var(--s4) var(--s2-5) var(--s3) var(--s4); }
  .side-drawer__body { padding: var(--s4) var(--s4) var(--s6); }
}
.side-drawer__head {
  flex: none;
  display: flex;
  align-items: flex-start;
  gap: var(--s3);
  padding: var(--s5) var(--s3-5) var(--s4) var(--s6);
  border-bottom: 1px solid var(--ink);
}
.side-drawer__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--s5) var(--s6) var(--s7);
}
[data-theme='dark'] .drawer-scrim {
  background: rgb(0 0 0 / 0.55);
}
</style>
