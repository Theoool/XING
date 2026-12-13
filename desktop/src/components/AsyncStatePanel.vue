<script setup lang="ts">
import { RefreshCw } from 'lucide-vue-next'

withDefaults(
  defineProps<{
    loading?: boolean
    error?: string | null
    empty?: boolean
    emptyTitle?: string
    emptyBody?: string
    rows?: number
  }>(),
  {
    loading: false,
    error: null,
    empty: false,
    emptyTitle: '还没有内容',
    emptyBody: '',
    rows: 3,
  },
)

const emit = defineEmits<{ retry: [] }>()
</script>

<template>
  <div v-if="loading" class="state-stack" aria-busy="true" aria-live="polite">
    <div v-for="i in rows" :key="i" class="state-skeleton" />
  </div>
  <div v-else-if="error" class="state-box state-box--bad">
    <strong>加载失败</strong>
    <p>{{ error }}</p>
    <button class="btn btn--sm" @click="emit('retry')">
      <RefreshCw :size="13" />重试
    </button>
  </div>
  <div v-else-if="empty" class="state-box">
    <strong>{{ emptyTitle }}</strong>
    <p v-if="emptyBody">{{ emptyBody }}</p>
    <slot name="empty-action" />
  </div>
  <slot v-else />
</template>

<style scoped>
.state-stack { display: grid; gap: 10px; }
.state-skeleton {
  height: 86px;
  border: 1px solid var(--line);
  background: linear-gradient(90deg, var(--surface-2), var(--surface), var(--surface-2));
  background-size: 240% 100%;
  border-radius: var(--r-md);
  animation: state-shimmer 1.4s var(--ease) infinite;
}
.state-box {
  padding: 22px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
  background: var(--surface);
}
.state-box strong { display: block; font-size: var(--text-sm); }
.state-box p { margin: 7px 0 12px; color: var(--muted); font-size: var(--text-xs); line-height: 1.7; }
.state-box--bad { border-color: var(--bad); background: var(--bad-soft); }
@keyframes state-shimmer {
  from { background-position: 100% 0; }
  to { background-position: -100% 0; }
}
@media (prefers-reduced-motion: reduce) {
  .state-skeleton { animation: none; }
}
</style>
