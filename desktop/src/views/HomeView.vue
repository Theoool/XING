<script setup lang="ts">
import {
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  CheckCircle2,
  CircleDashed,
  Clock3,
  FileText,
  Flame,
  Lightbulb,
  MessageSquare,
  Plus,
  Quote,
  Sparkles,
  TriangleAlert,
  Upload,
} from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { fetchHotTopics, fetchOpinionMap, fetchSessions, fetchTasks, listAssets } from '@/api'
import { fetchCostStats, fetchQualityStats, type CostStats, type QualityStats } from '@/api/analytics'
import type { Asset, HotTopic, OpinionPoint, Session, Task } from '@/api/types'
import MeterBar from '@/components/MeterBar.vue'
import OnboardingGuide from '@/components/OnboardingGuide.vue'
import PageHead from '@/components/PageHead.vue'
import StatusChip from '@/components/StatusChip.vue'
import { TYPE_LABEL, relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()

const assets = ref<Asset[]>([])
const tasks = ref<Task[]>([])
const hot = ref<HotTopic[]>([])
const sessions = ref<Session[]>([])
const points = ref<OpinionPoint[]>([])
const quality = ref<QualityStats | null>(null)
const cost = ref<CostStats | null>(null)
const loading = ref(true)

onMounted(async () => {
  const wsId = app.currentWorkspaceId
  if (!wsId) {
    loading.value = false
    return
  }
  const [a, t, h, s, o, q, c] = await Promise.all([
    listAssets(wsId, { limit: 100 }).catch(() => []),
    fetchTasks(wsId).catch(() => []),
    fetchHotTopics(wsId, 6).catch(() => []),
    fetchSessions(wsId).catch(() => []),
    fetchOpinionMap(wsId, 200).catch(() => []),
    fetchQualityStats(wsId).catch(() => null),
    fetchCostStats(wsId).catch(() => null),
  ])
  assets.value = a
  tasks.value = t
  hot.value = h
  sessions.value = s
  points.value = o
  quality.value = q
  cost.value = c
  loading.value = false
})

const readyCount = computed(() => assets.value.filter((a) => a.status === 'READY').length)
const draftAssets = computed(() =>
  assets.value
    .filter((a) => a.status === 'DRAFT')
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at)),
)
const recent = computed(() =>
  [...assets.value].sort((a, b) => b.updated_at.localeCompare(a.updated_at)).slice(0, 6),
)
const topHot = computed(() => hot.value.filter((h) => h.suitable).slice(0, 3))
/**
 * 引导的四个计数都来自真实数据。
 *
 * ``minedSessions`` 用「状态不是 DRAFT」而不是「点过挖掘按钮」：会话从 DRAFT
 * 走到 SIGNALS_READY 才算真的挖到了东西，把点击当完成会让引导说谎。
 */
const minedSessions = computed(() => sessions.value.filter((s) => s.status !== 'DRAFT').length)
const decidedSessions = computed(() => sessions.value.filter((s) => s.accepted_count > 0).length)

const running = computed(() =>
  tasks.value.filter((t) => ['PENDING', 'READY', 'RUNNING', 'RETRYING', 'WAITING'].includes(t.status)),
)
const failed = computed(() => tasks.value.filter((t) => t.status === 'FAILED'))
const activeSession = computed(
  () => sessions.value.find((s) => s.status === 'DRAFTED') ?? sessions.value[0] ?? null,
)
const sortedPoints = computed(() =>
  [...points.value].sort((a, b) => a.observed_at.localeCompare(b.observed_at)),
)
const opinionSpan = computed(() => {
  if (sortedPoints.value.length < 2) return 0
  const first = new Date(sortedPoints.value[0].observed_at).getTime()
  const last = new Date(sortedPoints.value[sortedPoints.value.length - 1].observed_at).getTime()
  return Math.round((last - first) / 86_400_000)
})

const today = new Intl.DateTimeFormat('zh-CN', {
  month: 'long',
  day: 'numeric',
  weekday: 'long',
}).format(new Date())

