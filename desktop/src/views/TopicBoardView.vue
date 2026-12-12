<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowRight,
  FileSearch,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  TriangleAlert,
  X,
} from 'lucide-vue-next'
import { NButton, NEmpty, NInput, NInputNumber, NModal, NSkeleton, NTag } from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { waitForTask } from '@/api'
import { createTopicResearch, getTopicReadiness, listTopics, rejectTopic, type Topic, type TopicReadiness } from '@/api/topics'
import { cancelWork, createWorkFromSelectedTopic, fetchWorkList, startWorkFromTopic } from '@/api/work'
import WorkflowStrip from '@/components/WorkflowStrip.vue'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { isTopicCandidate, nextActionLabel, topicDisplayStatus, topicFacts, verdictLabel } from '@/lib/workflow'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

type Tab = 'inbox' | 'active' | 'done' | 'archived'
const tab = ref<Tab>((route.query.tab as Tab) || 'inbox')
const search = ref('')
// 路由有两种入口：/topics?topic=xxx（列表里带选中）和 /topics/:id（详情）。
// 之前只读 query，于是发现页「查看已有选题」跳到 /topics/{id} 时选中态不生效，
// 永远回落到列表第一条。
const requestedId = computed(() => {
  const fromParam = route.params.id
  if (typeof fromParam === 'string' && fromParam) return fromParam
  const fromQuery = route.query.topic
  return typeof fromQuery === 'string' ? fromQuery : ''
})
const selectedId = ref(requestedId.value)
const wsId = computed(() => app.currentWorkspaceId)

const topicsQuery = useQuery({
  queryKey: computed(() => ['topics', wsId.value, 'board']),
  queryFn: () => listTopics(wsId.value, { limit: 100 }),
  enabled: computed(() => !!wsId.value),
})
const worksQuery = useQuery({
  queryKey: computed(() => ['works', wsId.value]),
  queryFn: () => fetchWorkList(wsId.value),
  enabled: computed(() => !!wsId.value),
})

const topics = computed<Topic[]>(() => topicsQuery.data.value ?? [])
const works = computed(() => worksQuery.data.value ?? [])

const runFor = (topicId: string) => works.value.find((work) => work.run.topic_id === topicId)?.run ?? null
const runPassed = (topicId: string) => {
  const run = runFor(topicId)
  return !!run && (run.status === 'PASSED' || run.stage === 'done')
}
const runActive = (topicId: string) => {
  const run = runFor(topicId)
  return !!run && (run.status === 'RUNNING' || run.status === 'WAITING_HUMAN' || run.status === 'FAILED')
}

const buckets = computed(() => {
  const q = search.value.trim().toLowerCase()
  // 旧 recommend 建的“事件占位行”不是选题：没有 brief/thesis/seed_task，
  // 它们只应出现在发现页。这里过滤掉，保证线索与选题各归其位。
  const filtered = topics.value.filter(
    (topic) =>
      isTopicCandidate(topic) &&
      (!q || topic.title.toLowerCase().includes(q) || (topic.description ?? '').toLowerCase().includes(q)),
  )
  return {
    inbox: filtered.filter((topic) => ['CANDIDATE', 'RECOMMENDED'].includes(topic.status) && !runFor(topic.id)),
    active: filtered.filter((topic) => topic.status === 'SELECTED' || runActive(topic.id)),
    done: filtered.filter((topic) => topic.status === 'USED' || runPassed(topic.id)),
    archived: filtered.filter((topic) => ['REJECTED', 'EXPIRED'].includes(topic.status)),
  }
})

const visible = computed(() => buckets.value[tab.value] ?? [])
// 显式请求的那条优先：它可能不在当前 tab 里，也不该被列表第一条顶掉。
const selected = computed(() => {
  const requested = selectedId.value
    ? topics.value.find((topic) => topic.id === selectedId.value)
    : undefined
  return requested ?? visible.value[0] ?? null
})
const selectedRun = computed(() => (selected.value ? runFor(selected.value.id) : null))
const facts = computed(() => topicFacts(selected.value))
const status = computed(() => (selected.value ? topicDisplayStatus(selected.value, selectedRun.value) : null))
const isSelectable = computed(() => !!selected.value && ['CANDIDATE', 'RECOMMENDED'].includes(selected.value.status) && !selectedRun.value)
const isSelectedWaiting = computed(() => selected.value?.status === 'SELECTED' && !selectedRun.value)

