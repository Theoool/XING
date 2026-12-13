<script setup lang="ts">
import { computed } from 'vue'

import type { HotlistPlatform } from '@/api/hotlist'

const props = defineProps<{
  platforms: HotlistPlatform[]
  active: string
  loading: boolean
}>()

const emit = defineEmits<{ (e: 'select', platform: string): void }>()

/** 按 category 分组，组内保持后端给的 sort_order。 */
const groups = computed(() => {
  const order: string[] = []
  const buckets = new Map<string, HotlistPlatform[]>()
  for (const platform of props.platforms) {
    if (!buckets.has(platform.category)) {
      buckets.set(platform.category, [])
      order.push(platform.category)
    }
    buckets.get(platform.category)!.push(platform)
  }
  return order.map((category) => ({ category, items: buckets.get(category)! }))
})

function dotClass(status: HotlistPlatform['status']) {
  return {
    'rail-dot--ok': status === 'OK',
    'rail-dot--stale': status === 'STALE',
    'rail-dot--error': status === 'ERROR',
    'rail-dot--paused': status === 'PAUSED',
  }
}
</script>

<template>
  <aside class="hot-rail">
    <div v-if="loading && !platforms.length" class="hot-rail__loading">
      <div v-for="i in 6" :key="i" class="hot-rail__skeleton" />
    </div>
    <div v-for="group in groups" :key="group.category" class="hot-rail__group">
      <div class="eyebrow hot-rail__label">{{ group.category }}</div>
      <button
        v-for="platform in group.items"
        :key="platform.platform"
        class="hot-rail__item"
        :class="{ 'hot-rail__item--active': platform.platform === active }"
        @click="emit('select', platform.platform)"
      >
        <span class="rail-dot" :class="dotClass(platform.status)" />
        <span class="hot-rail__name">{{ platform.name }}</span>
        <span class="hot-rail__count">{{ platform.item_count || '' }}</span>
      </button>
    </div>
    <p v-if="!loading && !platforms.length" class="hot-rail__empty">
      还没有热榜数据。先配置 newsnow，再等 worker 采集一轮。
    </p>
  </aside>
</template>

<style scoped>
.hot-rail {
  width: 176px;
  flex: none;
  padding-right: var(--s4);
  border-right: 1px solid var(--line);
  overflow-y: auto;
}

.hot-rail__group + .hot-rail__group {
  margin-top: var(--s4);
}

.hot-rail__label {
  padding: var(--s2) var(--s3) var(--s1);
}

.hot-rail__item {
  display: flex;
  align-items: center;
  gap: var(--s2);
  width: 100%;
  padding: 7px var(--s3);
  border: 1px solid transparent;
  border-radius: 8px;
  background: none;
  color: var(--ink-2);
  font-size: var(--text-sm);
  text-align: left;
  cursor: pointer;
}

.hot-rail__item:hover {
  background: var(--surface-2);
}

.hot-rail__item--active {
  background: var(--accent-soft);
  border-color: var(--accent-line);
  color: var(--ink);
  font-weight: 600;
}

.hot-rail__name {
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.hot-rail__count {
  color: var(--muted);
  font-size: var(--text-2xs);
  font-variant-numeric: tabular-nums;
}

.rail-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex: none;
  background: var(--line-strong);
}

.rail-dot--ok { background: var(--ok); }
.rail-dot--stale { background: var(--warn); }
.rail-dot--error { background: var(--bad); }
.rail-dot--paused { background: var(--muted); }

.hot-rail__skeleton {
  height: 26px;
  margin: var(--s2) var(--s2);
  border-radius: 6px;
  background: var(--surface-2);
}

.hot-rail__empty {
  padding: var(--s3);
  color: var(--muted);
  font-size: var(--text-xs);
  line-height: 1.6;
}
</style>