const qualityMetric = (key: string) => quality.value?.metrics.find((m) => m.key === key) ?? null
const metricPct = (key: string) => {
  const v = qualityMetric(key)?.value
  if (v == null) return '—'
  return v <= 1 ? `${Math.round(v * 100)}%` : String(Math.round(v * 10) / 10)
}
const adoptionPct = computed(() => {
  const v = qualityMetric('draft_adoption')?.value
  return v == null ? 0 : Math.round(v * 100)
})
const singleCost = computed(() => cost.value ? Math.round(cost.value.avg_cost_per_call * 1000) / 1000 : null)

const summary = computed(() => {
  if (loading.value) return '正在读取工作区…'
  if (!assets.value.length)
    return '这个工作区还没有资产。先导入 10 篇旧文，系统才能从里面挖出「只有你能写」的选题。'
  return `${readyCount.value} 篇资产可被引用，${draftAssets.value.length} 篇还是草稿。下面三条判断按「现在最值得动」排序。`
})

const judgments = computed(() => {
  const first = topHot.value[0]
  const draft = draftAssets.value[0]
  const firstPoint = sortedPoints.value[0]
  const lastPoint = sortedPoints.value[sortedPoints.value.length - 1]

  return [
    {
      no: '01',
      icon: Flame,
      tone: 'accent',
      label: '外部正在发生',
      title: first ? first.title : '热点池还没有内容',
      body: first
        ? first.fit_reason
        : '热点需要外部采集器灌入，当前接口只负责排序。也可以先手动录入几条，验证匹配逻辑。',
      action: first ? '看这条热点' : '打开洞察',
      to: '/insight?tab=hot',
      meta: first ? `匹配度 ${Math.round(first.asset_match_score * 100)}` : '0 条候选',
    },
    {
      no: '02',
      icon: TriangleAlert,
      tone: 'warn',
      label: draft ? '有一篇停在半路' : '资产状态',
      title: draft ? draft.title : '没有停在草稿里的内容',
      body: draft
        ? `最后更新于 ${relativeTime(draft.updated_at)}，第 ${draft.current_version_number} 版。草稿不进检索，定稿后才能被引用。`
        : '所有资产都已定稿，可以被检索与引用。下一步是从资产里挖新选题，而不是继续整理。',
      action: draft ? '继续这篇' : '去创作台',
      to: draft ? `/library/${draft.id}` : '/studio',
      meta: draft ? `${draftAssets.value.length} 篇草稿` : `${readyCount.value} 篇已定稿`,
    },
    {
      no: '03',
      icon: Quote,
      tone: 'info',
      label: '你的观点地图',
      title:
        sortedPoints.value.length >= 2 ? '你的立场有一条能看出来的线' : '观点地图还没形成',
      body:
        sortedPoints.value.length >= 2
          ? `从「${firstPoint.statement}」到「${lastPoint.statement}」。这类前后变化最适合单独成篇。`
          : '对资产跑一次原子提取，才能把立场按时间排出来。没有原子就没有时间线。',
      action: sortedPoints.value.length >= 2 ? '打开观点地图' : '去资产库提取',
      to: sortedPoints.value.length >= 2 ? '/insight?tab=opinion' : '/library',
      meta: sortedPoints.value.length >= 2 ? `跨度 ${opinionSpan.value} 天` : '0 条立场',
    },
  ]
})
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead :eyebrow="today" title="今天，从哪一篇开始？" :sub="summary">
        <template #actions>
          <button class="btn" @click="router.push('/ask')">
            <MessageSquare :size="14" :stroke-width="1.8" />问资产
          </button>
          <button class="btn" @click="router.push('/topics')">
            <Lightbulb :size="14" :stroke-width="1.8" />选题
          </button>
          <button class="btn" @click="router.push('/library?import=1')">
            <Upload :size="14" :stroke-width="1.8" />导入
          </button>
          <button class="btn btn--primary" @click="router.push('/studio?new=1')">
            <Plus :size="14" :stroke-width="2" />新建创作
          </button>
        </template>
      </PageHead>

      <!-- 有资产之后才出现四步引导；空库时下面那块冷启动卡更合适 -->
      <OnboardingGuide
        v-if="!loading && assets.length"
        :assets="assets.length"
        :mined-sessions="minedSessions"
        :decided-sessions="decidedSessions"
        :ready="readyCount"
      />

      <!-- 冷启动：没有资产时不给假进度，给一条起步路径 -->
      <div v-if="!loading && !assets.length" class="onboard rise">
        <div class="onboard__main">
          <span class="eyebrow">第一次使用</span>
          <h2 class="onboard__title display">先放进来十篇，<br />再决定写什么。</h2>
          <p class="onboard__body">
            系统不会凭空生成。它读你的旧文，找出你反复讲的、没讲完的、以及立场变过的地方，
            再把这些变成可以下注的选题。
          </p>
          <div class="onboard__steps">
            <div class="ostep">
              <span class="mono">01</span>
              <div><strong>导入 10 篇旧文</strong><em>粘贴或选文件，自动切块建索引</em></div>
            </div>
            <div class="ostep">
              <span class="mono">02</span>
              <div><strong>反推一次画像</strong><em>先看清自己是谁、在讲什么</em></div>
            </div>
            <div class="ostep">
              <span class="mono">03</span>
              <div><strong>开一次创作会话</strong><em>拿到 5–10 个带来源的选题</em></div>
            </div>
          </div>
          <div class="row gap-2">
            <button class="btn btn--primary btn--lg" @click="router.push('/library?import=1')">
              <Upload :size="15" />导入第一批
            </button>
            <button class="btn btn--lg btn--ghost" @click="router.push('/insight?tab=profile')">
              先看看画像 <ArrowRight :size="14" />
            </button>
          </div>
        </div>

        <aside class="onboard__side">
          <div class="oside">
            <BookOpen :size="15" :stroke-width="1.7" />
            <strong>资产不是文件夹</strong>
            <p>能被引用、引用可回溯的文字，才算库存。按篇归档只是存档。</p>
          </div>
          <div class="oside">
            <Sparkles :size="15" :stroke-width="1.7" />
            <strong>建议 10 篇起</strong>
            <p>少于 5 篇时信号很弱：主题需要至少 2 篇出处才能成立。</p>
          </div>
          <div class="oside">
            <CheckCircle2 :size="15" :stroke-width="1.7" />
            <strong>随时拿得走</strong>
            <p>Markdown + manifest 整库导出，离开这里也能读。</p>
          </div>
        </aside>
      </div>

      <template v-else>
        <!-- 继续 + 本周 -->
        <div class="hero rise">
          <button
            v-if="activeSession"
            class="hero__main"
            @click="router.push(`/studio/${activeSession.id}`)"
          >
            <div class="hero__top">
              <span class="hero__kicker">未完成的链路</span>
              <span class="hero__time">
                <Clock3 :size="12" :stroke-width="1.8" />{{ relativeTime(activeSession.updated_at) }}停在这里
              </span>
            </div>
            <h2 class="hero__title display">{{ activeSession.goal }}</h2>
            <p class="hero__sub">
              本次会话已挖到 {{ activeSession.idea_count }} 条信号，选定资产 {{ activeSession.resolved_asset_count }} 篇。
              从简报往下走，或回到创意板换一个方向。
            </p>
            <div class="hero__flow">
              <div class="flow-step is-done"><CheckCircle2 :size="13" />选题</div>
              <div class="flow-step is-done"><CheckCircle2 :size="13" />简报</div>
              <div class="flow-step is-now"><CircleDashed :size="13" />初稿</div>
              <div class="flow-step"><CircleDashed :size="13" />事实检查</div>
              <div class="flow-step"><CircleDashed :size="13" />变体</div>
            </div>
            <span class="hero__cta">继续这条链路 <ArrowRight :size="14" :stroke-width="2" /></span>
          </button>

          <button v-else class="hero__main" @click="router.push('/studio?new=1')">
            <div class="hero__top">
              <span class="hero__kicker">下一步</span>
              <span class="hero__time"><Sparkles :size="12" :stroke-width="1.8" />没有进行中的会话</span>
            </div>
            <h2 class="hero__title display">
              从 {{ readyCount }} 篇可引用资产里，<br />找下一个选题。
            </h2>
            <p class="hero__sub">
              选一批资产，挖出主题、缺口与矛盾，再生成 5–10 个带来源的创意。整个过程不会改动你的原文。
            </p>
            <span class="hero__cta">开一次创作会话 <ArrowRight :size="14" :stroke-width="2" /></span>
          </button>

          <div class="hero__side">
            <div class="side-head">
              <span class="eyebrow">本周</span>
              <span class="mono muted">W49</span>
            </div>
            <div class="stat">
              <span class="stat__num display">{{ adoptionPct ? adoptionPct : '—' }}<template v-if="adoptionPct">%</template></span>
              <span class="stat__label">
                初稿采纳率<em>{{ quality ? `样本 ${quality.metrics.find((m) => m.key === 'draft_adoption')?.denominator ?? '—'}` : '质量接口读不到' }}</em>
              </span>
            </div>
            <MeterBar :value="adoptionPct" />
            <div class="stat-grid">
              <div><span class="mono">{{ metricPct('citation_accuracy') }}</span><em>引用准确率</em></div>
              <div><span class="mono">{{ metricPct('avg_rework') }}</span><em>平均返工</em></div>
              <div><span class="mono">{{ singleCost == null ? '—' : `$${singleCost}` }}</span><em>单次成本</em></div>
              <div><span class="mono">{{ cost?.calls ?? '—' }}</span><em>调用次数</em></div>
            </div>
            <div class="side-foot">
              <Sparkles :size="13" :stroke-width="1.8" />
              <span>{{ app.demoMode ? '演示值：数据来自内置质量与成本样例' : '数据来自 analytics 质量 / 成本接口' }}</span>
            </div>
          </div>
        </div>

        <!-- 三个判断 -->
        <section class="section rise rise-1" style="margin-top: var(--s8)">
          <div class="section__head">
            <span class="section__title">今天的三个判断</span>
            <div class="section__actions">
              <button class="btn btn--ghost btn--sm" @click="router.push('/insight')">
                全部洞察 <ArrowUpRight :size="12" />
              </button>
            </div>
          </div>

          <div class="judge-grid">
            <button
              v-for="j in judgments"
              :key="j.no"
              class="judge"
              :class="`judge--${j.tone}`"
              @click="router.push(j.to)"
            >
              <div class="judge__head">
                <span class="judge__no mono">{{ j.no }}</span>
                <span class="judge__label">
                  <component :is="j.icon" :size="12" :stroke-width="1.9" />{{ j.label }}
                </span>
                <span v-if="j.meta" class="judge__meta mono">{{ j.meta }}</span>
              </div>
              <h3 class="judge__title">{{ j.title }}</h3>
              <p class="judge__body">{{ j.body }}</p>
              <span class="judge__action">{{ j.action }} <ArrowRight :size="12" :stroke-width="2" /></span>
            </button>
          </div>
        </section>

        <!-- 最近资产 + 任务 -->
        <div class="lower rise rise-2">
          <section>
            <div class="section__head">
              <span class="section__title">最近动过</span>
              <div class="section__actions">
                <button class="btn btn--ghost btn--sm" @click="router.push('/library')">
                  资产库 <ArrowRight :size="12" />
                </button>
              </div>
            </div>

            <div v-if="loading" class="col gap-2">
              <div v-for="i in 4" :key="i" class="skeleton" style="height: 46px" />
            </div>

            <div v-else class="asset-list">
              <button
                v-for="a in recent"
                :key="a.id"
                class="asset-row"
                @click="router.push(`/library/${a.id}`)"
              >
                <span class="asset-row__icon"><FileText :size="15" :stroke-width="1.6" /></span>
                <span class="grow" style="min-width: 0">
                  <span class="asset-row__title truncate">{{ a.title }}</span>
                  <span class="asset-row__meta">
                    {{ TYPE_LABEL[a.asset_type] ?? a.asset_type }} · {{ a.current_version_number }} 版 ·
                    {{ relativeTime(a.updated_at) }}
                  </span>
                </span>
                <span class="asset-row__tags">
                  <span v-for="t in (a.tags ?? []).slice(0, 2)" :key="t" class="tag">{{ t }}</span>
                </span>
                <StatusChip :status="a.status" />
              </button>
            </div>
          </section>

          <aside class="col gap-5">
            <div>
              <div class="section__head">
                <span class="section__title">队列</span>
                <div class="section__actions"><span class="mono muted">{{ tasks.length }} 项</span></div>
              </div>
              <div class="queue card">
                <div v-for="t in tasks.slice(0, 4)" :key="t.id" class="queue__row">
                  <span class="queue__dot" :class="`is-${t.status.toLowerCase()}`" />
                  <span class="grow" style="min-width: 0">
                    <span class="queue__kind">{{ t.task_type }}</span>
                    <span v-if="t.error" class="queue__err truncate">{{ t.error.message ?? t.error.code }}</span>
                    <span v-else class="queue__meta">{{ relativeTime(t.completed_at ?? t.started_at ?? t.created_at) }}</span>
                  </span>
                  <StatusChip :status="t.status" />
                </div>
                <div
                  v-if="!tasks.length"
                  class="queue__row"
                  style="color: var(--muted); font-size: var(--text-xs)"
                >
                  没有任务在跑
                </div>
                <div v-if="running.length" class="queue__foot">
                  <span class="mono">{{ running.length }} 个任务正在运行</span>
                  <button class="btn btn--ghost btn--sm" @click="router.push('/settings?tab=tasks')">查看</button>
                </div>
              </div>
              <div v-if="failed.length" class="queue__warn">
                <TriangleAlert :size="13" :stroke-width="1.9" />
                <span>{{ failed[0].error }}</span>
              </div>
            </div>

            <div>
              <div class="section__head">
                <span class="section__title">高匹配热点</span>
                <div class="section__actions"><span class="mono muted">按匹配度</span></div>
              </div>
              <div class="col gap-2">
                <button
                  v-for="h in topHot"
                  :key="h.event_id"
                  class="hot-mini"
                  @click="router.push('/insight?tab=hot')"
                >
                  <span class="hot-mini__score mono">{{ Math.round(h.final_score * 100) }}</span>
                  <span class="grow" style="min-width: 0">
                    <span class="hot-mini__title clamp-2">{{ h.title }}</span>
                    <span class="hot-mini__meta">
                      匹配 {{ Math.round(h.asset_match_score * 100) }} · 热度
                      {{ Math.round(h.freshness_score * 100) }}
                    </span>
                  </span>
                </button>
                <div v-if="!topHot.length && !loading" class="empty" style="padding: var(--s6)">
                  <Lightbulb :size="18" />
                  <span style="font-size: var(--text-sm)">还没有匹配的热点</span>
                </div>
              </div>
            </div>
          </aside>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