const readinessQuery = useQuery({
  queryKey: computed(() => ['topic-readiness', wsId.value, selectedId.value]),
  queryFn: () => getTopicReadiness(wsId.value, selectedId.value),
  enabled: computed(() => !!wsId.value && !!selectedId.value && isSelectable.value),
})
const readiness = computed<TopicReadiness | null>(() => readinessQuery.data.value ?? null)

watch(requestedId, (id) => {
  if (id) selectedId.value = id
})

// 选中的选题落在别的 tab 时，切过去 —— 否则列表里看不到它高亮。
// 只在数据变化时对齐，用户手动切 tab 不会被拽回来。
watch(
  [topics, works],
  () => {
    const id = requestedId.value
    if (!id) return
    const bucket = (Object.keys(buckets.value) as Tab[]).find((key) =>
      buckets.value[key].some((topic) => topic.id === id),
    )
    if (bucket && bucket !== tab.value) tab.value = bucket
  },
  { immediate: true },
)

function pickTopic(id: string) {
  selectedId.value = id
  if (route.params.id !== id) void router.replace({ name: 'topic', params: { id } })
}

const selectOpen = ref(false)
const selectForm = ref({ option: '', rationale: '' })
const maxChars = ref<number | null>(null)
const prepareOpen = ref(false)
const prepareBusy = ref(false)
const prepareStatus = ref('')
const rejectOpen = ref(false)
const rejectReason = ref('')
const researchOpen = ref(false)
const researchForm = ref('')
const researchBusy = ref(false)

function invalidate() {
  void queryClient.invalidateQueries({ queryKey: ['topics', wsId.value, 'board'] })
  void queryClient.invalidateQueries({ queryKey: ['works', wsId.value] })
}

const selectMutation = useMutation({
  mutationFn: async () => {
    if (!selected.value) throw new Error('没有选中的选题')
    return startWorkFromTopic(wsId.value, selected.value.id, {
      selected_option: selectForm.value.option || selected.value.title,
      rationale: selectForm.value.rationale || '人工判断后选定',
      max_chars: maxChars.value,
    })
  },
  onSuccess: async (detail) => {
    selectOpen.value = false
    invalidate()
    app.toast('已选定，作品进入研究阶段', 'ok')
    await router.push(`/work/${detail.run.id}`)
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '选定失败', 'bad'),
})

const startMutation = useMutation({
  mutationFn: async () => {
    if (!selected.value) throw new Error('没有选中的选题')
    return createWorkFromSelectedTopic(wsId.value, selected.value.id, maxChars.value)
  },
  onSuccess: async (detail) => {
    invalidate()
    app.toast('作品已开始', 'ok')
    await router.push(`/work/${detail.run.id}`)
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '启动失败', 'bad'),
})

const cancelOpen = ref(false)
const cancelReason = ref('')
const cancelMutation = useMutation({
  mutationFn: async () => {
    if (!selectedRun.value) throw new Error('没有进行中的作品')
    return cancelWork(wsId.value, selectedRun.value.id, cancelReason.value || '用户中断创作')
  },
  onSuccess: () => {
    cancelOpen.value = false
    cancelReason.value = ''
    invalidate()
    app.toast('作品已中断，选题保留在“进行中”', 'plain')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '中断失败', 'bad'),
})

