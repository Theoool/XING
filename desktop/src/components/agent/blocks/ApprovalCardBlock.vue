<script setup lang="ts">
import { ref } from 'vue'

import type { ApprovalCardProps } from '@/lib/uiBlocks'

const props = defineProps<
  { title?: string | null; onDecide?: (runId: string, approved: boolean) => void | Promise<void> } & ApprovalCardProps
>()

const submitting = ref(false)
const error = ref('')

async function decide(approved: boolean) {
  if (submitting.value || props.state !== 'pending') return
  submitting.value = true
  error.value = ''
  try {
    await props.onDecide?.(props.run_id, approved)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '提交失败'
  } finally {
    submitting.value = false
  }
}

const STATE_LABEL: Record<string, string> = {
  pending: '待确认',
  approved: '已批准',
  rejected: '已拒绝',
}
</script>

<template>
  <section class="ab ab--approval" :class="`ab--approval-${state}`">
    <header class="ab-kick">
      <span class="ab-kick__name">APPROVAL</span>
      <span class="ab-kick__count">{{ STATE_LABEL[state] ?? state }}</span>
      <span v-if="title" class="ab-kick__title">{{ title }}</span>
    </header>
    <p class="ab-ask">{{ question }}</p>
    <ul class="ab-list" role="list">
      <li v-for="(call, i) in calls" :key="i" class="ab-row ab-row--static">
        <span class="ab-main">
          <span class="ab-title ab-title--mono">{{ call.tool }}</span>
          <span v-if="call.summary" class="ab-snip">{{ call.summary }}</span>
        </span>
      </li>
    </ul>
    <div v-if="state === 'pending'" class="ab-actions">
      <button
        type="button"
        class="ab-btn ab-btn--primary"
        :disabled="submitting"
        :aria-busy="submitting"
        @click="decide(true)"
      >
        {{ submitting ? '提交中…' : '批准' }}
      </button>
      <button type="button" class="ab-btn" :disabled="submitting" @click="decide(false)">拒绝</button>
    </div>
    <p v-else class="ab-note">这张审批已处理（{{ STATE_LABEL[state] ?? state }}）。</p>
    <p v-if="error" class="ab-error" role="alert">{{ error }}</p>
  </section>
</template>