/* 冷启动 */
.onboard {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(260px, 1fr);
  gap: var(--s6);
  align-items: start;
}

.onboard__main {
  padding: var(--s8);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface-2);
  display: flex;
  flex-direction: column;
  gap: var(--s4);
}

.onboard__title {
  font-size: var(--text-2xl);
  line-height: 1.35;
  margin-top: var(--s2);
}

.onboard__body {
  font-size: var(--text-sm);
  line-height: 1.85;
  color: var(--ink-3);
  max-width: 46ch;
}

.onboard__steps {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: var(--s3);
  margin: var(--s3) 0 var(--s2);
  padding-top: var(--s4);
  border-top: 1px solid var(--line);
}

.ostep {
  display: flex;
  gap: 8px;
  font-size: var(--text-xs);
}

.ostep .mono {
  color: var(--accent);
  font-size: var(--text-2xs);
  padding-top: 2px;
}

.ostep strong {
  display: block;
  font-size: var(--text-sm);
  font-weight: 500;
}

.ostep em {
  display: block;
  font-style: normal;
  color: var(--muted);
  font-size: var(--text-2xs);
  margin-top: 2px;
  line-height: 1.5;
}

.onboard__side {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
}

.oside {
  padding: var(--s4);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.oside svg {
  color: var(--accent);
}

.oside strong {
  font-size: var(--text-sm);
  font-weight: 500;
}

.oside p {
  font-size: var(--text-xs);
  line-height: 1.65;
  color: var(--muted);
}

.hero {
  display: grid;
  grid-template-columns: minmax(0, 1.62fr) minmax(280px, 1fr);
  gap: var(--s4);
}

.hero__main {
  position: relative;
  text-align: left;
  padding: var(--s6);
  border-radius: var(--r-lg);
  background: var(--invert-bg);
  color: var(--invert-fg);
  border: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  overflow: hidden;
  transition: transform var(--t-base), box-shadow var(--t-base);
}

.hero__main:hover {
  transform: translateY(-1px);
  box-shadow: var(--shadow-2);
}

.hero__main::after {
  content: '';
  position: absolute;
  right: -60px;
  top: -80px;
  width: 260px;
  height: 260px;
  border-radius: 50%;
  background: radial-gradient(circle, var(--accent) 0%, transparent 68%);
  opacity: 0.28;
  pointer-events: none;
}

.hero__top {
  display: flex;
  align-items: center;
  gap: var(--s3);
  font-size: var(--text-2xs);
}

.hero__kicker {
  letter-spacing: 0.2em;
  text-transform: uppercase;
  color: var(--accent);
  font-weight: 600;
}

.hero__time {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 5px;
  opacity: 0.55;
}

.hero__title {
  font-size: var(--text-2xl);
  line-height: 1.22;
}

.hero__sub {
  font-size: var(--text-sm);
  line-height: 1.7;
  max-width: 54ch;
  opacity: 0.78;
}

.hero__flow {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: var(--s2);
}

.flow-step {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--text-2xs);
  padding: 4px 9px;
  border-radius: var(--r-full);
  border: 1px solid var(--invert-line);
  opacity: 0.5;
}

