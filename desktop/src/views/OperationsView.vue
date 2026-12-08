<script setup lang="ts">
import { Activity, BarChart3, FileCheck2, Radio, Scale } from 'lucide-vue-next'
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import PageHead from '@/components/PageHead.vue'
import DashboardPanel from '@/views/operations/DashboardPanel.vue'
import DecisionPanel from '@/views/operations/DecisionPanel.vue'
import ReviewPanel from '@/views/operations/ReviewPanel.vue'
import RssPanel from '@/views/operations/RssPanel.vue'
import StrategyPanel from '@/views/operations/StrategyPanel.vue'

type Tab = 'strategy' | 'review' | 'rss' | 'decisions' | 'dashboard'
const route = useRoute()
const router = useRouter()
const tab = ref<Tab>((route.query.tab as Tab) || 'strategy')
const tabs = [
  { key: 'strategy', label: '战略', icon: Activity },
  { key: 'review', label: '审核', icon: FileCheck2 },
  { key: 'rss', label: 'RSS', icon: Radio },
  { key: 'decisions', label: '决策', icon: Scale },
  { key: 'dashboard', label: '看板', icon: BarChart3 },
] as const

watch(tab, (t) => router.replace({ query: { ...route.query, tab: t } }))
watch(() => route.query.tab, (t) => {
  if (typeof t === 'string' && tabs.some((x) => x.key === t)) tab.value = t as Tab
})
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead eyebrow="运营" title="战略、审核、采集与决策" sub="把内容生产之外，但仍影响内容质量的那部分工作放到同一处。">
        <template #actions>
          <div class="segmented">
            <button v-for="t in tabs" :key="t.key" class="segmented__item" :class="{ 'is-active': tab === t.key }" @click="tab = t.key">
              <component :is="t.icon" :size="13" :stroke-width="1.8" />{{ t.label }}
            </button>
          </div>
        </template>
      </PageHead>
      <StrategyPanel v-if="tab === 'strategy'" />
      <ReviewPanel v-else-if="tab === 'review'" />
      <RssPanel v-else-if="tab === 'rss'" />
      <DecisionPanel v-else-if="tab === 'decisions'" />
      <DashboardPanel v-else />
    </div>
  </div>
</template>
