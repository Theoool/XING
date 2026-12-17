<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { ArrowRight, CheckCircle2, Flame, Radar, Upload } from 'lucide-vue-next'
import { NButton, NEmpty, NProgress, NSkeleton, NTag } from 'naive-ui'
import { computed } from 'vue'
import { useRouter } from 'vue-router'

import { fetchLeads } from '@/api'
import type { Lead } from '@/api/types'
import { listTopics } from '@/api/topics'
import { fetchWorkList, type WorkSummary } from '@/api/work'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { FLOW_STEPS, isTopicCandidate, topicDisplayStatus, topicFacts, type FlowStepKey } from '@/lib/workflow'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()
const wsId = computed(() => app.currentWorkspaceId)

const worksQuery = useQuery({
  queryKey: computed(() => ['works', wsId.value]),
  queryFn: () => fetchWorkList(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const topicsQuery = useQuery({
  queryKey: computed(() => ['topics', wsId.value, 'home']),
  queryFn: () => listTopics(wsId.value, { limit: 100 }),
  enabled: computed(() => !!wsId.value),
})
const leadsQuery = useQuery({
  queryKey: computed(() => ['leads', 'hot', wsId.value, 'home']),
  queryFn: () => fetchLeads(wsId.value, 'hot', 50, 48),
  enabled: computed(() => !!wsId.value),
})

const FLOW_LINKS: Record<FlowStepKey, string> = {
  discover: '/discover',
  topic: '/topics',
  work: '/work',
  done: '/work?tab=done',
}
const WORK_PRIORITY: Record<string, number> = {
  WAITING_HUMAN: 0,
  FAILED: 1,
  RUNNING: 2,
}

const works = computed(() => worksQuery.data.value ?? [])
const topics = computed(() => topicsQuery.data.value ?? [])
const newLeads = computed<Lead[]>(() =>
  (leadsQuery.data.value ?? []).filter((item) => {
    const status = item.verdict?.status ?? 'NEW'
    return status === 'NEW' && !item.researching_topic_id
  }),
)
const leads = computed<Lead[]>(() => newLeads.value.slice(0, 5))

const activeWorks = computed(() =>
  works.value
    .filter((work) =>
      work.run.status === 'RUNNING' || work.run.status === 'WAITING_HUMAN' || work.run.status === 'FAILED',
    )
    .sort(
      (a, b) =>
        (WORK_PRIORITY[a.run.status] ?? 9) - (WORK_PRIORITY[b.run.status] ?? 9) ||
        Date.parse(b.run.updated_at) - Date.parse(a.run.updated_at),
    ),
)
const focusWork = computed<WorkSummary | null>(() => activeWorks.value[0] ?? null)
const queueWorks = computed(() => activeWorks.value.slice(1, 4))
const doneWorks = computed(() =>
  works.value
    .filter((work) => work.run.status === 'PASSED' || work.run.stage === 'done')
    .sort((a, b) => Date.parse(b.run.updated_at) - Date.parse(a.run.updated_at)),
)
const waitingCount = computed(() => works.value.filter((work) => work.run.status === 'WAITING_HUMAN').length)
const topicsWithWorks = computed(() => new Set(works.value.map((work) => work.run.topic_id).filter(Boolean)))
const pendingTopicAll = computed(() =>
  topics.value.filter(
    (topic) =>
      isTopicCandidate(topic) &&
      ['CANDIDATE', 'RECOMMENDED'].includes(topic.status) &&
      !topicsWithWorks.value.has(topic.id),
  ),
)
const pendingTopics = computed(() => pendingTopicAll.value.slice(0, 4))

const counts = computed<Partial<Record<FlowStepKey, number>>>(() => ({
  discover: newLeads.value.length,
  topic: pendingTopicAll.value.length,
  work: activeWorks.value.length,
  done: doneWorks.value.length,
}))

const today = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date())
const loading = computed(() => worksQuery.isLoading.value || topicsQuery.isLoading.value || leadsQuery.isLoading.value)
const statusSummary = computed(() =>
  loading.value
    ? '正在整理今天的工作…'
    : `${activeWorks.value.length} 件推进中 · ${waitingCount.value} 件待终审 · ${newLeads.value.length} 条新线索`,
)

function statusType(work: WorkSummary) {
  if (work.run.status === 'WAITING_HUMAN') return 'warning'
  if (work.run.status === 'FAILED') return 'error'
  if (work.run.status === 'PASSED' || work.run.stage === 'done') return 'success'
  return 'info'
}

function statusTone(work: WorkSummary) {
  if (work.run.status === 'WAITING_HUMAN') return 'warn'
  if (work.run.status === 'FAILED') return 'bad'
  return 'run'
}

function workStatus(work: WorkSummary) {
  if (work.run.status === 'PASSED' || work.run.stage === 'done') return '已完稿'
  if (work.run.status === 'WAITING_HUMAN') return '待终审'
  if (work.run.status === 'FAILED') return '需要处理'
  return work.run.stage_label
}

function workAction(work: WorkSummary) {
  if (work.run.status === 'WAITING_HUMAN') return '去终审'
  if (work.run.status === 'FAILED') return '处理问题'
  return '继续调研'
}

function progressColor(work: WorkSummary) {
  return work.run.status === 'WAITING_HUMAN' ? 'var(--warn)' : work.run.status === 'FAILED' ? 'var(--bad)' : 'var(--accent)'
}

function openWork(work: WorkSummary) {
  void router.push(`/workflows/work_${work.run.id}`)
}

function openLead(item: Lead) {
  void router.push({ path: '/discover', query: { tab: 'hot', lead: item.event_id } })
}

function openNewLeads() {
  const first = leads.value[0]
  if (first) {
    openLead(first)
    return
  }
  void router.push({ path: '/discover', query: { tab: 'hot' } })
}

function leadScore(item: Lead) {
  return Math.round((item.verdict?.confidence ?? item.heat) * 100)
}

function leadMatch(item: Lead) {
  const raw = item.asset_match_score ?? item.profile_match_score ?? item.strategy_match_score
  return raw === undefined ? null : Math.round(raw * 100)
}

function leadMatchText(item: Lead) {
  const value = leadMatch(item)
  return value === null ? '匹配 —' : `匹配 ${value}`
}
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead :eyebrow="today" title="今天，先做哪一步？" :sub="statusSummary">
        <template #actions>
          <NButton secondary @click="router.push('/library?import=1')">
            <template #icon><Upload :size="14" /></template>
            导入资产
          </NButton>
          <NButton type="primary" @click="openNewLeads">
            <template #icon><Radar :size="14" /></template>
            看今天的新线索
          </NButton>
        </template>
      </PageHead>

      <nav class="home-flow" aria-label="内容工作流">
        <RouterLink
          v-for="step in FLOW_STEPS"
          :key="step.key"
          :to="FLOW_LINKS[step.key]"
          class="home-flow__step"
        >
          <span class="mono home-flow__no">{{ step.no }}</span>
          <span class="home-flow__label">{{ step.label }}</span>
          <b v-if="counts[step.key] !== undefined" class="mono home-flow__count">{{ counts[step.key] }}</b>
        </RouterLink>
      </nav>

      <div v-if="loading" class="col gap-4">
        <NSkeleton height="150px" />
        <NSkeleton height="180px" />
      </div>

      <template v-else>
        <div class="home-grid">
          <main class="home-main">
            <section class="section works-section">
              <div class="section__head">
                <div>
                  <span class="eyebrow">正在推进</span>
                  <h2>需要你继续的作品</h2>
                </div>
                <button class="link" @click="router.push('/work')">全部作品 <ArrowRight :size="12" /></button>
              </div>

              <div v-if="focusWork" class="work-board">
                <article class="focus-work" :class="`focus-work--${statusTone(focusWork)}`">
                  <div class="focus-work__top">
                    <NTag :type="statusType(focusWork)" size="small">{{ workStatus(focusWork) }}</NTag>
                    <span class="mono muted">{{ relativeTime(focusWork.run.updated_at) }}</span>
                  </div>
                  <h3>{{ focusWork.title }}</h3>
                  <p class="focus-work__reason">{{ focusWork.run.reason }}</p>
                  <div class="focus-work__foot">
                    <div class="focus-work__progress">
                      <NProgress
                        type="line"
                        :percentage="Math.round(focusWork.progress * 100)"
                        :show-indicator="false"
                        :height="4"
                        :color="progressColor(focusWork)"
                      />
                      <span class="mono">{{ Math.round(focusWork.progress * 100) }}%</span>
                      <span class="focus-work__next">{{ focusWork.nextLabel }}</span>
                    </div>
                    <NButton type="primary" size="small" @click="openWork(focusWork)">
                      {{ workAction(focusWork) }}
                      <ArrowRight :size="13" />
                    </NButton>
                  </div>
                </article>

                <div v-if="queueWorks.length" class="work-queue">
                  <button
                    v-for="work in queueWorks"
                    :key="work.run.id"
                    class="work-row"
                    @click="openWork(work)"
                  >
                    <span class="work-row__status" :class="`is-${statusTone(work)}`">
                      <i />{{ workStatus(work) }}
                    </span>
                    <strong class="work-row__title">{{ work.title }}</strong>
                    <span class="work-row__next">{{ work.nextLabel }}</span>
                    <span class="work-row__bar">
                      <NProgress
                        type="line"
                        :percentage="Math.round(work.progress * 100)"
                        :show-indicator="false"
                        :height="3"
                        :color="progressColor(work)"
                      />
                    </span>
                    <span class="mono work-row__pct">{{ Math.round(work.progress * 100) }}%</span>
                    <ArrowRight :size="14" class="work-row__arrow" />
                  </button>
                </div>
              </div>

              <div v-else class="empty-box">
                <NEmpty description="没有进行中的作品">
                  <template #extra>
                    <NButton size="small" type="primary" @click="router.push('/topics')">去选题池挑一条</NButton>
                  </template>
                </NEmpty>
              </div>
            </section>

            <section class="section topics-section">
              <div class="section__head">
                <div>
                  <span class="eyebrow">等你判断</span>
                  <h2>这些候选值得写吗</h2>
                </div>
                <button class="link" @click="router.push('/topics')">去选题池 <ArrowRight :size="12" /></button>
              </div>

              <div v-if="pendingTopics.length" class="topic-stack">
                <button
                  v-for="topic in pendingTopics"
                  :key="topic.id"
                  class="topic-mini"
                  @click="router.push(`/topics/${topic.id}`)"
                >
                  <div class="topic-mini__top">
                    <NTag size="small" :type="topicDisplayStatus(topic).tone === 'accent' ? 'success' : 'default'">
                      {{ topicDisplayStatus(topic).label }}
                    </NTag>
                    <span class="mono muted">{{ relativeTime(topic.discovered_at) }}</span>
                  </div>
                  <strong>{{ topic.title }}</strong>
                  <span class="topic-mini__thesis">{{ topicFacts(topic).thesis || topic.description || '还没有形成一句判断' }}</span>
                  <div class="topic-mini__foot">
                    <span class="topic-mini__meta">{{ topicFacts(topic).stanceCount }} 立场 · {{ topicFacts(topic).evidenceCount }} 证据</span>
                    <span class="topic-mini__cta">判断 <ArrowRight :size="11" /></span>
                  </div>
                </button>
              </div>
              <div v-else class="empty-box">
                <NEmpty description="没有待判断的候选">
                  <template #extra>
                    <NButton size="small" @click="openNewLeads">去看新线索</NButton>
                  </template>
                </NEmpty>
              </div>
            </section>
          </main>

          <aside class="home-aside">
            <section class="side-section">
              <div class="section__head">
                <div>
                  <span class="eyebrow">新线索</span>
                  <h2>外面在发生什么</h2>
                </div>
                <Flame :size="16" style="color: var(--accent)" />
              </div>
              <button
                v-for="lead in leads"
                :key="lead.event_id"
                class="lead-mini"
                @click="openLead(lead)"
              >
                <span class="lead-mini__score mono">{{ leadScore(lead) }}</span>
                <span class="grow" style="min-width: 0">
                  <strong>{{ lead.title }}</strong>
                  <small>综合 {{ leadScore(lead) }} · {{ leadMatchText(lead) }} · {{ relativeTime(lead.published_at) }}</small>
                </span>
              </button>
              <NEmpty v-if="!leads.length" description="还没有未处理的新线索" style="padding: 24px 0" />
              <button class="side-more" @click="router.push({ path: '/discover', query: { tab: 'hot' } })">
                查看全部线索 <ArrowRight :size="12" />
              </button>
            </section>

            <button
              v-if="doneWorks.length"
              class="done-line"
              @click="router.push(`/workflows/work_${doneWorks[0].run.id}`)"
            >
              <CheckCircle2 :size="14" />
              <span class="done-line__label">最近完成</span>
              <strong class="done-line__title">{{ doneWorks[0].title }}</strong>
              <span class="mono">{{ relativeTime(doneWorks[0].run.updated_at) }}</span>
              <ArrowRight :size="13" />
            </button>
          </aside>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.home-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 28px;
  align-items: start;
}

.home-main {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.home-flow {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 20px;
  padding: 4px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}

.home-flow__step {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 32px;
  padding: 0 10px;
  border-radius: var(--r-sm);
  color: var(--ink-3);
  transition: background var(--t-fast), color var(--t-fast);
}

.home-flow__step:hover {
  background: var(--surface);
  color: var(--ink);
}

.home-flow__no {
  color: var(--muted);
  font-size: 10px;
}

.home-flow__label {
  font-size: var(--text-xs);
  font-weight: 600;
  white-space: nowrap;
}

.home-flow__count {
  min-width: 20px;
  height: 20px;
  padding: 0 6px;
  display: grid;
  place-items: center;
  border-radius: var(--r-full);
  background: var(--surface);
  color: var(--accent);
  font-size: 10px;
  border: 1px solid var(--line);
}

.section__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--s4);
  margin-bottom: 12px;
}