.flow-step.is-done {
  opacity: 0.9;
  border-color: color-mix(in srgb, var(--invert-fg) 30%, transparent);
}

.flow-step.is-now {
  opacity: 1;
  border-color: var(--accent);
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 14%, transparent);
}

.hero__cta {
  margin-top: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--accent);
}

.hero__side {
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  padding: var(--s5);
  display: flex;
  flex-direction: column;
  gap: var(--s3);
}

.side-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
}

.stat {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.stat__num {
  font-size: 44px;
  line-height: 1;
}

.stat__label {
  font-size: var(--text-xs);
  color: var(--ink-3);
  display: flex;
  flex-direction: column;
}

.stat__label em {
  font-style: normal;
  color: var(--muted);
  font-size: var(--text-2xs);
}

.stat-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s3);
  padding-top: var(--s3);
  border-top: 1px solid var(--line);
}

.stat-grid div {
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.stat-grid span {
  font-size: var(--text-md);
  color: var(--ink);
}

.stat-grid em {
  font-style: normal;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.side-foot {
  margin-top: auto;
  display: flex;
  gap: 6px;
  align-items: flex-start;
  font-size: var(--text-2xs);
  color: var(--muted);
  line-height: 1.5;
  padding-top: var(--s2);
}

.judge-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--s3);
}

