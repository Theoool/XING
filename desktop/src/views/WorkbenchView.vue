<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  Check,
  CircleAlert,
  CircleStop,
  Clock3,
  FlaskConical,
  ImagePlus,
  Images,
  LayoutTemplate,
  PenLine,
  Sparkles,
  X,
} from 'lucide-vue-next'
import {
  NButton,
  NEmpty,
  NInput,
  NModal,
  NProgress,
  NSelect,
  NSkeleton,
  NTag,
} from 'naive-ui'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { subscribeWorkEvents } from '@/api/sse'
import {
  advanceWork,
  approveWork,
  cancelWork,
  fetchWorkDetail,
  fetchWorkList,
  rejectWork,
  restartWork,
  type WorkDetail,
  type WorkSummary,
} from '@/api/work'
import ArticleVisualWorkspace from '@/components/ArticleVisualWorkspace.vue'
import IllustratedBody from '@/components/IllustratedBody.vue'
import PublicationPanel from '@/components/publication/PublicationPanel.vue'
import SocialStudioModal from '@/components/SocialStudioModal.vue'
import WechatExportModal from '@/components/WechatExportModal.vue'
import PageHead from '@/components/PageHead.vue'
import type { SocialPlatform } from '@/lib/contentStudio'
import { relativeTime } from '@/lib/format'
import { WORK_STAGES, stageIndex, stageLabelForRun, topicFacts, verdictLabel } from '@/lib/workflow'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

const runId = computed(() => (typeof route.params.runId === 'string' ? route.params.runId : ''))
const wsId = computed(() => app.currentWorkspaceId)

const listQuery = useQuery({
  queryKey: computed(() => ['works', wsId.value]),
  queryFn: () => fetchWorkList(wsId.value),
  enabled: computed(() => !!wsId.value),
})

const detailQuery = useQuery({
  queryKey: computed(() => ['work', wsId.value, runId.value]),
  queryFn: () => fetchWorkDetail(wsId.value, runId.value),
  enabled: computed(() => !!wsId.value && !!runId.value),
  refetchInterval: (query) => {
    const data = query.state.data as WorkDetail | undefined
    return data && (data.run.status === 'RUNNING' || data.run.status === 'WAITING_HUMAN') ? 4000 : false
  },
  refetchIntervalInBackground: false,
})

// 工作流条第四步链到这里（/work?tab=done）。列表把「进行中 / 最近完成」
// 放在同一页，所以它的作用是滚到已完成分组，而不是切一个不存在的 tab。
watch(
  () => route.query.tab,
  async (value) => {
    if (value !== 'done') return
    await nextTick()
    document.getElementById('done-works')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  },
  { immediate: true },
)

// 只在「换了一条作品」时收起弹窗；4 秒一次的轮询刷新不该打断正在写的驳回理由。
// 旧写法监听整个 detail，弹窗会自己关掉、评语会被清空。
watch(
  () => detailQuery.data.value?.run.id,
  () => {
    humanOpen.value = false
    comment.value = ''
  },
)

const works = computed<WorkSummary[]>(() => listQuery.data.value ?? [])
const activeWorks = computed(() => works.value.filter((work) => ['RUNNING', 'WAITING_HUMAN', 'FAILED', 'CANCELLED'].includes(work.run.status)))
const doneWorks = computed(() => works.value.filter((work) => work.run.status === 'PASSED' || work.run.stage === 'done'))
const detail = computed<WorkDetail | null>(() => detailQuery.data.value ?? null)
const run = computed(() => detail.value?.run ?? null)
const topic = computed(() => detail.value?.topic ?? null)
const content = computed(() => detail.value?.content ?? null)
const contentSegments = computed(() => {
  const raw = content.value?.current_version?.metadata?.segments
  if (!Array.isArray(raw)) return []
  return raw
    .filter((item): item is Record<string, unknown> => !!item && typeof item === 'object')
    .map((item) => ({
      index: Number(item.index ?? 0),
      kind: String(item.kind ?? 'paragraph'),
      text: String(item.text ?? ''),
      hash: String(item.hash ?? ''),
    }))
    .filter((item) => item.text)
})
const sourceLead = computed(() => detail.value?.source_lead ?? null)
const facts = computed(() => topicFacts(topic.value))
const currentStage = computed(() => stageIndex(run.value))
const done = computed(() => run.value?.status === 'PASSED' || run.value?.stage === 'done')
const progress = computed(() => {
  if (done.value) return 100
  if (run.value?.status === 'WAITING_HUMAN') return 88
  if (run.value?.stage === 'review' || run.value?.stage === 'revise') return 68
  if (run.value?.stage === 'draft') return 42
  return 18
})

const workOptions = computed(() =>
  works.value.map((work) => ({
    label: `${work.title} · ${work.run.stage_label}`,
    value: work.run.id,
  })),
)

