<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import { queryKeys } from '@/api/queryKeys'
import {
  createTopicCard,
  listLedgerQuestions,
  listSeries,
  listTopicCards,
  promoteTopicCard,
  updateTopicCard,
  type CardOrigin,
  type CardStatus,
  type TopicCard,
  type TopicSeries,
} from '@/api/topic-ledger'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import { relativeTime } from '@/lib/format'

const props = defineProps<{ workspaceId: string }>()
const router = useRouter()

type OriginFilter = 'ALL' | CardOrigin
const ORIGINS: { key: OriginFilter; label: string }[] = [
  { key: 'ALL', label: '全部' },
  { key: 'DEMAND', label: '需求侧' },
  { key: 'ASSET', label: '资产侧' },
  { key: 'TRIGGER', label: '触发侧' },
]
const ORIGIN_TEXT: Record<string, string> = { DEMAND: '需求侧', ASSET: '资产侧', TRIGGER: '触发侧' }
const STATUS_TEXT: Record<string, string> = {
  SUGGESTED: '待处理',
  SHORTLISTED: '已入选',
  SELECTED: '已选定',
  SPIKED: '已放弃',
  EXPIRED: '已过期',
  ARCHIVED: '已归档',
}
function statusTone(status: string): string {
  if (status === 'SUGGESTED') return 'todo'
  if (status === 'SHORTLISTED') return 'wait'
  if (status === 'SELECTED') return 'ok'
  if (status === 'EXPIRED') return 'bad'
  return 'neutral'
}

const queryClient = useQueryClient()
function invalidate() {
  void queryClient.invalidateQueries({ queryKey: queryKeys.ledger.all(props.workspaceId) })
}

const originFilter = ref<OriginFilter>('ALL')
const cardsQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.cards(props.workspaceId, originFilter.value)),
  queryFn: () =>
    listTopicCards(
      props.workspaceId,
      originFilter.value === 'ALL' ? {} : { origin: originFilter.value },
    ),
  enabled: computed(() => !!props.workspaceId),
})
const cards = computed<TopicCard[]>(() => cardsQuery.data.value ?? [])

const busyId = ref('')
const actionError = ref('')
const notice = ref('')

async function transit(card: TopicCard, status: CardStatus, reason?: string) {
  if (busyId.value) return
  busyId.value = card.id
  actionError.value = ''
  try {
    await updateTopicCard(props.workspaceId, card.id, { status, reason: reason ?? null })
    invalidate()
  } catch (error) {
    actionError.value = describeError(error)
  } finally {
    busyId.value = ''
  }
}

async function promote(card: TopicCard) {
  if (busyId.value) return
  busyId.value = card.id
  actionError.value = ''
  try {
    const result = await promoteTopicCard(props.workspaceId, card.id)
    notice.value = `已选定「${card.title}」，展开任务 ${result.task_id.slice(0, 8)}… 已排上；候选出来后在「选题」页选定、进入创作。`
    invalidate()
  } catch (error) {
    actionError.value = describeError(error)
  } finally {
    busyId.value = ''
  }
}

/* ── 放弃（必须写原因） ─────────────────────────────────────── */
const spikeOpen = ref(false)
const spikeTarget = ref<TopicCard | null>(null)
const spikeReason = ref('')
const spikeBusy = ref(false)
const spikeError = ref('')

function openSpike(card: TopicCard) {
  spikeTarget.value = card
  spikeReason.value = ''
  spikeError.value = ''
  spikeOpen.value = true
}

async function confirmSpike() {
  const card = spikeTarget.value
  if (!card) return
  if (!spikeReason.value.trim()) {
    spikeError.value = '放弃要写一句原因（它会进决策账本）'
    return
  }
  spikeBusy.value = true
  spikeError.value = ''
  try {
    await updateTopicCard(props.workspaceId, card.id, {
      status: 'SPIKED',
      reason: spikeReason.value.trim(),
    })
    spikeOpen.value = false
    invalidate()
  } catch (error) {
    spikeError.value = describeError(error)
  } finally {
    spikeBusy.value = false
  }
}

/* ── 新建选题卡 ─────────────────────────────────────────────── */
const cardOpen = ref(false)
const cardBusy = ref(false)
const cardError = ref('')
const cardForm = ref({
  origin: 'DEMAND' as CardOrigin,
  title: '',
  judgment: '',
  counter: '',
  boundary: '',
  stakes: '',
  why_me: '',
  why_now: '',
  audience: '',
  question_id: '',
  series_id: '',
})

const questionsQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.questions(props.workspaceId)),
  queryFn: () => listLedgerQuestions(props.workspaceId, { limit: 100 }),
  enabled: computed(() => !!props.workspaceId && cardOpen.value),
})
const questionOptions = computed(() => questionsQuery.data.value ?? [])

const seriesQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.series(props.workspaceId)),
  queryFn: () => listSeries(props.workspaceId),
  enabled: computed(() => !!props.workspaceId),
})
const seriesOptions = computed<TopicSeries[]>(() => seriesQuery.data.value ?? [])

