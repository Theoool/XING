<script setup lang="ts">
import { useAppStore } from '@/stores/app'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowUpRight, Bot, CheckCircle2, FilePlus2, RotateCcw, X } from 'lucide-vue-next'

import { getAsset } from '@/api'
import {
  approvePublishJob,
  cancelPublishJob,
  createPublishJob,
  enqueuePublishJob,
  listPlatformAccounts,
  listPublishJobs,
  markPublishJobPublished,
  requeuePublishJobAfterReview,
  type PlatformAccount,
  type PublishJob,
} from '@/api/publishing'
import { errorMessage } from '@/api/client'
import BaseSelect from '@/components/BaseSelect.vue'
import { buildWechatSnapshot } from '@/lib/wechatSnapshot'
import PublishApprovalModal from '@/components/publication/PublishApprovalModal.vue'

interface WorkerStatus {
  available: boolean
  running: boolean
  paired: boolean
}

const app = useAppStore()
const props = defineProps<{ workspaceId: string; contentId: string }>()
const emit = defineEmits<{ changed: [] }>()
const router = useRouter()

const accounts = ref<PlatformAccount[]>([])
const jobs = ref<PublishJob[]>([])
const accountId = ref('')
const worker = ref<WorkerStatus | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const approvalJob = ref<PublishJob | null>(null)
const approvalSaving = ref(false)
let unsubscribe: (() => void) | null = null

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
const selectedAccount = computed(() => accounts.value.find((row) => row.id === accountId.value) ?? null)
/* 账号下拉：一行把显示名 / 平台 / Profile 说清，BaseSelect 的选项就在这里拼。 */
const accountOptions = computed(() =>
  accounts.value.map((account) => ({
    value: account.id,
    label: `${account.display_name} · ${platformLabel[account.platform] ?? account.platform} · ${account.profile_key}`,
  })),
)

async function refreshWorker() {
  const bridge = window.xing?.browserWorker
  if (!bridge) return
  try {
    const status = (await bridge.status()) as WorkerStatus
    worker.value = status
  } catch {
    worker.value = null
  }
}

