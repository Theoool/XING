<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { computed, ref } from 'vue'

import { queryKeys } from '@/api/queryKeys'
import {
  getLedgerFeedback,
  type LedgerFeedback,
  type LedgerFeedbackGroup,
} from '@/api/topic-ledger'

const props = defineProps<{ workspaceId: string }>()

const WINDOWS = [30, 90, 180, 365]
const ORIGIN_TEXT: Record<string, string> = { DEMAND: '需求侧', ASSET: '资产侧', TRIGGER: '触发侧' }

const windowDays = ref(90)

const feedbackQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.feedback(props.workspaceId, windowDays.value)),
  queryFn: () => getLedgerFeedback(props.workspaceId, windowDays.value),
  enabled: computed(() => !!props.workspaceId),
})
const data = computed<LedgerFeedback | null>(() => feedbackQuery.data.value ?? null)

function pct(value: number | null): string {
  if (value === null) return '—'
  return `${(value * 100).toFixed(1)}%`
}

type GroupKind = 'series' | 'origin' | 'pillar'

const groups = computed<{ kind: GroupKind; title: string; rows: LedgerFeedbackGroup[] }[]>(() => {
  const value = data.value
  if (!value) return []
  return [
    { kind: 'series', title: '按系列', rows: value.by_series },
    { kind: 'origin', title: '按来源', rows: value.by_origin },
    { kind: 'pillar', title: '按栏目', rows: value.by_pillar },
  ]
})

function groupName(kind: GroupKind, row: LedgerFeedbackGroup): string {
  if (kind === 'origin') return ORIGIN_TEXT[row.name] ?? row.name
  return row.name
}

function num(value: number): string {
  return value.toLocaleString('zh-CN')
}
</script>

<template>
  <div>
    <div class="query">
      <div class="chips" role="group" aria-label="统计窗口">
        <button
          v-for="days in WINDOWS"
          :key="days"
          type="button"
          class="fchip"
          :class="{ on: windowDays === days }"
          :aria-pressed="windowDays === days"
          @click="windowDays = days"
        >
          近 {{ days }} 天
        </button>
      </div>
      <span v-if="data" class="fb-sum">
        已发布 {{ data.published_cards }} 张卡 · 总播放 {{ num(data.total_views) }} · 平均互动率
        {{ pct(data.avg_engagement_rate) }}
      </span>
    </div>

    <p v-if="feedbackQuery.isLoading.value" class="lede">正在汇总反馈…</p>
    <div v-else-if="!data || data.published_cards === 0" class="empty-manuscript">
      <h3>还没有已发布的内容</h3>
      <p>卡片选定 → 成稿 → 发布并录入指标之后，这里会把表现折回系列、来源和栏目。</p>
    </div>
    <template v-else>
      <div class="fb-groups">
        <section v-for="block in groups" :key="block.kind" class="fb-group">
          <h3 class="fb-title">{{ block.title }}</h3>
          <p v-if="!block.rows.length" class="fb-empty">暂无数据</p>
          <div v-for="row in block.rows" :key="row.key" class="fb-row">
            <span class="fb-name clamp-1">{{ groupName(block.kind, row) }}</span>
            <span class="fb-meta">{{ row.published }} 张 · 分位 {{ pct(row.outcome) }}</span>
            <span class="fb-factor" :class="{ up: row.factor > 1, down: row.factor < 1 }">
              ×{{ row.factor.toFixed(3) }}
            </span>
          </div>
        </section>
      </div>

      <div class="ledger">
        <div class="ledger-head lg-fb">
          <span>已发布的卡</span>
          <span>系列</span>
          <span>播放</span>
          <span>互动率</span>
          <span>分位</span>
        </div>
        <div v-for="card in data.cards" :key="card.card_id" class="ledger-row lg-fb">
          <div class="row-main">
            <div class="entry-title clamp-2">{{ card.title }}</div>
            <div class="entry-meta">{{ card.platform ?? '—' }} · 发布 {{ card.published_count }} 次</div>
          </div>
          <span class="sm">{{ card.series_name ?? '—' }}</span>
          <span class="cell-time">{{ num(card.views) }}</span>
          <span class="cell-time">{{ pct(card.engagement_rate) }}</span>
          <span class="cell-time">{{ pct(card.outcome) }}</span>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.query { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); margin-bottom: var(--s2-5); }
.fchip { height: 24px; padding: 0 var(--s2-5); font-size: var(--text-caption); color: var(--ink-2); background: transparent; border: 1px solid var(--rule); border-radius: 0; cursor: pointer; }
.fchip:hover { border-color: var(--rule-strong); }
.fchip.on { color: var(--cinnabar); border-color: var(--cinnabar); background: var(--cinnabar-wash); }
.fb-sum { font-family: var(--font-mono); font-size: var(--text-caption); color: var(--ink-3); }
.lede { padding: var(--s3) 0; font-size: var(--text-body-sm); color: var(--ink-3); }
.fb-groups { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--s3-5); margin: var(--s3-5) 0 var(--s5-5); }
.fb-group { border: 1px solid var(--rule); padding: var(--s2-5) var(--s3); }
.fb-title { margin: 0 0 var(--s1-5); font-size: var(--text-caption); font-weight: var(--fw-medium); color: var(--ink-3); }
.fb-empty { margin: 0; font-size: var(--text-caption); color: var(--ink-4); }
.fb-row { display: flex; align-items: baseline; gap: var(--s2); padding: var(--s1-5) 0; border-top: 1px solid var(--rule); font-size: var(--text-body-sm); }
.fb-row:first-of-type { border-top: none; }
.fb-name { flex: 1; min-width: 0; color: var(--ink); }
.fb-meta { font-family: var(--font-mono); font-size: var(--text-caption); color: var(--ink-3); white-space: nowrap; }
.fb-factor { font-family: var(--font-mono); font-size: var(--text-caption); color: var(--ink-2); white-space: nowrap; }
.fb-factor.up { color: var(--ok, #2F6B4F); }
.fb-factor.down { color: var(--claret); }
.lg-fb { grid-template-columns: minmax(0, 1fr) 120px 80px 88px 72px; }
.ledger-row.lg-fb { grid-template-columns: minmax(0, 1fr) 120px 80px 88px 72px; }
</style>
