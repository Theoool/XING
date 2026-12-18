<script setup lang="ts">
import { computed } from 'vue'
import {
  ArrowRight,
  CheckCircle2,
  Clock3,
  FilePlus2,
  Pencil,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Trash2,
  X,
} from 'lucide-vue-next'
import type { PlatformAccount, PublishJob, PublishJobDetail } from '@/api/publishing'

type QueueFilter = 'all' | 'active' | 'awaiting' | 'published' | 'issues'

const props = defineProps<{
  jobs: PublishJob[]
  accounts: PlatformAccount[]
  details: Record<string, PublishJobDetail>
  loading: boolean
  busy: boolean
  filter: QueueFilter
}>()
const emit = defineEmits<{
  'update:filter': [value: QueueFilter]
  refresh: []
  select: [job: PublishJob]
  review: [job: PublishJob]
  retry: [job: PublishJob]
  cancel: [job: PublishJob]
  markPublished: [job: PublishJob]
  requeueReview: [job: PublishJob]
  recreate: [job: PublishJob]
  edit: [job: PublishJob]
  remove: [job: PublishJob]
}>()

const platformLabel: Record<string, string> = { WECHAT: '公众号', XIAOHONGSHU: '小红书' }
const stateLabel: Record<string, string> = {
  DRAFT: '待审核',
  APPROVED: '已审批',
  QUEUED: '排队中',
  PREPARING: '准备草稿',
  AWAITING_FINAL_CLICK: '待人工发布',
  PUBLISHED: '已发布',
  FAILED: '执行失败',
  AUTH_REQUIRED: '需要登录',
  LAYOUT_CHANGED: '页面改版',
  NEEDS_REVIEW: '人工检查',
  CANCELLED: '已取消',
}
const stateTone: Record<string, string> = {
  DRAFT: '',
  APPROVED: 'chip--info',
  QUEUED: 'chip--info',
  PREPARING: 'chip--info',
  AWAITING_FINAL_CLICK: 'chip--warn',
  PUBLISHED: 'chip--ok',
  FAILED: 'chip--bad',
  AUTH_REQUIRED: 'chip--warn',
  LAYOUT_CHANGED: 'chip--warn',
  NEEDS_REVIEW: 'chip--warn',
  CANCELLED: '',
}
const phaseLabel: Record<string, string> = {
  CLAIMED: 'Worker 已领取',
  PREFLIGHT: '检查登录态',
  OPENING_EDITOR: '打开编辑器',
  FILLING: '填写内容',
  SAVING_DRAFT: '保存草稿',
  VERIFYING: '核对列表',
  DONE: '执行完成',
}
const failureLabel: Record<string, string> = {
  AUTH: '登录失效',
  CONTENT: '内容冲突',
  PLATFORM_LAYOUT: '页面改版',
  TRANSIENT: '临时失败',
  AMBIGUOUS: '结果不明确',
  DEVICE: '设备环境',
  CONFIG: '配置版本',
}
const filters: Array<{ key: QueueFilter; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'active', label: '进行中' },
  { key: 'awaiting', label: '待人工' },
  { key: 'published', label: '已发布' },
  { key: 'issues', label: '异常' },
]

const counts = computed<Record<QueueFilter, number>>(() => ({
  all: props.jobs.length,
  active: props.jobs.filter((job) => ['APPROVED', 'QUEUED', 'PREPARING'].includes(job.state)).length,
  awaiting: props.jobs.filter((job) => job.state === 'AWAITING_FINAL_CLICK').length,
  published: props.jobs.filter((job) => job.state === 'PUBLISHED').length,
  issues: props.jobs.filter((job) =>
    ['FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED', 'NEEDS_REVIEW'].includes(job.state),
  ).length,
}))
const filteredJobs = computed(() => {
  if (props.filter === 'active') return props.jobs.filter((job) => ['APPROVED', 'QUEUED', 'PREPARING'].includes(job.state))
  if (props.filter === 'awaiting') return props.jobs.filter((job) => job.state === 'AWAITING_FINAL_CLICK')
  if (props.filter === 'published') return props.jobs.filter((job) => job.state === 'PUBLISHED')
  if (props.filter === 'issues') return props.jobs.filter((job) => ['FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED', 'NEEDS_REVIEW'].includes(job.state))
  return props.jobs
})

