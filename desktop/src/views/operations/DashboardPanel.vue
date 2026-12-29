<script setup lang="ts">
import { RefreshCw } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'

import { fetchCostStats, fetchQualityStats, type CostStats, type QualityStats } from '@/api/analytics'
import EmptyState from '@/components/EmptyState.vue'
import MeterBar from '@/components/MeterBar.vue'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const quality = ref<QualityStats | null>(null)
const cost = ref<CostStats | null>(null)
const loading = ref(true)
const canQuality = computed(() => app.currentWorkspace?.permissions?.includes('analytics:read') || app.currentWorkspace?.role === 'OWNER')
const canCost = computed(() => app.currentWorkspace?.permissions?.includes('analytics:cost') || app.currentWorkspace?.role === 'OWNER')

async function load() {
  loading.value = true
  try {
    const [q, c] = await Promise.all([
      canQuality.value ? fetchQualityStats(app.currentWorkspaceId).catch(() => null) : Promise.resolve(null),
      canCost.value ? fetchCostStats(app.currentWorkspaceId).catch(() => null) : Promise.resolve(null),
    ])
    quality.value = q
    cost.value = c
  } finally { loading.value = false }
}

function pct(v: number | null) {
  if (v == null) return '—'
  return v <= 1 ? `${Math.round(v * 100)}%` : v.toFixed(2)
}

onMounted(load)
</script>

<template>
  <div class="col gap-4">
    <div class="row gap-2"><span class="section__title">质量与成本</span><span class="spacer" /><button class="btn btn--sm btn--ghost" :disabled="loading" @click="load"><RefreshCw :size="13" :class="{ spin: loading }" />刷新</button></div>

    <div v-if="loading" class="col gap-2"><div v-for="i in 4" :key="i" class="skeleton" style="height: 70px" /></div>
    <template v-else>
      <div class="section">
        <div class="section__head"><span class="section__title">质量指标</span><span class="mono muted">{{ quality ? `${quality.period_start.slice(0,10)} → ${quality.period_end.slice(0,10)}` : '无权限' }}</span></div>
        <div v-if="quality" class="metric-grid">
          <div v-for="m in quality.metrics" :key="m.key" class="card metric-card">
            <div class="row"><span>{{ m.label }}</span><span class="spacer" /><span class="mono">{{ pct(m.value) }}</span></div>
            <MeterBar :value="m.value == null ? 0 : (m.value <= 1 ? m.value * 100 : Math.min(100, m.value))" tone="accent" />
            <span class="mono muted">{{ m.numerator != null ? `${m.numerator}/${m.denominator}` : '—' }}<template v-if="m.target != null"> · 目标 {{ pct(m.target) }}</template></span>
          </div>
        </div>
        <EmptyState v-else title="没有质量看板权限" body="请联系管理员开放权限。" />
      </div>

      <div class="section">
        <div class="section__head"><span class="section__title">成本</span><span class="mono muted">{{ cost ? `${cost.currency} · ${cost.calls} 次调用` : '无权限' }}</span></div>
        <template v-if="cost">
          <div class="cost-grid">
            <div class="card metric-card"><span class="cost-num">{{ cost.total_cost.toFixed(2) }}</span><span class="mono muted">总成本 {{ cost.currency }}</span></div>
            <div class="card metric-card"><span class="cost-num">{{ cost.total_tokens.toLocaleString() }}</span><span class="mono muted">总 token</span></div>
            <div class="card metric-card"><span class="cost-num">{{ cost.avg_cost_per_call.toFixed(4) }}</span><span class="mono muted">单次调用</span></div>
            <div class="card metric-card"><span class="cost-num">{{ cost.calls }}</span><span class="mono muted">调用次数</span></div>
          </div>

          <div class="bucket-grid">
            <div class="card bucket-card" v-for="group in [
              { title: '按模型', rows: cost.by_model },
              { title: '按用途', rows: cost.by_purpose },
              { title: '按任务', rows: cost.by_task_type },
              { title: '按 Agent', rows: cost.by_agent },
            ]" :key="group.title">
              <div class="section__head"><span class="section__title">{{ group.title }}</span></div>
              <div v-for="row in group.rows.slice(0, 6)" :key="row.key" class="bucket-row">
                <span class="truncate">{{ row.label || row.key }}</span>
                <span class="mono muted">{{ row.calls }} 次</span>
                <span class="mono">{{ row.cost.toFixed(3) }}</span>
              </div>
              <div v-if="!group.rows.length" class="muted" style="font-size: var(--text-caption)">暂无数据</div>
            </div>
          </div>
        </template>
        <EmptyState v-else title="没有成本看板权限" body="请联系管理员开放权限。" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.metric-grid, .cost-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: var(--s2-5); }
.metric-card { padding: var(--s3) var(--s3-5); display: flex; flex-direction: column; gap: var(--s2); }
.metric-card > .row { font-size: var(--text-caption); }
.cost-num { font-family: var(--font-mono); font-size: var(--text-title); color: var(--ink); }
.bucket-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr)); gap: var(--s2-5); margin-top: var(--s2-5); }
.bucket-card { padding: var(--s3) var(--s3-5); }
.bucket-row { display: flex; align-items: center; gap: var(--s2); padding: var(--s1-5) 0; border-bottom: 1px solid var(--line); font-size: var(--text-caption); }
.bucket-row:last-child { border-bottom: 0; }
.bucket-row .truncate { flex: 1; min-width: 0; }
@container viewport (width < 960px) { .bucket-grid { grid-template-columns: 1fr; } }
</style>