/* BaseSelect 的选项是 { value: string, label: string }，原来由 <option> 内联给出。 */
const ORIGIN_OPTIONS = [
  { value: 'DEMAND', label: '需求侧 · 受众问题' },
  { value: 'ASSET', label: '资产侧 · 我的母题' },
  { value: 'TRIGGER', label: '触发侧 · 热点 / 线索' },
]
const seriesSelectOptions = computed(() => [
  { value: '', label: '不挂系列' },
  ...seriesOptions.value.map((s) => ({ value: s.id, label: s.name })),
])
const questionSelectOptions = computed(() => [
  { value: '', label: '选择一个问题…' },
  ...questionOptions.value.map((q) => ({ value: q.id, label: q.question })),
])
function seriesName(id: string | null): string {
  if (!id) return ''
  return seriesOptions.value.find((row) => row.id === id)?.name ?? '—'
}

function openCardModal() {
  cardForm.value = {
    origin: 'DEMAND',
    title: '',
    judgment: '',
    counter: '',
    boundary: '',
    stakes: '',
    why_me: '',
    why_now: '',
    audience: '',
    question_id: '',
    series_id: '',
  }
  cardError.value = ''
  cardOpen.value = true
}

function optional(value: string): string | null {
  return value.trim() ? value.trim() : null
}

async function submitCard() {
  const form = cardForm.value
  cardError.value = ''
  if (form.title.trim().length < 2) {
    cardError.value = '标题至少 2 个字'
    return
  }
  if (form.judgment.trim().length < 4) {
    cardError.value = '写一句可被反驳的判断（至少 4 个字）——没有判断的卡只是标题'
    return
  }
  if (form.origin === 'DEMAND' && !form.question_id) {
    cardError.value = '需求侧的卡必须挂一个受众问题'
    return
  }
  cardBusy.value = true
  try {
    await createTopicCard(props.workspaceId, {
      origin: form.origin,
      title: form.title.trim(),
      judgment: form.judgment.trim(),
      counter: optional(form.counter),
      boundary: optional(form.boundary),
      stakes: optional(form.stakes),
      why_me: optional(form.why_me),
      why_now: optional(form.why_now),
      audience: optional(form.audience),
      question_id: form.question_id || null,
      series_id: form.series_id || null,
    })
    cardOpen.value = false
    invalidate()
  } catch (error) {
    cardError.value = describeError(error)
  } finally {
    cardBusy.value = false
  }
}
</script>

