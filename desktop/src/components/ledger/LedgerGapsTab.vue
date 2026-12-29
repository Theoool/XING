<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref } from 'vue'

import { describeError } from '@/api/client'
import { queryKeys } from '@/api/queryKeys'
import { listTopicGaps, updateLedgerQuestion, type TopicGapItem } from '@/api/topic-ledger'
import { relativeTime } from '@/lib/format'

const props = defineProps<{ workspaceId: string }>()

const FREQS: { value: number; label: string }[] = [
  { value: 1, label: '全部' },
  { value: 2, label: '被问 ≥ 2' },
  { value: 3, label: '被问 ≥ 3' },
]
const minFrequency = ref(1)

const queryClient = useQueryClient()
function invalidate() {
  void queryClient.invalidateQueries({ queryKey: queryKeys.ledger.all(props.workspaceId) })
}

const gapsQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.gaps(props.workspaceId, minFrequency.value)),
  queryFn: () =>
    listTopicGaps(props.workspaceId, { min_frequency: minFrequency.value }),
  enabled: computed(() => !!props.workspaceId),
})
const gap = computed(() => gapsQuery.data.value ?? null)
const items = computed<TopicGapItem[]>(() => gap.value?.items ?? [])

const busyId = ref('')
const actionError = ref('')

function percent(value: number): string {
  return `${Math.round(value * 100)}%`
}

async function markAnswered(item: TopicGapItem) {
  if (busyId.value) return
  busyId.value = item.question_id
  actionError.value = ''
  try {
    await updateLedgerQuestion(props.workspaceId, item.question_id, { status: 'ANSWERED' })
    invalidate()
  } catch (error) {
    actionError.value = describeError(error)
  } finally {
    busyId.value = ''
  }
}
</script>

<template>
  <div>
    <div class="query">
      <div class="chips" role="group" aria-label="被问次数筛选">
        <button
          v-for="f in FREQS"
          :key="f.value"
          type="button"
          class="fchip"
          :class="{ on: minFrequency === f.value }"
          :aria-pressed="minFrequency === f.value"
          @click="minFrequency = f.value"
        >
          {{ f.label }}
        </button>
      </div>
    </div>

    <p v-if="actionError" class="inline-error">{{ actionError }}</p>

    <div v-if="gap" class="gap-stats" aria-label="缺口概况">
      <div class="gap-stat"><span class="num">{{ gap.competitor_total }}</span><span class="lbl">竞品问题</span></div>
      <div class="gap-stat"><span class="num">{{ gap.open }}</span><span class="lbl">还开着</span></div>
      <div class="gap-stat"><span class="num">{{ gap.covered }}</span><span class="lbl">已被我覆盖</span></div>
      <div class="gap-stat gap-stat--accent"><span class="num">{{ gap.gaps }}</span><span class="lbl">缺口</span></div>
    </div>

    <div class="sheet-block">
      <p v-if="gapsQuery.isLoading.value" class="lede">正在对比竞品问题与我的覆盖…</p>
      <div v-else-if="!items.length" class="empty-manuscript">
        <h3>没有缺口</h3>
        <p>竞品评论区里还没被我们覆盖的问题会出现在这里。先在作者详情页打开评论采集、从评论里抽受众问题。</p>
      </div>
      <div v-else class="ledger">
        <div class="ledger-head lg-gaps">
          <span>他们在问</span>
          <span>被问</span>
          <span>像我的问题</span>
          <span>出处</span>
          <span />
        </div>
        <div v-for="item in items" :key="item.question_id" class="ledger-row lg-gaps">
          <div class="row-main">
            <div class="entry-title clamp-2">{{ item.question }}</div>
            <div class="entry-meta">
              <span v-if="item.audience">{{ item.audience }}</span>
              <span v-if="item.audience" class="sep">·</span>
              <span>最近 {{ relativeTime(item.last_asked_at) }}</span>
            </div>
          </div>
          <span class="cell-13 mono">×{{ item.frequency }}</span>
          <span class="cell-time">{{ percent(item.similarity) }}</span>
          <span class="cell-time">{{ item.comment_ids.length }} 条评论</span>
          <div class="row-action">
            <button type="button" class="btn btn--inline btn--sm" :disabled="busyId === item.question_id" @click="markAnswered(item)">我已答过</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.fchip { height: 24px; padding: 0 var(--s2-5); font-size: var(--text-caption); color: var(--ink-2); background: transparent; border: 1px solid var(--rule); border-radius: 0; cursor: pointer; }
.fchip:hover { border-color: var(--rule-strong); }
.fchip.on { color: var(--cinnabar); border-color: var(--cinnabar); background: var(--cinnabar-wash); }
.gap-stats { display: flex; gap: var(--s7); margin: 0 0 var(--s4-5); padding: var(--s3-5) 0; border-top: 1px solid var(--rule); border-bottom: 1px solid var(--rule); }
.gap-stat { display: flex; flex-direction: column; gap: var(--s-half); }
.gap-stat .num { font-family: var(--font-mono); font-size: var(--text-title); font-variant-numeric: tabular-nums; color: var(--ink); }
.gap-stat .lbl { font-size: var(--text-caption); color: var(--ink-3); }
.gap-stat--accent .num { color: var(--cinnabar); }
.lg-gaps { grid-template-columns: minmax(0, 1fr) 56px 92px 86px 110px; }
.ledger-row.lg-gaps { grid-template-columns: minmax(0, 1fr) 56px 92px 86px 110px; }
.lede { padding: var(--s4) 0; font-size: var(--text-body-sm); color: var(--ink-3); }
.inline-error { margin: 0 0 var(--s2-5); font-size: var(--text-body-sm); color: var(--claret); }
.mono { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
</style>
