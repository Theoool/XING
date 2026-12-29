<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref } from 'vue'

import { describeError } from '@/api/client'
import { queryKeys } from '@/api/queryKeys'
import {
  addLedgerQuestion,
  listLedgerQuestions,
  updateLedgerQuestion,
  type AudienceQuestion,
  type QuestionOwner,
  type QuestionStatus,
} from '@/api/topic-ledger'
import BaseModal from '@/components/BaseModal.vue'
import { relativeTime } from '@/lib/format'

const props = defineProps<{ workspaceId: string }>()

type OwnerFilter = 'ALL' | QuestionOwner
const OWNERS: { key: OwnerFilter; label: string }[] = [
  { key: 'ALL', label: '全部' },
  { key: 'self', label: '我的号' },
  { key: 'competitor', label: '对标号' },
]
const STATUS_TEXT: Record<string, string> = { OPEN: '待回答', ANSWERED: '已回答', ARCHIVED: '已归档' }
const SOURCE_TEXT: Record<string, string> = {
  MANUAL: '手录',
  COMMENT: '评论',
  DM: '私信',
  SEARCH: '搜索词',
  SIGNAL: '资产信号',
  DISCUSSION: '讨论',
  OTHER: '其他',
}

function ownerOf(question: AudienceQuestion): string {
  const value = question.source_ref.owner
  return typeof value === 'string' ? value : ''
}
function statusTone(status: string): string {
  if (status === 'OPEN') return 'todo'
  if (status === 'ANSWERED') return 'ok'
  return 'neutral'
}

const queryClient = useQueryClient()
function invalidate() {
  void queryClient.invalidateQueries({ queryKey: queryKeys.ledger.all(props.workspaceId) })
}

const ownerFilter = ref<OwnerFilter>('ALL')
const questionsQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.questions(props.workspaceId, ownerFilter.value)),
  queryFn: () =>
    listLedgerQuestions(
      props.workspaceId,
      ownerFilter.value === 'ALL' ? {} : { owner: ownerFilter.value },
    ),
  enabled: computed(() => !!props.workspaceId),
})
const questions = computed<AudienceQuestion[]>(() => questionsQuery.data.value ?? [])

const busyId = ref('')
const actionError = ref('')

async function setStatus(question: AudienceQuestion, status: QuestionStatus) {
  if (busyId.value) return
  busyId.value = question.id
  actionError.value = ''
  try {
    await updateLedgerQuestion(props.workspaceId, question.id, { status })
    invalidate()
  } catch (error) {
    actionError.value = describeError(error)
  } finally {
    busyId.value = ''
  }
}

/* ── 新增受众问题 ───────────────────────────────────────────── */
const addOpen = ref(false)
const addBusy = ref(false)
const addError = ref('')
const addForm = ref({ question: '', audience: '' })

function openAdd() {
  addForm.value = { question: '', audience: '' }
  addError.value = ''
  addOpen.value = true
}

async function submitAdd() {
  const form = addForm.value
  addError.value = ''
  if (form.question.trim().length < 2) {
    addError.value = '问题至少 2 个字'
    return
  }
  addBusy.value = true
  try {
    await addLedgerQuestion(props.workspaceId, {
      question: form.question.trim(),
      audience: form.audience.trim() || null,
      source: 'MANUAL',
    })
    addOpen.value = false
    invalidate()
  } catch (error) {
    addError.value = describeError(error)
  } finally {
    addBusy.value = false
  }
}
</script>

