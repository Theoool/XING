<script setup lang="ts">
import { computed } from 'vue'
import { CheckCircle2, FileText, History, Pencil, RotateCcw, ShieldAlert, Trash2, X } from 'lucide-vue-next'
import BaseModal from '@/components/BaseModal.vue'
import ArticleReader from '@/components/article/ArticleReader.vue'
import CollectionJobManager from '@/components/publication/CollectionJobManager.vue'
import type {
  CollectionJob,
  PlatformAccount,
  PublishJob,
  PublishJobDetail,
} from '@/api/publishing'

const props = defineProps<{
  open: boolean
  workspaceId: string
  job: PublishJob | null
  detail: PublishJobDetail | null
  collections: CollectionJob[]
  account: PlatformAccount | null
  busy: boolean
}>()
const emit = defineEmits<{
  close: []
  review: [job: PublishJob]
  retry: [job: PublishJob]
  cancel: [job: PublishJob]
  markPublished: [job: PublishJob]
  requeueReview: [job: PublishJob]
  edit: [job: PublishJob]
  remove: [job: PublishJob]
  collectionsChanged: []
}>()

const platformLabel: Record<string, string> = { WECHAT: '公众号', XIAOHONGSHU: '小红书' }
const stateLabel: Record<string, string> = {
  DRAFT: '待审核', APPROVED: '已审批', QUEUED: '排队中', PREPARING: '准备草稿',
  AWAITING_FINAL_CLICK: '待人工发布', PUBLISHED: '已发布', FAILED: '执行失败',
  AUTH_REQUIRED: '需要登录', LAYOUT_CHANGED: '页面改版', NEEDS_REVIEW: '人工检查', CANCELLED: '已取消',
}
const stateTone: Record<string, string> = {
  APPROVED: 'chip--info', QUEUED: 'chip--info', PREPARING: 'chip--info',
  AWAITING_FINAL_CLICK: 'chip--warn', PUBLISHED: 'chip--ok', FAILED: 'chip--bad',
  AUTH_REQUIRED: 'chip--warn', LAYOUT_CHANGED: 'chip--warn', NEEDS_REVIEW: 'chip--warn',
}
const failureLabel: Record<string, string> = {
  AUTH: '登录失效', CONTENT: '内容冲突', PLATFORM_LAYOUT: '页面改版',
  TRANSIENT: '临时失败', AMBIGUOUS: '结果不明确', DEVICE: '设备环境', CONFIG: '配置版本',
}
const phaseLabel: Record<string, string> = {
  CLAIMED: '已领取', PREFLIGHT: '检查登录态', OPENING_EDITOR: '打开编辑器',
  FILLING: '填写内容', SAVING_DRAFT: '保存草稿', VERIFYING: '核对列表', DONE: '完成',
}
const title = computed(() => String(props.job?.payload.title ?? ''))
const body = computed(() => String(props.job?.payload.body ?? ''))
const attempts = computed(() => props.detail?.attempts ?? [])

function fmt(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString('zh-CN') : '—'
}
function attemptLabel(attempt: (typeof attempts.value)[number]): string {
  if (attempt.phase === 'DONE') return attempt.outcome === 'PREPARED' ? '准备完成' : '执行失败'
  return phaseLabel[attempt.phase || ''] || attempt.phase || '等待执行'
}

function canRetry(job: PublishJob): boolean {
  return job.state === 'APPROVED' || (['FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED'].includes(job.state) && job.retryable)
}
function canCancel(job: PublishJob): boolean {
  return ['DRAFT', 'APPROVED', 'QUEUED', 'AWAITING_FINAL_CLICK', 'FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED', 'NEEDS_REVIEW'].includes(job.state)
}
function canDelete(job: PublishJob): boolean {
  return ['DRAFT', 'CANCELLED', 'FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED', 'NEEDS_REVIEW'].includes(job.state)
}
</script>