function accountName(job: PublishJob): string {
  return props.accounts.find((account) => account.id === job.platform_account_id)?.display_name ?? '未知账号'
}
function fmt(value: string | null): string {
  return value ? new Date(value).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—'
}
function latestAttempt(jobId: string) {
  return props.details[jobId]?.attempts?.[0] ?? null
}
function attemptLabel(attempt: ReturnType<typeof latestAttempt>): string {
  if (!attempt) return ''
  if (attempt.phase === 'DONE') return attempt.outcome === 'PREPARED' ? '准备完成' : '执行失败'
  return phaseLabel[attempt.phase || ''] || attempt.phase || '等待执行'
}
function canRetry(job: PublishJob): boolean {
  return job.state === 'APPROVED' || (['FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED'].includes(job.state) && job.retryable)
}
function canDelete(job: PublishJob): boolean {
  return ['DRAFT', 'CANCELLED', 'FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED', 'NEEDS_REVIEW'].includes(job.state)
}

function canCancel(job: PublishJob): boolean {
  return !['PREPARING', 'CANCELLED', 'PUBLISHED'].includes(job.state)
}
</script>

<template>
  <section class="queue">
    <header class="queue__head">
      <div>
        <span class="eyebrow">Publishing Queue</span>
        <h2>发布任务</h2>
      </div>
    </header>

    <div class="queue__tabs" role="tablist" aria-label="发布任务筛选">
      <button
        v-for="item in filters"
        :key="item.key"
        class="queue__tab"
        :class="{ 'is-on': filter === item.key }"
        @click="emit('update:filter', item.key)"
      >
        {{ item.label }}<span class="mono">{{ counts[item.key] }}</span>
      </button>
      <button class="queue__refresh" title="刷新" :disabled="loading" @click="emit('refresh')">
        <RefreshCw :size="13" :class="{ 'is-spinning': loading }" />
      </button>
    </div>

    <div v-if="filteredJobs.length" class="queue__rows">
      <article
        v-for="job in filteredJobs"
        :key="job.id"
        class="job-row"
        :class="`job-row--${job.state.toLowerCase()}`"
        @click="emit('select', job)"
      >
        <div class="job-row__platform" :class="`job-row__platform--${job.platform.toLowerCase()}`">
          {{ job.platform === 'WECHAT' ? '公' : '小' }}
        </div>
        <div class="job-row__main">
          <div class="job-row__title">
            <strong class="truncate">{{ job.payload.title || '未命名任务' }}</strong>
            <span class="chip" :class="stateTone[job.state]">{{ stateLabel[job.state] || job.state }}</span>
          </div>
          <div class="job-row__meta">
            <span>{{ platformLabel[job.platform] || job.platform }}</span>
            <span>{{ accountName(job) }}</span>
            <span>创建于 {{ fmt(job.created_at) }}</span>
            <span>尝试 {{ details[job.id]?.attempts?.length ?? 0 }}/{{ job.max_attempts }}</span>
          </div>
          <div v-if="latestAttempt(job.id)" class="job-row__progress">
            <Clock3 :size="12" />
            <span>{{ attemptLabel(latestAttempt(job.id)) }}</span>
            <span v-if="latestAttempt(job.id)?.message" class="truncate">· {{ latestAttempt(job.id)?.message }}</span>
          </div>
          <div v-if="job.error_message" class="job-row__issue">
            <ShieldAlert :size="12" />
            <span v-if="job.failure_category">{{ failureLabel[job.failure_category] || job.failure_category }}：</span>
            <span class="truncate">{{ job.error_message }}</span>
          </div>
          <div v-else-if="job.state === 'AWAITING_FINAL_CLICK'" class="job-row__ready">
            <CheckCircle2 :size="12" />草稿已准备完成，等待你在平台后台确认发表
          </div>
        </div>
        <div class="job-row__actions" @click.stop>
          <button v-if="job.state === 'DRAFT'" class="btn btn--sm" :disabled="busy" @click="emit('edit', job)">
            <Pencil :size="12" />编辑
          </button>
          <button v-if="job.state === 'DRAFT'" class="btn btn--primary btn--sm" :disabled="busy" @click="emit('review', job)">
            审核 <ArrowRight :size="12" />
          </button>
          <button v-if="canRetry(job)" class="btn btn--primary btn--sm" :disabled="busy" @click="emit('retry', job)">
            <RotateCcw :size="12" />{{ job.state === 'APPROVED' ? '入队' : '安全重试' }}
          </button>
          <button v-if="job.state === 'NEEDS_REVIEW'" class="btn btn--primary btn--sm" :disabled="busy" @click="emit('requeueReview', job)">
            <RotateCcw :size="12" />确认后重试
          </button>
          <button v-if="job.state === 'AWAITING_FINAL_CLICK'" class="btn btn--primary btn--sm" :disabled="busy" @click="emit('markPublished', job)">
            我已在平台发表
          </button>
          <button v-if="job.state === 'CANCELLED'" class="btn btn--sm" :disabled="busy" @click="emit('recreate', job)">
            重新创建
          </button>
          <button v-if="canDelete(job)" class="btn btn--ghost btn--sm" :disabled="busy" @click="emit('remove', job)">
            <Trash2 :size="12" />删除
          </button>
          <button v-if="canCancel(job)" class="btn btn--ghost btn--sm" :disabled="busy" @click="emit('cancel', job)">
            <X :size="12" />{{ job.state === 'AWAITING_FINAL_CLICK' ? '关闭任务' : '取消' }}
          </button>
        </div>
      </article>
    </div>
    <div v-else class="queue__empty">
      <div class="queue__empty-icon"><FilePlus2 :size="22" /></div>
      <strong>这个视图里还没有发布任务</strong>
      <span>从“新建发布任务”开始，或切换上方筛选条件。</span>
    </div>
  </section>
