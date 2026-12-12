<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowRight,
  ArrowUpRight,
  CircleSlash,
  Flame,
  GitBranch,
  Loader2,
  Quote,
  Radar,
  RefreshCw,
  Target,
  UserRound,
} from 'lucide-vue-next'
import { NButton, NEmpty, NProgress, NSkeleton, NTag } from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { fetchLeadBrief, fetchLeads, fetchProfile, judgeLeads, waitForTask } from '@/api'
import type { Lead, LeadBrief, Profile } from '@/api/types'
import { createTopicResearch } from '@/api/topics'
import MeterBar from '@/components/MeterBar.vue'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

type Tab = 'hot' | 'match'
const tab = ref<Tab>(route.query.tab === 'match' ? 'match' : 'hot')
/* 只看「与我有关」：素材（material）也算有关，因为它能当引文用。 */
const onlyRelevant = ref(false)
const onlyUnresearched = ref(true)
const researchingKey = ref('')
const researchStatus = ref('')
const researchError = ref('')

const wsId = computed(() => app.currentWorkspaceId)

/*
 * 两条线各查各的，查询键不共用。
 * 热点线判过的不影响匹配线 —— 它们对「值不值得写」的取法不同：
 * 热点看外面在发生什么，匹配只看判据给出的 topic。
 */