<template>
  <BaseModal
    :open="open"
    :title="title || '发布任务详情'"
    :subtitle="job ? `${platformLabel[job.platform] || job.platform} · ${account?.display_name || '未知账号'}` : ''"
    :width="820"
    @close="emit('close')"
  >
    <div v-if="job" class="detail">
      <div class="detail__topline">
        <span class="chip" :class="stateTone[job.state]">{{ stateLabel[job.state] || job.state }}</span>
        <code class="mono muted">{{ job.id }}</code>
        <span class="muted">v{{ job.content_version_number }}</span>
        <span v-if="job.submit_policy === 'MANUAL_FINAL'" class="chip">人工最终发表</span>
      </div>

      <section class="detail__section detail__section--snapshot">
        <div class="detail__section-head">
          <div class="detail__section-title"><FileText :size="14" /> 成稿预览</div>
          <span class="detail__hash mono muted">payload {{ job.payload_hash.slice(0, 12) }}</span>
        </div>
        <ArticleReader
          v-if="body.trim()"
          :workspace-id="workspaceId"
          :content-id="job.content_id"
          :version-number="job.content_version_number"
          :title="title"
          :body="body"
          density="compact"
          show-meta
          drop-leading-title
        />
        <div v-else class="detail__empty">这篇成稿还没有正文。</div>
      </section>

      <section v-if="job.error_message || job.failure_category" class="detail__issue">
        <ShieldAlert :size="15" />
        <div>
          <strong>{{ failureLabel[job.failure_category || ''] || job.failure_category || '执行异常' }}</strong>
          <span>{{ job.error_message }}</span>
        </div>
        <span v-if="job.retryable" class="chip chip--warn">可安全重试</span>
        <span v-else class="chip chip--bad">需要人工处理</span>
      </section>

      <section class="detail__section">
        <div class="detail__section-title"><History :size="14" /> 执行尝试</div>
        <div v-if="attempts.length" class="timeline">
          <div v-for="attempt in attempts" :key="attempt.id" class="timeline__item">
            <span class="timeline__index">{{ attempt.attempt_number }}</span>
            <div class="timeline__main">
              <strong>{{ attemptLabel(attempt) }}</strong>
              <span class="muted">{{ fmt(attempt.started_at) }} · fence {{ attempt.fencing_token }} · {{ attempt.status }}</span>
              <span v-if="attempt.message">{{ attempt.message }}</span>
              <span v-if="attempt.error" class="detail__attempt-error">{{ attempt.error.code }} · {{ attempt.error.message }}</span>
            </div>
          </div>
        </div>
        <div v-else class="detail__empty">还没有 Worker 领取过这个任务。</div>
      </section>

      <section class="detail__section">
        <CollectionJobManager
          :key="job.id"
          :workspace-id="workspaceId"
          :job="job"
          :collections="collections"
          :busy="busy"
          @changed="emit('collectionsChanged')"
        />
      </section>

      <div class="detail__meta">
        <span>审批：{{ fmt(job.approved_at) }}</span>
        <span>入队：{{ fmt(job.enqueued_at) }}</span>
        <span>准备完成：{{ fmt(job.prepared_at) }}</span>
        <span>创建：{{ fmt(job.created_at) }}</span>
      </div>
    </div>

    <template #footer>
      <button class="btn" @click="emit('close')">关闭</button>
      <button v-if="job?.state === 'DRAFT'" class="btn" :disabled="busy" @click="emit('edit', job)">
        <Pencil :size="13" />编辑
      </button>
      <button v-if="job && canDelete(job)" class="btn btn--ghost" :disabled="busy" @click="emit('remove', job)">
        <Trash2 :size="13" />删除任务
      </button>
      <button v-if="job?.state === 'DRAFT'" class="btn btn--primary" :disabled="busy" @click="emit('review', job)">
        审核内容
      </button>
      <button v-if="job && canRetry(job)" class="btn btn--primary" :disabled="busy" @click="emit('retry', job)">
        <RotateCcw :size="13" />{{ job.state === 'APPROVED' ? '加入队列' : '安全重试' }}
      </button>
      <button v-if="job?.state === 'NEEDS_REVIEW'" class="btn btn--primary" :disabled="busy" @click="emit('requeueReview', job)">
        <RotateCcw :size="13" />人工确认后重试
      </button>
      <button v-if="job?.state === 'AWAITING_FINAL_CLICK'" class="btn btn--primary" :disabled="busy" @click="emit('markPublished', job)">
        <CheckCircle2 :size="13" />我已在平台发表
      </button>
      <button v-if="job && canCancel(job)" class="btn btn--ghost" :disabled="busy" @click="emit('cancel', job)">
        <X :size="13" />{{ job.state === 'AWAITING_FINAL_CLICK' ? '关闭任务' : '取消任务' }}
      </button>
    </template>
  </BaseModal>
</template>

<style scoped>
.detail { display: grid; gap: var(--s4); max-height: 68vh; overflow: auto; padding-right: var(--s1); }
.detail__topline { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2); }
.detail__section { display: grid; gap: var(--s2); padding: var(--s3); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.detail__section-head { display: flex; align-items: center; justify-content: space-between; gap: var(--s2-5); }
.detail__section-title { display: flex; align-items: center; gap: var(--s1-5); color: var(--ink-3); font-size: var(--text-caption); font-weight: var(--fw-semibold); }
.detail__section h3 { margin: var(--s-half) 0; font-family: var(--font-display); font-size: var(--text-lead); }
.detail__hash { font-size: var(--text-label); }
.detail__issue { display: flex; align-items: flex-start; gap: var(--s2-5); padding: var(--s3) var(--s3); border-radius: var(--r-md); color: var(--bad); background: var(--bad-soft); }
.detail__issue div { display: grid; gap: var(--s-half); flex: 1; font-size: var(--text-caption); }
.detail__issue strong { font-size: var(--text-body-sm); }
.timeline { display: grid; gap: var(--s2-5); }
.timeline__item { display: grid; grid-template-columns: 24px minmax(0, 1fr); gap: var(--s2-5); }
.timeline__index { width: 24px; height: 24px; display: grid; place-items: center; border-radius: 50%; background: var(--surface-3); color: var(--ink-3); font-family: var(--font-mono); font-size: var(--text-label); }
.timeline__main { display: grid; gap: var(--s-half); min-width: 0; font-size: var(--text-label); }
.timeline__main strong { font-size: var(--text-caption); }
.detail__attempt-error { color: var(--bad); }
.detail__empty { padding: var(--s4); border: 1px dashed var(--line-strong); border-radius: var(--r-md); color: var(--muted); font-size: var(--text-caption); text-align: center; }
.detail__meta { display: flex; flex-wrap: wrap; gap: var(--s1-5) var(--s3-5); padding-top: var(--s1); color: var(--muted); font-size: var(--text-label); }
</style>