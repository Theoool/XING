<script setup lang="ts">
import { computed, ref } from 'vue'
import { CalendarClock, Clock3, Plus, RotateCcw, Trash2, X } from 'lucide-vue-next'

import { errorMessage } from '@/api/client'
import {
  createCollectionJob,
  deleteCollectionJob,
  updateCollectionJob,
  type CollectionJob,
  type PublishJob,
} from '@/api/publishing'
import BaseSelect from '@/components/BaseSelect.vue'

const props = withDefaults(
  defineProps<{
    workspaceId: string
    job: PublishJob
    collections: CollectionJob[]
    busy?: boolean
  }>(),
  { busy: false },
)
const emit = defineEmits<{ changed: [] }>()

const BUCKETS = ['1H', '6H', '24H', '72H', '7D', '30D'] as const
type EditorMode = 'create' | 'reschedule' | 'restore'

const stateLabel: Record<string, string> = {
  SCHEDULED: '等待采样',
  COLLECTING: '正在采样',
  SUCCEEDED: '已采集',
  FAILED: '采样失败',
  CANCELLED: '已取消',
}
const stateTone: Record<string, string> = {
  SCHEDULED: 'chip--info',
  COLLECTING: 'chip--warn',
  SUCCEEDED: 'chip--ok',
  FAILED: 'chip--bad',
  CANCELLED: '',
}
const bucketLabel: Record<string, string> = {
  '1H': '1 小时',
  '6H': '6 小时',
  '24H': '24 小时',
  '72H': '72 小时',
  '7D': '7 天',
  '30D': '30 天',
}

const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const editor = ref<{ mode: EditorMode; collectionId: string | null } | null>(null)
const form = ref({ bucket: '6H', dueAt: '' })
const saving = ref(false)
const rowBusy = ref('')
const confirming = ref<{ action: 'cancel' | 'delete'; collectionId: string } | null>(null)

const canUseSampling = computed(
  () =>
    props.job.state === 'PUBLISHED' &&
    props.job.platform === 'WECHAT' &&
    Boolean(props.job.publication_id),
)
const existingBuckets = computed(() => new Set(props.collections.map((row) => row.age_bucket)))
const bucketOptions = computed(() =>
  BUCKETS.filter((bucket) => !existingBuckets.value.has(bucket)).map((bucket) => ({
    value: bucket,
    label: `${bucket} · ${bucketLabel[bucket]}`,
  })),
)
const editorRow = computed(() =>
  editor.value?.collectionId
    ? props.collections.find((row) => row.id === editor.value?.collectionId) ?? null
    : null,
)
const editorTitle = computed(() => {
  if (editor.value?.mode === 'create') return '新增采样任务'
  const bucket = editorRow.value?.age_bucket ?? form.value.bucket
  return editor.value?.mode === 'restore' ? `恢复 ${bucket} 采样` : `${bucket} 采样改期`
})
const confirmText = computed(() =>
  confirming.value?.action === 'delete'
    ? '删除后不可恢复；如仍需该时间桶的采样，只能重新创建。'
    : '取消后不会自动采样，但保留记录，可以随时恢复。',
)

function toLocalInput(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return shifted.toISOString().slice(0, 16)
}

function fromLocalInput(value: string): string | null {
  if (!value) return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  return date.toISOString()
}

