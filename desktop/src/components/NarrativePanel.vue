<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed } from 'vue'

import {
  chooseTopicNarrative,
  getTopicNarrative,
  planTopicNarrative,
  type NarrativeSkeleton,
} from '@/api/narrative'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ workspaceId: string; topicId: string }>()
const app = useAppStore()
const queryClient = useQueryClient()

const queryKey = computed(
  () => ['workspace', props.workspaceId, 'narrative', props.topicId] as const,
)

const planQuery = useQuery({
  queryKey,
  queryFn: () => getTopicNarrative(props.workspaceId, props.topicId),
  enabled: computed(() => !!props.workspaceId && !!props.topicId),
})

const plan = computed(() => planQuery.data.value ?? null)
const skeletons = computed<NarrativeSkeleton[]>(() => plan.value?.skeletons ?? [])

const planMutation = useMutation({
  mutationFn: () => planTopicNarrative(props.workspaceId, props.topicId),
  onSuccess: (data) => {
    queryClient.setQueryData(queryKey.value, data)
    app.toast('已生成叙事骨架', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '生成叙事骨架失败', 'bad'),
})

const chooseMutation = useMutation({
  mutationFn: (skeletonId: string) =>
    chooseTopicNarrative(props.workspaceId, props.topicId, skeletonId),
  onSuccess: (data) => {
    queryClient.setQueryData(queryKey.value, data)
    app.toast('已选定叙事骨架，写作会按它组织段落', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '选定失败', 'bad'),
})

function isChosen(item: NarrativeSkeleton): boolean {
  return plan.value?.chosen_id === item.id
}
</script>

<template>
  <section class="card narrative-panel">
    <div class="narrative-head">
      <div>
        <span class="eyebrow">叙事决策层</span>
        <h2>叙事骨架</h2>
        <p class="narrative-sub">写作前先定「怎么讲」：最多 3 个开场类型互不相同的骨架，选一个再写。</p>
      </div>
      <button
        class="btn btn--sm"
        :disabled="planMutation.isPending.value || planQuery.isLoading.value"
        @click="planMutation.mutate()"
      >
        {{ planMutation.isPending.value ? '正在生成…' : skeletons.length ? '重新生成' : '生成叙事骨架' }}
      </button>
    </div>

    <p v-if="planQuery.isLoading.value" class="narrative-empty">正在读取叙事骨架…</p>
    <p v-else-if="!skeletons.length" class="narrative-empty">
      还没有叙事骨架 —— 生成 2–3 个骨架，选一个再写。
    </p>

    <div v-else class="narrative-list">
      <article
        v-for="item in skeletons"
        :key="item.id"
        class="narrative-item"
        :class="{ 'is-chosen': isChosen(item) }"
      >
        <div class="narrative-item__head">
          <div class="row gap-2 wrap">
            <strong>{{ item.name }}</strong>
            <span class="chip chip--plain">{{ item.opening_type }}</span>
            <span class="chip chip--plain">{{ item.perspective }}</span>
            <span v-if="isChosen(item)" class="chip chip--ok">已选定</span>
          </div>
          <button
            class="btn btn--sm"
            :class="{ 'btn--primary': !isChosen(item) }"
            :disabled="chooseMutation.isPending.value || isChosen(item)"
            @click="chooseMutation.mutate(item.id)"
          >
            {{ isChosen(item) ? '使用中' : '选它' }}
          </button>
        </div>
        <ol class="narrative-sections">
          <li v-for="(section, index) in item.sections" :key="index">
            <span class="chip chip--plain mono">{{ section.function }}</span>
            <span>{{ section.purpose }}</span>
          </li>
        </ol>
        <p class="narrative-closing"><span class="muted">收束：</span>{{ item.closing }}</p>
        <p v-if="item.rationale" class="narrative-rationale">{{ item.rationale }}</p>
      </article>
    </div>
  </section>
</template>

<style scoped>
.narrative-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s4); }
.narrative-head h2 { margin: var(--s1) 0 var(--s1-5); font-family: var(--font-display); font-size: var(--text-title-sm); }
.narrative-sub { margin: 0; color: var(--ink-2); font-size: var(--text-body-sm); line-height: 1.6; }
.narrative-empty { margin: var(--s3-5) 0 0; color: var(--ink-3); font-size: var(--text-body-sm); }
.narrative-list { display: grid; gap: var(--s3); margin-top: var(--s3-5); }
.narrative-item { border: 1px solid var(--line); border-radius: var(--r-none); padding: var(--s3) var(--s3-5); background: var(--surface-2); }
.narrative-item.is-chosen { border-color: var(--accent-line); background: var(--accent-soft); }
.narrative-item__head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s3); }
.narrative-sections { margin: var(--s2-5) 0 var(--s2); padding-left: var(--s5); display: grid; gap: var(--s1-5); font-size: var(--text-body-sm); line-height: 1.6; }
.narrative-sections li { display: flex; align-items: baseline; gap: var(--s2); }
.narrative-closing { margin: 0; font-size: var(--text-body-sm); line-height: 1.6; }
.narrative-rationale { margin: var(--s1-5) 0 0; color: var(--ink-3); font-size: var(--text-caption); line-height: 1.6; }
</style>