.judge {
  text-align: left;
  padding: var(--s5);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  display: flex;
  flex-direction: column;
  gap: 8px;
  position: relative;
  transition: border-color var(--t-fast), transform var(--t-fast);
}

.judge:hover {
  border-color: var(--line-strong);
  transform: translateY(-1px);
}

.judge::before {
  content: '';
  position: absolute;
  left: -1px;
  top: 18px;
  bottom: 18px;
  width: 2px;
  border-radius: 2px;
  background: var(--line-strong);
}

.judge--accent::before { background: var(--accent); }
.judge--warn::before { background: var(--warn); }
.judge--info::before { background: var(--info); }

.judge__head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.judge__no {
  color: var(--muted);
  font-size: var(--text-2xs);
}

.judge__label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--text-2xs);
  color: var(--ink-3);
  letter-spacing: 0.04em;
}

.judge--accent .judge__label { color: var(--accent); }
.judge--warn .judge__label { color: var(--warn); }
.judge--info .judge__label { color: var(--info); }

.judge__meta {
  margin-left: auto;
  color: var(--muted);
  font-size: var(--text-2xs);
}

.judge__title {
  font-family: var(--font-display);
  font-size: var(--text-md);
  line-height: 1.42;
  letter-spacing: -0.01em;
}

.judge__body {
  font-size: var(--text-sm);
  line-height: 1.68;
  color: var(--ink-3);
}