const hotQuery = useQuery({
  queryKey: computed(() => ['leads', 'hot', wsId.value]),
  queryFn: () => fetchLeads(wsId.value, 'hot', 40, 48),
  enabled: computed(() => !!wsId.value),
})
const matchQuery = useQuery({
  queryKey: computed(() => ['leads', 'match', wsId.value]),
  // 匹配线首次要现判一批（约 8 秒），所以只在切到这个 tab 时才发请求。
  queryFn: () => fetchLeads(wsId.value, 'match', 12, 48),
  enabled: computed(() => !!wsId.value && tab.value === 'match'),
})
const briefQuery = useQuery({
  queryKey: computed(() => ['lead-brief', wsId.value]),
  queryFn: () => fetchLeadBrief(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const profileQuery = useQuery({
  queryKey: computed(() => ['profile', wsId.value]),
  queryFn: () => fetchProfile(wsId.value),
  enabled: computed(() => !!wsId.value),
})

const hot = computed<Lead[]>(() => hotQuery.data.value ?? [])
const matchLeads = computed<Lead[]>(() => matchQuery.data.value ?? [])
const brief = computed<LeadBrief | null>(() => briefQuery.data.value ?? null)
const profile = computed<Profile | null>(() => profileQuery.data.value ?? null)

const visibleHot = computed(() =>
  onlyRelevant.value ? hot.value.filter((item) => isRelevant(item)) : hot.value,
)
const visibleMatch = computed(() =>
  onlyUnresearched.value
    ? matchLeads.value.filter((item) => !item.researching_topic_id)
    : matchLeads.value,
)

function isRelevant(item: Lead) {
  const tier = item.verdict?.tier
  return tier === 'topic' || tier === 'material'
}

function headline(item: Lead) {
  // 判据给的标题是按 strategy.titles 改过的；没有就退回原文标题。
  return item.verdict?.headline || item.title
}

function angleLine(item: Lead) {
  return item.verdict?.angle || item.summary || '来源没有提供摘要，打开原文核对。'
}

function sourceSummary(item: Lead) {
  if (item.source_count > 1) return `${item.source_count} 家报道`
  return item.source_names?.[0] ?? '单一来源'
}

const TIER_LABEL: Record<string, string> = {
  topic: '能写',
  material: '可当素材',
  none: '与你无关',
}

function tierLabel(item: Lead) {
  const tier = item.verdict?.tier
  return tier ? (TIER_LABEL[tier] ?? tier) : '未判定'
}

function tierTagType(item: Lead): 'success' | 'info' | 'default' {
  const tier = item.verdict?.tier
  if (tier === 'topic') return 'success'
  if (tier === 'material') return 'info'
  return 'default'
}

function pillarShare(item: Lead) {
  const id = item.verdict?.pillar_id
  if (!id || !brief.value) return 0
  return (brief.value.pillars.find((p) => p.id === id)?.share ?? 0) * 100
}

const judgeMutation = useMutation({
  mutationFn: (kind: Tab) => judgeLeads(wsId.value, kind, kind === 'hot' ? 30 : 40, 48),
  onSuccess: async (result) => {
    await queryClient.invalidateQueries({ queryKey: ['leads'] })
    app.toast(`已判 ${result.judged} 条：能写 ${result.topic} / 素材 ${result.material}`, 'ok')
  },
  onError: (error) => {
    app.toast(error instanceof Error ? error.message : '判定失败', 'bad')
  },
})

const researchMutation = useMutation({
  mutationFn: async (input: { key: string; item: Lead }) => {
    researchingKey.value = input.key
    researchStatus.value = '正在创建调研任务…'
    researchError.value = ''
    const queue = await import('@/api/skills-tasks')
      .then((api) => api.getQueueStatus(wsId.value))
      .catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    // 线索是事件粒度，直接拿 event_id 当种子；没有事件才退化成方向。
    const ref = await createTopicResearch(wsId.value, {
      seed_type: 'event',
      event_id: input.item.event_id,
    })
    researchStatus.value = '正在检索材料、抽取立场…'
    const task = await waitForTask(
      wsId.value,
      ref.task_id,
      (current) => {
        researchStatus.value =
          current.status === 'RETRYING'
            ? '模型调用失败，正在自动重试…'
            : current.status === 'RUNNING'
              ? '正在检索材料、抽取立场…'
              : '正在收尾…'
      },
      1500,
      240_000,
    )
    if (task.status === 'FAILED') throw new Error(task.error?.message ?? '调研任务失败')
    const ids = Array.isArray(task.output?.topic_ids) ? (task.output.topic_ids as string[]) : []
    await queryClient.invalidateQueries({ queryKey: ['leads'] })
    return ids
  },
  onSuccess: (ids) => {
    researchingKey.value = ''
    researchStatus.value = ''
    if (ids[0]) {
      app.toast('调研完成，候选已进入选题池', 'ok')
      void router.push({ path: '/topics', query: { topic: ids[0] } })
    } else {
      app.toast('调研完成，但没有生成可用的候选选题', 'plain')
    }
  },
  onError: (error) => {
    researchingKey.value = ''
    researchStatus.value = ''
    researchError.value = error instanceof Error ? error.message : '调研失败'
    app.toast(researchError.value, 'bad')
  },
})

function research(item: Lead) {
  researchMutation.mutate({ key: `${tab.value}:${item.event_id}`, item })
}

function openResearched(topicId: string | null) {
  if (topicId) void router.push(`/topics/${topicId}`)
}

async function refresh() {
  await Promise.all([
    hotQuery.refetch(),
    briefQuery.refetch(),
    profileQuery.refetch(),
    tab.value === 'match' ? matchQuery.refetch() : Promise.resolve(),
  ])
  app.toast('线索已刷新', 'ok')
}

watch(
  () => route.query.tab,
  (value) => {
    const next: Tab = value === 'match' ? 'match' : 'hot'
    if (next !== tab.value) tab.value = next
  },
)

function switchTab(next: Tab) {
  tab.value = next
  void router.replace({ query: { ...route.query, tab: next } })
}

const profileFields = computed(() => {
  const p = profile.value
  if (!p) return []
  return [
    { label: '定位', value: p.positioning },
    { label: '差异化', value: p.differentiation },
    { label: '目标读者', value: p.target_audience },
    { label: '读者卡点', value: p.audience_pain },
  ].filter((item) => item.value)
})

const matchError = computed(() => {
  const error = matchQuery.error.value
  if (!error) return ''
  const message = error instanceof Error ? error.message : ''
  if (/战略|strategy/i.test(message)) return '需要先创建并激活战略，判据才有输入。'
  return message || '匹配线索读取失败'
})
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead
        eyebrow="发现"
        title="外面在发生什么，什么与你有关"
        sub="这里只有线索，没有选题。热点线索按报道广度与社媒热度排，匹配线索只列判据判成「能写」的；调研完成后才进入选题池。"
      >
        <template #actions>
          <NButton secondary :loading="hotQuery.isFetching.value" @click="refresh">
            <template #icon><RefreshCw :size="14" /></template>
            刷新线索
          </NButton>
          <NButton type="primary" @click="router.push('/topics')">
            去选题池 <ArrowRight :size="14" />
          </NButton>
        </template>
      </PageHead>

      <div class="lead-summary">
        <button class="summary-card" :class="{ 'is-on': tab === 'hot' }" @click="switchTab('hot')">
          <span class="summary-card__icon"><Flame :size="16" /></span>
          <span class="summary-card__copy">
            <b>热点线索</b>
            <small>同一件事的多家报道会并成一条；社媒只放大覆盖度，单源热搜压不过多源报道</small>
          </span>
          <span class="summary-card__count mono">{{ hotQuery.isLoading.value ? '—' : hot.length }}</span>
        </button>
        <button class="summary-card" :class="{ 'is-on': tab === 'match' }" @click="switchTab('match')">
          <span class="summary-card__icon"><Target :size="16" /></span>
          <span class="summary-card__copy">
            <b>匹配线索</b>
            <small>只有判据判成「能写」的才在这里；每条都带栏目、角度和一句原文证据</small>
          </span>
          <span class="summary-card__count mono">{{ matchQuery.isLoading.value ? '—' : matchLeads.length }}</span>
        </button>
        <div class="summary-card summary-card--static">
          <span class="summary-card__icon"><UserRound :size="16" /></span>
          <span class="summary-card__copy">
            <b>写作资格</b>
            <small>{{ profile?.display_name ?? '还没有画像' }} · {{ profile?.headline ?? '先反推一次画像' }}</small>
          </span>
          <button class="link" @click="router.push('/insight?tab=profile')">查看</button>
        </div>
      </div>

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

      <div class="discover-layout">
        <main class="discover-main">
          <div class="list-head">
            <div>
              <span class="eyebrow">{{ tab === 'hot' ? '热点线索' : '匹配线索' }}</span>
              <h2>{{ tab === 'hot' ? '正在扩散的事件' : '判据认为你能写的' }}</h2>
            </div>
            <div v-if="tab === 'hot'" class="row gap-3" style="align-items: center">
              <label class="check-label">
                <input v-model="onlyRelevant" type="checkbox" />
                只看与我有关
              </label>
              <NButton size="tiny" secondary :loading="judgeMutation.isPending.value"
                @click="judgeMutation.mutate('hot')">
                判定前 30 条
              </NButton>
            </div>
            <div v-else class="row gap-3" style="align-items: center">
              <label class="check-label">
                <input v-model="onlyUnresearched" type="checkbox" />
                只看未调研
              </label>
              <NButton size="tiny" secondary :loading="judgeMutation.isPending.value"
                @click="judgeMutation.mutate('match')">
                再判一批
              </NButton>
            </div>
          </div>

          <template v-if="tab === 'hot'">
            <div v-if="hotQuery.isLoading.value" class="col gap-3">
              <NSkeleton v-for="i in 4" :key="i" height="126px" />
            </div>

            <div v-else-if="!visibleHot.length" class="empty card">
              <NEmpty :description="onlyRelevant ? '这一屏还没有判定过，打开「只看与我有关」前先点「判定前 30 条」' : '还没有热点线索'">
                <template #extra>
                  <span class="muted" style="font-size: var(--text-xs)">
                    需要 RSS 采集器持续入库；同一件事的多家报道会自动并成一条。
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="lead-list">
              <article
                v-for="(item, index) in visibleHot"
                :key="item.event_id"
                class="hot-lead"
                :class="{ 'is-dim': item.verdict?.tier === 'none' }"
                :style="{ animationDelay: `${index * 25}ms` }"
              >
                <div class="hot-lead__score">
                  <span class="display">{{ Math.round(item.heat * 100) }}</span>
                  <small>热度</small>
                </div>

                <div class="hot-lead__body">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <NTag :type="tierTagType(item)" size="small">{{ tierLabel(item) }}</NTag>
                    <NTag v-if="item.verdict?.pillar_name" size="small">
                      {{ item.verdict.pillar_name }}
                    </NTag>
                    <NTag v-if="item.researching_topic_id" type="info" size="small">已出题</NTag>
                    <NTag type="warning" size="small">{{ sourceSummary(item) }}</NTag>
                    <span class="mono muted">{{ relativeTime(item.published_at) }}</span>
                  </div>

                  <h3>{{ headline(item) }}</h3>
                  <p v-if="headline(item) !== item.title" class="mono muted" style="font-size: var(--text-xs)">
                    原文：{{ item.title }}
                  </p>
                  <p class="hot-lead__summary">{{ angleLine(item) }}</p>

                  <div v-if="item.verdict?.evidence" class="hot-lead__fit">
                    <Quote :size="11" />
                    <span>{{ item.verdict.evidence }}</span>
                  </div>

                  <div class="hot-lead__bars">
                    <div>
                      <span>热度</span>
                      <MeterBar :value="item.heat * 100" :height="3" />
                      <em class="mono">{{ Math.round(item.heat * 100) }}</em>
                    </div>
                    <div>
                      <span>社媒</span>
                      <MeterBar :value="item.social * 100" tone="info" :height="3" />
                      <em class="mono">{{ Math.round(item.social * 100) }}</em>
                    </div>
                    <div>
                      <span>信源</span>
                      <MeterBar :value="Math.min(100, item.source_count * 20)" tone="ok" :height="3" />
                      <em class="mono">{{ item.source_count }}</em>
                    </div>
                  </div>
                </div>

                <div class="hot-lead__actions">
                  <NButton
                    v-if="item.researching_topic_id"
                    size="small"
                    type="primary"
                    @click="openResearched(item.researching_topic_id)"
                  >
                    查看已有选题 <ArrowUpRight :size="12" />
                  </NButton>
                  <NButton v-else size="small" :disabled="!!researchingKey" @click="research(item)">
                    <template #icon><Radar :size="13" /></template>
                    调研这条线索
                  </NButton>
                </div>
              </article>
            </div>
          </template>

          <template v-else>
            <div v-if="matchQuery.isLoading.value" class="col gap-3">
              <NSkeleton v-for="i in 4" :key="i" height="140px" />
              <span class="muted" style="font-size: var(--text-xs)">
                首次进入要现判一批（约 8 秒），之后走缓存。
              </span>
            </div>

            <div v-else-if="matchError" class="empty card">
              <NEmpty :description="matchError">
                <template #extra>
                  <NButton size="small" type="primary" @click="router.push('/operations?tab=strategy')">
                    先建战略
                  </NButton>
                </template>
              </NEmpty>
            </div>

            <div v-else-if="!visibleMatch.length" class="empty card">
              <NEmpty description="这一批里没有判成「能写」的">
                <template #extra>
                  <span class="muted" style="font-size: var(--text-xs)">
                    这是供给问题，不是排序问题：48 小时内真正能写成一篇的通常只有个位数。
                    点「再判一批」扩大范围。
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="match-list">
              <article v-for="item in visibleMatch" :key="item.event_id" class="match-lead">
                <div class="match-lead__head">
                  <div class="match-lead__score">
                    <span class="display">{{ Math.round((item.verdict?.confidence ?? 0) * 100) }}</span>
                    <small>置信</small>
                  </div>
                  <div class="grow" style="min-width: 0">
                    <div class="row gap-2" style="flex-wrap: wrap">
                      <NTag type="success" size="small">{{ item.verdict?.pillar_name ?? '未定栏目' }}</NTag>
                      <NTag type="warning" size="small">{{ sourceSummary(item) }}</NTag>
                      <span class="mono muted">{{ relativeTime(item.published_at) }}</span>
                    </div>
                    <h3>{{ headline(item) }}</h3>
                    <p>{{ angleLine(item) }}</p>
                  </div>
                  <NButton
                    v-if="item.researching_topic_id"
                    size="small"
                    type="primary"
                    @click="openResearched(item.researching_topic_id)"
                  >
                    查看已有选题
                  </NButton>
                  <NButton v-else size="small" :disabled="!!researchingKey" @click="research(item)">
                    <template #icon><Radar :size="13" /></template>
                    调研成选题
                  </NButton>
                </div>

                <div class="match-lead__scores">
                  <div>
                    <span>置信</span>
                    <MeterBar :value="(item.verdict?.confidence ?? 0) * 100" tone="ok" :height="3" />
                    <em class="mono">{{ Math.round((item.verdict?.confidence ?? 0) * 100) }}</em>
                  </div>
                  <div>
                    <span>栏目份额</span>
                    <MeterBar :value="pillarShare(item)" :height="3" />
                    <em class="mono">{{ Math.round(pillarShare(item)) }}</em>
                  </div>
                  <div>
                    <span>热度</span>
                    <MeterBar :value="item.heat * 100" tone="info" :height="3" />
                    <em class="mono">{{ Math.round(item.heat * 100) }}</em>
                  </div>
                </div>

                <div v-if="item.verdict?.evidence" class="match-lead__why">
                  <Quote :size="11" />
                  <span>{{ item.verdict.evidence }}</span>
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
  </div>
</template>

<style scoped>
.lead-summary {
  display: grid;
  grid-template-columns: 1fr 1fr 1.15fr;
  gap: var(--s3);
  margin-bottom: var(--s5);
}

.summary-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 13px 14px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  transition: background var(--t-fast), border-color var(--t-fast);
}

.summary-card:hover,
.summary-card.is-on {
  background: var(--surface-2);
  border-color: var(--line-strong);
}

.summary-card.is-on {
  box-shadow: inset 0 -2px 0 var(--accent);
}

.summary-card--static {
  cursor: default;
}

.summary-card__icon {
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  border-radius: var(--r-sm);
  background: var(--accent-soft);
  color: var(--accent);
  flex: none;
}

.summary-card__copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.summary-card__copy b {
  font-size: var(--text-sm);
}

.summary-card__copy small {
  font-size: var(--text-2xs);
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.summary-card__count {
  font-size: var(--text-lg);
  color: var(--ink-2);
}

.research-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  margin-bottom: var(--s4);
  border: 1px solid var(--info);
  border-radius: var(--r-md);
  background: var(--info-soft);
}

.research-bar__head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-sm);
  color: var(--info);
}

