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

import { fetchLeadClusters, fetchProfile, waitForTask } from '@/api'
import type { LeadCluster, Profile } from '@/api/types'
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
const onlySuitable = ref(false)
const onlyUnresearched = ref(true)
const includeExplore = ref(false)
const researchingKey = ref('')
const researchStatus = ref('')
const researchError = ref('')

const wsId = computed(() => app.currentWorkspaceId)

const hotQuery = useQuery({
  queryKey: computed(() => ['lead-clusters', 'hot', wsId.value]),
  // 热点页要的是「外面在发生什么」，所以显式要 all：默认值会随 kind 变化，
  // 这里写清楚，避免以后改默认值把热点页变成空列表。
  queryFn: () => fetchLeadClusters(wsId.value, 'hot', 50, 'all'),
  enabled: computed(() => !!wsId.value),
})
const matchQuery = useQuery({
  queryKey: computed(() => ['lead-clusters', 'match', wsId.value, includeExplore.value]),
  queryFn: () =>
    fetchLeadClusters(wsId.value, 'match', 30, includeExplore.value ? 'all' : 'strong'),
  // 匹配分支要扫全量 cluster 并逐条算资产交集（冷启动 ~2s）。用户不点这个
  // tab 就不该付这笔钱 —— 之前 enabled 只看 wsId，进页面两个查询一起发。
  enabled: computed(() => !!wsId.value && tab.value === 'match'),
})
const profileQuery = useQuery({
  queryKey: computed(() => ['profile', wsId.value]),
  queryFn: () => fetchProfile(wsId.value),
  enabled: computed(() => !!wsId.value),
})

const hot = computed<LeadCluster[]>(() => hotQuery.data.value ?? [])
const matchLeads = computed<LeadCluster[]>(() => matchQuery.data.value ?? [])
const profile = computed<Profile | null>(() => profileQuery.data.value ?? null)
const visibleHot = computed(() =>
  // 「只看我能写」= 与战略/画像/资产有交集（STRONG 或 EXPLORE），不是只留 STRONG。
  // 旧实现用 suitable（只等于 STRONG），一开开关整页就空了。
  onlySuitable.value
    ? hot.value.filter((item) => item.match_tier !== 'NONE')
    : hot.value,
)
const visibleMatch = computed(() =>
  onlyUnresearched.value
    ? matchLeads.value.filter((item) => !item.already_researched)
    : matchLeads.value,
)

const PLATFORM_LABEL: Record<string, string> = {
  ZHIHU: '知乎',
  WEIBO: '微博',
  WECHAT: '微信',
  RSS: 'RSS',
}

function platformLabel(platform: string) {
  return PLATFORM_LABEL[platform] ?? platform
}

function sourceSummary(item: LeadCluster) {
  if (item.source_count > 1) return `${item.source_count} 家报道`
  return item.source_names?.[0] ?? `${item.event_count || 1} 条来源`
}

const TIER_LABEL: Record<LeadCluster['match_tier'], string> = {
  STRONG: '我能写',
  EXPLORE: '可探索',
  NONE: '与你无关',
}

function tierLabel(item: LeadCluster) {
  return TIER_LABEL[item.match_tier] ?? '与你无关'
}

function tierTagType(item: LeadCluster): 'success' | 'info' | 'default' {
  if (item.match_tier === 'STRONG') return 'success'
  if (item.match_tier === 'EXPLORE') return 'info'
  return 'default'
}