function fmt(value: string | null | undefined): string {
  if (!value) return '—'
  return new Date(value).toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function metricSummary(row: CollectionJob): string {
  const views = row.result_summary.views
  const likes = row.result_summary.likes
  if (views == null && likes == null) return ''
  return `阅读 ${String(views ?? 0)} · 赞 ${String(likes ?? 0)}`
}

function defaultDueInput(row?: CollectionJob | null): string {
  if (row) {
    const raw = new Date(row.due_at).getTime()
    const time = Number.isFinite(raw) ? Math.max(raw, Date.now()) : Date.now()
    return toLocalInput(new Date(time).toISOString())
  }
  return toLocalInput(new Date(Date.now() + 60 * 60_000).toISOString())
}

function resetMessages() {
  error.value = null
  notice.value = null
  confirming.value = null
}

function openCreate() {
  resetMessages()
  if (!canUseSampling.value) return
  if (!bucketOptions.value.length) {
    error.value = '所有采样时间桶都已存在，请先删除或恢复已有任务。'
    return
  }
  const bucket = bucketOptions.value.some((row) => row.value === '6H')
    ? '6H'
    : bucketOptions.value[0].value
  form.value = { bucket, dueAt: defaultDueInput(null) }
  editor.value = { mode: 'create', collectionId: null }
}

function openReschedule(row: CollectionJob) {
  resetMessages()
  form.value = { bucket: row.age_bucket, dueAt: defaultDueInput(row) }
  editor.value = { mode: 'reschedule', collectionId: row.id }
}

function openRestore(row: CollectionJob) {
  resetMessages()
  form.value = { bucket: row.age_bucket, dueAt: defaultDueInput(row) }
  editor.value = { mode: 'restore', collectionId: row.id }
}

function closeEditor() {
  editor.value = null
}

async function submitEditor() {
  if (!editor.value || saving.value) return
  const due = fromLocalInput(form.value.dueAt)
  if (!due) {
    error.value = '请选择有效的计划时间'
    return
  }
  saving.value = true
  error.value = null
  notice.value = null
  try {
    if (editor.value.mode === 'create') {
      if (!props.job.publication_id) {
        error.value = '只有已确认发布的公众号任务可以创建采样任务'
        return
      }
      await createCollectionJob(props.workspaceId, {
        publication_id: props.job.publication_id,
        platform_account_id: props.job.platform_account_id,
        age_bucket: form.value.bucket as (typeof BUCKETS)[number],
        due_at: due,
      })
      notice.value = `已创建 ${form.value.bucket} 采样任务`
    } else if (editor.value.collectionId) {
      if (editor.value.mode === 'reschedule') {
        await updateCollectionJob(props.workspaceId, editor.value.collectionId, { due_at: due })
        notice.value = '采样任务已改期'
      } else {
        await updateCollectionJob(props.workspaceId, editor.value.collectionId, {
          state: 'SCHEDULED',
          due_at: due,
        })
        notice.value = '采样任务已恢复排期'
      }
    }
    editor.value = null
    emit('changed')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    saving.value = false
  }
}

function askCancel(row: CollectionJob) {
  resetMessages()
  confirming.value = { action: 'cancel', collectionId: row.id }
}

function askDelete(row: CollectionJob) {
  resetMessages()
  confirming.value = { action: 'delete', collectionId: row.id }
}

function confirmRow(row: CollectionJob) {
  const action = confirming.value?.action
  if (!action) return
  void runConfirmed(row, action)
}

async function runConfirmed(row: CollectionJob, action: 'cancel' | 'delete') {
  if (rowBusy.value) return
  rowBusy.value = row.id
  error.value = null
  notice.value = null
  try {
    if (action === 'cancel') {
      await updateCollectionJob(props.workspaceId, row.id, { state: 'CANCELLED' })
      notice.value = `${row.age_bucket} 采样任务已取消`
    } else {
      await deleteCollectionJob(props.workspaceId, row.id)
      notice.value = `${row.age_bucket} 采样任务已删除`
      if (editor.value?.collectionId === row.id) editor.value = null
    }
    confirming.value = null
    emit('changed')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    rowBusy.value = ''
  }
}

function canReschedule(row: CollectionJob): boolean {
  return row.state === 'SCHEDULED'
}
function canRestore(row: CollectionJob): boolean {
  return row.state === 'CANCELLED' || row.state === 'FAILED'
}
function canCancel(row: CollectionJob): boolean {
  return row.state === 'SCHEDULED'
}
function canDelete(row: CollectionJob): boolean {
  return row.state !== 'COLLECTING'
}
</script>

<template>
  <div class="sampling">
    <header class="sampling__head">
      <span class="sampling__title"><Clock3 :size="14" /> 发布后采样</span>
      <span v-if="collections.length" class="chip chip--plain sampling__count">{{ collections.length }} 个</span>
      <span class="spacer" />
      <button
        v-if="canUseSampling"
        class="btn btn--sm btn--ghost"
        :disabled="busy || saving || !bucketOptions.length"
        :title="!bucketOptions.length ? '所有采样时间桶都已存在' : ''"
        @click="openCreate"
      >
        <Plus :size="12" />新增采样
      </button>
    </header>

    <div v-if="error" class="sampling__banner sampling__banner--bad">{{ error }}</div>
    <div v-else-if="notice" class="sampling__banner">{{ notice }}</div>

    <div v-if="editor" class="sampling__editor">
      <div class="sampling__editor-head">
        <strong>{{ editorTitle }}</strong>
        <span class="muted">Worker 在计划时间之后的下一次轮询领取</span>
      </div>
      <div class="sampling__form">
        <div v-if="editor.mode === 'create'" class="field">
          <span class="field__label">时间桶</span>
          <BaseSelect v-model="form.bucket" :options="bucketOptions" aria-label="时间桶" />
        </div>
        <label class="field">
          <span class="field__label">计划时间</span>
          <input v-model="form.dueAt" class="input" type="datetime-local" />
        </label>
      </div>
      <div class="sampling__editor-actions">
        <button class="btn btn--sm" :disabled="saving" @click="closeEditor">取消</button>
        <button class="btn btn--sm btn--primary" :disabled="saving || !form.dueAt" @click="submitEditor">
          {{ saving ? '保存中…' : editor.mode === 'create' ? '创建采样' : editor.mode === 'restore' ? '恢复排期' : '保存改期' }}
        </button>
      </div>
    </div>

    <div v-if="collections.length" class="sampling__rows">
      <div v-for="row in collections" :key="row.id" class="sampling__row">
        <span class="sampling__bucket">{{ row.age_bucket }}</span>
        <div class="sampling__main">
          <div class="sampling__line">
            <span class="chip" :class="stateTone[row.state]">{{ stateLabel[row.state] || row.state }}</span>
            <span class="muted sampling__due">计划 {{ fmt(row.due_at) }} · 尝试 {{ row.attempt_count }}</span>
          </div>
          <span v-if="row.result_summary.views != null" class="sampling__metric">{{ metricSummary(row) }}</span>
          <span v-if="row.error_message" class="sampling__error">{{ row.error_message }}</span>
        </div>
        <div class="sampling__actions">
          <template v-if="confirming && confirming.collectionId === row.id">
            <span class="sampling__confirm-text">{{ confirmText }}</span>
            <button class="btn btn--sm" :disabled="rowBusy === row.id" @click="confirming = null">返回</button>
            <button
              class="btn btn--sm"
              :class="confirming.action === 'delete' ? 'btn--danger' : 'btn--primary'"
              :disabled="rowBusy === row.id"
              @click="confirmRow(row)"
            >
              {{ rowBusy === row.id ? '处理中…' : confirming.action === 'delete' ? '确认删除' : '确认取消' }}
            </button>
          </template>
          <template v-else>
            <button v-if="canReschedule(row)" class="btn btn--sm btn--ghost" :disabled="busy || rowBusy === row.id" @click="openReschedule(row)">
              <CalendarClock :size="12" />改期
            </button>
            <button v-if="canRestore(row)" class="btn btn--sm btn--ghost" :disabled="busy || rowBusy === row.id" @click="openRestore(row)">
              <RotateCcw :size="12" />恢复
            </button>
            <button v-if="canCancel(row)" class="btn btn--sm btn--ghost" :disabled="busy || rowBusy === row.id" @click="askCancel(row)">
              <X :size="12" />取消
            </button>
            <button v-if="canDelete(row)" class="btn btn--sm btn--ghost" :disabled="busy || rowBusy === row.id" @click="askDelete(row)">
              <Trash2 :size="12" />删除
            </button>
            <span v-if="row.state === 'COLLECTING'" class="muted sampling__hint">正在执行，暂不可修改</span>
          </template>
        </div>
      </div>
    </div>
    <div v-else-if="job.state === 'PUBLISHED' && job.platform !== 'WECHAT'" class="sampling__empty">该平台采样 Adapter 尚未接入。</div>
    <div v-else-if="job.state === 'PUBLISHED'" class="sampling__empty">暂无采样记录，可点击“新增采样”手动创建。</div>
    <div v-else class="sampling__empty">人工确认发布后，将自动安排 1H / 24H / 72H / 7D 采样。</div>
  </div>
</template>

<style scoped>
.sampling { display: grid; gap: var(--s2-5); }
.sampling__head { display: flex; align-items: center; gap: var(--s2); }
.sampling__title { display: inline-flex; align-items: center; gap: var(--s1-5); color: var(--ink-3); font-size: var(--text-caption); font-weight: var(--fw-semibold); }
.sampling__count { height: 18px; }
.sampling__banner { padding: var(--s2) var(--s2-5); border-radius: var(--r-sm); background: var(--surface-2); font-size: var(--text-label); }
.sampling__banner--bad { color: var(--bad); background: var(--bad-soft); }
.sampling__editor { display: grid; gap: var(--s2-5); padding: var(--s3) var(--s3); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface-2); }
.sampling__editor-head { display: flex; align-items: baseline; justify-content: space-between; gap: var(--s2-5); font-size: var(--text-caption); }
.sampling__editor-head span { font-size: var(--text-label); }
.sampling__form { display: grid; grid-template-columns: repeat(2, minmax(160px, 1fr)); gap: var(--s2-5); }
.sampling__editor-actions { display: flex; justify-content: flex-end; gap: var(--s1-5); }
.field { display: grid; gap: var(--s1-5); }
.field__label { color: var(--ink-3); font-size: var(--text-label); font-weight: var(--fw-semibold); }
.sampling__rows { display: grid; gap: var(--s2); }
.sampling__row { display: flex; align-items: flex-start; gap: var(--s2-5); padding: var(--s2-5) var(--s3); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.sampling__bucket { width: 38px; height: 24px; flex: none; display: grid; place-items: center; border-radius: var(--r-sm); background: var(--surface-3); color: var(--ink-3); font-family: var(--font-mono); font-size: var(--text-label); }
.sampling__main { display: grid; gap: var(--s1); flex: 1; min-width: 0; font-size: var(--text-label); }
.sampling__line { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s1-5); }
.sampling__line .chip { height: 18px; }
.sampling__due { font-size: var(--text-label); }
.sampling__metric { color: var(--ok); font-weight: var(--fw-semibold); }
.sampling__error { color: var(--bad); }
.sampling__actions { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: var(--s1); max-width: 52%; }
.sampling__actions .btn { padding: 0 var(--s2); }
.sampling__confirm-text { color: var(--muted); font-size: var(--text-label); }
.sampling__hint { font-size: var(--text-label); }
.sampling__empty { padding: var(--s4); border: 1px dashed var(--line-strong); border-radius: var(--r-md); color: var(--muted); font-size: var(--text-caption); text-align: center; }
@media (width <= 640px) {
  .sampling__row { flex-wrap: wrap; }
  .sampling__actions { max-width: none; width: 100%; justify-content: flex-start; padding-left: var(--s12); }
  .sampling__form { grid-template-columns: 1fr; }
}
</style>