<template>
  <div>
    <div class="query">
      <div class="chips" role="group" aria-label="归属筛选">
        <button
          v-for="item in OWNERS"
          :key="item.key"
          type="button"
          class="fchip"
          :class="{ on: ownerFilter === item.key }"
          :aria-pressed="ownerFilter === item.key"
          @click="ownerFilter = item.key"
        >
          {{ item.label }}
        </button>
      </div>
      <div class="query-right">
        <button type="button" class="btn btn--primary btn--sm" @click="openAdd">记一个问题</button>
      </div>
    </div>

    <p v-if="actionError" class="inline-error">{{ actionError }}</p>

    <div class="sheet-block">
      <p v-if="questionsQuery.isLoading.value" class="lede">正在加载受众问题…</p>
      <div v-else-if="!questions.length" class="empty-manuscript">
        <h3>还没有受众问题</h3>
        <p>读者最常问你的问题是什么？记下来；被问得越多，它就越该被回答。也可以在作者详情页从评论里抽。</p>
        <button type="button" class="btn btn--primary" @click="openAdd">记一个问题</button>
      </div>
      <div v-else class="ledger">
        <div class="ledger-head lg-questions">
          <span>问题</span>
          <span>归属</span>
          <span>被问</span>
          <span>状态</span>
          <span />
        </div>
        <div v-for="q in questions" :key="q.id" class="ledger-row lg-questions">
          <div class="row-main">
            <div class="entry-title clamp-2">{{ q.question }}</div>
            <div class="entry-meta">
              <span>{{ SOURCE_TEXT[q.source] ?? q.source }}</span>
              <span v-if="q.audience" class="sep">·</span>
              <span v-if="q.audience">{{ q.audience }}</span>
              <span class="sep">·</span>
              <span>最近 {{ relativeTime(q.last_asked_at) }}</span>
            </div>
          </div>
          <span class="chip">{{ ownerOf(q) === 'self' ? '我的号' : ownerOf(q) === 'competitor' ? '对标号' : '—' }}</span>
          <span class="cell-13 mono">×{{ q.frequency }}</span>
          <span class="sm" :class="`sm--${statusTone(q.status)}`"><i />{{ STATUS_TEXT[q.status] ?? q.status }}</span>
          <div class="row-action">
            <template v-if="q.status === 'OPEN'">
              <button type="button" class="btn btn--inline btn--sm" :disabled="busyId === q.id" @click="setStatus(q, 'ANSWERED')">标记已答</button>
              <button type="button" class="btn btn--text btn--sm" :disabled="busyId === q.id" @click="setStatus(q, 'ARCHIVED')">归档</button>
            </template>
            <template v-else>
              <button type="button" class="btn btn--text btn--sm" :disabled="busyId === q.id" @click="setStatus(q, 'OPEN')">重新打开</button>
            </template>
          </div>
        </div>
      </div>
    </div>

    <BaseModal :open="addOpen" title="记一个受众问题" subtitle="同一个问题（去掉标点与空白后）再记一次，只会累加「被问次数」。" :width="560" @close="addOpen = false">
      <div class="field">
        <label class="field-label">问题 <span>必填</span></label>
        <textarea v-model="addForm.question" class="textarea" rows="2" maxlength="500" placeholder="例如：新手到底要不要先买设备？" />
      </div>
      <div class="field">
        <label class="field-label">谁在问 <span>可选</span></label>
        <input v-model="addForm.audience" class="input-line" maxlength="200" placeholder="人群 / 场景" />
      </div>
      <p v-if="addError" class="field-err">{{ addError }}</p>
      <template #footer>
        <button type="button" class="btn btn--text" @click="addOpen = false">取消</button>
        <button type="button" class="btn btn--primary" :disabled="addBusy" @click="submitAdd">
          {{ addBusy ? '正在记录…' : '记下' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.lg-questions { grid-template-columns: minmax(0, 1fr) 76px 60px 84px 168px; }
.ledger-row.lg-questions { grid-template-columns: minmax(0, 1fr) 76px 60px 84px 168px; }
.fchip { height: 24px; padding: 0 var(--s2-5); font-size: var(--text-caption); color: var(--ink-2); background: transparent; border: 1px solid var(--rule); border-radius: 0; cursor: pointer; }
.fchip:hover { border-color: var(--rule-strong); }
.fchip.on { color: var(--cinnabar); border-color: var(--cinnabar); background: var(--cinnabar-wash); }
.lede { padding: var(--s4) 0; font-size: var(--text-body-sm); color: var(--ink-3); }
.inline-error { margin: 0 0 var(--s2-5); font-size: var(--text-body-sm); color: var(--claret); }
.mono { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
</style>