</template>

<style scoped>
.queue { display: grid; gap: 14px; }
.queue__head { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; }
.queue__head h2 { margin-top: 3px; font-family: var(--font-display); font-size: var(--text-xl); }
.queue__tabs { display: flex; align-items: center; gap: 4px; padding-bottom: 10px; border-bottom: 1px solid var(--line); }
.queue__tab { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: var(--r-full); color: var(--muted); font-size: var(--text-xs); }
.queue__tab:hover { color: var(--ink); background: var(--surface-2); }
.queue__tab.is-on { color: var(--accent-ink); background: var(--accent); }
.queue__tab.is-on .mono { opacity: 0.72; }
.queue__refresh { margin-left: auto; width: 30px; height: 30px; display: grid; place-items: center; border-radius: 8px; color: var(--muted); }
.queue__refresh:hover { background: var(--surface-2); }
.is-spinning { animation: spin 0.9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.queue__rows { display: grid; gap: 8px; }
.job-row { display: grid; grid-template-columns: 38px minmax(0, 1fr) auto; align-items: center; gap: 12px; padding: 14px; border: 1px solid var(--line); border-radius: var(--r-lg); background: var(--surface); cursor: pointer; transition: border-color var(--t-fast), transform var(--t-fast), box-shadow var(--t-fast); }
.job-row:hover { border-color: var(--line-strong); box-shadow: var(--shadow-1); transform: translateY(-1px); }
.job-row__platform { width: 38px; height: 38px; display: grid; place-items: center; border-radius: 11px; font-family: var(--font-display); font-size: var(--text-md); font-weight: 700; }
.job-row__platform--wechat { color: #fff; background: #1b9b58; }
.job-row__platform--xiaohongshu { color: #fff; background: #d83a42; }
.job-row__main { display: grid; gap: 4px; min-width: 0; }
.job-row__title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.job-row__title strong { font-size: var(--text-sm); }
.job-row__meta { display: flex; flex-wrap: wrap; gap: 4px 12px; color: var(--muted); font-size: var(--text-2xs); }
.job-row__progress, .job-row__issue, .job-row__ready { display: flex; align-items: center; gap: 5px; font-size: var(--text-2xs); }
.job-row__progress { color: var(--info); }
.job-row__issue { color: var(--bad); }
.job-row__ready { color: var(--ok); }
.job-row__actions { display: flex; align-items: flex-start; justify-content: flex-end; flex-wrap: wrap; gap: 6px; max-width: 300px; }
.queue__empty { display: grid; justify-items: center; gap: 6px; padding: 54px 20px; border: 1px dashed var(--line-strong); border-radius: var(--r-lg); color: var(--muted); text-align: center; }
.queue__empty-icon { width: 46px; height: 46px; display: grid; place-items: center; border-radius: 14px; color: var(--accent); background: var(--accent-soft); margin-bottom: 4px; }
.queue__empty strong { color: var(--ink); }
@media (max-width: 980px) { .job-row { grid-template-columns: 38px 1fr; } .job-row__actions { grid-column: 2; max-width: none; justify-content: flex-start; } }
</style>