<template>
  <div>
    <div class="query">
      <div class="chips" role="group" aria-label="来源筛选">
        <button
          v-for="item in ORIGINS"
          :key="item.key"
          type="button"
          class="fchip"
          :class="{ on: originFilter === item.key }"
          :aria-pressed="originFilter === item.key"
          @click="originFilter = item.key"
        >
          {{ item.label }}
        </button>
      </div>
      <div class="query-right">
        <button type="button" class="btn btn--primary btn--sm" @click="openCardModal">新建选题卡</button>
      </div>
    </div>

    <p v-if="actionError" class="inline-error">{{ actionError }}</p>
    <p v-if="notice" class="notice">{{ notice }} <button type="button" class="btn btn--text btn--sm" @click="router.push('/topics')">去选题页</button></p>

    <div class="sheet-block">
      <p v-if="cardsQuery.isLoading.value" class="lede">正在加载选题卡…</p>
      <div v-else-if="!cards.length" class="empty-manuscript">
        <h3>这一栏还没有选题卡</h3>
        <p>选题卡是一句可被反驳的判断：从受众问题、自己的母题或一个热点长出来。</p>
        <button type="button" class="btn btn--primary" @click="openCardModal">新建选题卡</button>
      </div>
      <div v-else class="ledger">
        <div class="ledger-head lg-cards">
          <span>判断 · 标题</span>
          <span>来源</span>
          <span>状态</span>
          <span>时效</span>
          <span />
        </div>
        <div v-for="card in cards" :key="card.id" class="ledger-row lg-cards">
          <div class="row-main">
            <div class="entry-title clamp-2">{{ card.title }}</div>
            <div class="entry-sub clamp-2">{{ card.judgment }}</div>
            <div v-if="card.spike_reason" class="entry-meta">放弃原因：{{ card.spike_reason }}</div>
            <div v-else-if="card.why_now" class="entry-meta">为什么现在：{{ card.why_now }}</div>
            <div v-if="card.series_id" class="entry-meta">系列：{{ seriesName(card.series_id) }}</div>
          </div>
          <span class="chip">{{ ORIGIN_TEXT[card.origin] ?? card.origin }}</span>
          <span class="sm" :class="`sm--${statusTone(card.status)}`"><i />{{ STATUS_TEXT[card.status] ?? card.status }}</span>
          <span class="cell-time">{{ card.expires_at ? `过期 ${relativeTime(card.expires_at)}` : '常青' }}</span>
          <div class="row-action">
            <template v-if="card.status === 'SUGGESTED'">
              <button type="button" class="btn btn--inline btn--sm" :disabled="busyId === card.id" @click="transit(card, 'SHORTLISTED')">入选</button>
              <button type="button" class="btn btn--text btn--sm" :disabled="busyId === card.id" @click="openSpike(card)">放弃</button>
            </template>
            <template v-else-if="card.status === 'SHORTLISTED'">
              <button type="button" class="btn btn--inline btn--sm" :disabled="busyId === card.id" @click="promote(card)">选定开题</button>
              <button type="button" class="btn btn--text btn--sm" :disabled="busyId === card.id" @click="transit(card, 'SUGGESTED')">退回</button>
              <button type="button" class="btn btn--text btn--sm" :disabled="busyId === card.id" @click="openSpike(card)">放弃</button>
            </template>
            <template v-else-if="card.status === 'EXPIRED'">
              <button type="button" class="btn btn--inline btn--sm" :disabled="busyId === card.id" @click="transit(card, 'SUGGESTED')">复活</button>
            </template>
          </div>
        </div>
      </div>
    </div>

    <BaseModal :open="spikeOpen" title="放弃这张选题卡" subtitle="放弃要写原因——它会进决策账本。" :width="520" @close="spikeOpen = false">
      <div class="field">
        <label class="field-label">原因</label>
        <textarea v-model="spikeReason" class="textarea" rows="3" placeholder="例如：和账号定位不一致 / 时机过了" />
        <p v-if="spikeError" class="field-err">{{ spikeError }}</p>
      </div>
      <template #footer>
        <button type="button" class="btn btn--text" @click="spikeOpen = false">取消</button>
        <button type="button" class="btn btn--primary" :disabled="spikeBusy" @click="confirmSpike">
          {{ spikeBusy ? '提交中…' : '确认放弃' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal :open="cardOpen" title="新建选题卡" subtitle="一句可被反驳的判断 + 为什么是我 + 为什么现在。" :width="620" @close="cardOpen = false">
      <div class="field">
        <label class="field-label">来源</label>
        <BaseSelect v-model="cardForm.origin" :options="ORIGIN_OPTIONS" aria-label="来源" />
      </div>
      <div class="field">
        <label class="field-label">挂到系列 <span>可选</span></label>
        <BaseSelect v-model="cardForm.series_id" :options="seriesSelectOptions" aria-label="挂到系列" />
      </div>
      <div v-if="cardForm.origin === 'DEMAND'" class="field">
        <label class="field-label">回答哪个受众问题 <span>必填</span></label>
        <BaseSelect
          v-model="cardForm.question_id"
          :options="questionSelectOptions"
          placeholder="选择一个问题…"
          aria-label="受众问题"
        />
      </div>
      <div class="field">
        <label class="field-label">标题 <span>必填</span></label>
        <input v-model="cardForm.title" class="input-line" maxlength="200" placeholder="一句话说清这张卡在讲什么" />
      </div>
      <div class="field">
        <label class="field-label">判断 <span>必填</span></label>
        <textarea v-model="cardForm.judgment" class="textarea" rows="2" maxlength="600" placeholder="不是「XX 事件分析」，是「这件事真正说明什么」" />
        <p class="field-hint">这一句是「评价」而不是「描述」的分水岭。</p>
      </div>
      <div class="field">
        <label class="field-label">为什么是我</label>
        <input v-model="cardForm.why_me" class="input-line" maxlength="600" placeholder="母题 / 立场 / 亲历" />
      </div>
      <div class="field">
        <label class="field-label">为什么是现在</label>
        <input v-model="cardForm.why_now" class="input-line" maxlength="600" placeholder="触发了什么 / 时效窗口" />
      </div>
      <div class="field">
        <label class="field-label">反方 / 边界 / 读者意义 <span>可选</span></label>
        <input v-model="cardForm.counter" class="input-line" maxlength="600" placeholder="最常见的误读" />
        <input v-model="cardForm.boundary" class="input-line" maxlength="600" placeholder="什么条件下这个判断不成立" />
        <input v-model="cardForm.stakes" class="input-line" maxlength="600" placeholder="对读者意味着什么" />
      </div>
      <p v-if="cardError" class="field-err">{{ cardError }}</p>
      <template #footer>
        <button type="button" class="btn btn--text" @click="cardOpen = false">取消</button>
        <button type="button" class="btn btn--primary" :disabled="cardBusy" @click="submitCard">
          {{ cardBusy ? '正在创建…' : '建卡' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.lg-cards { grid-template-columns: minmax(0, 1fr) 76px 92px 120px 200px; }
.ledger-row.lg-cards { grid-template-columns: minmax(0, 1fr) 76px 92px 120px 200px; }
.fchip { height: 24px; padding: 0 var(--s2-5); font-size: var(--text-caption); color: var(--ink-2); background: transparent; border: 1px solid var(--rule); border-radius: 0; cursor: pointer; }
.fchip:hover { border-color: var(--rule-strong); }
.fchip.on { color: var(--cinnabar); border-color: var(--cinnabar); background: var(--cinnabar-wash); }
.lede { padding: var(--s4) 0; font-size: var(--text-body-sm); color: var(--ink-3); }
.notice { margin: 0 0 var(--s2-5); font-size: var(--text-body-sm); color: var(--ink-2); }
.inline-error { margin: 0 0 var(--s2-5); font-size: var(--text-body-sm); color: var(--claret); }
</style>