function openWork(id: string) {
  void router.push(`/workflows/work_${id}`)
}

/** 未成稿（待终审）阶段的去 AI 味：进入作品页并自动打开改写弹窗。 */
function openWorkHumanize(id: string) {
  void router.push({ path: `/workflows/work_${id}`, query: { humanize: '1' } })
}

function openStudio(platform: SocialPlatform = 'wechat') {
  if (!content.value) return
  studioPlatform.value = platform
  studioOpen.value = true
}

function backToList() {
  void router.push('/work')
}

function openContent() {
  if (!run.value?.content_id) return
  void router.push(`/library/${run.value.content_id}`)
}

function openSource() {
  const url = sourceLead.value?.url
  if (!url) return
  if (window.xing?.openExternal) void window.xing.openExternal(url)
  else window.open(url, '_blank', 'noopener,noreferrer')
}

function openAngleLab() {
  if (!topic.value) return
  void router.push('/discover?tab=asset')
}

const advanceMutation = useMutation({
  mutationFn: () => advanceWork(wsId.value, runId.value),
  onSuccess: async () => {
    await queryClient.invalidateQueries({ queryKey: ['work', wsId.value, runId.value] })
    await queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
    app.toast('阶段已推进', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '推进失败', 'bad'),
})

const approveMutation = useMutation({
  mutationFn: (text: string) => approveWork(wsId.value, detail.value!, text),
  onSuccess: async () => {
    humanOpen.value = false
    comment.value = ''
    await queryClient.invalidateQueries({ queryKey: ['work', wsId.value, runId.value] })
    await queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
    app.toast('已通过终审，成稿进入资产库', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '终审失败', 'bad'),
})

const rejectMutation = useMutation({
  mutationFn: (text: string) => rejectWork(wsId.value, detail.value!, text),
  onSuccess: async () => {
    humanOpen.value = false
    comment.value = ''
    await queryClient.invalidateQueries({ queryKey: ['work', wsId.value, runId.value] })
    await queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
    app.toast('已驳回，作品进入修订', 'plain')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '驳回失败', 'bad'),
})

const cancelMutation = useMutation({
  mutationFn: (reason: string) => cancelWork(wsId.value, runId.value, reason),
  onSuccess: async () => {
    cancelOpen.value = false
    cancelReason.value = ''
    await queryClient.invalidateQueries({ queryKey: ['work', wsId.value, runId.value] })
    await queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
    app.toast('作品已中断，已生成内容保留', 'plain')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '中断失败', 'bad'),
})

const restartMutation = useMutation({
  mutationFn: () => restartWork(wsId.value, runId.value),
  onSuccess: async (detail) => {
    await queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
    app.toast('已重新开始一条作品', 'ok')
    await router.push(`/workflows/work_${detail.run.id}`)
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '重新开始失败', 'bad'),
})

const cancelOpen = ref(false)
const illustrationOpen = ref(false)
const wechatOpen = ref(false)
const studioOpen = ref(false)
const studioPlatform = ref<SocialPlatform>('wechat')
const illustrationRefreshKey = ref(0)
const cancelReason = ref('')

const streamState = ref<'idle' | 'live' | 'offline'>('idle')
let workStream: AbortController | null = null

function connectWorkStream() {
  workStream?.abort()
  workStream = null
  if (!wsId.value || !runId.value || app.demoMode) {
    streamState.value = 'idle'
    return
  }
  const controller = new AbortController()
  workStream = controller
  streamState.value = 'live'
  void subscribeWorkEvents(
    wsId.value,
    runId.value,
    {
      onSnapshot: () => {
        streamState.value = 'live'
      },
      onStage: () => {
        streamState.value = 'live'
        void queryClient.invalidateQueries({ queryKey: ['work', wsId.value, runId.value] })
        void queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
      },
      onDone: () => {
        streamState.value = 'live'
        void queryClient.invalidateQueries({ queryKey: ['work', wsId.value, runId.value] })
        void queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
      },
      onError: () => {
        streamState.value = 'offline'
      },
    },
    controller.signal,
  )
}

watch([wsId, runId, () => app.demoMode], connectWorkStream, { immediate: true })
onBeforeUnmount(() => workStream?.abort())

const humanOpen = ref(false)
const humanMode = ref<'approve' | 'reject'>('approve')
const comment = ref('')

function openHuman(mode: 'approve' | 'reject') {
  humanMode.value = mode
  humanOpen.value = true
}

function submitHuman() {
  if (!detail.value) return
  if (humanMode.value === 'approve') approveMutation.mutate(comment.value)
  else rejectMutation.mutate(comment.value || '需要修订')
}

function primary() {
  if (!run.value) return
  if (done.value) return openContent()
  if (run.value.status === 'CANCELLED') return restartMutation.mutate()
  if (run.value.status === 'WAITING_HUMAN') return openHuman('approve')
  if (run.value.status === 'FAILED') {
    app.toast(run.value.reason || '作品失败，需要人工处理', 'bad')
    return
  }
  if (run.value.next_action === 'wait') return
  advanceMutation.mutate()
}

const primaryLabel = computed(() => {
  if (!run.value) return ''
  if (done.value) return '打开成稿'
  if (run.value.status === 'CANCELLED') return '重新开始'
  if (run.value.status === 'WAITING_HUMAN') return '去终审'
  if (run.value.status === 'FAILED') return '处理失败'
  if (run.value.next_action === 'wait') return '正在执行…'
  return run.value.next_action_label || '推进到下一步'
})
const primaryDisabled = computed(
  () => !!run.value && run.value.status === 'RUNNING' && run.value.next_action === 'wait',
)

function statusText(work: WorkSummary) {
  if (work.run.status === 'PASSED' || work.run.stage === 'done') return '已完稿'
  if (work.run.status === 'WAITING_HUMAN') return '待终审'
  if (work.run.status === 'FAILED') return '需要处理'
  if (work.run.status === 'CANCELLED') return '已中断'
  return work.run.stage_label
}
</script>

<template>
  <div class="page">
    <div class="page-inner page-inner--wide">
      <PageHead
        v-if="!runId"
        eyebrow="作品"
        title="创作"
        sub="选定选题之后，只在这条线上走：研究 → 写作 → 评审 → 终审。完成会留下回执，不再只弹一个 toast。"
      >
        <template #actions>
          <NButton secondary @click="router.push('/topics')">
            <template #icon><Sparkles :size="14" /></template>
            去选题池
          </NButton>
          <NButton type="primary" @click="router.push('/discover')">
            <template #icon><ArrowRight :size="14" /></template>
            从线索开始
          </NButton>
        </template>
      </PageHead>

      <!-- 作品列表 -->
      <template v-if="!runId">
        <div v-if="listQuery.isLoading.value" class="col gap-3">
          <NSkeleton v-for="i in 4" :key="i" height="92px" />
        </div>

        <div v-else class="work-list">
          <section class="work-group">
            <div class="work-group__head">
              <h2>正在推进</h2>
              <span class="mono muted">{{ activeWorks.length }} 篇</span>
            </div>
            <div v-if="!activeWorks.length" class="empty-card">
              <NEmpty description="没有进行中的作品">
                <template #extra>
                  <NButton size="small" @click="router.push('/topics')">从选题开始</NButton>
                </template>
              </NEmpty>
            </div>
            <div v-for="work in activeWorks" :key="work.run.id" class="work-row-wrap">
              <button class="work-row" @click="openWork(work.run.id)">
                <div class="work-row__main">
                  <div class="row gap-2">
                    <NTag :type="work.run.status === 'WAITING_HUMAN' ? 'warning' : 'info'" size="small">
                      {{ statusText(work) }}
                    </NTag>
                    <span class="mono muted">{{ relativeTime(work.run.updated_at) }}</span>
                  </div>
                  <strong>{{ work.title }}</strong>
                  <span class="work-row__reason">{{ work.run.reason }}</span>
                </div>
                <div class="work-row__side">
                  <NProgress
                    type="line"
                    :percentage="Math.round(work.progress * 100)"
                    :show-indicator="false"
                    :height="4"
                    :color="work.run.status === 'WAITING_HUMAN' ? 'var(--warn)' : 'var(--accent)'"
                  />
                  <span class="mono">{{ work.nextLabel }}</span>
                </div>
              </button>
              <NButton
                v-if="work.run.status === 'WAITING_HUMAN'"
                class="work-row-wrap__action"
                secondary
                size="small"
                @click="openWorkHumanize(work.run.id)"
              >
                <template #icon><Sparkles :size="13" /></template>
                去 AI 味
              </NButton>
            </div>
          </section>

          <section id="done-works" class="work-group">
            <div class="work-group__head">
              <h2>最近完成</h2>
              <span class="mono muted">{{ doneWorks.length }} 篇</span>
            </div>
            <div v-if="!doneWorks.length" class="empty-card">
              <NEmpty description="还没有完成的作品" />
            </div>
            <button
              v-for="work in doneWorks"
              :key="work.run.id"
              class="work-row work-row--done"
              @click="openWork(work.run.id)"
            >
              <div class="work-row__main">
                <div class="row gap-2">
                  <NTag type="success" size="small">已完稿</NTag>
                  <span class="mono muted">{{ relativeTime(work.run.updated_at) }}</span>
                </div>
                <strong>{{ work.title }}</strong>
                <span class="work-row__reason">{{ work.run.reason }}</span>
              </div>
              <div class="work-row__side">
                <Check :size="16" style="color: var(--ok)" />
                <span class="mono">查看成稿</span>
              </div>
            </button>
          </section>
        </div>
      </template>

      <!-- 作品详情 -->
      <template v-else>
        <div v-if="detailQuery.isLoading.value" class="col gap-4">
          <NSkeleton height="56px" />
          <NSkeleton height="220px" />
          <NSkeleton height="320px" />
        </div>

        <div v-else-if="detailQuery.isError.value" class="empty-card">
          <NEmpty description="作品读取失败">
            <template #extra>
              <NButton size="small" @click="backToList">回到作品列表</NButton>
            </template>
          </NEmpty>
        </div>

        <template v-else-if="detail && run">
          <header class="wb-head">
            <div class="wb-head__left">
              <button class="back-link" @click="backToList">
                <ArrowLeft :size="14" />全部作品
              </button>
              <div class="row gap-2" style="margin-top: 8px; flex-wrap: wrap">
                <NTag :type="done ? 'success' : run.status === 'WAITING_HUMAN' ? 'warning' : run.status === 'CANCELLED' ? 'default' : run.status === 'FAILED' ? 'error' : 'info'" size="small">
                  {{ done ? '已完稿' : run.status === 'WAITING_HUMAN' ? '待终审' : run.status === 'CANCELLED' ? '已中断' : run.status === 'FAILED' ? '需要处理' : run.stage_label }}
                </NTag>
                <span class="mono muted">第 {{ run.attempt + 1 }} 轮 · ¥{{ run.cost_total.toFixed(2) }}</span>
                <span class="stream-state" :class="`is-${streamState}`">
                  <i />{{ streamState === 'live' ? 'SSE 实时' : streamState === 'offline' ? '轮询中' : '演示数据' }}
                </span>
              </div>
              <h1 class="display wb-title">{{ topic?.title ?? `作品 ${run.id.slice(0, 8)}` }}</h1>
              <p class="wb-reason">{{ run.reason }}</p>
            </div>

            <div class="wb-head__right">
              <NSelect
                :value="run.id"
                :options="workOptions"
                size="small"
                style="width: 260px"
                @update:value="openWork"
              />
              <NButton
                type="primary"
                size="small"
                :loading="advanceMutation.isPending.value || restartMutation.isPending.value"
                :disabled="primaryDisabled"
                @click="primary"
              >
                {{ primaryLabel }}
              </NButton>
              <NButton v-if="content" secondary size="small" @click="openStudio('wechat')">
                <template #icon><Images :size="14" /></template>
                贴图工坊
              </NButton>
              <NButton v-if="content" secondary size="small" @click="wechatOpen = true">
                <template #icon><LayoutTemplate :size="14" /></template>
                公众号导出
              </NButton>
              <NButton
                v-if="run.status === 'RUNNING' || run.status === 'WAITING_HUMAN' || run.status === 'FAILED'"
                secondary
                size="small"
                @click="cancelOpen = true"
              >
                <template #icon><CircleStop :size="14" /></template>
                中断创作
              </NButton>
            </div>
          </header>

          <div class="stagebar card">
            <div class="stagebar__steps">
              <div
                v-for="(stage, index) in WORK_STAGES"
                :key="stage.key"
                class="stagebar__step"
                :class="{
                  'is-on': currentStage === index,
                  'is-done': currentStage > index,
                }"
              >
                <span class="stagebar__dot">
                  <Check v-if="currentStage > index" :size="12" />
                  <span v-else class="mono">{{ index + 1 }}</span>
                </span>
                <div class="stagebar__copy">
                  <b>{{ stage.label }}</b>
                  <small>{{ stage.hint }}</small>
                </div>
              </div>
            </div>
            <NProgress
              type="line"
              :percentage="progress"
              :show-indicator="false"
              :height="4"
              :color="done ? 'var(--ok)' : 'var(--accent)'"
            />
          </div>

          <div v-if="run.status === 'CANCELLED'" class="cancel-banner">
            <div class="receipt__mark" style="background: var(--muted)"><CircleStop :size="20" /></div>
            <div class="grow">
              <span class="eyebrow">作品已中断</span>
              <h2 class="display">这条创作链已经停下</h2>
              <p>{{ run.reason }}。已生成正文保留；选题仍然是已选定，可以重新开始一条作品。</p>
            </div>
            <NButton type="primary" size="small" :loading="restartMutation.isPending.value" @click="restartMutation.mutate()">
              重新开始
            </NButton>
          </div>

          <div v-if="done" class="receipt">
            <div class="receipt__mark"><Check :size="20" /></div>
            <div class="grow">
              <span class="eyebrow">完成回执</span>
              <h2 class="display">这篇已经完成</h2>
              <p>
                从选题到终审共用 {{ run.attempt + 1 }} 轮，成稿
                {{ content?.current_version_number ? `v${content.current_version_number}` : '已生成' }}，
                总成本 ¥{{ run.cost_total.toFixed(2) }}。
              </p>
            </div>
            <NButton type="primary" size="small" @click="openContent">打开成稿</NButton>
          </div>

          <div class="wb-grid">
            <main class="wb-main">
              <section class="paper card">
                <div class="paper__head">
                  <div>
                    <span class="eyebrow">{{ done ? '成稿' : stageLabelForRun(run) }}</span>
                    <h2 class="display">{{ content?.title ?? topic?.title ?? '正在生成' }}</h2>
                  </div>
                  <div v-if="content" class="row gap-2">
                    <NButton size="small" secondary @click="illustrationOpen = true">
                      <template #icon><ImagePlus :size="14" /></template>
                      文中信息图
                    </NButton>
                    <NTag size="small" :type="content.pending_approval ? 'warning' : 'default'">
                      {{ content.pending_approval ? '待终审' : `v${content.current_version_number}` }}
                    </NTag>
                  </div>
                </div>

                <div v-if="run.stage === 'research' && !content" class="research-stage">
                  <div class="research-stage__icon"><FlaskConical :size="22" /></div>
                  <div>
                    <h3>正在把选题变成可写的简报</h3>
                    <p>
                      系统正在检索材料、抽取立场、建立证据。完成后会自动进入写作，不需要你手动点“开始流程”。
                    </p>
                  </div>
                  <div class="research-grid">
                    <div><span class="mono">{{ facts.stanceCount }}</span><em>立场</em></div>
                    <div><span class="mono">{{ facts.evidenceCount }}</span><em>证据</em></div>
                    <div><span class="mono">{{ verdictLabel(facts.verdict) }}</span><em>舆论检测</em></div>
                  </div>
                </div>

                <IllustratedBody
                  v-else-if="content?.current_version?.body"
                  :workspace-id="wsId"
                  :content-id="content.id"
                  :version-number="content.current_version_number"
                  :title="content.title"
                  :summary="topic?.description ?? ''"
                  :body="content.current_version.body"
                  :segments="contentSegments"
                  :refresh-key="illustrationRefreshKey"
                />
                <div v-else class="paper__empty">
                  <CircleAlert :size="18" />
                  <span>这一阶段还没有正文。{{ run.reason }}</span>
                </div>

                <div v-if="run.gate?.findings?.length" class="gate-box">
                  <div class="gate-box__head">
                    <b>{{ run.gate.name }}</b>
                    <span>{{ run.gate.passed ? '通过' : run.gate.summary }}</span>
                  </div>
                  <ul>
                    <li v-for="finding in run.gate.findings" :key="finding.code">
                      <code>{{ finding.code }}</code>{{ finding.detail }}
                    </li>
                  </ul>
                </div>

                <div v-if="run.status === 'WAITING_HUMAN'" class="human-box">
                  <div>
                    <span class="eyebrow">最后一步</span>
                    <h3>你来签字</h3>
                    <p>通过后成稿进入资产库；驳回会带着原因进入修订，最多再修 2 轮。</p>
                  </div>
                  <div class="row gap-2">
                    <NButton type="primary" size="small" @click="openHuman('approve')">
                      <template #icon><Check :size="14" /></template>
                      通过终审
                    </NButton>
                    <NButton secondary size="small" @click="openHuman('reject')">
                      <template #icon><X :size="14" /></template>
                      驳回
                    </NButton>
                  </div>
                </div>

                <div v-if="content && (content.status === 'READY' || run.status === 'PASSED')" class="wb-publish">
                  <PublicationPanel :workspace-id="wsId" :content-id="content.id" />
                </div>
              </section>
            </main>

            <aside class="wb-aside">
              <section class="card side-card">
                <span class="eyebrow">这篇的判断题</span>
                <p class="side-thesis">{{ facts.thesis ?? '还没有形成一句可被反驳的判断。' }}</p>
                <div v-if="facts.audience" class="side-kv">
                  <span>写给谁</span><b>{{ facts.audience }}</b>
                </div>
                <div v-if="facts.whyNow" class="side-kv">
                  <span>为什么是现在</span><b>{{ facts.whyNow }}</b>
                </div>
              </section>

              <section class="card side-card">
                <div class="side-card__head">
                  <span class="eyebrow">原线索</span>
                  <span v-if="sourceLead" class="mono muted">{{ sourceLead.source_type }}</span>
                </div>
                <template v-if="sourceLead">
                  <p class="side-thesis">{{ sourceLead.title }}</p>
                  <p v-if="sourceLead.summary" class="source-summary">{{ sourceLead.summary }}</p>
                  <div class="source-meta">
                    <span v-if="sourceLead.source_published_at">{{ relativeTime(sourceLead.source_published_at) }}</span>
                    <button v-if="sourceLead.url" class="side-link" @click="openSource">查看原文 <ArrowUpRight :size="12" /></button>
                  </div>
                  <p class="source-rule">这篇成文至少要回应这条线索的主体、时间或具体事实，不能写成与它无关的泛论。</p>
                </template>
                <p v-else class="muted" style="font-size: var(--text-xs); line-height: 1.6">
                  这是方向型选题，没有外部原线索。写作依据来自简报与证据。
                </p>
              </section>

              <section class="card side-card">
                <div class="side-card__head">
                  <span class="eyebrow">凭什么</span>
                  <NTag size="small" :type="facts.verdict === 'GROUNDED' ? 'success' : facts.verdict ? 'warning' : 'default'">
                    {{ verdictLabel(facts.verdict) }}
                  </NTag>
                </div>
                <div class="evidence-grid">
                  <div><span class="mono">{{ facts.stanceCount }}</span><em>立场</em></div>
                  <div><span class="mono">{{ facts.evidenceCount }}</span><em>证据</em></div>
                </div>
                <button class="side-link" @click="router.push(`/topics/${topic?.id}`)">
                  <BookOpen :size="13" />回到选题依据
                </button>
              </section>

              <section class="card side-card side-card--muted">
                <div class="side-card__head">
                  <span class="eyebrow">流程事实</span>
                  <Clock3 :size="13" style="color: var(--muted)" />
                </div>
                <div class="side-kv"><span>开始于</span><b>{{ relativeTime(run.updated_at) }}</b></div>
                <div class="side-kv"><span>轮次</span><b>{{ run.attempt }} / {{ run.max_rounds }}</b></div>
                <div v-if="run.max_chars" class="side-kv"><span>篇幅上限</span><b>{{ run.max_chars }} 字</b></div>
                <div class="side-kv"><span>任务</span><b>{{ run.tasks.length }} 个</b></div>
                <button class="side-link" @click="openAngleLab">
                  <PenLine :size="13" />想换角度？查看资产派生
                </button>
              </section>
            </aside>
          </div>
        </template>
      </template>
    </div>

    <WechatExportModal
      :workspace-id="wsId"
      :content-id="content?.id ?? ''"
      :version-number="content?.current_version_number ?? 1"
      :title="content?.title ?? '公众号导出'"
      :summary="topic?.description ?? ''"
      :body="content?.current_version?.body ?? ''"
      :segments="contentSegments"
      :open="wechatOpen && !!content"
      @close="wechatOpen = false"
    />

    <SocialStudioModal
      :workspace-id="wsId"
      :asset-id="content?.id ?? ''"
      :platform="studioPlatform"
      :title="content?.title ?? topic?.title ?? ''"
      :summary="topic?.description ?? ''"
      :body="content?.current_version?.body ?? ''"
      :version-number="content?.current_version_number ?? 1"
      :open="studioOpen && !!content"
      @close="studioOpen = false"
    />

    <NModal v-model:show="humanOpen" preset="card" style="width: 520px" :title="humanMode === 'approve' ? '通过终审' : '驳回并进入修订'">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">
          {{ humanMode === 'approve'
            ? '通过后这篇成稿会进入资产库，之后可以被引用、导出或派生变体。'
            : '驳回会带着你的意见进入修订；请说清楚哪里不过，不要只写“再改改”。' }}
        </p>
        <NInput
          v-model:value="comment"
          type="textarea"
          :autosize="{ minRows: 3, maxRows: 6 }"
          :placeholder="humanMode === 'approve' ? '可选：留一句签字意见' : '哪里不成立？需要补什么证据？'"
        />
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="humanOpen = false">取消</NButton>
          <NButton
            :type="humanMode === 'approve' ? 'primary' : 'error'"
            :loading="approveMutation.isPending.value || rejectMutation.isPending.value"
            @click="submitHuman"
          >
            {{ humanMode === 'approve' ? '确认通过' : '确认驳回' }}
          </NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="cancelOpen" preset="card" style="width: 520px" title="中断这条作品">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">
          中断会取消当前研究/写作/评审任务，已生成的正文保留为草稿。选题仍然保留在“进行中”，之后可以重新开始一条作品。
        </p>
        <NInput
          v-model:value="cancelReason"
          type="textarea"
          :autosize="{ minRows: 3, maxRows: 6 }"
          placeholder="可选：为什么停下？例如先换一个角度、等材料齐了再写。"
        />
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="cancelOpen = false">取消</NButton>
          <NButton type="error" :loading="cancelMutation.isPending.value" @click="cancelMutation.mutate(cancelReason)">
            确认中断
          </NButton>
        </div>
      </template>
    </NModal>

      <NModal
        v-model:show="illustrationOpen"
        preset="card"
        style="width: min(1120px, 95vw)"
        title="文中信息图"
        :bordered="false"
      >
        <ArticleVisualWorkspace
          v-if="content"
          :workspace-id="wsId"
          :content-id="content.id"
          :version-number="content.current_version_number"
          :title="content.title"
          :body="content.current_version?.body ?? ''"
          :segments="contentSegments"
          :visible="illustrationOpen"
          @changed="illustrationRefreshKey++"
        />
      </NModal>
  </div>
</template>

<style scoped>
.work-list {
  display: flex;
  flex-direction: column;
  gap: var(--s8);
}

.work-group__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: var(--s3);
}

