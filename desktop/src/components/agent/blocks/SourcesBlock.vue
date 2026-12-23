<script setup lang="ts">
import { computed, ref } from 'vue'

import type { SourcesProps } from '@/lib/uiBlocks'

const props = defineProps<{ title?: string | null } & SourcesProps>()

/** 默认只露 4 条：引用是可点开的脚注，不该比正文还占地方；其余收在「其余 N 条」后。 */
const VISIBLE = 4
const expanded = ref(false)
const shown = computed(() => (expanded.value ? props.items : props.items.slice(0, VISIBLE)))
</script>

<template>
  <section class="ab ab--sources">
    <header class="ab-kick">
      <span class="ab-kick__name">SOURCES</span>
      <span class="ab-kick__count">{{ items.length }}</span>
    </header>
    <ol class="ab-chips" role="list">
      <li
        v-for="it in shown"
        :key="`${it.type}:${it.id}`"
        class="ab-chip"
        :title="it.snippet || it.title || it.label || it.id"
      >
        <span class="ab-num">{{ it.n ?? '·' }}</span>
        <span class="ab-chip__t">{{ it.title || it.label || it.id }}</span>
      </li>
    </ol>
    <button
      v-if="items.length > VISIBLE"
      type="button"
      class="ab-more"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      {{ expanded ? '收起' : `其余 ${items.length - VISIBLE} 条` }}
    </button>
    <p v-if="truncated" class="ab-note">仅显示前 {{ items.length }} 条依据</p>
  </section>
</template>