.judge__action {
  margin-top: auto;
  padding-top: 6px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--text-xs);
  color: var(--ink-2);
  font-weight: 500;
}

.lower {
  display: grid;
  grid-template-columns: minmax(0, 1.62fr) minmax(280px, 1fr);
  gap: var(--s8);
  margin-top: var(--s8);
}

.asset-list {
  border-top: 1px solid var(--line);
}

.asset-row {
  display: flex;
  align-items: center;
  gap: var(--s3);
  width: 100%;
  padding: 11px 6px;
  border-bottom: 1px solid var(--line);
  text-align: left;
  transition: background var(--t-fast);
}

.asset-row:hover {
  background: var(--surface-2);
}

.asset-row__icon {
  width: 28px;
  height: 28px;
  border-radius: var(--r-sm);
  display: grid;
  place-items: center;
  background: var(--surface-2);
  color: var(--ink-3);
  flex: none;
}

.asset-row__title {
  display: block;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--ink);
}

.asset-row__meta {
  display: block;
  font-size: var(--text-2xs);
  color: var(--muted);
  margin-top: 2px;
}

.asset-row__tags {
  display: flex;
  gap: 4px;
}

.queue {
  padding: 4px 0;
}

.queue__row {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 12px;
}

.queue__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--muted);
  flex: none;
}