.work-group__head h2 {
  font-size: var(--text-md);
  font-weight: 600;
}

.work-row-wrap {
  display: flex;
  align-items: stretch;
  gap: 8px;
  margin-bottom: 8px;
}

.work-row-wrap .work-row {
  flex: 1;
  min-width: 0;
  margin-bottom: 0;
}

.work-row-wrap__action {
  flex: none;
  align-self: center;
}

.work-row {
  display: flex;
  align-items: center;
  gap: var(--s4);
  width: 100%;
  padding: 14px 16px;
  text-align: left;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  margin-bottom: 8px;
  transition: background var(--t-fast), border-color var(--t-fast), transform var(--t-fast);
}

.work-row:hover {
  background: var(--surface-2);
  border-color: var(--line-strong);
}

.work-row:active {
  transform: translateY(1px);
}

.work-row__main {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  flex: 1;
}

.work-row__main strong {
  font-size: var(--text-base);
  font-weight: 600;
}

.work-row__reason {
  font-size: var(--text-xs);
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.work-row__side {
  width: 150px;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 7px;
  flex: none;
}

.empty-card {
  padding: var(--s8);
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
}

.wb-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s6);
  margin-bottom: var(--s5);
}

.back-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--text-xs);
  color: var(--muted);
}

.back-link:hover {
  color: var(--ink);
}

