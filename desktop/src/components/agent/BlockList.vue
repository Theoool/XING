<script setup lang="ts">
import { JSONUIProvider, Renderer } from '@json-render/vue'
import { computed, onErrorCaptured, ref } from 'vue'

import type { AgentBlock } from '@/lib/uiBlocks'
import { blockToText, toSpec } from '@/lib/uiBlocks'

import { createBlockRegistry } from './blockCatalog'
import '@/styles/agent-blocks.css'

/** Agent 输出的 UI block 渲染器：json-render 的 catalog + <Renderer>。
 *  渲染失败（未知组件 / 组件抛错）→ 退化成等宽纯文本，不空白、不报错。 */

const props = defineProps<{
  blocks: AgentBlock[]
  onRoute?: (to: string) => void
  onPrompt?: (text: string) => void
  onResume?: (runId: string, approved: boolean) => void | Promise<void>
}>()

const registry = createBlockRegistry({
  route: (to) => props.onRoute?.(to),
  prompt: (text) => props.onPrompt?.(text),
  resume: (runId, approved) => props.onResume?.(runId, approved),
})

const failed = ref(false)

onErrorCaptured(() => {
  failed.value = true
  return false
})

const spec = computed(() => (failed.value ? null : toSpec(props.blocks)))
const fallbackText = computed(() => props.blocks.map(blockToText).join('\n'))
</script>

<template>
  <div v-if="spec" class="ab-wrap">
    <JSONUIProvider :registry="registry">
      <Renderer :spec="spec" :registry="registry" />
    </JSONUIProvider>
  </div>
  <pre v-else-if="failed && blocks.length" class="ab-fallback">{{ fallbackText }}</pre>
</template>