const rejectMutation = useMutation({
  mutationFn: async () => {
    if (!selected.value) throw new Error('没有选中的选题')
    return rejectTopic(wsId.value, selected.value.id, { reason: rejectReason.value || undefined })
  },
  onSuccess: () => {
    rejectOpen.value = false
    rejectReason.value = ''
    invalidate()
    app.toast('已放弃这条选题', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '操作失败', 'bad'),
})

async function openSelect() {
  if (!selected.value) return
  if (!readiness.value) {
    prepareOpen.value = true
    return
  }
  if (!readiness.value.can_select) {
    prepareOpen.value = true
    return
  }
  selectForm.value = { option: selected.value.title, rationale: '' }
  selectOpen.value = true
}

function primary() {
  if (!selected.value) return
  if (selectedRun.value) return void router.push(`/work/${selectedRun.value.id}`)
  if (isSelectedWaiting.value) return startMutation.mutate()
  if (isSelectable.value) return openSelect()
}

const primaryText = computed(() => {
  if (!selected.value) return ''
  if (selectedRun.value) {
    if (selectedRun.value.status === 'PASSED') return '查看成稿'
    if (selectedRun.value.status === 'CANCELLED') return '处理中断'
    return '继续创作'
  }
  if (isSelectedWaiting.value) return '开始创作'
  return readiness.value?.can_select ? '选定并开始创作' : '先补调研'
})

async function prepareTopic() {
  if (!selected.value || prepareBusy.value) return
  prepareBusy.value = true
  prepareStatus.value = '正在创建调研任务…'
  try {
    const queue = await import('@/api/skills-tasks').then((api) => api.getQueueStatus(wsId.value)).catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    const ref = await createTopicResearch(wsId.value, {
      seed_type: selected.value.primary_event_id ? 'event' : 'direction',
      ...(selected.value.primary_event_id ? { event_id: selected.value.primary_event_id } : { direction: selected.value.title }),
    } as { seed_type: 'event'; event_id: string } | { seed_type: 'direction'; direction: string })
    prepareStatus.value = '正在检索材料、抽取立场…'
    const task = await waitForTask(wsId.value, ref.task_id, (current) => {
      prepareStatus.value = current.status === 'RETRYING' ? '模型调用失败，正在自动重试…' : '正在检索材料、抽取立场…'
    }, 1500, 240_000)
    if (task.status === 'FAILED') throw new Error(task.error?.message ?? '调研任务失败')
    const ids = Array.isArray(task.output?.topic_ids) ? task.output.topic_ids as string[] : []
    prepareOpen.value = false
    invalidate()
    if (ids[0]) selectedId.value = ids[0]
    app.toast('调研完成，可以判断这条选题了', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '调研失败', 'bad')
  } finally {
    prepareBusy.value = false
    prepareStatus.value = ''
  }
}

async function startResearch() {
  if (!researchForm.value.trim() || researchBusy.value) return
  researchBusy.value = true
  try {
    const queue = await import('@/api/skills-tasks').then((api) => api.getQueueStatus(wsId.value)).catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')
    const ref = await createTopicResearch(wsId.value, { seed_type: 'direction', direction: researchForm.value.trim() })
    const task = await waitForTask(wsId.value, ref.task_id, () => undefined, 1500, 240_000)
    if (task.status === 'FAILED') throw new Error(task.error?.message ?? '调研任务失败')
    const ids = Array.isArray(task.output?.topic_ids) ? task.output.topic_ids as string[] : []
    researchOpen.value = false
    researchForm.value = ''
    invalidate()
    if (ids[0]) selectedId.value = ids[0]
    app.toast('调研完成，候选已进入选题池', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '调研失败', 'bad')
  } finally {
    researchBusy.value = false
  }
}

function statusType(topic: Topic) {
  const state = topicDisplayStatus(topic, runFor(topic.id))
  if (state.tone === 'ok') return 'success'
  if (state.tone === 'warn') return 'warning'
  if (state.tone === 'bad') return 'error'
  if (state.tone === 'info') return 'info'
  return 'default'
}

const tabItems = computed(() => [
  { key: 'inbox' as Tab, label: '待判断', count: buckets.value.inbox.length },
  { key: 'active' as Tab, label: '进行中', count: buckets.value.active.length },
  { key: 'done' as Tab, label: '已完成', count: buckets.value.done.length },
  { key: 'archived' as Tab, label: '已放弃', count: buckets.value.archived.length },
])

function changeTab(next: Tab) {
  tab.value = next
  void router.replace({ query: { ...route.query, tab: next, topic: selectedId.value || undefined } })
}
</script>

<template>
  <div class="page">
    <div class="page-inner page-inner--wide">
      <PageHead
        eyebrow="选题池"
        title="这里只判断写不写"
        sub="线索先调研成候选；带命题、受众、证据，并通过舆论检测的候选，才值得你选定。选定后进入作品，不在本页写稿。"
      >
        <template #actions>
          <NButton secondary :loading="topicsQuery.isFetching.value" @click="topicsQuery.refetch(); worksQuery.refetch()">
            <template #icon><RefreshCw :size="14" /></template>
            刷新
          </NButton>
          <NButton type="primary" @click="researchOpen = true">
            <template #icon><Plus :size="14" /></template>
            新建调研
          </NButton>
        </template>
      </PageHead>

      <WorkflowStrip active="topic" :counts="{ topic: buckets.inbox.length, work: buckets.active.length, done: buckets.done.length }" />

      <div class="topic-board">
        <aside class="topic-list card">
          <div class="topic-list__tabs">
            <button
              v-for="item in tabItems"
              :key="item.key"
              class="topic-tab"
              :class="{ 'is-on': tab === item.key }"
              @click="changeTab(item.key)"
            >
              <span>{{ item.label }}</span>
              <span class="mono">{{ item.count }}</span>
            </button>
          </div>

          <label class="topic-search">
            <Search :size="13" />
            <input v-model="search" placeholder="搜索标题或描述…" />
          </label>

          <div v-if="topicsQuery.isLoading.value" class="col gap-2" style="padding: 10px">
            <NSkeleton v-for="i in 5" :key="i" height="72px" />
          </div>

          <NEmpty v-else-if="!visible.length" description="这一栏是空的" style="padding: 32px 12px" />

          <button
            v-for="topic in visible"
            :key="topic.id"
            class="topic-row"
            :class="{ 'is-on': selected?.id === topic.id }"
            @click="pickTopic(topic.id)"
          >
            <div class="topic-row__top">
              <NTag :type="statusType(topic)" size="small">{{ topicDisplayStatus(topic, runFor(topic.id)).label }}</NTag>
              <span class="mono muted">{{ relativeTime(topic.discovered_at) }}</span>
            </div>
            <strong>{{ topic.title }}</strong>
            <span class="topic-row__thesis clamp-2">{{ topicFacts(topic).thesis || topic.description || '还没有形成一句判断' }}</span>
            <div class="topic-row__foot">
              <span class="mono">{{ topicFacts(topic).stanceCount }} 立场 · {{ topicFacts(topic).evidenceCount }} 证据</span>
              <span class="topic-row__next">{{ nextActionLabel(topic, runFor(topic.id)) }} <ArrowRight :size="12" /></span>
            </div>
          </button>
        </aside>

        <section v-if="selected" class="topic-detail card">
          <div class="topic-detail__head">
            <div>
              <div class="row gap-2">
                <span class="eyebrow">选题详情</span>
                <NTag v-if="status" :type="statusType(selected)" size="small">{{ status.label }}</NTag>
              </div>
              <h2 class="display topic-detail__title">{{ selected.title }}</h2>
            </div>
            <div class="topic-detail__actions">
              <NInputNumber
                v-if="!selectedRun"
                v-model:value="maxChars"
                :min="200"
                :max="50000"
                :step="100"
                size="small"
                placeholder="上限字数"
                style="width: 120px"
              />
              <NButton
                type="primary"
                :loading="selectMutation.isPending.value || startMutation.isPending.value"
                :disabled="!!selectedRun && selectedRun.status === 'FAILED'"
                @click="primary"
              >
                {{ primaryText }}
                <template #icon><ArrowRight :size="14" /></template>
              </NButton>
              <NButton v-if="!isSelectedWaiting && !selectedRun" secondary @click="rejectOpen = true">
                <template #icon><X :size="14" /></template>
                放弃
              </NButton>
            </div>
          </div>

          <div class="thesis-block">
            <span class="eyebrow">一句话命题</span>
            <p>{{ facts.thesis ?? '这条候选还没有一句可被反驳的判断。先做一次调研，或换一条候选。' }}</p>
          </div>

          <div class="detail-grid">
            <div class="detail-card">
              <span>写给谁</span>
              <p>{{ facts.audience ?? '还没有明确受众' }}</p>
            </div>
            <div class="detail-card">
              <span>为什么是现在</span>
              <p>{{ facts.whyNow ?? '材料里还没有时间线索' }}</p>
            </div>
            <div class="detail-card">
              <span>舆论检测</span>
              <p>{{ verdictLabel(facts.verdict) }}</p>
            </div>
            <div class="detail-card">
              <span>依据</span>
              <p>{{ facts.stanceCount }} 条立场 · {{ facts.evidenceCount }} 条证据</p>
            </div>
          </div>

          <div v-if="readiness && !readiness.can_select" class="readiness-warn">
            <TriangleAlert :size="15" />
            <div>
              <strong>{{ readiness.reason_detail ?? '这条还不能选定' }}</strong>
              <span v-for="gap in readiness.missing_details" :key="gap">{{ gap }}</span>
            </div>
          </div>

          <div v-if="selectedRun" class="run-box">
            <div>
              <span class="eyebrow">作品状态</span>
              <strong>{{ selectedRun.status === 'CANCELLED' ? '已中断' : selectedRun.stage_label }} · {{ selectedRun.reason }}</strong>
            </div>
            <div class="row gap-2">
              <NButton
                v-if="['RUNNING', 'WAITING_HUMAN', 'FAILED'].includes(selectedRun.status)"
                secondary
                size="small"
                @click="cancelOpen = true"
              >
                中断创作
              </NButton>
              <NButton size="small" @click="router.push(`/work/${selectedRun.id}`)">打开作品</NButton>
            </div>
          </div>

          <div class="detail-note">
            <FileSearch :size="14" />
            <span>创意不是选题。创意只是“可以怎么写”的角度；本页只处理“决定写什么”。</span>
          </div>

          <div class="detail-foot">
            <span class="mono muted">发现于 {{ relativeTime(selected.discovered_at) }}</span>
            <button v-if="selected.seed_task_id" class="link" @click="prepareOpen = true">查看取证 / 补调研</button>
          </div>
        </section>

        <section v-else class="topic-detail card">
          <NEmpty description="选一条选题">
            <template #extra>
              <span class="muted" style="font-size: var(--text-xs)">左侧点开任意候选，这里显示命题、依据和下一步。</span>
            </template>
          </NEmpty>
        </section>
      </div>
    </div>

    <NModal v-model:show="selectOpen" preset="card" style="width: 540px" title="选定并开始创作">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">
          选定会写一条决策记录，并立即创建作品。之后这条选题从“待判断”移动到“进行中”。
        </p>
        <div class="field" style="display: flex; flex-direction: column; gap: 6px">
          <label class="eyebrow">选定选项</label>
          <NInput v-model:value="selectForm.option" />
        </div>
        <div class="field" style="display: flex; flex-direction: column; gap: 6px">
          <label class="eyebrow">理由</label>
          <NInput v-model:value="selectForm.rationale" type="textarea" :autosize="{ minRows: 3, maxRows: 5 }" placeholder="为什么这条值得写？" />
        </div>
        <div class="field" style="display: flex; flex-direction: column; gap: 6px">
          <label class="eyebrow">文章最长字数（可选）</label>
          <NInputNumber v-model:value="maxChars" :min="200" :max="50000" :step="100" placeholder="例如 3000；留空按内容类型默认" />
          <span class="muted" style="font-size: var(--text-xs)">这是上限，不是硬性目标；正文超过它会在评审时提示。</span>
        </div>
        <div v-if="readiness?.missing_details?.length" class="readiness-gaps">
          <strong>选了会虚的地方</strong>
          <span v-for="gap in readiness.missing_details" :key="gap">{{ gap }}</span>
        </div>
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="selectOpen = false">取消</NButton>
          <NButton type="primary" :loading="selectMutation.isPending.value" @click="selectMutation.mutate()">确认选定</NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="prepareOpen" preset="card" style="width: 560px" title="这条选题还缺调研">
      <div class="col gap-4">
        <div v-if="prepareBusy" class="preparing">
          <Loader2 :size="16" class="spin" />
          <span>{{ prepareStatus }}</span>
        </div>
        <template v-else>
          <p class="muted" style="line-height: 1.7">
            这条候选现在只有标题和摘要，或者舆论检测还没完成。补一次调研会走完检索、抽立场和检测；完成后就能判断。
          </p>
          <div v-if="readiness" class="readiness-gaps">
            <strong>{{ readiness.reason_detail ?? '还差这些' }}</strong>
            <span v-for="gap in readiness.missing_details" :key="gap">{{ gap }}</span>
          </div>
        </template>
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary :disabled="prepareBusy" @click="prepareOpen = false">取消</NButton>
          <NButton type="primary" :loading="prepareBusy" @click="prepareTopic">
            {{ prepareBusy ? '调研中…' : '补做调研' }}
          </NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="rejectOpen" preset="card" style="width: 500px" title="放弃这条选题">
      <NInput v-model:value="rejectReason" type="textarea" :autosize="{ minRows: 4, maxRows: 7 }" placeholder="例如：材料不够、角度太泛、不是我想写的。" />
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="rejectOpen = false">取消</NButton>
          <NButton type="error" :loading="rejectMutation.isPending.value" @click="rejectMutation.mutate()">确认放弃</NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="researchOpen" preset="card" style="width: 560px" title="新建选题调研">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">输入一个方向，系统会先搜索公开材料与社媒讨论，再生成带来源的候选选题。</p>
        <NInput v-model:value="researchForm" type="textarea" :autosize="{ minRows: 4, maxRows: 7 }" placeholder="例如：AI 功能采用率低，团队为什么还在优化准确率" />
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="researchOpen = false">取消</NButton>
          <NButton type="primary" :loading="researchBusy" :disabled="!researchForm.trim()" @click="startResearch">开始调研</NButton>
        </div>
      </template>
    </NModal>

    <NModal v-model:show="cancelOpen" preset="card" style="width: 520px" title="中断这条作品的创作链">
      <div class="col gap-4">
        <p class="muted" style="line-height: 1.7">
          中断会取消当前研究/写作/评审任务，已生成的正文保留。选题不会退回候选池，仍然留在“进行中”，之后可以重新开始。
        </p>
        <NInput
          v-model:value="cancelReason"
          type="textarea"
          :autosize="{ minRows: 3, maxRows: 6 }"
          placeholder="可选：为什么停下？"
        />
      </div>
      <template #footer>
        <div class="row gap-2" style="justify-content: flex-end">
          <NButton secondary @click="cancelOpen = false">取消</NButton>
          <NButton type="error" :loading="cancelMutation.isPending.value" @click="cancelMutation.mutate()">确认中断</NButton>
        </div>
      </template>
    </NModal>
  </div>
</template>

<style scoped>
.topic-board {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr);
  gap: var(--s4);
  align-items: start;
}