.wb-title {
  font-size: var(--text-2xl);
  max-width: 780px;
  margin-top: 8px;
}

.wb-reason {
  margin-top: 6px;
  font-size: var(--text-sm);
  color: var(--muted);
}

.wb-head__right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
}

.stagebar {
  padding: 14px 16px;
  margin-bottom: var(--s5);
}

.stagebar__steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}

.stagebar__step {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  color: var(--muted);
}

.stagebar__step.is-on {
  color: var(--ink);
}

.stagebar__step.is-done {
  color: var(--ok);
}

.stagebar__dot {
  width: 22px;
  height: 22px;
  border: 1px solid currentColor;
  border-radius: 50%;
  display: grid;
  place-items: center;
  flex: none;
  font-size: 10px;
}

.stagebar__step.is-on .stagebar__dot,
.stagebar__step.is-done .stagebar__dot {
  background: currentColor;
  color: var(--surface);
}

.stagebar__copy {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.stagebar__copy b {
  font-size: var(--text-sm);
}

.stagebar__copy small {
  font-size: var(--text-2xs);
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.receipt {
  display: flex;
  align-items: center;
  gap: var(--s4);
  padding: 16px 18px;
  border: 1px solid color-mix(in srgb, var(--ok) 35%, var(--line));
  border-radius: var(--r-md);
  background: color-mix(in srgb, var(--ok) 7%, var(--surface));
  margin-bottom: var(--s5);
}

.receipt__mark {
  width: 42px;
  height: 42px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: var(--ok);
  color: var(--surface);
  flex: none;
}

.receipt h2 {
  font-size: var(--text-lg);
  margin: 2px 0 3px;
}

.receipt p {
  font-size: var(--text-sm);
  color: var(--ink-3);
}

.wb-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: var(--s5);
  align-items: start;
}

.paper {
  padding: 24px 28px;
  min-height: 480px;
}

.paper__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s4);
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 20px;
}

