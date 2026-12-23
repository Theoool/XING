<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import PageHead from '@/components/PageHead.vue'
import { useAppStore } from '@/stores/app'
import DashboardPanel from '@/views/operations/DashboardPanel.vue'
import DecisionPanel from '@/views/operations/DecisionPanel.vue'
import ReviewPanel from '@/views/operations/ReviewPanel.vue'
import RssPanel from '@/views/operations/RssPanel.vue'
import StrategyPanel from '@/views/operations/StrategyPanel.vue'

type Tab = 'strategy' | 'review' | 'rss' | 'decisions' | 'dashboard'
const route = useRoute()
const router = useRouter()
const app = useAppStore()
const tab = ref<Tab>((route.query.tab as Tab) || 'strategy')
const tabs = [
  { key: 'strategy', label: '战略' },
  { key: 'review', label: '审核' },
  { key: 'rss', label: '订阅源（RSS）' },
  { key: 'decisions', label: '决策' },
  { key: 'dashboard', label: '看板' },
] as const

const ROLE_LABEL: Record<string, string> = { OWNER: '所有者', ADMIN: '管理员', EDITOR: '编辑', VIEWER: '只读' }
const roleText = computed(() => ROLE_LABEL[app.currentWorkspace?.role ?? ''] ?? '成员')

watch(tab, (t) => router.replace({ query: { ...route.query, tab: t } }))
watch(
  () => route.query.tab,
  (t) => {
    if (typeof t === 'string' && tabs.some((x) => x.key === t)) tab.value = t as Tab
  },
)
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead eyebrow="治理 / 运营" title="运营" :sub="`当前身份：${roleText} · 内容治理：战略、审核、订阅源与决策。`" />
        <div class="ops-layout">
          <nav class="ops-nav" aria-label="运营分区">
            <button
              v-for="t in tabs"
              :key="t.key"
              class="ops-navbtn"
              :class="{ active: tab === t.key }"
              :aria-current="tab === t.key ? 'page' : undefined"
              @click="tab = t.key"
            >
              <span>{{ t.label }}</span>
            </button>
          </nav>
          <div class="ops-content">
            <StrategyPanel v-if="tab === 'strategy'" />
            <ReviewPanel v-else-if="tab === 'review'" />
            <RssPanel v-else-if="tab === 'rss'" />
            <DecisionPanel v-else-if="tab === 'decisions'" />
            <DashboardPanel v-else />
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
