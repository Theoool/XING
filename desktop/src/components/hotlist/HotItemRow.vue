<script setup lang="ts">
import { ArrowDown, ArrowUp, ExternalLink, Radar } from 'lucide-vue-next'
import { NButton } from 'naive-ui'
import { computed } from 'vue'

import type { HotlistItem } from '@/api/hotlist'

const props = defineProps<{
  item: HotlistItem
  busy: boolean
}>()

const emit = defineEmits<{
  (e: 'research', item: HotlistItem): void
  (e: 'open', item: HotlistItem): void
}>()

const rise = computed(() => {
  if (props.item.prev_rank == null) return 0
  return props.item.prev_rank - props.item.rank
})
</script>

<template>
  <li class="hot-row" :class="{ 'hot-row--top': item.rank <= 3 }">
    <span class="hot-row__rank">{{ item.rank }}</span>

    <div class="hot-row__main">
      <button class="hot-row__title" type="button" @click="emit('open', item)">
        {{ item.title }}
      </button>
      <div class="hot-row__meta">
        <span v-if="item.heat_text" class="hot-row__heat">{{ item.heat_text }}</span>
        <span v-if="item.is_new" class="hot-row__badge hot-row__badge--new">新</span>
        <span v-else-if="rise > 0" class="hot-row__badge hot-row__badge--up">
          <ArrowUp :size="10" />{{ rise }}
        </span>
        <span v-else-if="rise < 0" class="hot-row__badge hot-row__badge--down">
          <ArrowDown :size="10" />{{ -rise }}
        </span>
      </div>
    </div>

    <div class="hot-row__actions">
      <NButton size="tiny" quaternary @click="emit('open', item)">
        <template #icon><ExternalLink :size="12" /></template>
        原文
      </NButton>
      <NButton size="tiny" secondary type="primary" :loading="busy" @click="emit('research', item)">
        <template #icon><Radar :size="12" /></template>
        调研
      </NButton>
    </div>
  </li>
</template>

<style scoped>
.hot-row {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: 10px var(--s3);
  border-bottom: 1px solid var(--line);
  list-style: none;
}

.hot-row:hover {
  background: var(--surface-2);
}

.hot-row__rank {
  width: 22px;
  flex: none;
  font-family: var(--font-mono);
  font-size: var(--text-md);
  color: var(--muted);
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.hot-row--top .hot-row__rank {
  color: var(--accent);
  font-weight: 700;
}

.hot-row__main {
  flex: 1;
  min-width: 0;
}

.hot-row__title {
  display: block;
  max-width: 100%;
  padding: 0;
  border: none;
  background: none;
  color: var(--ink);
  font-size: var(--text-base);
  text-align: left;
  line-height: 1.45;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: pointer;
}

.hot-row__title:hover {
  color: var(--accent);
  text-decoration: underline;
  text-underline-offset: 3px;
}

.hot-row__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 3px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.hot-row__heat {
  font-variant-numeric: tabular-nums;
}

.hot-row__badge {
  display: inline-flex;
  align-items: center;
  gap: 1px;
  padding: 0 4px;
  border-radius: 4px;
  font-weight: 600;
  line-height: 15px;
}

.hot-row__badge--new { color: var(--bad); background: var(--bad-soft); }
.hot-row__badge--up { color: var(--ok); background: var(--ok-soft); }
.hot-row__badge--down { color: var(--muted); background: var(--surface-3); }

.hot-row__actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: 4px;
  opacity: 0;
  transition: opacity 0.12s ease;
}

.hot-row:hover .hot-row__actions,
.hot-row:focus-within .hot-row__actions {
  opacity: 1;
}
</style>