.research-bar__hint {
  font-size: var(--text-2xs);
  color: var(--ink-3);
}

.research-error {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  margin-bottom: var(--s4);
  border: 1px solid var(--bad);
  border-radius: var(--r-md);
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-sm);
}

.discover-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: var(--s5);
  align-items: start;
}

.discover-main {
  min-width: 0;
}

.list-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: var(--s4);
  margin-bottom: var(--s3);
}

.list-head h2 {
  font-size: var(--text-lg);
  margin-top: 3px;
}

.check-label {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: var(--text-xs);
  color: var(--ink-3);
  cursor: pointer;
  flex: none;
}

.check-label input {
  accent-color: var(--accent);
}

.lead-list,
.match-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hot-lead {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr) 150px;
  gap: var(--s4);
  padding: 17px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  animation: rise 220ms both;
}

.hot-lead.is-dim {
  opacity: 0.62;
}

.hot-lead__score,
.match-lead__score {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  border-right: 1px solid var(--line);
  padding-right: 12px;
}

.hot-lead__score span,
.match-lead__score span {
  font-size: var(--text-2xl);
}

.hot-lead__score small,
.match-lead__score small {
  font-size: var(--text-2xs);
  color: var(--muted);
}

.hot-lead__body {
  min-width: 0;
}