.section__head .eyebrow {
  color: var(--accent);
}

.section__head h2 {
  font-family: var(--font-display);
  font-size: var(--text-xl);
  font-weight: 600;
  line-height: 1.22;
  letter-spacing: -0.015em;
  margin-top: 4px;
}

.link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 2px;
  border-radius: var(--r-xs);
  font-size: var(--text-xs);
  color: var(--ink-3);
  transition: color var(--t-fast);
}

.link:hover {
  color: var(--accent);
}

.work-board {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.focus-work {
  position: relative;
  padding: 10px 15px 10px 17px;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-1);
  overflow: hidden;
}

.focus-work::before {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: 3px;
  background: var(--accent);
}

.focus-work--warn::before {
  background: var(--warn);
}

.focus-work--bad::before {
  background: var(--bad);
}

.focus-work__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.focus-work h3 {
  margin-top: 5px;
  font-family: var(--font-display);
  font-size: 17px;
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: -0.01em;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.focus-work__reason {
  margin-top: 2px;
  font-size: var(--text-xs);
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.focus-work__foot {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-top: 7px;
}

.focus-work__progress {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-xs);
  color: var(--ink-3);
}

.focus-work__progress .n-progress {
  width: 110px;
  flex: none;
}

.focus-work__next {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.work-queue {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.work-row {
  display: grid;
  grid-template-columns: 74px minmax(120px, 1fr) minmax(70px, auto) 58px 34px 14px;
  align-items: center;
  gap: 9px;
  height: 42px;
  padding: 0 11px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  text-align: left;
  transition: border-color var(--t-fast), background var(--t-fast), transform var(--t-fast);
}

.work-row:hover {
  border-color: var(--line-strong);
  background: var(--surface-2);
  transform: translateX(2px);
}

.work-row__status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--text-2xs);
  color: var(--ink-3);
  white-space: nowrap;
}

.work-row__status i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
}