.topic-list {
  overflow: hidden;
  position: sticky;
  top: var(--s4);
}

.topic-list__tabs {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  border-bottom: 1px solid var(--line);
}

.topic-tab {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 10px 4px;
  font-size: var(--text-xs);
  color: var(--muted);
  border-bottom: 2px solid transparent;
}

.topic-tab.is-on {
  color: var(--ink);
  border-bottom-color: var(--accent);
  background: var(--accent-soft);
}

.topic-tab .mono {
  font-size: 9.5px;
  opacity: 0.7;
}

.topic-search {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 10px;
  padding: 7px 9px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  color: var(--muted);
  background: var(--surface-2);
}

.topic-search input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-size: var(--text-xs);
}

.topic-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
  padding: 12px 14px;
  text-align: left;
  border-top: 1px solid var(--line);
  transition: background var(--t-fast);
}

.topic-row:hover,
.topic-row.is-on {
  background: var(--surface-2);
}

.topic-row.is-on {
  box-shadow: inset 2px 0 0 var(--accent);
}

.topic-row__top,
.topic-row__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.topic-row strong {
  font-size: var(--text-sm);
  line-height: 1.45;
}

.topic-row__thesis {
  font-size: var(--text-xs);
  color: var(--muted);
  line-height: 1.55;
}