.queue__dot.is-running { background: var(--info); box-shadow: 0 0 0 3px var(--info-soft); }
.queue__dot.is-succeeded { background: var(--ok); }
.queue__dot.is-failed { background: var(--bad); }

.queue__kind {
  display: block;
  font-size: var(--text-xs);
  font-family: var(--font-mono);
  color: var(--ink-2);
}

.queue__meta {
  display: block;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.queue__err {
  display: block;
  font-size: var(--text-2xs);
  color: var(--bad);
  max-width: 190px;
}

.queue__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-top: 1px solid var(--line);
  font-size: var(--text-2xs);
  color: var(--muted);
}

.queue__warn {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: var(--r-sm);
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-2xs);
  line-height: 1.5;
}

.hot-mini {
  display: flex;
  gap: 10px;
  text-align: left;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  transition: border-color var(--t-fast);
}

.hot-mini:hover {
  border-color: var(--line-strong);
}

.hot-mini__score {
  font-size: var(--text-md);
  color: var(--accent);
  line-height: 1.2;
}

.hot-mini__title {
  display: block;
  font-size: var(--text-xs);
  color: var(--ink-2);
  line-height: 1.5;
}

.hot-mini__meta {
  display: block;
  margin-top: 3px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

@media (max-width: 1180px) {
  .hero,
  .lower,
  .onboard {
    grid-template-columns: 1fr;
  }
  .judge-grid,
  .onboard__steps {
    grid-template-columns: 1fr;
  }
}
</style>
