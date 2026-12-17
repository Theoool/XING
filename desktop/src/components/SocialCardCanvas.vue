<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

import {
  drawCardCanvas,
  type CardFormat,
  type CardRenderData,
  type CardRenderOptions,
} from '@/lib/cardRenderer'
import type { CardTemplateId, SocialPlatform } from '@/lib/contentStudio'

const props = withDefaults(
  defineProps<{
    card: CardRenderData
    format?: CardFormat
    template?: CardTemplateId
    platform?: SocialPlatform
    index?: number
    total?: number
    label?: string
  }>(),
  {
    format: 'portrait',
    template: 'paper',
    platform: undefined,
    index: 0,
    total: 1,
    label: '',
  },
)

const canvas = ref<HTMLCanvasElement | null>(null)

function options(): CardRenderOptions {
  return {
    format: props.format,
    template: props.template,
    platform: props.platform,
    index: props.index,
    total: props.total,
  }
}

function paint() {
  if (!canvas.value) return
  drawCardCanvas(canvas.value, props.card, options())
}

watch(
  () => [props.card, props.format, props.template, props.platform, props.index, props.total],
  paint,
  { deep: true },
)
onMounted(paint)
</script>

<template>
  <canvas
    ref="canvas"
    class="social-card-canvas"
    :class="`is-${format}`"
    role="img"
    :aria-label="label || `${card.title}：${card.body}`"
  />
</template>

<style scoped>
.social-card-canvas {
  display: block;
  width: 100%;
  height: auto;
  background: var(--surface-2);
}
</style>