.hot-lead__body h3,
.match-lead h3 {
  font-size: var(--text-md);
  margin: 7px 0 4px;
}

.hot-lead__summary,
.match-lead p {
  font-size: var(--text-sm);
  color: var(--ink-3);
  line-height: 1.65;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.hot-lead__fit,
.match-lead__why {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 9px;
  padding: 8px 10px;
  border-radius: var(--r-sm);
  background: var(--surface-2);
  color: var(--ink-3);
  font-size: var(--text-xs);
  line-height: 1.55;
}

.hot-lead__bars,
.match-lead__scores {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-top: 9px;
}

.hot-lead__bars > div,
.match-lead__scores > div {
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 7px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.hot-lead__bars em,
.match-lead__scores em {
  font-style: normal;
  color: var(--ink-3);
}

.hot-lead__actions {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
}

.match-lead {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 17px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}

.match-lead__head {
  display: flex;
  align-items: flex-start;
  gap: var(--s3);
}

.match-lead__head > .n-button {
  flex: none;
}

.match-lead__scores {
  grid-template-columns: repeat(3, 1fr);
  padding-left: 88px;
}

.discover-aside {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  position: sticky;
  top: var(--s4);
}

.aside-card {
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}

.aside-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.aside-card h3 {
  font-size: var(--text-lg);
  margin: 10px 0 4px;
}

.aside-card__headline {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.55;
  margin-bottom: 12px;
}

.profile-fields {
  display: flex;
  flex-direction: column;
  gap: 9px;
  margin-bottom: 12px;
}

.profile-fields span {
  font-size: var(--text-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}

.profile-fields p {
  font-size: var(--text-xs);
  line-height: 1.55;
  margin-top: 2px;
}

.aside-card--guide {
  background: var(--surface-2);
}

.guide-step {
  display: grid;
  grid-template-columns: 28px 1fr;
  gap: 8px;
  align-items: baseline;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-xs);
}

.guide-step b {
  font-family: var(--font-mono);
  color: var(--accent);
  font-size: 10px;
}

.aside-note {
  margin-top: 10px;
  font-size: var(--text-2xs);
  line-height: 1.6;
  color: var(--muted);
}

.aside-card--muted {
  background: var(--surface-2);
}

.link {
  font-size: var(--text-xs);
  color: var(--accent);
}

@media (max-width: 1100px) {
  .lead-summary {
    grid-template-columns: 1fr 1fr;
  }
  .summary-card--static {
    grid-column: 1 / -1;
  }
  .discover-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .discover-aside {
    position: static;
  }
  .hot-lead {
    grid-template-columns: 64px minmax(0, 1fr);
  }
  .hot-lead__actions {
    grid-column: 1 / -1;
    flex-direction: row;
    justify-content: flex-end;
  }
  .match-lead__scores {
    padding-left: 0;
  }
}
</style>