.paper__head h2 {
  font-size: var(--text-xl);
  margin-top: 5px;
}

.paper__body {
  white-space: pre-wrap;
  font-family: var(--font-display);
  font-size: 16px;
  line-height: 1.9;
  color: var(--ink);
  margin: 0;
}

.research-stage {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 14px;
  align-items: start;
  padding: 20px;
  background: var(--surface-2);
  border-radius: var(--r-md);
}

.research-stage__icon {
  width: 42px;
  height: 42px;
  border-radius: var(--r-md);
  background: var(--accent-soft);
  color: var(--accent);
  display: grid;
  place-items: center;
}

.research-stage h3 {
  font-size: var(--text-md);
}

.research-stage p {
  margin-top: 5px;
  color: var(--ink-3);
  font-size: var(--text-sm);
  line-height: 1.7;
}

.research-grid {
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 1px;
  background: var(--line);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  overflow: hidden;
  margin-top: 8px;
}

.research-grid > div {
  background: var(--surface);
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.research-grid span {
  font-size: var(--text-lg);
}

.research-grid em {
  font-style: normal;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.paper__empty {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--muted);
  font-size: var(--text-sm);
  padding: 24px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
}

.gate-box {
  margin-top: var(--s5);
  padding: 14px 16px;
  border-radius: var(--r-md);
  background: color-mix(in srgb, var(--ok) 7%, var(--surface));
  font-size: var(--text-sm);
}

.gate-box__head {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.gate-box ul {
  margin: 8px 0 0;
  padding-left: 18px;
  color: var(--ink-3);
}

.gate-box code {
  font-family: var(--font-mono);
  font-size: 10px;
  margin-right: 6px;
}

.human-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--s4);
  margin-top: var(--s5);
  padding: 16px 18px;
  border: 1px solid var(--accent-line);
  background: var(--accent-soft);
  border-radius: var(--r-md);
}