.work-row__status.is-warn i {
  background: var(--warn);
}

.work-row__status.is-bad i {
  background: var(--bad);
}

.work-row__title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-sm);
  font-weight: 550;
  color: var(--ink);
}

.work-row__next {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-xs);
  color: var(--muted);
}

.work-row__bar {
  display: block;
}

.work-row__pct {
  text-align: right;
  font-size: 10px;
  color: var(--muted);
}

.work-row__arrow {
  color: var(--muted);
}

.topic-stack {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.topic-mini {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
  padding: 13px 14px 12px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-1);
  transition: border-color var(--t-fast), background var(--t-fast), transform var(--t-fast);
}

.topic-mini:hover {
  border-color: var(--accent-line);
  background: var(--surface);
  transform: translateY(-1px);
}

.topic-mini__top,
.topic-mini__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.topic-mini strong {
  font-family: var(--font-display);
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.4;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.topic-mini__thesis {
  display: -webkit-box;
  overflow: hidden;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  font-size: var(--text-xs);
  line-height: 1.55;
  color: var(--ink-3);
}

.topic-mini__meta {
  font-size: 10px;
  color: var(--muted);
}

.topic-mini__cta {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: var(--text-2xs);
  color: var(--accent);
}

.home-aside {
  position: sticky;
  top: 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.side-section {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 15px 16px 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-1);
}

.side-section .section__head {
  align-items: flex-start;
  margin-bottom: 8px;
}

.side-section .eyebrow {
  font-size: 10px;
  color: var(--muted);
}

.side-section .section__head h2 {
  font-family: var(--font-display);
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.25;
  margin-top: 3px;
}

.lead-mini {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px;
  margin: 0 -8px;
  border-radius: var(--r-sm);
  text-align: left;
  transition: background var(--t-fast);
}

.lead-mini:hover {
  background: var(--surface-2);
}

.lead-mini__score {
  width: 32px;
  height: 32px;
  flex: none;
  display: grid;
  place-items: center;
  border: 1px solid var(--accent-line);
  border-radius: 9px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 11px;
}

.lead-mini strong {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-sm);
  font-weight: 550;
  line-height: 1.45;
  color: var(--ink);
}