.topic-row__foot {
  font-size: 10px;
  color: var(--muted);
}

.topic-row__next {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--accent);
  flex: none;
}

.topic-detail {
  min-height: 520px;
  padding: 24px 26px;
}

.topic-detail__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s4);
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}

.topic-detail__title {
  font-size: var(--text-2xl);
  margin-top: 8px;
  max-width: 760px;
}

.topic-detail__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
}

.thesis-block {
  margin: 20px 0;
  padding: 18px 20px;
  border-left: 3px solid var(--accent);
  background: var(--accent-soft);
  border-radius: 0 var(--r-md) var(--r-md) 0;
}

.thesis-block p {
  font-family: var(--font-display);
  font-size: var(--text-lg);
  line-height: 1.7;
  margin-top: 5px;
}

.detail-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 1px;
  background: var(--line);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}

.detail-card {
  background: var(--surface);
  padding: 14px 16px;
}

.detail-card span {
  font-size: var(--text-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}

.detail-card p {
  font-size: var(--text-sm);
  line-height: 1.6;
  margin-top: 4px;
}

.readiness-warn,
.run-box {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-top: 16px;
  padding: 12px 14px;
  border-radius: var(--r-md);
  font-size: var(--text-sm);
}

.readiness-warn {
  background: var(--warn-soft);
  color: var(--warn);
}

.readiness-warn div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.run-box {
  align-items: center;
  justify-content: space-between;
  background: var(--info-soft);
  color: var(--info);
}

.run-box div {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.detail-note {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px dashed var(--line);
  color: var(--muted);
  font-size: var(--text-xs);
}

.detail-foot {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: auto;
  padding-top: 24px;
}

.readiness-gaps {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 12px 14px;
  border: 1px solid var(--warn);
  border-radius: var(--r-md);
  background: var(--warn-soft);
  color: var(--warn);
  font-size: var(--text-xs);
}

.readiness-gaps strong {
  font-size: var(--text-sm);
}

.preparing {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 18px;
  border-radius: var(--r-md);
  background: var(--info-soft);
  color: var(--info);
  font-size: var(--text-sm);
}

@media (max-width: 1100px) {
  .topic-board {
    grid-template-columns: 300px minmax(0, 1fr);
  }
  .topic-detail__head {
    flex-direction: column;
  }
}
</style>