.human-box h3 {
  font-size: var(--text-md);
  margin: 3px 0;
}

.human-box p {
  font-size: var(--text-xs);
  color: var(--ink-3);
}

.wb-aside {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  position: sticky;
  top: var(--s5);
}

.side-card {
  padding: 16px;
}

.side-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.side-thesis {
  font-family: var(--font-display);
  font-size: var(--text-md);
  line-height: 1.65;
  margin: 8px 0 12px;
}

.side-kv {
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding-top: 8px;
  margin-top: 8px;
  border-top: 1px solid var(--line);
  font-size: var(--text-xs);
}

.side-kv span {
  color: var(--muted);
}

.side-kv b {
  font-weight: 500;
  line-height: 1.55;
}

.evidence-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1px;
  background: var(--line);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  overflow: hidden;
  margin-top: 10px;
}

.evidence-grid > div {
  display: flex;
  flex-direction: column;
  padding: 10px 12px;
  background: var(--surface);
}

.evidence-grid span {
  font-size: var(--text-lg);
}

.evidence-grid em {
  font-style: normal;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.side-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 12px;
  font-size: var(--text-xs);
  color: var(--accent);
}

.side-card--muted {
  background: var(--surface-2);
}

.stream-state {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 9.5px;
  letter-spacing: 0.08em;
  color: var(--muted);
  text-transform: uppercase;
}

