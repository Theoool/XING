<script setup lang="ts">
import { computed } from 'vue'

import type { PlatformAccount, PublishJob, PublishJobDetail } from '@/api/publishing'
import BaseTabs from '@/components/BaseTabs.vue'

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
/* BaseTabs 的 items：key 作 value，label 上带计数。 */
const filterItems = computed(() => filters.map((item) => ({ value: item.key, label: item.label, count: counts.value[item.key] })))
function setFilter(value: string) {
  const hit = filters.find((item) => item.key === value)
  if (hit) emit('update:filter', hit.key)
}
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

/** 状态词 → 6px 墨点：待你落笔（空心环）/ 失败（绛红）/ 已发布（苔绿）/ 其余无点。 */
function smClass(state: string): 'todo' | 'wait' | 'ok' | 'bad' | 'neutral' {
  if (state === 'DRAFT' || state === 'AWAITING_FINAL_CLICK' || state === 'NEEDS_REVIEW') return 'todo'
  if (state === 'PUBLISHED') return 'ok'
  if (['FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED'].includes(state)) return 'bad'
  return 'neutral'
}

</script>

<template>
  <section class="queue">
    <BaseTabs
      :model-value="filter"
      :items="filterItems"
      aria-label="发布任务筛选"
      @update:model-value="setFilter"
    >
      <template #right>
        <div class="tabs-right">
          <span class="keys-hint">关闭页面后任务仍在排字房运行</span>
          <button class="btn btn--text btn--sm" :disabled="loading" @click="emit('refresh')">
            {{ loading ? '刷新中…' : '刷新' }}
          </button>
        </div>
      </template>
    </BaseTabs>

    <div v-if="filteredJobs.length" class="sheet-block">
      <div class="ledger">
        <div class="ledger-head lg-pubx"><span>资产</span><span>平台 / 账号</span><span>状态</span><span>时间</span><span /></div>
        <div
          v-for="job in filteredJobs"
          :key="job.id"
          class="ledger-row lg-pubx"
          :data-row-id="job.id"
          tabindex="0"
          @click="emit('select', job)"
          @keydown.enter="emit('select', job)"
        >
          <div class="row-main">
            <div class="entry-title clamp-2">{{ job.payload.title || '未命名任务' }}</div>
            <div v-if="latestAttempt(job.id)" class="entry-meta">
              <span>{{ attemptLabel(latestAttempt(job.id)) }}</span>
              <template v-if="latestAttempt(job.id)?.message">
                <span class="sep">·</span>
                <span class="ellip">{{ latestAttempt(job.id)?.message }}</span>
              </template>
            </div>
            <div v-if="job.error_message" class="entry-meta" style="color: var(--claret)">
              <span v-if="job.failure_category">{{ failureLabel[job.failure_category] || job.failure_category }}：</span>
              <span class="ellip">{{ job.error_message }}</span>
            </div>
            <div v-else-if="job.state === 'AWAITING_FINAL_CLICK'" class="entry-meta">
              <span>草稿已准备完成，等待你在平台后台确认发表</span>
            </div>
          </div>

          <div class="cell-13">
            <div>{{ platformLabel[job.platform] || job.platform }}</div>
            <div class="entry-meta">{{ accountName(job) }}</div>
          </div>

          <span class="sm" :class="`sm--${smClass(job.state)}`"><i />{{ stateLabel[job.state] || job.state }}</span>
          <span class="cell-time">{{ fmt(job.created_at) }}</span>

          <div class="row-action" @click.stop>
            <template v-if="job.state === 'DRAFT'">
              <button class="btn btn--inline" :disabled="busy" @click="emit('review', job)">审核提交</button>
              <button class="btn btn--text btn--sm" :disabled="busy" @click="emit('edit', job)">编辑</button>
            </template>
            <button v-else-if="canRetry(job)" class="btn btn--inline" :disabled="busy" @click="emit('retry', job)">
              {{ job.state === 'APPROVED' ? '入队' : '重试' }}
            </button>
            <button v-else-if="job.state === 'NEEDS_REVIEW'" class="btn btn--inline" :disabled="busy" @click="emit('requeueReview', job)">
              确认后重试
            </button>
            <button v-else-if="job.state === 'AWAITING_FINAL_CLICK'" class="btn btn--inline" :disabled="busy" @click="emit('markPublished', job)">
              我已在平台发表
            </button>
            <button v-else-if="job.state === 'CANCELLED'" class="btn btn--inline" :disabled="busy" @click="emit('recreate', job)">
              重新创建
            </button>
            <button v-if="canDelete(job)" class="btn btn--text btn--sm" :disabled="busy" @click="emit('remove', job)">删除</button>
            <button
              v-if="canCancel(job) && job.state !== 'CANCELLED'"
              class="btn btn--text btn--sm"
              :disabled="busy"
              @click="emit('cancel', job)"
            >
              {{ job.state === 'AWAITING_FINAL_CLICK' ? '关闭任务' : '取消' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="empty-manuscript">
      <h3>这个视图里还没有发布任务</h3>
      <p>从「新建发布」开始，或切换上方筛选条件；已完成与失败的任务会一直留在这里，方便回看。</p>
    </div>
  </section>
</template>

<style scoped>
.queue { min-width: 0; }
.lg-pubx { grid-template-columns: minmax(0, 1fr) 132px 116px 92px auto; column-gap: var(--s4); }
</style>
