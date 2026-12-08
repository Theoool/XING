<script setup lang="ts">
import { computed } from 'vue'

import { STATUS_LABEL, STATUS_TONE } from '@/lib/format'

const props = withDefaults(
  defineProps<{ status: string; label?: string; plain?: boolean }>(),
  { label: '', plain: false },
)

const text = computed(() => props.label || STATUS_LABEL[props.status] || props.status)
const tone = computed(() => (props.plain ? 'plain' : STATUS_TONE[props.status] ?? 'plain'))
</script>

<template>
  <span class="chip" :class="`chip--${tone}`">
    <i class="dot" />{{ text }}
  </span>
</template>
