<script setup lang="ts">
import { ArrowRight, ArrowUpRight, ChevronDown, CircleSlash, Flame, GitBranch, Layers, Loader2, Quote, Radar, RefreshCw, Target, UserRound } from 'lucide-vue-next'
import { NButton, NEmpty, NProgress, NSkeleton, NTag } from 'naive-ui'
import MeterBar from '@/components/MeterBar.vue'
import PageHead from '@/components/PageHead.vue'
import CreativeBriefDrawer from '@/components/CreativeBriefDrawer.vue'
import CreativeSessionPanel from '@/components/CreativeSessionPanel.vue'
import { useDiscoverController } from './discover/useDiscoverController'

const { STATUS_CHIPS, angleLine, assetCandidates, assetQuery, brief, briefIdea, briefOpen, currentLeads, emptyLeadDescription, hasRelevance, headline, highlightedIdeaId, highlightedLeadId, hotQuery, isLeadExpanded, judgeMutation, leadLoading, leadMetrics, leadPrimaryMeta, leadScoreValue, leadStateLabel, leadStateTone, matchError, onlyRelevant, onlyUnresearched, openBrief, openRecommendation, openResearched, pipeline, pipelineBusy, pipelineProgress, pipelineQuery, pipelineStep, profile, profileFields, promoteMutation, recReason, recSourceLabel, recommendationQuery, refresh, relativeTime, research, researchError, researchStatus, researchingKey, router, runAssetPipeline, setStatusFilter, statusFilter, switchTab, tab, tabCount, toggleLeadRow, toggleRelevant, toggleUnresearched, topRecommendation, wsId } = useDiscoverController()
</script>

