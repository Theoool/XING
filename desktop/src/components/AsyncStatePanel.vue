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
    emptyTitle: '这里还没有内容',
    emptyBody: '',
    rows: 4,
  },
)

const emit = defineEmits<{ retry: [] }>()
</script>

<template>
  <!-- 排版骨架：与真实行同高的发丝线占位（呼吸 2.4s），不做扫光 -->
  <div v-if="loading" class="state-stack" aria-busy="true" aria-live="polite">
    <div class="state-head mono">载入中</div>
    <div v-for="i in rows" :key="i" class="state-row">
      <span class="state-line" :style="{ width: `${64 - i * 6}%` }" />
      <span class="state-line state-line--sub" :style="{ width: `${34 + i * 4}%` }" />
    </div>
  </div>
  <!-- 区块失败：2px 绛红左线 + 原因 + 重试 -->
  <div v-else-if="error" class="state-fail" role="alert">
    <p>没能载入：{{ error }}</p>
    <button class="btn btn--text btn--sm" @click="emit('retry')"><RefreshCw :size="13" />重试</button>
  </div>
  <!-- 稿纸空态 -->
  <div v-else-if="empty" class="empty-manuscript">
    <h3>{{ emptyTitle }}</h3>
    <p v-if="emptyBody">{{ emptyBody }}</p>
    <div v-if="$slots['empty-action']" style="margin-top: var(--s3-5)"><slot name="empty-action" /></div>
  </div>
  <slot v-else />
</template>

<style scoped>
.state-stack { display: grid; gap: 0; }
.state-head { padding: var(--s1-5) 0 var(--s2-5); letter-spacing: 0.08em; }
.state-row { padding: var(--s3-5) 0; border-top: 1px solid var(--rule); display: grid; gap: var(--s2); }
.state-line { display: block; height: 10px; background: var(--sheet-2); animation: breathe2 2.4s ease-in-out infinite; }
.state-line--sub { height: 8px; opacity: 0.7; }
.state-fail { border-left: 2px solid var(--claret); padding: var(--s1-5) 0 var(--s1-5) var(--s3-5); }
.state-fail p { font-size: var(--text-body-sm); line-height: 1.6; color: var(--ink-2); margin-bottom: var(--s1-5); }
</style>
