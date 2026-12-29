<script setup lang="ts">
import { computed, ref } from 'vue'

import AutoIllustrationPanel from '@/components/AutoIllustrationPanel.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import IllustrationPanel from '@/components/IllustrationPanel.vue'
import type { ContentSegment } from '@/lib/contentStudio'

const props = withDefaults(
  defineProps<{
    workspaceId: string
    contentId: string
    versionNumber?: number
    title: string
    body: string
    segments?: ContentSegment[]
    visible: boolean
  }>(),
  { versionNumber: 1, segments: () => [] },
)

const emit = defineEmits<{ changed: [] }>()
const tab = ref<'graphics' | 'illustrations'>('graphics')

/* 两项都带一行副标题，副标题按 value 查表，BaseTabs 的 items 仍只用 value/label。 */
const VISUAL_TABS = [
  { value: 'graphics', label: '信息图' },
  { value: 'illustrations', label: '自动配图' },
]
const VISUAL_HINTS: Record<string, string> = {
  graphics: '从正文提炼 16:9 观点卡',
  illustrations: '素材库 / 网络 / AI 候选',
}
/* BaseTabs 吃字符串，tab 保持窄联合类型。 */
const tabValue = computed({
  get: () => tab.value,
  set: (value: string) => {
    if (value === 'graphics' || value === 'illustrations') tab.value = value
  },
})
</script>

<template>
  <div class="article-visual-workspace">
    <BaseTabs
      v-model="tabValue"
      :items="VISUAL_TABS"
      list-class="av-tabs"
      item-class="av-tab"
      active-class="is-active"
      aria-label="文中视觉模式"
    >
      <template #item="{ item }">
        {{ item.label }}
        <span>{{ VISUAL_HINTS[item.value] }}</span>
      </template>
    </BaseTabs>

    <IllustrationPanel
      v-if="tab === 'graphics' && props.contentId"
      :workspace-id="props.workspaceId"
      :content-id="props.contentId"
      :version-number="props.versionNumber"
      :title="props.title"
      :body="props.body"
      :segments="props.segments"
      :visible="props.visible && tab === 'graphics'"
      @changed="emit('changed')"
    />

    <AutoIllustrationPanel
      v-else-if="tab === 'illustrations' && props.contentId"
      :workspace-id="props.workspaceId"
      :content-id="props.contentId"
      :version-number="props.versionNumber"
      :visible="props.visible && tab === 'illustrations'"
      @changed="emit('changed')"
    />
  </div>
</template>

<style scoped>
.article-visual-workspace {
  display: flex;
  flex-direction: column;
  gap: var(--s4);
}

:deep(.av-tabs) {
  display: inline-flex;
  align-self: flex-start;
  gap: var(--s1);
  padding: var(--s1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}

:deep(.av-tab) {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--s-half);
  min-width: 150px;
  padding: var(--s2) var(--s3);
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-2);
  text-align: left;
  cursor: pointer;
  transition: border-color var(--t-fast), background var(--t-fast), color var(--t-fast);
}

:deep(.av-tab:hover) {
  background: var(--surface);
  color: var(--ink);
}

:deep(.av-tab.is-active) {
  border-color: var(--line);
  background: var(--surface);
  color: var(--ink);
  box-shadow: var(--shadow-1);
}

:deep(.av-tab span) {
  color: var(--muted);
  font-size: var(--text-micro);
  font-weight: var(--fw-regular);
  line-height: 1.35;
}

:deep(.av-tab.is-active span) {
  color: var(--ink-3);
}
</style>
