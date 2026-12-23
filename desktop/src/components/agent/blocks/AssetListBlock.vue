<script setup lang="ts">
import type { AssetItem, AssetListProps } from '@/lib/uiBlocks'

defineProps<{ title?: string | null; onOpen?: (item: AssetItem) => void } & AssetListProps>()
</script>

<template>
  <section class="ab ab--assets">
    <header class="ab-kick">
      <span class="ab-kick__name">ASSETS</span>
      <span class="ab-kick__count">{{ String(items.length).padStart(2, '0') }}</span>
      <span v-if="title" class="ab-kick__title">{{ title }}</span>
    </header>
    <ul class="ab-list" role="list">
      <li v-for="it in items" :key="it.id" class="ab-row ab-row--btn">
        <button type="button" class="ab-hit" :aria-label="`打开 ${it.title}`" @click="onOpen?.(it)">
          <span class="ab-main">
            <span class="ab-title">{{ it.title }}</span>
            <span v-if="it.snippet" class="ab-snip">{{ it.snippet }}</span>
          </span>
          <span v-if="it.kind" class="ab-meta">{{ it.kind }}</span>
        </button>
      </li>
    </ul>
    <p v-if="truncated" class="ab-note">
      仅显示前 {{ items.length }} 条{{ total && total > items.length ? ` / 共 ${total} 条` : '' }}
    </p>
  </section>
</template>