.stream-state i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: currentColor;
}

.stream-state.is-live {
  color: var(--ok);
}

.stream-state.is-offline {
  color: var(--warn);
}

.cancel-banner {
  display: flex;
  align-items: center;
  gap: var(--s4);
  padding: 16px 18px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-md);
  background: var(--surface-2);
  margin-bottom: var(--s5);
}

.cancel-banner h2 {
  font-size: var(--text-lg);
  margin: 2px 0 3px;
}

.cancel-banner p {
  font-size: var(--text-sm);
  color: var(--ink-3);
}

.source-summary {
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--ink-3);
  margin-top: -4px;
}

.source-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 8px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.source-rule {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
  font-size: var(--text-2xs);
  line-height: 1.6;
  color: var(--muted);
}

@media (max-width: 1100px) {
  .wb-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  .wb-aside {
    position: static;
  }
  .wb-head {
    flex-direction: column;
  }
}
.wb-publish { margin-top: 18px; padding-top: 18px; border-top: 1px solid var(--line); }

/* ── v2 视觉升级 ─────────────────────────────────────────────── */
.work-list { gap: 30px; }

.work-group__head {
  align-items: center;
  padding-bottom: 10px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--line);
}

.work-group__head h2 {
  font-family: var(--font-display);
  font-size: var(--text-xl);
  font-weight: 600;
  letter-spacing: -0.015em;
}

.work-row {
  padding: 18px 20px;
  border-radius: var(--r-lg);
  box-shadow: var(--shadow-1);
  margin-bottom: 10px;
  transition: background var(--t-fast), border-color var(--t-fast),
    box-shadow var(--t-fast), transform var(--t-fast);
}

.work-row:hover {
  background: var(--surface);
  border-color: var(--line-strong);
  box-shadow: var(--shadow-2);
  transform: translateY(-1px);
}

.work-row__main strong {
  font-family: var(--font-display);
  font-size: var(--text-lg);
  font-weight: 600;
  line-height: 1.35;
  letter-spacing: -0.01em;
}

.work-row__reason {
  font-size: var(--text-sm);
  color: var(--ink-3);
}

.work-row__side { width: 170px; }

.empty-card {
  padding: 30px;
  border-radius: var(--r-lg);
  background: var(--surface-2);
}

.wb-title { font-family: var(--font-display); font-weight: 600; letter-spacing: -0.018em; }
.wb-reason { font-size: var(--text-sm); color: var(--ink-3); }

.stagebar {
  border-radius: var(--r-lg);
  box-shadow: var(--shadow-1);
}

</style>
