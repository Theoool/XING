<script setup lang="ts">
import { computed } from 'vue'

import { STATUS_LABEL, STATUS_TONE } from '@/lib/format'

const props = withDefaults(
  defineProps<{ status: string; label?: string; plain?: boolean }>(),
  { label: '', plain: false },
)

const text = computed(() => props.label || STATUS_LABEL[props.status] || props.status)
/** 旧色板 → 状态墨点：ok / wait / bad / neutral（info 与 plain 都是中性无点）。 */
const cls = computed(() => {
  if (props.plain) return 'neutral'
  const tone = STATUS_TONE[props.status] ?? 'plain'
  if (tone === 'ok') return 'ok'
  if (tone === 'warn') return 'wait'
  if (tone === 'bad') return 'bad'
  return 'neutral'
})
</script>

<template>
  <span class="sm" :class="`sm--${cls}`"><i />{{ text }}</span>
</template>
