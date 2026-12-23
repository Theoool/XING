<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

import { queryKeys } from '@/api/queryKeys'
import { getLedgerHealth } from '@/api/topic-ledger'
import PageHead from '@/components/PageHead.vue'
import LedgerCardsTab from '@/components/ledger/LedgerCardsTab.vue'
import LedgerFeedbackTab from '@/components/ledger/LedgerFeedbackTab.vue'
import LedgerGapsTab from '@/components/ledger/LedgerGapsTab.vue'
import LedgerPlanTab from '@/components/ledger/LedgerPlanTab.vue'
import LedgerQuestionsTab from '@/components/ledger/LedgerQuestionsTab.vue'
import LedgerSeriesTab from '@/components/ledger/LedgerSeriesTab.vue'
import { useAppStore } from '@/stores/app'

type Tab = 'cards' | 'plan' | 'series' | 'questions' | 'gaps' | 'feedback'
const TABS: { key: Tab; label: string }[] = [
  { key: 'cards', label: '选题卡' },
  { key: 'plan', label: '排期' },
  { key: 'series', label: '系列' },
  { key: 'questions', label: '受众问题' },
  { key: 'gaps', label: '内容缺口' },
  { key: 'feedback', label: '反馈回流' },
]

const app = useAppStore()
const router = useRouter()
const wsId = computed(() => app.currentWorkspaceId)
const tab = ref<Tab>('cards')

const healthQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.health(wsId.value)),
  queryFn: () => getLedgerHealth(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const health = computed(() => healthQuery.data.value ?? null)

function pct(value: number): string {
  return `${Math.round(value * 100)}%`
}
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead
          eyebrow="栏目 / 判断"
          title="选题账本"
          sub="选题之前：受众在问什么 × 我真懂什么 × 现在发生了什么 —— 汇成一句可被反驳的判断。"
        >
          <template #actions>
            <button type="button" class="btn btn--text btn--sm" @click="router.push('/topics')">回选题台</button>
          </template>
        </PageHead>

        <div class="tabs" role="tablist">
          <button
            v-for="t in TABS"
            :key="t.key"
            type="button"
            class="tab"
            :class="{ active: tab === t.key }"
            role="tab"
            :aria-selected="tab === t.key"
            @click="tab = t.key"
          >
            {{ t.label }}
          </button>
        </div>

        <section v-if="health" class="ledger-health" aria-label="选题账本组合体检">
          <div class="health-line">
            <span class="health-k">近 {{ health.window_days }} 天</span>
            <span class="health-n">{{ health.total }} 张卡</span>
            <span class="health-sep">·</span>
            <span>待处理 {{ health.pending }}</span>
            <span class="health-sep">·</span>
            <span>热点依赖 {{ pct(health.hot_dependency) }}</span>
            <span class="health-sep">·</span>
            <span>常青 {{ pct(health.evergreen_share) }}</span>
            <template v-if="health.oldest_pending_days !== null">
              <span class="health-sep">·</span>
              <span>最老待处理 {{ health.oldest_pending_days }} 天</span>
            </template>
            <template v-if="health.overdue > 0">
              <span class="health-sep">·</span>
              <span class="health-warn">过期未沉底 {{ health.overdue }}</span>
            </template>
          </div>
          <ul v-if="health.warnings.length" class="health-warns">
            <li v-for="w in health.warnings" :key="w.code" class="warn-chip">{{ w.message }}</li>
          </ul>
        </section>

        <LedgerCardsTab v-if="tab === 'cards'" :workspace-id="wsId" />
        <LedgerPlanTab v-else-if="tab === 'plan'" :workspace-id="wsId" />
        <LedgerSeriesTab v-else-if="tab === 'series'" :workspace-id="wsId" />
        <LedgerQuestionsTab v-else-if="tab === 'questions'" :workspace-id="wsId" />
        <LedgerGapsTab v-else-if="tab === 'gaps'" :workspace-id="wsId" />
        <LedgerFeedbackTab v-else :workspace-id="wsId" />
      </div>
    </div>
  </section>
</template>

<style scoped>
.ledger-health { margin: 0 0 18px; padding: 10px 0 2px; border-bottom: 1px solid var(--rule); }
.health-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-family: var(--font-mono); font-size: 12px; color: var(--ink-3); font-variant-numeric: tabular-nums; }
.health-k { color: var(--ink-4); }
.health-n { color: var(--ink-2); }
.health-sep { color: var(--ink-4); }
.health-warn { color: var(--claret); }
.health-warns { list-style: none; margin: 8px 0 10px; padding: 0; display: flex; flex-wrap: wrap; gap: 6px; }
.warn-chip { font-size: 12px; line-height: 1.5; color: var(--ochre, #8A6A1F); }
</style>
