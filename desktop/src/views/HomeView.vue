<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import {
  ArrowRight,
  CheckCircle2,
  Flame,
  Lightbulb,
  Plus,
  Radar,
  Sparkles,
  Upload,
} from 'lucide-vue-next'
import { NButton, NEmpty, NProgress, NSkeleton, NTag } from 'naive-ui'
import { computed } from 'vue'
import { useRouter } from 'vue-router'

import { fetchHotTopics } from '@/api'
import { listTopics } from '@/api/topics'
import { fetchWorkList } from '@/api/work'
import WorkflowStrip from '@/components/WorkflowStrip.vue'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { isTopicCandidate, topicDisplayStatus, topicFacts } from '@/lib/workflow'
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
  queryKey: computed(() => ['leads', wsId.value]),
  queryFn: () => fetchHotTopics(wsId.value, 8),
  enabled: computed(() => !!wsId.value),
})

const works = computed(() => worksQuery.data.value ?? [])
const topics = computed(() => topicsQuery.data.value ?? [])
const leads = computed(() => (leadsQuery.data.value ?? []).filter((item) => item.suitable))

const activeWorks = computed(() =>
  works.value
    .filter((work) => work.run.status === 'RUNNING' || work.run.status === 'WAITING_HUMAN' || work.run.status === 'FAILED')
    .slice(0, 3),
)
const doneWorks = computed(() =>
  works.value
    .filter((work) => work.run.status === 'PASSED' || work.run.stage === 'done')
    .slice(0, 3),
)
const topicsWithWorks = computed(() => new Set(works.value.map((work) => work.run.topic_id).filter(Boolean)))
const pendingTopics = computed(() =>
  topics.value
    .filter(
      (topic) =>
        isTopicCandidate(topic) &&
        ['CANDIDATE', 'RECOMMENDED'].includes(topic.status) &&
        !topicsWithWorks.value.has(topic.id),
    )
    .slice(0, 4),
)
const counts = computed(() => ({
  discover: leads.value.length,
  topic: pendingTopics.value.length,
  work: activeWorks.value.length,
  done: doneWorks.value.length,
}))

const today = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' }).format(new Date())
const loading = computed(() => worksQuery.isLoading.value || topicsQuery.isLoading.value || leadsQuery.isLoading.value)

function statusType(work: { run: { status: string; stage: string } }) {
  if (work.run.status === 'WAITING_HUMAN') return 'warning'
  if (work.run.status === 'FAILED') return 'error'
  if (work.run.status === 'PASSED' || work.run.stage === 'done') return 'success'
  return 'info'
}

function workStatus(work: { run: { status: string; stage_label: string; stage: string } }) {
  if (work.run.status === 'PASSED' || work.run.stage === 'done') return '已完稿'
  if (work.run.status === 'WAITING_HUMAN') return '待终审'
  if (work.run.status === 'FAILED') return '需要处理'
  return work.run.stage_label
}
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead :eyebrow="today" title="今天，先做哪一步？" sub="先判断选题，再进入作品。每一步都有明确的下一步，完成之后会留下成稿与回执。">
        <template #actions>
          <NButton secondary @click="router.push('/library?import=1')">
            <template #icon><Upload :size="14" /></template>
            导入资产
          </NButton>
          <NButton type="primary" @click="router.push('/discover')">
            <template #icon><Radar :size="14" /></template>
            看今天的新线索
          </NButton>
        </template>
      </PageHead>

      <WorkflowStrip :counts="counts" />

      <div v-if="loading" class="col gap-4">
        <NSkeleton height="180px" />
        <NSkeleton height="220px" />
      </div>

      <template v-else>
        <div class="home-grid">
          <main class="home-main">
            <section class="section">
              <div class="section__head">
                <div>
                  <span class="eyebrow">正在推进</span>
                  <h2>需要你继续的作品</h2>
                </div>
                <button class="link" @click="router.push('/work')">全部作品 <ArrowRight :size="12" /></button>
              </div>

              <div v-if="activeWorks.length" class="work-stack">
                <button
                  v-for="work in activeWorks"
                  :key="work.run.id"
                  class="home-work"
                  @click="router.push(`/work/${work.run.id}`)"
                >
                  <div class="home-work__top">
                    <NTag :type="statusType(work)" size="small">{{ workStatus(work) }}</NTag>
                    <span class="mono muted">{{ relativeTime(work.run.updated_at) }}</span>
                  </div>
                  <strong>{{ work.title }}</strong>
                  <span class="home-work__reason">{{ work.run.reason }}</span>
                  <div class="home-work__progress">
                    <NProgress
                      type="line"
                      :percentage="Math.round(work.progress * 100)"
                      :show-indicator="false"
                      :height="4"
                      :color="work.run.status === 'WAITING_HUMAN' ? 'var(--warn)' : 'var(--accent)'"
                    />
                    <span>{{ work.nextLabel }}</span>
                  </div>
                </button>
              </div>

              <div v-else class="empty-box">
                <NEmpty description="没有进行中的作品">
                  <template #extra>
                    <NButton size="small" type="primary" @click="router.push('/topics')">去选题池挑一条</NButton>
                  </template>
                </NEmpty>
              </div>
            </section>

            <section class="section">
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
                  <span class="topic-mini__meta">{{ topicFacts(topic).stanceCount }} 立场 · {{ topicFacts(topic).evidenceCount }} 证据</span>
                </button>
              </div>
              <div v-else class="empty-box">
                <NEmpty description="没有待判断的候选">
                  <template #extra>
                    <NButton size="small" @click="router.push('/discover')">去看新线索</NButton>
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
                v-for="lead in leads.slice(0, 4)"
                :key="lead.event_id"
                class="lead-mini"
                @click="router.push('/discover')"
              >
                <span class="lead-mini__score mono">{{ Math.round(lead.final_score * 100) }}</span>
                <span class="grow" style="min-width: 0">
                  <strong>{{ lead.title }}</strong>
                  <small>匹配 {{ Math.round(lead.asset_match_score * 100) }} · 热度 {{ Math.round(lead.freshness_score * 100) }}</small>
                </span>
              </button>
              <NEmpty v-if="!leads.length" description="还没有匹配的线索" style="padding: 24px 0" />
              <button class="side-more" @click="router.push('/discover')">查看全部线索 <ArrowRight :size="12" /></button>
            </section>

            <section class="side-section">
              <div class="section__head">
                <div>
                  <span class="eyebrow">最近完成</span>
                  <h2>做完的事</h2>
                </div>
                <CheckCircle2 :size="16" style="color: var(--ok)" />
              </div>
              <button
                v-for="work in doneWorks"
                :key="work.run.id"
                class="done-mini"
                @click="router.push(`/work/${work.run.id}`)"
              >
                <CheckCircle2 :size="14" style="color: var(--ok)" />
                <span class="grow" style="min-width: 0">
                  <strong>{{ work.title }}</strong>
                  <small>{{ relativeTime(work.run.updated_at) }} · 成稿可查看</small>
                </span>
              </button>
              <NEmpty v-if="!doneWorks.length" description="还没有完成的作品" style="padding: 24px 0" />
            </section>

            <section class="quick-start">
              <span class="eyebrow">快捷开始</span>
              <button @click="router.push('/topics')"><Lightbulb :size="14" />判断选题</button>
              <button @click="router.push('/discover')"><Radar :size="14" />调研线索</button>
              <button @click="router.push('/work')"><Sparkles :size="14" />打开作品</button>
              <button @click="router.push('/discover?tab=asset')"><Plus :size="14" />资产派生</button>
            </section>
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
  gap: var(--s6);
  align-items: start;
}