const researchMutation = useMutation({
  mutationFn: async (input: { key: string; cluster: LeadCluster }) => {
    researchingKey.value = input.key
    researchStatus.value = '正在创建调研任务…'
    researchError.value = ''
    const queue = await import('@/api/skills-tasks')
      .then((api) => api.getQueueStatus(wsId.value))
      .catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    const eventId = input.cluster.representative_event_id
    const ref = eventId
      ? await createTopicResearch(wsId.value, { seed_type: 'event', event_id: eventId })
      : await createTopicResearch(wsId.value, { seed_type: 'direction', direction: input.cluster.title })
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
    // 前缀失效：查询键是 ['lead-clusters','hot'|'match',ws…]，
    // 用 ['lead-clusters', wsId] 做前缀是匹配不上的，等于什么也没刷。
    await queryClient.invalidateQueries({ queryKey: ['lead-clusters'] })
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

function researchCluster(item: LeadCluster) {
  researchMutation.mutate({ key: `${tab.value}:${item.id}`, cluster: item })
}

function openResearched(topicId: string | null) {
  if (topicId) void router.push(`/topics/${topicId}`)
}

async function refresh() {
  // 两个 tab 都刷：用户点「刷新线索」时并不关心当前在哪个 tab，
  // 只刷一半会让切过去看到的是旧数据。
  await Promise.all([
    hotQuery.refetch(),
    profileQuery.refetch(),
    matchQuery.refetch(),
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
  if (/战略|strategy/i.test(message)) return '需要先创建并激活战略，匹配线索才有评分依据。'
  return message || '匹配线索读取失败'
})
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead
        eyebrow="发现"
        title="外面在发生什么，什么与你有关"
        sub="这里只有线索，没有选题。热点线索看跨源覆盖与社媒热度，匹配线索看你的资产交集；调研完成后，候选才进入选题池。"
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
            <small>同题聚合后按覆盖、社媒热度、扩散速度排序；资产交集只是参考</small>
          </span>
          <span class="summary-card__count mono">{{ hotQuery.isLoading.value ? '—' : hot.length }}</span>
        </button>
        <button class="summary-card" :class="{ 'is-on': tab === 'match' }" @click="switchTab('match')">
          <span class="summary-card__icon"><Target :size="16" /></span>
          <span class="summary-card__copy">
            <b>匹配线索</b>
            <small>热点聚类中与你的资产有交集、但还没有调研的线索</small>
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
              <h2>{{ tab === 'hot' ? '正在扩散的事件' : '与你的资产交叉的线索' }}</h2>
            </div>
            <label v-if="tab === 'hot'" class="check-label">
              <input v-model="onlySuitable" type="checkbox" />
              只看「我能写」
            </label>
            <div v-else class="row gap-3" style="align-items: center">
              <label class="check-label">
                <input v-model="onlyUnresearched" type="checkbox" />
                只看未调研
              </label>
              <label class="check-label">
                <input v-model="includeExplore" type="checkbox" />
                包含可探索
              </label>
            </div>
          </div>

          <template v-if="tab === 'hot'">
            <div v-if="hotQuery.isLoading.value" class="col gap-3">
              <NSkeleton v-for="i in 4" :key="i" height="126px" />
            </div>

            <div v-else-if="!visibleHot.length" class="empty card">
              <NEmpty :description="onlySuitable ? '当前没有与你相交的热点' : '还没有热点线索'">
                <template #extra>
                  <span class="muted" style="font-size: var(--text-xs)">
                    {{
                      onlySuitable
                        ? '取消「只看我能写」可以看全部热点；也可以去匹配线索里按资产交集找。'
                        : '需要 RSS 采集器持续入库；同一事件的多个来源会自动合成一条。'
                    }}
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="lead-list">
              <article
                v-for="(item, index) in visibleHot"
                :key="item.id"
                class="hot-lead"
                :class="{ 'is-dim': item.match_tier === 'NONE' }"
                :style="{ animationDelay: `${index * 25}ms` }"
              >
                <div class="hot-lead__score">
                  <span class="display">{{ Math.round(item.hot_score * 100) }}</span>
                  <small>热度</small>
                </div>

                <div class="hot-lead__body">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <NTag :type="tierTagType(item)" size="small">
                      {{ tierLabel(item) }}
                    </NTag>
                    <NTag v-if="item.already_researched" type="info" size="small">已出题</NTag>
                    <NTag type="warning" size="small">{{ sourceSummary(item) }}</NTag>
                    <NTag
                      v-for="(rank, platform) in item.heat_ranks"
                      :key="platform"
                      type="error"
                      size="small"
                    >
                      {{ platformLabel(String(platform)) }}第{{ rank }}
                    </NTag>
                    <span class="mono muted">{{ relativeTime(item.last_seen_at) }}更新</span>
                  </div>

                  <h3>{{ item.title }}</h3>
                  <p class="hot-lead__summary">{{ item.summary || '来源没有提供摘要，打开原文核对。' }}</p>

                  <div class="hot-lead__fit">
                    <Quote :size="11" />
                    <span>{{ item.fit_reason }}</span>
                  </div>

                  <div class="hot-lead__bars">
                    <div>
                      <span>覆盖度</span>
                      <MeterBar :value="item.coverage_score * 100" :height="3" />
                      <em class="mono">{{ Math.round(item.coverage_score * 100) }}</em>
                    </div>
                    <div>
                      <span>社媒热度</span>
                      <MeterBar :value="item.social_score * 100" tone="info" :height="3" />
                      <em class="mono">{{ Math.round(item.social_score * 100) }}</em>
                    </div>
                    <div>
                      <span>相关性</span>
                      <MeterBar :value="item.relevance_score * 100" tone="ok" :height="3" />
                      <em class="mono">{{ Math.round(item.relevance_score * 100) }}</em>
                    </div>
                  </div>
                </div>

                <div class="hot-lead__actions">
                  <NButton
                    v-if="item.already_researched && item.topic_id"
                    size="small"
                    type="primary"
                    @click="openResearched(item.topic_id)"
                  >
                    查看已有选题 <ArrowUpRight :size="12" />
                  </NButton>
                  <NButton
                    v-else
                    size="small"
                    :disabled="!!researchingKey"
                    @click="researchCluster(item)"
                  >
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
            </div>

            <div v-else-if="matchError" class="empty card">
              <NEmpty :description="matchError">
                <template #extra>
                  <NButton size="small" type="primary" @click="router.push('/operations?tab=strategy')">先建战略</NButton>
                </template>
              </NEmpty>
            </div>

            <div v-else-if="!visibleMatch.length" class="empty card">
              <NEmpty description="没有待调研的匹配线索">
                <template #extra>
                  <span class="muted" style="font-size: var(--text-xs)">
                    匹配线索来自热点聚合与你的资产交集；补一篇资产或调整战略后再看。
                  </span>
                </template>
              </NEmpty>
            </div>

            <div v-else class="match-list">
              <article v-for="item in visibleMatch" :key="item.id" class="match-lead">
                <div class="match-lead__head">
                  <div class="match-lead__score">
                    <span class="display">{{ Math.round(item.match_score * 100) }}</span>
                    <small>匹配</small>
                  </div>
                  <div class="grow" style="min-width: 0">
                    <div class="row gap-2" style="flex-wrap: wrap">
                      <NTag
                        :type="item.match_tier === 'STRONG' ? 'success' : 'default'"
                        size="small"
                      >
                        {{ item.match_tier === 'STRONG' ? '强匹配' : '可探索' }}
                      </NTag>
                      <NTag type="warning" size="small">{{ sourceSummary(item) }}</NTag>
                      <span class="mono muted">{{ relativeTime(item.last_seen_at) }}</span>
                    </div>
                    <h3>{{ item.title }}</h3>
                    <p>{{ item.summary || '还没有摘要' }}</p>
                  </div>
                  <NButton
                    v-if="item.already_researched && item.topic_id"
                    size="small"
                    type="primary"
                    @click="openResearched(item.topic_id)"
                  >
                    查看已有选题
                  </NButton>
                  <NButton v-else size="small" :disabled="!!researchingKey" @click="researchCluster(item)">
                    <template #icon><Radar :size="13" /></template>
                    调研成选题
                  </NButton>
                </div>

                <div class="match-lead__scores">
                  <div>
                    <span>热度</span>
                    <MeterBar :value="item.hot_score * 100" :height="3" />
                    <em class="mono">{{ Math.round(item.hot_score * 100) }}</em>
                  </div>
                  <div>
                    <span>相关性</span>
                    <MeterBar :value="item.relevance_score * 100" tone="info" :height="3" />
                    <em class="mono">{{ Math.round(item.relevance_score * 100) }}</em>
                  </div>
                  <div>
                    <span>综合</span>
                    <MeterBar :value="item.match_score * 100" tone="ok" :height="3" />
                    <em class="mono">{{ Math.round(item.match_score * 100) }}</em>
                  </div>
                </div>

                <div class="match-lead__why">
                  <Quote :size="11" />
                  <span>{{ item.fit_reason }}</span>
                </div>
              </article>
            </div>
          </template>
        </main>

        <aside class="discover-aside">
          <section class="aside-card">
            <div class="aside-card__head">
              <span class="eyebrow">写作资格</span>
              <UserRound :size="15" style="color: var(--muted)" />
            </div>
            <h3 class="display">{{ profile?.display_name ?? '还没有画像' }}</h3>
            <p class="aside-card__headline">{{ profile?.headline ?? '先反推一次画像，匹配线索才有风格依据。' }}</p>
            <div v-if="profileFields.length" class="profile-fields">
              <div v-for="field in profileFields.slice(0, 3)" :key="field.label">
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
            <NButton size="small" secondary block @click="router.push('/insight?tab=opinion')">打开观点地图</NButton>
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
