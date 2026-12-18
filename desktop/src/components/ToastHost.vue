<script setup lang="ts">
import { useAppStore } from '@/stores/app'

const app = useAppStore()
</script>

<template>
  <TransitionGroup name="toast" tag="div" class="toasts" aria-live="polite">
    <div
      v-for="t in app.toasts"
      :key="t.id"
      class="toast"
      :class="{ 'toast--ok': t.kind === 'ok', 'toast--bad': t.kind === 'bad' }"
    >
      <i class="dot" style="margin-top: 6px" />
      <span>{{ t.text }}</span>
    </div>
  </TransitionGroup>
</template>
