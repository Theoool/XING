<script setup lang="ts">
import { ref } from 'vue'

import AutoIllustrationPanel from '@/components/AutoIllustrationPanel.vue'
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
</script>

<template>
  <div class="article-visual-workspace">
    <div class="av-tabs" role="tablist" aria-label="文中视觉模式">
      <button
        class="av-tab"
        :class="{ 'is-active': tab === 'graphics' }"
        role="tab"
        :aria-selected="tab === 'graphics'"
        @click="tab = 'graphics'"
      >
        信息图
        <span>从正文提炼 16:9 观点卡</span>
      </button>
      <button
        class="av-tab"
        :class="{ 'is-active': tab === 'illustrations' }"
        role="tab"
        :aria-selected="tab === 'illustrations'"
        @click="tab = 'illustrations'"
      >
        自动配图
        <span>素材库 / 网络 / AI 候选</span>
      </button>
    </div>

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
  gap: 16px;
}

.av-tabs {
  display: inline-flex;
  align-self: flex-start;
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}

.av-tab {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  min-width: 150px;
  padding: 8px 13px;
  border: 1px solid transparent;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--ink-2);
  text-align: left;
  cursor: pointer;
  transition: border-color var(--t-fast), background var(--t-fast), color var(--t-fast);
}

.av-tab:hover {
  background: var(--surface);
  color: var(--ink);
}

.av-tab.is-active {
  border-color: var(--line);
  background: var(--surface);
  color: var(--ink);
  box-shadow: var(--shadow-1);
}

.av-tab span {
  color: var(--muted);
  font-size: 10px;
  font-weight: 400;
  line-height: 1.35;
}

.av-tab.is-active span {
  color: var(--ink-3);
}
</style>
