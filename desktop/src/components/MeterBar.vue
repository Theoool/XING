<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{ value: number; tone?: 'accent' | 'ok' | 'info' | 'warn'; height?: number }>(),
  { tone: 'accent', height: 2 },
)

const pct = computed(() => `${Math.max(0, Math.min(100, props.value))}%`)
</script>

<template>
  <div class="meter" :style="{ height: `${props.height}px` }">
    <div class="meter__fill" :class="`meter__fill--${tone}`" :style="{ width: pct }" />
  </div>
</template>
