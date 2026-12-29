<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { ArrowUpRight, ChevronDown } from 'lucide-vue-next'

import CreativeSessionPanel from '@/components/CreativeSessionPanel.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import MeterBar from '@/components/MeterBar.vue'
import { DISCOVER_CONTEXT } from './context'

const controller = inject(DISCOVER_CONTEXT)
if (!controller) throw new Error('DiscoverRecPanel must be used inside DiscoverView')
const {
  STATUS_CHIPS, angleLine, assetCandidates, assetQuery, currentLeads, emptyLeadDescription, hasRelevance, headline, highlightedIdeaId,
  highlightedLeadId, isLeadExpanded, judgeMutation, leadLoading, leadMetrics, leadPrimaryMeta, leadStateLabel, leadStateTone, matchError,
  onlyRelevant, onlyUnresearched, openBrief, openRecommendation, openResearched, pipeline, pipelineBusy, pipelineProgress, pipelineStep,
  promoteMutation, recReason, recSourceLabel, relativeTime, research, researchError, researchStatus, researchingKey, router,
  runAssetPipeline, setStatusFilter, statusFilter, switchTab, tab, tabCount, toggleLeadRow, toggleRelevant, toggleUnresearched,
  topRecommendation, wsId,
} = controller

const leadLoadingAny = computed(() => leadLoading.value)

/* 线索类型分段：文字沿用原来的「名称 + 条数」，不改 .seg-item 里的排版。 */
const tabItems = computed(() => [
  { value: 'hot', label: `热点 ${tabCount('hot')}` },
  { value: 'match', label: `匹配 ${tabCount('match')}` },
  { value: 'asset', label: `资产派生 ${tabCount('asset')}` },
])
const tabValue = computed({
  get: () => tab.value,
  set: (value: string) => {
    if (value === 'hot' || value === 'match' || value === 'asset') switchTab(value)
  },
})

/* ── 筛选浮纸：状态 + 是否与我有关 ────────────────────────────── */
const filterOpen = ref(false)
const appliedCount = computed(() => {
  let n = 0
  if (statusFilter.value !== 'ALL') n++
  if (tab.value === 'hot' && !onlyRelevant.value) n++
  if (tab.value === 'match' && !onlyUnresearched.value) n++
  return n
})
const appliedTags = computed(() => {
  const tags: Array<{ key: string; label: string; value: string; remove: () => void }> = []
  if (statusFilter.value !== 'ALL') {
    const label = STATUS_CHIPS.find((c: { value: string; label: string }) => c.value === statusFilter.value)?.label ?? ''
    tags.push({ key: 'status', label: '状态', value: label, remove: () => setStatusFilter('ALL') })
  }
  if (tab.value === 'hot' && !onlyRelevant.value) {
    tags.push({ key: 'rel', label: '范围', value: '全部线索', remove: () => toggleRelevant() })
  }
  if (tab.value === 'match' && !onlyUnresearched.value) {
    tags.push({ key: 'unres', label: '范围', value: '含已调研', remove: () => toggleUnresearched() })
  }
  return tags
})
function clearFilters() {
  if (statusFilter.value !== 'ALL') setStatusFilter('ALL')
  if (tab.value === 'hot' && !onlyRelevant.value) toggleRelevant()
  if (tab.value === 'match' && !onlyUnresearched.value) toggleUnresearched()
}
</script>