.home-main {
  display: flex;
  flex-direction: column;
  gap: var(--s8);
}

.section__head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--s4);
  margin-bottom: var(--s3);
}

.section__head h2 {
  font-size: var(--text-lg);
  margin-top: 3px;
}

.work-stack,
.topic-stack {
  display: grid;
  grid-template-columns: 1fr;
  gap: 8px;
}

.home-work {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 18px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  transition: background var(--t-fast), border-color var(--t-fast);
}

.home-work:hover {
  background: var(--surface-2);
  border-color: var(--line-strong);
}

.home-work__top,
.home-work__progress {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.home-work strong {
  font-size: var(--text-lg);
  font-family: var(--font-display);
  line-height: 1.35;
}

.home-work__reason {
  font-size: var(--text-sm);
  color: var(--muted);
}

.home-work__progress {
  margin-top: 4px;
  font-size: var(--text-xs);
  color: var(--ink-3);
}

.home-work__progress .n-progress {
  flex: 1;
}

.topic-stack {
  grid-template-columns: 1fr 1fr;
}

.topic-mini {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 14px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}

.topic-mini:hover {
  background: var(--surface-2);
}

.topic-mini__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.topic-mini strong {
  font-size: var(--text-sm);
  line-height: 1.45;
}

.topic-mini__thesis {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.55;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.topic-mini__meta {
  font-size: 10px;
  color: var(--muted);
}

.home-aside {
  display: flex;
  flex-direction: column;
  gap: var(--s6);
  position: sticky;
  top: var(--s4);
}

.side-section {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.lead-mini,
.done-mini {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 10px 11px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}

.lead-mini:hover,
.done-mini:hover {
  background: var(--surface-2);
}

.lead-mini__score {
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  border-radius: var(--r-sm);
  background: var(--accent-soft);
  color: var(--accent);
  flex: none;
  font-size: 11px;
}

.lead-mini strong,
.done-mini strong {
  display: block;
  font-size: var(--text-xs);
  line-height: 1.45;
}

.lead-mini small,
.done-mini small {
  display: block;
  margin-top: 2px;
  font-size: 10px;
  color: var(--muted);
}

.side-more {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 2px;
  font-size: var(--text-xs);
  color: var(--accent);
  align-self: flex-end;
}

.quick-start {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  padding: 14px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
}

.quick-start .eyebrow {
  grid-column: 1 / -1;
}

.quick-start button {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px;
  border-radius: var(--r-sm);
  background: var(--surface-2);
  font-size: var(--text-xs);
  text-align: left;
}

.quick-start button:hover {
  background: var(--accent-soft);
  color: var(--accent);
}

.empty-box {
  padding: var(--s8);
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
}

@media (max-width: 1100px) {
  .home-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .home-aside {
    position: static;
  }
  .topic-stack {
    grid-template-columns: 1fr;
  }
}
</style>