<template>

  <div class="page">
    <div class="page-inner">
      <PageHead
        eyebrow="发现"
        title="外面在发生什么，什么与你有关"
        sub="线索不是选题；调研确认后才会进入选题池。"
      >
        <template #actions>
          <NButton secondary @click="router.push('/discover/all')">
            <template #icon><Layers :size="14" /></template>
            阅览全部
          </NButton>
          <NButton secondary :loading="hotQuery.isFetching.value" @click="refresh">
            <template #icon><RefreshCw :size="14" /></template>
            刷新线索
          </NButton>
          <NButton type="primary" @click="router.push('/topics')">
            去选题池 <ArrowRight :size="14" />
          </NButton>
        </template>
      </PageHead>

      <div class="discover-toolbar">
        <div class="seg-tabs" role="tablist" aria-label="线索类型">
          <button
            class="seg-tab"
            :class="{ 'is-on': tab === 'hot' }"
            role="tab"
            :aria-selected="tab === 'hot'"
            @click="switchTab('hot')"
          >
            <Flame :size="14" />
            热点
            <span class="mono">{{ tabCount('hot') }}</span>
          </button>
          <button
            class="seg-tab"
            :class="{ 'is-on': tab === 'match' }"
            role="tab"
            :aria-selected="tab === 'match'"
            @click="switchTab('match')"
          >
            <Target :size="14" />
            匹配
            <span class="mono">{{ tabCount('match') }}</span>
          </button>
          <button
            class="seg-tab"
            :class="{ 'is-on': tab === 'asset' }"
            role="tab"
            :aria-selected="tab === 'asset'"
            @click="switchTab('asset')"
          >
            <Layers :size="14" />
            资产派生
            <span class="mono">{{ tabCount('asset') }}</span>
          </button>
        </div>

        <div v-if="tab !== 'asset'" class="filter-bar">
          <div class="filter-chips" role="group" aria-label="线索筛选">
            <button
              v-for="chip in STATUS_CHIPS"
              :key="chip.value"
              class="filter-chip"
              :class="{ 'is-on': statusFilter === chip.value }"
              @click="setStatusFilter(chip.value)"
            >
              {{ chip.label }}
            </button>
            <button
              v-if="tab === 'hot'"
              class="filter-chip"
              :class="{ 'is-on': onlyRelevant }"
              @click="toggleRelevant"
            >
              与我有关
            </button>
            <button
              v-else
              class="filter-chip"
              :class="{ 'is-on': onlyUnresearched }"
              @click="toggleUnresearched"
            >
              只看未调研
            </button>
          </div>
          <button
            class="text-action"
            :disabled="judgeMutation.isPending.value"
            @click="judgeMutation.mutate(tab === 'match' ? 'match' : 'hot')"
          >
            <Loader2 v-if="judgeMutation.isPending.value" :size="12" class="spin" />
            {{ tab === 'hot' ? '判定前 30 条' : '再判一批' }}
          </button>
        </div>

        <div v-else class="filter-bar">
          <span class="toolbar-note">
            来自 {{ pipeline?.assets_with_atoms ?? '—' }} 篇有原子资产 /
            {{ pipeline?.asset_signals ?? '—' }} 条资产信号 /
            {{ pipeline?.asset_ideas ?? '—' }} 条创意
          </span>
          <button class="text-action" @click="router.push('/library')">补资产</button>
        </div>
      </div>

      <div class="discover-layout">
        <main class="discover-main">
          <div v-if="recommendationQuery.isLoading.value" class="priority-banner priority-banner--skeleton" aria-hidden="true" />
          <button v-else-if="topRecommendation" class="priority-banner" @click="openRecommendation(topRecommendation)">
            <span class="priority-banner__eyebrow">今日优先</span>
            <span class="priority-banner__copy">
              <strong>{{ topRecommendation.title }}</strong>
              <small>{{ recReason(topRecommendation) }}</small>
            </span>
            <span class="priority-banner__source">{{ recSourceLabel(topRecommendation) }}</span>
            <ArrowRight :size="14" />
          </button>

          <div v-if="researchingKey" class="research-bar">
            <div class="research-bar__head">
              <Loader2 :size="14" class="spin" />
              <strong>{{ researchStatus }}</strong>
              <span class="mono muted">{{ researchingKey.startsWith('hot:') ? '热点线索' : '匹配线索' }}</span>
            </div>
            <NProgress type="line" :percentage="60" :show-indicator="false" :height="4" processing />
            <span class="research-bar__hint">调研完成后会自动跳到选题池；这段时间不需要守着页面。</span>
          </div>

          <div v-if="researchError" class="research-error">
            <CircleSlash :size="14" />
            <span>{{ researchError }}</span>
          </div>

          <template v-if="tab !== 'asset'">
            <div v-if="tab === 'match' && matchError" class="empty card">
              <NEmpty :description="matchError">
                <template #extra>
                  <NButton size="small" type="primary" @click="router.push('/operations?tab=strategy')">
                    先建战略
                  </NButton>
                </template>
              </NEmpty>
            </div>

            <div v-else-if="leadLoading" class="col gap-3">
              <NSkeleton v-for="i in 6" :key="i" height="58px" />
              <span v-if="tab === 'match'" class="muted loading-note">
                首次进入要现判一批（约 8 秒），之后走缓存。
              </span>
            </div>

            <div v-else-if="!currentLeads.length" class="empty card">
              <NEmpty :description="emptyLeadDescription">
                <template #extra>
                  <span v-if="tab === 'match'" class="muted empty-note">
                    这是供给问题，不是排序问题：7 天内真正能写成一篇的通常只有个位数。点「再判一批」扩大范围。
                  </span>
                  <span v-else class="muted empty-note">
                    需要 RSS 采集器持续入库；同一件事的多家报道会自动并成一条。
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="lead-list">
              <article
                v-for="item in currentLeads"
                :key="item.event_id"
                class="lead-row"
                :class="{
                  'is-expanded': isLeadExpanded(item),
                  'is-target': highlightedLeadId === item.event_id,
                  'is-dim': item.verdict?.tier === 'none',
                }"
                :data-lead-id="item.event_id"
                @click="toggleLeadRow(item)"
              >
                <div class="lead-row__summary">
                  <div class="lead-row__score">
                    <strong class="mono">{{ leadScoreValue(item) }}</strong>
                    <small>{{ tab === 'match' ? '置信' : '热度' }}</small>
                  </div>

                  <div class="lead-row__main">
                    <h3>{{ headline(item) }}</h3>
                    <div class="lead-row__meta">
                      <span class="truncate">{{ leadPrimaryMeta(item) }}</span>
                      <i>·</i>
                      <span class="nowrap">{{ relativeTime(item.published_at) }}</span>
                      <i>·</i>
                      <span class="lead-row__state" :class="`is-${leadStateTone(item)}`">{{ leadStateLabel(item) }}</span>
                    </div>
                  </div>

                  <div class="lead-row__actions">
                    <template v-if="!isLeadExpanded(item)">
                      <NButton
                        v-if="item.researching_topic_id"
                        size="small"
                        type="primary"
                        @click.stop="openResearched(item.researching_topic_id)"
                      >
                        查看选题
                      </NButton>
                      <NButton
                        v-else
                        size="small"
                        type="primary"
                        :disabled="!!researchingKey"
                        @click.stop="research(item)"
                      >
                        调研
                      </NButton>
                    </template>
                    <button
                      class="row-expander"
                      :aria-label="isLeadExpanded(item) ? '收起详情' : '展开详情'"
                      :aria-expanded="isLeadExpanded(item)"
                      @click.stop="toggleLeadRow(item)"
                    >
                      <ChevronDown :size="16" :class="{ 'is-open': isLeadExpanded(item) }" />
                    </button>
                  </div>
                </div>

                <div v-if="isLeadExpanded(item)" class="lead-row__details" @click.stop>
                  <div class="lead-row__story">
                    <p class="lead-row__angle">{{ angleLine(item) }}</p>
                    <p v-if="headline(item) !== item.title" class="lead-row__original">原文：{{ item.title }}</p>
                    <div v-if="item.verdict?.evidence" class="lead-row__evidence">
                      <Quote :size="12" />
                      <span>{{ item.verdict.evidence }}</span>
                    </div>
                    <div v-if="hasRelevance(item)" class="lead-row__relevance">
                      <span v-if="item.profile_match_score !== undefined">IP {{ Math.round(item.profile_match_score * 100) }}</span>
                      <span v-if="item.strategy_match_score !== undefined">战略 {{ Math.round(item.strategy_match_score * 100) }}</span>
                      <span v-if="item.asset_match_score !== undefined">资产 {{ Math.round(item.asset_match_score * 100) }}</span>
                      <span v-if="tab === 'match' && item.style_match_score !== undefined">
                        风格 {{ Math.round(item.style_match_score * 100) }}
                      </span>
                      <em v-if="item.match_reasons?.length">{{ item.match_reasons.join('；') }}</em>
                      <em v-else-if="item.context_missing" class="is-warn">还没有画像/战略，当前只按热度排序</em>
                    </div>
                  </div>

                  <div class="lead-row__metrics">
                    <div v-for="metric in leadMetrics(item)" :key="metric.label" class="lead-metric">
                      <span>{{ metric.label }}</span>
                      <MeterBar :value="metric.value" :tone="metric.tone" :height="3" />
                      <em class="mono">{{ metric.display }}</em>
                    </div>
                    <div class="lead-row__detail-actions">
                      <NButton
                        v-if="item.researching_topic_id"
                        size="small"
                        type="primary"
                        @click="openResearched(item.researching_topic_id)"
                      >
                        查看已有选题 <ArrowUpRight :size="12" />
                      </NButton>
                      <NButton v-else size="small" type="primary" :disabled="!!researchingKey" @click="research(item)">
                        <template #icon><Radar :size="13" /></template>
                        {{ tab === 'match' ? '调研成选题' : '调研这条线索' }}
                      </NButton>
                    </div>
                  </div>
                </div>
              </article>
            </div>
          </template>

          <template v-else>
            <div v-if="pipeline" class="pipeline card">
              <div class="pipeline__head">
                <div>
                  <span class="eyebrow">资产派生链路</span>
                  <h3>旧文 → 原子 → 信号 → 创意</h3>
                </div>
                <span class="mono muted">
                  {{ pipeline.assets_total }} 篇资产 · {{ pipeline.assets_with_body }} 篇有正文
                </span>
              </div>

              <div class="pipeline__steps">
                <span class="pipeline__step">资产 {{ pipeline.assets_total }}</span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step" :class="{ 'is-warn': pipeline.assets_with_atoms < pipeline.assets_total }">
                  有原子 {{ pipeline.assets_with_atoms }}
                </span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step">{{ pipeline.atoms_total }} 条原子</span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step" :class="{ 'is-warn': pipeline.asset_signals === 0 }">
                  {{ pipeline.asset_signals }} 条资产信号
                </span>
                <span class="pipeline__arrow">→</span>
                <span class="pipeline__step" :class="{ 'is-warn': pipeline.asset_ideas === 0 }">
                  {{ pipeline.asset_ideas }} 条创意
                </span>
              </div>

              <p v-if="!pipeline.assets_with_atoms" class="pipeline__hint">
                当前资产库还没有提取过原子。已有的信号/创意来自选题调研，不计入资产派生。
              </p>
              <p v-else-if="!pipeline.asset_ideas" class="pipeline__hint">
                原子已就绪，但还没有跑过资产会话；点下面生成第一批候选。
              </p>

              <div class="pipeline__actions">
                <NButton
                  type="primary"
                  :loading="pipelineBusy"
                  :disabled="pipelineBusy || pipeline.assets_with_body === 0"
                  @click="runAssetPipeline"
                >
                  {{
                    pipeline.missing_atom_count
                      ? `补 ${pipeline.missing_atom_count} 篇原子并生成候选`
                      : pipeline.asset_ideas
                        ? '再生成一批候选'
                        : '生成资产派生候选'
                  }}
                </NButton>
                <span v-if="pipelineStep" class="muted">{{ pipelineStep }}</span>
                <span v-else class="muted pipeline__note">
                  原子提取 + 信号挖掘 + 创意生成，{{ pipeline.assets_total }} 篇大约 3–6 分钟
                </span>
                <span class="grow" />
                <CreativeSessionPanel :workspace-id="wsId" />
              </div>
              <NProgress
                v-if="pipelineBusy"
                type="line"
                :percentage="pipelineProgress"
                :show-indicator="false"
                :height="4"
                processing
              />
            </div>

            <div v-if="assetQuery.isLoading.value" class="col gap-3">
              <NSkeleton v-for="i in 3" :key="i" height="110px" />
            </div>
            <div v-else-if="!assetCandidates.length" class="empty card">
              <NEmpty description="还没有资产派生候选">
                <template #extra>
                  <span class="muted empty-note">
                    点上方「补原子并生成候选」，系统会先提取原子，再挖信号、生成创意。
                  </span>
                </template>
              </NEmpty>
            </div>
            <div v-else class="asset-list">
              <article
                v-for="item in assetCandidates"
                :key="item.id"
                class="asset-lead"
                :class="{ 'is-target': highlightedIdeaId === item.id }"
                :data-idea-id="item.id"
              >
                <div class="asset-lead__score">
                  <span class="display">{{ Math.round(item.score) }}</span>
                  <small>候选分</small>
                </div>
                <div class="grow" style="min-width: 0">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <NTag type="success" size="small">{{ item.signal_types.join(' / ') || '信号' }}</NTag>
                    <NTag size="small">来源 {{ item.source_assets.length }} 篇</NTag>
                    <NTag size="small">引文 {{ item.evidence_count }}</NTag>
                    <NTag v-if="item.promoted_topic_id" type="info" size="small">已进入选题池</NTag>
                  </div>
                  <h3>{{ item.title }}</h3>
                  <p>{{ item.one_liner }}</p>
                  <div class="asset-lead__thesis">{{ item.thesis }}</div>
                  <div class="asset-lead__scores">
                    <span>拟合 {{ item.fit_score }}</span>
                    <span>新颖 {{ item.novelty_score }}</span>
                    <span>风险 {{ item.risk_score }}</span>
                    <span>成本 {{ item.effort_score }}</span>
                  </div>
                </div>
                <div class="asset-lead__actions">
                  <NButton
                    v-if="item.promoted_topic_id"
                    size="small"
                    type="primary"
                    @click="router.push(`/topics/${item.promoted_topic_id}`)"
                  >
                    查看选题
                  </NButton>
                  <NButton v-if="!item.promoted_topic_id" size="small" secondary @click="openBrief(item)">
                    写简报
                  </NButton>
                  <NButton
                    v-if="!item.promoted_topic_id"
                    size="small"
                    :loading="promoteMutation.isPending.value"
                    @click="promoteMutation.mutate({ id: item.id })"
                  >
                    <template #icon><ArrowUpRight :size="13" /></template>
                    提升为选题
                  </NButton>
                </div>
              </article>
            </div>
          </template>
        </main>

        <aside class="discover-aside">
          <section class="aside-card">
            <div class="aside-card__head">
              <span class="eyebrow">判据（写作资格怎么用）</span>
              <UserRound :size="15" style="color: var(--muted)" />
            </div>
            <p class="aside-card__headline">
              {{ brief?.identity ?? '还没有判据：先建战略与画像，机器才知道你的尺子。' }}
            </p>
            <div v-if="brief" class="profile-fields">
              <div v-for="pillar in brief.pillars.slice(0, 6)" :key="pillar.id">
                <span>{{ pillar.name }} · {{ Math.round(pillar.share * 100) }}%</span>
                <p>{{ pillar.must_have[0] ?? '—' }}</p>
              </div>
            </div>
            <p v-if="brief?.guards.length" class="aside-note">
              红线：{{ brief.guards.slice(0, 2).join('；') }}
            </p>
          </section>

          <section class="aside-card">
            <div class="aside-card__head">
              <span class="eyebrow">画像</span>
              <UserRound :size="15" style="color: var(--muted)" />
            </div>
            <h3 class="display">{{ profile?.display_name ?? '还没有画像' }}</h3>
            <p class="aside-card__headline">{{ profile?.headline ?? '先反推一次画像，判据才有风格依据。' }}</p>
            <div v-if="profileFields.length" class="profile-fields">
              <div v-for="field in profileFields.slice(0, 2)" :key="field.label">
                <span>{{ field.label }}</span>
                <p>{{ field.value }}</p>
              </div>
            </div>
            <NButton size="small" secondary block @click="router.push('/insight?tab=profile')">
              查看完整画像 <ArrowUpRight :size="12" />
            </NButton>
          </section>

          <section class="aside-card aside-card--guide">
            <span class="eyebrow">这条路径怎么走</span>
            <div class="guide-step"><b>01</b><span>热点或匹配线索</span></div>
            <div class="guide-step"><b>02</b><span>调研：检索 + 抽立场 + 检测</span></div>
            <div class="guide-step"><b>03</b><span>候选选题进入选题池</span></div>
            <div class="guide-step"><b>04</b><span>你判断，选定后进入作品</span></div>
            <p class="aside-note">线索不能直接写。没有调研的线索，选定了也只会写出材料平均值。</p>
          </section>

          <section class="aside-card aside-card--muted">
            <div class="aside-card__head">
              <span class="eyebrow">观点地图</span>
              <GitBranch :size="15" style="color: var(--muted)" />
            </div>
            <p class="aside-note">你的立场变化会决定什么线索值得追。打开观点地图，看你最近在反复讲什么。</p>
            <NButton size="small" secondary block @click="router.push('/insight?tab=opinion')">
              打开观点地图
            </NButton>
          </section>
        </aside>
      </div>
    </div>

    <CreativeBriefDrawer
      :workspace-id="wsId"
      :idea-id="briefIdea?.id ?? ''"
      :idea-title="briefIdea?.title ?? ''"
      :open="briefOpen && !!briefIdea"
      @close="briefOpen = false"
      @changed="assetQuery.refetch(); pipelineQuery.refetch()"
    />
  </div>
</template>

<style scoped src="@/styles/views/discover-view.css"></style>