async function load() {
  if (!props.workspaceId || !props.contentId) return
  loading.value = true
  error.value = null
  try {
    const [accountRows, jobRows] = await Promise.all([
      listPlatformAccounts(props.workspaceId),
      listPublishJobs(props.workspaceId, props.contentId),
    ])
    const usableAccounts = accountRows.filter((row) => row.status !== 'DISABLED')
    accounts.value = usableAccounts
    jobs.value = jobRows
    if (!accountId.value || !usableAccounts.some((row) => row.id === accountId.value)) {
      accountId.value = usableAccounts[0]?.id ?? ''
    }
    await refreshWorker()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function createTask() {
  if (!accountId.value || !selectedAccount.value) return
  busy.value = true
  error.value = null
  try {
    const account = selectedAccount.value
    const detail = await getAsset(props.workspaceId, props.contentId)
    const title = detail.title
    const body = (detail.current_version?.body ?? detail.summary ?? '').trim()
    let html: string | undefined
    if (account.platform === 'WECHAT' && body) {
      const snapshot = await buildWechatSnapshot({
        workspaceId: props.workspaceId,
        contentId: props.contentId,
        versionNumber: detail.current_version_number || 1,
        title,
        summary: detail.summary,
        body,
      })
      html = snapshot.html
    }
    const job = await createPublishJob(props.workspaceId, props.contentId, {
      platform_account_id: account.id,
      ...(title ? { title } : {}),
      ...(body ? { body } : {}),
      ...(html ? { html } : {}),
    })
    approvalJob.value = job
    jobs.value = [job, ...jobs.value.filter((row) => row.id !== job.id)]
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

async function confirmApproval() {
  if (!approvalJob.value) return
  approvalSaving.value = true
  try {
    await approvePublishJob(props.workspaceId, approvalJob.value.id)
    await enqueuePublishJob(props.workspaceId, approvalJob.value.id)
    approvalJob.value = null
    notice.value = '内容已批准并入队，可在发布中心查看执行进度'
    if (window.xing?.browserWorker && worker.value?.paired && !worker.value.running) {
      await window.xing.browserWorker.start().catch(() => undefined)
      await refreshWorker()
    }
    await load()
    emit('changed')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    approvalSaving.value = false
  }
}

async function retry(job: PublishJob) {
  busy.value = true
  try {
    await enqueuePublishJob(props.workspaceId, job.id)
    notice.value = '任务已进入安全重试队列'
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

async function cancel(job: PublishJob) {
  busy.value = true
  try {
    await cancelPublishJob(props.workspaceId, job.id)
    notice.value = job.state === 'AWAITING_FINAL_CLICK' ? '任务已关闭，平台草稿保留' : '任务已取消'
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

async function requeueReview(job: PublishJob) {
  const ok = await app.confirm({
    title: '重新入队',
    body: '请确认已检查平台编辑器或草稿，且不存在重复内容。确认后重新执行？',
    confirmText: '重新执行',
  })
  if (!ok) return
  busy.value = true
  try {
    await requeuePublishJobAfterReview(props.workspaceId, job.id)
    notice.value = '任务已重新入队'
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

async function markPublished(job: PublishJob) {
  busy.value = true
  try {
    await markPublishJobPublished(props.workspaceId, job.id)
    notice.value = job.platform === 'WECHAT' ? '已登记发布并安排 1H / 24H / 72H / 7D 采样' : '已登记人工发布'
    await load()
    emit('changed')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

function canRetry(job: PublishJob): boolean {
  return job.state === 'APPROVED' || (['FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED'].includes(job.state) && job.retryable)
}

watch(() => [props.workspaceId, props.contentId], load, { immediate: true })
onMounted(() => {
  unsubscribe = window.xing?.browserWorker?.onEvent((payload) => {
    if (payload.type === 'status' && payload.status && typeof payload.status === 'object') {
      worker.value = payload.status as WorkerStatus
    }
    if (payload.type === 'event') {
      const event = payload.event as Record<string, unknown> | undefined
      if (event && String(event.event).startsWith('job.')) void load()
    }
  }) ?? null
})
onBeforeUnmount(() => unsubscribe?.())
</script>

<template>
  <section class="quick-pub">
    <header class="quick-pub__head">
      <div>
        <span class="eyebrow">Distribute</span>
        <h3>发布此内容</h3>
        <p>只准备平台草稿，最终发表由你在平台后台确认。</p>
      </div>
      <div class="row gap-2">
        <span v-if="worker" class="chip" :class="worker.running ? 'chip--ok' : ''">
          <Bot :size="12" />{{ worker.running ? 'Worker 在线' : 'Worker 离线' }}
        </span>
        <button class="btn btn--ghost btn--sm" @click="router.push('/publishing')">
          发布中心 <ArrowUpRight :size="12" />
        </button>
      </div>
    </header>

    <div v-if="error" class="quick-pub__banner quick-pub__banner--bad">{{ error }}</div>
    <div v-else-if="notice" class="quick-pub__banner">{{ notice }}</div>

    <div v-if="accounts.length" class="quick-pub__composer">
      <BaseSelect v-model="accountId" :options="accountOptions" width="100%" aria-label="平台账号" />
      <button class="btn btn--primary" :disabled="busy || !selectedAccount" @click="createTask">
        <FilePlus2 :size="14" />创建任务并审核
      </button>
    </div>
    <div v-else class="quick-pub__setup">
      <span>还没有可用的平台账号。</span>
      <button class="btn btn--sm" @click="router.push('/publishing')">前往发布中心配对设备</button>
    </div>

    <div v-if="jobs.length" class="quick-pub__jobs">
      <div v-for="job in jobs.slice(0, 4)" :key="job.id" class="quick-job">
        <div class="quick-job__main">
          <div class="row gap-2">
            <strong class="truncate">{{ job.payload.title || '未命名任务' }}</strong>
            <span class="chip" :class="stateTone[job.state]">{{ stateLabel[job.state] || job.state }}</span>
          </div>
          <span class="muted">
            {{ platformLabel[job.platform] }} · 尝试 {{ job.max_attempts }} 次上限
            <template v-if="job.error_message"> · {{ job.error_message }}</template>
          </span>
        </div>
        <div class="row gap-2">
          <button v-if="job.state === 'DRAFT'" class="btn btn--primary btn--sm" :disabled="busy" @click="approvalJob = job">审核</button>
          <button v-if="canRetry(job)" class="btn btn--primary btn--sm" :disabled="busy" @click="retry(job)">
            <RotateCcw :size="12" />{{ job.state === 'APPROVED' ? '入队' : '重试' }}
          </button>
          <button v-if="job.state === 'NEEDS_REVIEW'" class="btn btn--primary btn--sm" :disabled="busy" @click="requeueReview(job)">
            <RotateCcw :size="12" />确认后重试
          </button>
          <button v-if="job.state === 'AWAITING_FINAL_CLICK'" class="btn btn--primary btn--sm" :disabled="busy" @click="markPublished(job)">
            <CheckCircle2 :size="12" />已发表
          </button>
          <button v-if="!['PREPARING', 'PUBLISHED', 'CANCELLED'].includes(job.state)" class="btn btn--ghost btn--sm" :disabled="busy" @click="cancel(job)">
            <X :size="12" />{{ job.state === 'AWAITING_FINAL_CLICK' ? '关闭' : '取消' }}
          </button>
          <button class="btn btn--ghost btn--sm" @click="router.push({ path: '/publishing', query: { job: job.id } })">详情</button>
        </div>
      </div>
    </div>
    <div v-else class="quick-pub__empty">这篇内容还没有发布任务。</div>

    <PublishApprovalModal
      :open="Boolean(approvalJob)"
      :workspace-id="workspaceId"
      :job="approvalJob"
      :saving="approvalSaving"
      @close="approvalJob = null"
      @confirm="confirmApproval"
    />
  </section>
</template>

<style scoped>
.quick-pub { display: grid; gap: var(--s3); padding: var(--s4); border: 1px solid var(--line); border-radius: var(--r-lg); background: linear-gradient(145deg, var(--surface), color-mix(in srgb, var(--surface) 88%, var(--accent-soft))); }
.quick-pub__head { display: flex; justify-content: space-between; align-items: flex-start; gap: var(--s3); }
.quick-pub__head h3 { margin: var(--s1) 0; font-family: var(--font-display); font-size: var(--text-lead); }
.quick-pub__head p { color: var(--muted); font-size: var(--text-caption); }
.quick-pub__banner { padding: var(--s2-5) var(--s3); border-radius: var(--r-md); background: var(--surface-2); font-size: var(--text-caption); }
.quick-pub__banner--bad { color: var(--bad); background: var(--bad-soft); }
.quick-pub__composer { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--s2); }
.quick-pub__setup { display: flex; justify-content: space-between; align-items: center; gap: var(--s2-5); padding: var(--s2-5) var(--s3); border: 1px dashed var(--line-strong); border-radius: var(--r-md); color: var(--muted); font-size: var(--text-caption); }
.quick-pub__jobs { display: grid; gap: var(--s2); }
.quick-job { display: flex; justify-content: space-between; align-items: center; gap: var(--s3); padding: var(--s2-5) var(--s3); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.quick-job__main { display: grid; gap: var(--s1); min-width: 0; }
.quick-job__main span { font-size: var(--text-label); }
.quick-pub__empty { padding: var(--s4); border: 1px dashed var(--line-strong); border-radius: var(--r-md); color: var(--muted); text-align: center; font-size: var(--text-caption); }
@media (width <= 760px) { .quick-pub__composer, .quick-job { grid-template-columns: 1fr; } .quick-job { align-items: flex-start; } .quick-pub__composer { display: grid; } }
</style>