.lead-mini small {
  display: block;
  margin-top: 2px;
  font-size: 10.5px;
  color: var(--muted);
}

.side-more {
  display: inline-flex;
  align-items: center;
  align-self: flex-end;
  gap: 4px;
  margin-top: 6px;
  font-size: var(--text-xs);
  font-weight: 500;
  color: var(--accent);
}

.done-line {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  padding: 9px 11px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
  color: var(--ink-3);
  text-align: left;
  transition: border-color var(--t-fast), background var(--t-fast);
}

.done-line:hover {
  border-color: var(--line-strong);
  background: var(--surface);
}

.done-line svg:first-child {
  color: var(--ok);
  flex: none;
}

.done-line__label {
  flex: none;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.done-line__title {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--text-xs);
  font-weight: 550;
}

.empty-box {
  padding: 28px 20px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-lg);
  background: var(--surface-2);
}

@media (max-width: 1160px) {
  .home-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .home-aside {
    position: static;
  }
}

@media (max-width: 760px) {
  .home-flow__no,
  .home-flow__label {
    display: none;
  }

  .topic-stack {
    grid-template-columns: 1fr;
  }

  .work-row {
    grid-template-columns: 70px minmax(0, 1fr) 14px;
  }

  .work-row__next,
  .work-row__bar,
  .work-row__pct {
    display: none;
  }
}
</style>