<template>
  <div>
    <div class="query">
      <BaseTabs v-model="tabValue" :items="tabItems" variant="seg" aria-label="线索类型" />
      <div v-if="tab !== 'asset'" class="query-right">
        <button class="btn btn--text btn--sm" :aria-expanded="filterOpen" @click="filterOpen = !filterOpen">
          筛选{{ appliedCount ? ` (${appliedCount})` : '' }}
        </button>
        <button v-if="appliedCount" class="btn btn--text btn--sm" @click="clearFilters">清除</button>
        <button
          class="btn btn--text btn--sm"
          :disabled="judgeMutation.isPending.value"
          @click="judgeMutation.mutate(tab === 'match' ? 'match' : 'hot')"
        >
          {{ tab === 'hot' ? '判定前 30 条' : '再判一批' }}
        </button>
      </div>
      <div v-else class="query-right">
        <span class="keys-hint">{{ pipeline?.assets_total ?? '—' }} 篇资产 · {{ pipeline?.asset_ideas ?? '—' }} 条候选</span>
        <button class="btn btn--text btn--sm" @click="router.push('/library')">补资产</button>
      </div>
    </div>

    <!-- 筛选浮纸：分组复选，应用后条件以 13px 文本显示 -->
    <div v-if="tab !== 'asset' && filterOpen" class="filter-pop" role="dialog" aria-label="筛选线索">
      <div class="fp-group">
        <div class="fp-label">状态</div>
        <button
          v-for="chip in STATUS_CHIPS"
          :key="chip.value"
          class="fp-row"
          role="checkbox"
          :aria-checked="statusFilter === chip.value"
          @click="setStatusFilter(chip.value)"
        >
          <span class="chk" :class="{ on: statusFilter === chip.value }" />
          <span>{{ chip.label }}</span>
        </button>
      </div>
      <div class="fp-group">
        <div class="fp-label">{{ tab === 'hot' ? '与我有关' : '调研状态' }}</div>
        <button
          v-if="tab === 'hot'"
          class="fp-row"
          role="checkbox"
          :aria-checked="onlyRelevant"
          @click="toggleRelevant"
        >
          <span class="chk" :class="{ on: onlyRelevant }" />
          <span>只看和我资产 / 画像有关的线索</span>
        </button>
        <button
          v-else
          class="fp-row"
          role="checkbox"
          :aria-checked="onlyUnresearched"
          @click="toggleUnresearched"
        >
          <span class="chk" :class="{ on: onlyUnresearched }" />
          <span>只看还没调研过的</span>
        </button>
      </div>
      <div class="fp-foot">
        <button class="btn btn--text btn--sm" @click="clearFilters">重置</button>
        <button class="btn btn--primary btn--sm" @click="filterOpen = false">应用</button>
      </div>
    </div>

    <div v-if="tab !== 'asset' && appliedTags.length" class="filter-line">
      <span>已应用</span>
      <span v-for="tag in appliedTags" :key="tag.key" class="filter-tag">
        <b>{{ tag.label }}：</b>{{ tag.value }}
        <button :aria-label="`移除${tag.label}筛选`" @click="tag.remove()">×</button>
      </span>
    </div>

    <!-- 今日优先 -->
    <div v-if="tab === 'hot' && topRecommendation" class="focus-wrap" style="margin-bottom: var(--s5)">
      <article class="focus-paper" style="padding: var(--s5) var(--s6)" @click="openRecommendation(topRecommendation)">
        <div class="focus-top" style="margin-bottom: var(--s2-5)">
          <span class="sm sm--todo"><i />今日优先</span>
          <span class="mono">{{ recSourceLabel(topRecommendation) }}</span>
        </div>
        <h2 class="focus-title" style="font-size: var(--text-title)">{{ topRecommendation.title }}</h2>
        <p class="focus-reason" style="margin-top: var(--s2)">{{ recReason(topRecommendation) }}</p>
      </article>
    </div>

    <div v-if="researchingKey" class="sheet-block" style="margin-bottom: var(--s3-5); padding: var(--s3) var(--s5)">
      <div class="row gap-2">
        <span class="sm sm--todo"><i />{{ researchStatus || '正在调研…' }}</span>
        <span class="mono">{{ researchingKey.startsWith('hot:') ? '热点线索' : '匹配线索' }} · 完成后自动进入选题池</span>
      </div>
      <div style="margin-top: var(--s2)"><MeterBar :value="60" tone="accent" :height="2" /></div>
    </div>
    <div v-if="researchError" class="state-fail" role="alert" style="margin-bottom: var(--s3-5)">
      <p>{{ researchError }}</p>
    </div>

    <!-- 线索 -->
    <template v-if="tab !== 'asset'">
      <div v-if="tab === 'match' && matchError" class="empty-manuscript">
        <h3>还没有外部匹配</h3>
        <p>{{ matchError }}</p>
        <div style="margin-top: var(--s3-5)">
          <button class="btn btn--primary" @click="router.push('/operations?tab=strategy')">先建战略</button>
        </div>
      </div>
      <div v-else-if="leadLoadingAny" class="sheet-block">
        <div class="state-stack">
          <div v-for="i in 6" :key="i" class="state-row">
            <span class="state-line" :style="{ width: `${72 - i * 4}%` }" />
            <span class="state-line state-line--sub" :style="{ width: '32%' }" />
          </div>
        </div>
      </div>
      <div v-else-if="!currentLeads.length" class="empty-manuscript">
        <h3>还没有符合条件的线索</h3>
        <p>{{ emptyLeadDescription }} 添加订阅源后，相关报道会汇总到这里。</p>
        <div style="margin-top: var(--s3-5)">
          <button class="btn btn--primary" @click="router.push('/operations?tab=rss')">添加来源</button>
        </div>
      </div>
      <div v-else class="sheet-block">
        <div class="ledger">
          <div
            v-for="item in currentLeads"
            :key="item.event_id"
            class="ledger-row lg-discover"
            :class="{ selected: highlightedLeadId === item.event_id }"
            :data-row-id="item.event_id"
            :style="item.verdict?.tier === 'none' ? 'opacity:.62' : ''"
            @click="toggleLeadRow(item)"
          >
            <div class="row-main">
              <div class="entry-title clamp2">{{ headline(item) }}</div>
              <div v-if="angleLine(item)" class="entry-sub clamp2">{{ angleLine(item) }}</div>
              <div class="entry-meta">
                <span>{{ leadPrimaryMeta(item) }}</span>
                <span class="sep">·</span>
                <span>{{ relativeTime(item.published_at) }}</span>
                <span class="sep">·</span>
                <span class="sm sm--sm" :class="`sm--${leadStateTone(item) === 'ok' ? 'ok' : leadStateTone(item) === 'warn' ? 'wait' : 'neutral'}`">
                  <i />{{ leadStateLabel(item) }}
                </span>
                <span v-if="item.verdict?.evidence" class="sep">·</span>
                <span v-if="item.verdict?.evidence">「{{ item.verdict.evidence }}」</span>
              </div>

              <!-- 行内展开：依据与度量 -->
              <div v-if="isLeadExpanded(item)" style="margin-top: var(--s3-5); border-top: 1px solid var(--rule); padding-top: var(--s3)" @click.stop>
                <p v-if="headline(item) !== item.title" class="mono" style="margin-bottom: var(--s2)">原文：{{ item.title }}</p>
                <div v-if="hasRelevance(item)" class="entry-meta" style="margin-bottom: var(--s2-5)">
                  <span v-if="item.profile_match_score !== undefined">IP {{ Math.round(item.profile_match_score * 100) }}</span>
                  <span v-if="item.strategy_match_score !== undefined">战略 {{ Math.round(item.strategy_match_score * 100) }}</span>
                  <span v-if="item.asset_match_score !== undefined">资产 {{ Math.round(item.asset_match_score * 100) }}</span>
                  <span v-if="tab === 'match' && item.style_match_score !== undefined">风格 {{ Math.round(item.style_match_score * 100) }}</span>
                  <em v-if="item.match_reasons?.length">{{ item.match_reasons.join('；') }}</em>
                  <em v-else-if="item.context_missing">还没有画像/战略，当前只按热度排序</em>
                </div>
                <div style="display: grid; gap: var(--s2); max-width: 520px">
                  <div v-for="metric in leadMetrics(item)" :key="metric.label" class="row gap-3">
                    <span class="mono" style="width: 64px">{{ metric.label }}</span>
                    <MeterBar :value="metric.value" :tone="metric.tone" :height="2" />
                    <em class="mono" style="width: 40px; text-align: right">{{ metric.display }}</em>
                  </div>
                </div>
              </div>
            </div>
            <div class="row-action">
              <button v-if="item.researching_topic_id" class="btn btn--inline" @click.stop="openResearched(item.researching_topic_id)">查看选题</button>
              <button v-else class="btn btn--inline" :disabled="!!researchingKey" @click.stop="research(item)">调研</button>
              <button class="row-more" :aria-label="isLeadExpanded(item) ? '收起详情' : '展开详情'" @click.stop="toggleLeadRow(item)">
                <ChevronDown :size="16" :stroke-width="1.5" :style="isLeadExpanded(item) ? 'transform: rotate(180deg)' : ''" />
              </button>
            </div>
          </div>
        </div>
        <div class="ledger-foot">
          <span class="mono">热点线看「现在发生了什么」，匹配线看「为什么与你有关」</span>
        </div>
      </div>
    </template>

    <!-- 资产派生 -->
    <template v-else>
      <div v-if="pipeline" class="sheet-block" style="margin-bottom: var(--s3-5)">
        <div class="sec-head" style="padding-top: var(--s2-5)">
          <h2 class="sec-title">从资产生成候选</h2>
          <span class="sec-meta">{{ pipeline.assets_total }} 篇资产 · {{ pipeline.assets_with_body }} 篇有正文</span>
        </div>
        <div class="entry-meta" style="gap: var(--s3-5); margin-bottom: var(--s3)">
          <span>资产 {{ pipeline.assets_total }}</span>
          <span>已整理 {{ pipeline.assets_with_atoms }}</span>
          <span>要点 {{ pipeline.atoms_total }}</span>
          <span>资产信号 {{ pipeline.asset_signals }}</span>
          <span>创意 {{ pipeline.asset_ideas }}</span>
        </div>
        <div class="row gap-3" style="flex-wrap: wrap">
          <button class="btn btn--secondary btn--sm" :disabled="pipelineBusy || pipeline.assets_with_body === 0" @click="runAssetPipeline">
            {{
              pipelineBusy
                ? '正在整理…'
                : pipeline.missing_atom_count
                  ? `整理 ${pipeline.missing_atom_count} 篇资产并生成候选`
                  : pipeline.asset_ideas
                    ? '再生成一批候选'
                    : '生成资产派生候选'
            }}
          </button>
          <span class="mono">{{ pipelineStep || `${pipeline.assets_total} 篇资产预计 3–6 分钟完成` }}</span>
          <span class="grow" />
          <CreativeSessionPanel :workspace-id="wsId" />
        </div>
        <div v-if="pipelineBusy" style="margin-top: var(--s3)"><MeterBar :value="pipelineProgress" tone="accent" :height="2" /></div>
      </div>

      <div v-if="assetQuery.isLoading.value" class="sheet-block">
        <div class="state-stack">
          <div v-for="i in 3" :key="i" class="state-row"><span class="state-line" :style="{ width: `${70 - i * 8}%` }" /></div>
        </div>
      </div>
      <div v-else-if="!assetCandidates.length" class="empty-manuscript">
        <h3>还没有资产派生候选</h3>
        <p>先生成一批候选，再回来挑选要写的题。</p>
      </div>
      <div v-else class="sheet-block">
        <div class="ledger">
          <div v-for="item in assetCandidates" :key="item.id" class="ledger-row lg-discover" :class="{ selected: highlightedIdeaId === item.id }" :data-row-id="item.id">
            <div class="row-main">
              <div class="entry-title">{{ item.title }}</div>
              <div class="entry-sub clamp2">{{ item.one_liner }}</div>
              <div class="entry-meta">
                <span>{{ item.signal_types.join(' / ') || '信号' }}</span>
                <span class="sep">·</span>
                <span>来源 {{ item.source_assets.length }} 篇</span>
                <span class="sep">·</span>
                <span>引文 {{ item.evidence_count }}</span>
                <span class="sep">·</span>
                <span>拟合 {{ item.fit_score }} · 新颖 {{ item.novelty_score }} · 风险 {{ item.risk_score }} · 成本 {{ item.effort_score }}</span>
                <span v-if="item.promoted_topic_id" class="sep">·</span>
                <span v-if="item.promoted_topic_id">已进入选题池</span>
              </div>
            </div>
            <div class="row-action">
              <button v-if="item.promoted_topic_id" class="btn btn--inline" @click="router.push(`/topics/${item.promoted_topic_id}`)">查看选题</button>
              <template v-else>
                <button class="btn btn--text btn--sm" @click="openBrief(item)">写简报</button>
                <button class="btn btn--inline" :disabled="promoteMutation.isPending.value" @click="promoteMutation.mutate({ id: item.id })">
                  提升为选题 <ArrowUpRight :size="12" />
                </button>
              </template>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.filter-pop {
  width: 360px; max-width: 100%; margin: calc(var(--s1) * -1) 0 var(--s3-5); padding: var(--s3) 0 0;
  border: 1px solid var(--ink); background: var(--paper);
}
.fp-group { padding: 0 var(--s3-5) var(--s2-5); }
.fp-label { font-family: var(--font-mono); font-size: var(--text-label); letter-spacing: 0.12em; text-transform: uppercase; color: var(--ink-3); padding: var(--s1) 0 var(--s1-5); }
.fp-row { display: flex; align-items: center; gap: var(--s2-5); width: 100%; height: 32px; font-size: var(--text-body); color: var(--ink-2); text-align: left; }
.fp-row:hover { color: var(--ink); background: var(--sheet-2); }
.fp-foot { display: flex; justify-content: flex-end; gap: var(--s1); padding: var(--s2-5) var(--s3); border-top: 1px solid var(--rule); }
</style>
