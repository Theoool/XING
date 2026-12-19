<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { CheckCircle2, CircleAlert, Clock3, Plus, RefreshCw, Radio } from 'lucide-vue-next'

import { listAssets } from '@/api'
import { errorMessage } from '@/api/client'
import {
  approvePublishJob,
  cancelPublishJob,
  createPublishJob,
  deletePublishJob,
  enqueuePublishJob,
  getPublishJobDetail,
  listBrowserDevices,
  listPlatformAccounts,
  listPublishJobCollections,
  listPublishJobs,
  markPublishJobPublished,
  requeuePublishJobAfterReview,
  updatePublishJob,
  type BrowserDevice,
  type CollectionJob,
  type PlatformAccount,
  type PublishJob,
  type PublishJobDetail,
  type PublishJobUpdateInput,
} from '@/api/publishing'
import type { Asset } from '@/api/types'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import PageHead from '@/components/PageHead.vue'
import CreatePublishJobModal from '@/components/publication/CreatePublishJobModal.vue'
import EditPublishJobModal from '@/components/publication/EditPublishJobModal.vue'
import PublishApprovalModal from '@/components/publication/PublishApprovalModal.vue'
import PublishJobDetailModal from '@/components/publication/PublishJobDetailModal.vue'
import PublishingQueue from '@/components/publication/PublishingQueue.vue'
import PublishingSetupPanel from '@/components/publication/PublishingSetupPanel.vue'
import { buildWechatSnapshot } from '@/lib/wechatSnapshot'
import { useAppStore } from '@/stores/app'

type QueueFilter = 'all' | 'active' | 'awaiting' | 'published' | 'issues'
interface WorkerStatus {
  available: boolean
  version: string | null
  running: boolean
  pid: number | null
  paired: boolean
  lastError: string | null
}

const app = useAppStore()
const route = useRoute()
const workspaceId = computed(() => app.currentWorkspaceId)
const devices = ref<BrowserDevice[]>([])
const accounts = ref<PlatformAccount[]>([])
const jobs = ref<PublishJob[]>([])
const assets = ref<Asset[]>([])
const details = ref<Record<string, PublishJobDetail>>({})
const collectionMap = ref<Record<string, CollectionJob[]>>({})
const worker = ref<WorkerStatus | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const queueFilter = ref<QueueFilter>('all')
const createOpen = ref(false)
const approvalJob = ref<PublishJob | null>(null)
const approvalSaving = ref(false)
const detailJob = ref<PublishJob | null>(null)
const detailLoading = ref(false)
const editJob = ref<PublishJob | null>(null)
const editSaving = ref(false)
const editError = ref<string | null>(null)
const removeTarget = ref<PublishJob | null>(null)
let pollTimer: ReturnType<typeof setTimeout> | null = null
let unsubscribeWorker: (() => void) | null = null

const activeAccounts = computed(() =>
  accounts.value.filter(
    (account) =>
      account.status !== 'DISABLED' &&
      devices.value.some((device) => device.id === account.device_id && device.status === 'ACTIVE'),
  ),
)
const stats = computed(() => ({
  activeDevices: devices.value.filter((device) => device.status === 'ACTIVE').length,
  preparing: jobs.value.filter((job) => ['QUEUED', 'PREPARING'].includes(job.state)).length,
  awaiting: jobs.value.filter((job) => job.state === 'AWAITING_FINAL_CLICK').length,
  issues: jobs.value.filter((job) =>
    ['FAILED', 'AUTH_REQUIRED', 'LAYOUT_CHANGED', 'NEEDS_REVIEW'].includes(job.state),
  ).length,
  published: jobs.value.filter((job) => job.state === 'PUBLISHED').length,
}))
const detail = computed(() => (detailJob.value ? details.value[detailJob.value.id] ?? null : null))
const detailCollections = computed(() => (detailJob.value ? collectionMap.value[detailJob.value.id] ?? [] : []))
const detailAccount = computed(() =>
  detailJob.value ? accounts.value.find((row) => row.id === detailJob.value?.platform_account_id) ?? null : null,
)
const removeBody = computed(() => {
  const job = removeTarget.value
  if (!job) return ''
  const label = job.payload.title || '未命名任务'
  if (job.state === 'DRAFT') {
    return `将删除「${label}」这条待审核发布任务，平台不会收到任何内容，删除后不能恢复。`
  }
  return `将删除「${label}」这条已结束的发布任务记录，删除后不能恢复；平台已发布的内容不受影响。`
})

function openFromQuery() {
  const id = typeof route.query.job === 'string' ? route.query.job : ''
  if (!id) return
  const job = jobs.value.find((row) => row.id === id)
  if (job) void openDetail(job)
}

function clearPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function refreshWorkerStatus() {
  const bridge = window.xing?.browserWorker
  if (!bridge) {
    worker.value = null
    return
  }
  try {
    worker.value = (await bridge.status()) as WorkerStatus
  } catch {
    worker.value = null
  }
}

async function loadJobDetails(rows: PublishJob[]) {
  const targets = rows.slice(0, 12)
  if (!workspaceId.value || !targets.length) {
    details.value = {}
    return
  }
  const entries = await Promise.all(
    targets.map(async (job) => [job.id, await getPublishJobDetail(workspaceId.value, job.id)] as const),
  )
  details.value = Object.fromEntries(entries)
  if (detailJob.value) {
    const active = targets.find((row) => row.id === detailJob.value?.id)
    if (active) detailJob.value = active
  }
}

async function refreshJobs() {
  if (!workspaceId.value) return
  clearPoll()
  jobs.value = await listPublishJobs(workspaceId.value)
  await loadJobDetails(jobs.value)
  if (jobs.value.some((job) => ['QUEUED', 'PREPARING'].includes(job.state))) {
    pollTimer = setTimeout(() => void refreshJobs().catch(() => undefined), 2400)
  }
  if (detailJob.value) await loadDetailCollections(detailJob.value.id)
}

async function loadAll() {
  if (!workspaceId.value) return
  loading.value = true
  error.value = null
  try {
    const [deviceRows, accountRows, jobRows, assetRows] = await Promise.all([
      listBrowserDevices(workspaceId.value),
      listPlatformAccounts(workspaceId.value),
      listPublishJobs(workspaceId.value),
      listAssets(workspaceId.value, { status: 'READY', limit: 100 }),
    ])
    devices.value = deviceRows
    accounts.value = accountRows
    jobs.value = jobRows
    assets.value = assetRows
    await loadJobDetails(jobRows)
    await refreshWorkerStatus()
    clearPoll()
    if (jobRows.some((job) => ['QUEUED', 'PREPARING'].includes(job.state))) {
      pollTimer = setTimeout(() => void refreshJobs().catch(() => undefined), 2400)
    }
    openFromQuery()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function loadDetailCollections(jobId: string) {
  if (!workspaceId.value) return
  try {
    const rows = await listPublishJobCollections(workspaceId.value, jobId)
    collectionMap.value = { ...collectionMap.value, [jobId]: rows }
  } catch {
    collectionMap.value = { ...collectionMap.value, [jobId]: [] }
  }
}

async function openDetail(job: PublishJob) {
  detailJob.value = job
  detailLoading.value = true
  error.value = null
  try {
    const [jobDetail, rows] = await Promise.all([
      getPublishJobDetail(workspaceId.value, job.id),
      listPublishJobCollections(workspaceId.value, job.id),
    ])
    details.value = { ...details.value, [job.id]: jobDetail }
    collectionMap.value = { ...collectionMap.value, [job.id]: rows }
    detailJob.value = jobDetail
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    detailLoading.value = false
  }
}

function requestCreate() {
  if (!activeAccounts.value.length) {
    error.value = '请先在右侧完成设备配对，并为当前活动设备绑定平台账号'
    return
  }
  if (!assets.value.length) {
    error.value = '当前工作区还没有 READY 成稿'
    return
  }
  createOpen.value = true
}

async function afterJobCreated(job: PublishJob) {
  jobs.value = [job, ...jobs.value.filter((row) => row.id !== job.id)]
  approvalJob.value = job
  notice.value = '任务已创建，请审核内容后入队'
  await refreshJobs()
}

async function confirmApproval() {
  if (!approvalJob.value) return
  approvalSaving.value = true
  error.value = null
  try {
    await approvePublishJob(workspaceId.value, approvalJob.value.id)
    await enqueuePublishJob(workspaceId.value, approvalJob.value.id)
    approvalJob.value = null
    notice.value = '内容已批准并加入本机队列'
    if (window.xing?.browserWorker && !worker.value?.running && worker.value?.paired) {
      window.xing.browserWorker.start().then((status) => (worker.value = status as WorkerStatus)).catch(() => undefined)
    }
    await refreshJobs()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    approvalSaving.value = false
  }
}

function openReview(job: PublishJob) {
  detailJob.value = null
  approvalJob.value = job
}

async function recreateJob(job: PublishJob) {
  busy.value = true
  error.value = null
  try {
    const title = String(job.payload.title ?? '')
    const body = String(job.payload.body ?? '')
    let html: string | undefined
    if (job.platform === 'WECHAT' && workspaceId.value) {
      const snapshot = await buildWechatSnapshot({
        workspaceId: workspaceId.value,
        contentId: job.content_id,
        versionNumber: job.content_version_number,
        title,
        summary: assets.value.find((row) => row.id === job.content_id)?.summary ?? null,
        body,
      })
      html = snapshot.html
    }
    const created = await createPublishJob(workspaceId.value, job.content_id, {
      platform_account_id: job.platform_account_id,
      title,
      body,
      ...(html ? { html } : {}),
    })
    approvalJob.value = created
    notice.value = '已根据原任务重新创建，请再次审核内容'
    await refreshJobs()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

function openEditJob(job: PublishJob) {
  if (job.state !== 'DRAFT') return
  if (detailJob.value?.id === job.id) detailJob.value = null
  editError.value = null
  editJob.value = job
}

function closeEditJob() {
  if (editSaving.value) return
  editError.value = null
  editJob.value = null
}

async function saveEditedJob(payload: PublishJobUpdateInput) {
  if (!editJob.value || editSaving.value || !workspaceId.value) return
  editSaving.value = true
  editError.value = null
  error.value = null
  try {
    const job = editJob.value
    const accountId = payload.platform_account_id ?? job.platform_account_id
    const targetPlatform = accounts.value.find((row) => row.id === accountId)?.platform ?? job.platform
    const nextPayload: PublishJobUpdateInput = { ...payload }
    if (targetPlatform === 'WECHAT') {
      const snapshot = await buildWechatSnapshot({
        workspaceId: workspaceId.value,
        contentId: job.content_id,
        versionNumber: job.content_version_number,
        title: payload.title ?? String(job.payload.title ?? ''),
        summary: assets.value.find((row) => row.id === job.content_id)?.summary ?? null,
        body: payload.body ?? String(job.payload.body ?? ''),
      })
      nextPayload.html = snapshot.html
    } else {
      nextPayload.html = null
    }
    await updatePublishJob(workspaceId.value, job.id, nextPayload)
    editJob.value = null
    notice.value = '发布任务已更新，请重新审核内容'
    await refreshJobs()
  } catch (cause) {
    editError.value = errorMessage(cause)
  } finally {
    editSaving.value = false
  }
}

function requestRemoveJob(job: PublishJob) {
  if (detailJob.value?.id === job.id) detailJob.value = null
  removeTarget.value = job
}

async function confirmRemoveJob() {
  const target = removeTarget.value
  if (!target || !workspaceId.value || busy.value) return
  busy.value = true
  error.value = null
  try {
    await deletePublishJob(workspaceId.value, target.id)
    removeTarget.value = null
    notice.value = '发布任务已删除'
    await refreshJobs()
  } catch (cause) {
    error.value = errorMessage(cause)
    removeTarget.value = null
  } finally {
    busy.value = false
  }
}

async function reloadDetailCollections() {
  if (detailJob.value) await loadDetailCollections(detailJob.value.id)
}

async function retryJob(job: PublishJob) {
  busy.value = true
  error.value = null
  try {
    await enqueuePublishJob(workspaceId.value, job.id)
    notice.value = job.state === 'APPROVED' ? '任务已加入本机队列' : '任务已进入安全重试队列'
    if (window.xing?.browserWorker && !worker.value?.running && worker.value?.paired) {
      worker.value = (await window.xing.browserWorker.start()) as WorkerStatus
    }
    await refreshJobs()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

async function cancelJob(job: PublishJob) {
  busy.value = true
  error.value = null
  try {
    await cancelPublishJob(workspaceId.value, job.id)
    notice.value = job.state === 'AWAITING_FINAL_CLICK' ? '任务已关闭，平台草稿不会被删除' : '任务已取消'
    if (detailJob.value?.id === job.id) detailJob.value = null
    await refreshJobs()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

async function requeueReview(job: PublishJob) {
  if (!window.confirm('请确认已检查平台编辑器或草稿，且不存在重复内容。确认后重新执行这个任务？')) return
  busy.value = true
  error.value = null
  try {
    await requeuePublishJobAfterReview(workspaceId.value, job.id)
    notice.value = '任务已按人工确认重新入队'
    if (window.xing?.browserWorker && !worker.value?.running && worker.value?.paired) {
      worker.value = (await window.xing.browserWorker.start()) as WorkerStatus
    }
    await refreshJobs()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

async function markPublished(job: PublishJob) {
  busy.value = true
  error.value = null
  try {
    const result = await markPublishJobPublished(workspaceId.value, job.id)
    notice.value = `已确认为人工发布；采样计划：${Object.keys(result.scheduled_collections).join(' / ') || '暂无'}`
    await refreshJobs()
    if (detailJob.value?.id === job.id) {
      await openDetail(result.job)
    }
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  unsubscribeWorker = window.xing?.browserWorker?.onEvent((payload) => {
    if (payload.type === 'status' && payload.status && typeof payload.status === 'object') {
      worker.value = payload.status as WorkerStatus
    }
    if (payload.type === 'event') {
      const event = payload.event as Record<string, unknown> | undefined
      if (event && String(event.event).startsWith('job.')) {
        void refreshJobs().catch(() => undefined)
      }
    }
  }) ?? null
  void loadAll()
})
watch(workspaceId, () => void loadAll())
watch(() => route.query.job, openFromQuery)
onBeforeUnmount(() => {
  clearPoll()
  unsubscribeWorker?.()
})
</script>

<template>
  <div class="page">
    <div class="page-inner page-inner--wide publishing-page">
      <PageHead
        eyebrow="Distribution"
        title="发布中心"
        sub="集中管理本机 Chrome Worker、平台账号、内容审批、草稿准备与发布后采样。"
      >
        <template #actions>
          <button class="btn btn--ghost btn--sm" :disabled="loading" @click="loadAll">
            <RefreshCw :size="13" />刷新
          </button>
          <button class="btn btn--primary btn--sm" :disabled="busy" @click="requestCreate">
            <Plus :size="13" />新建发布任务
          </button>
        </template>
      </PageHead>

      <div v-if="error" class="publishing-banner publishing-banner--bad">{{ error }}</div>
      <div v-else-if="notice" class="publishing-banner">{{ notice }}</div>

      <section class="publishing-stats" aria-label="发布概览">
        <div class="stat-card">
          <span class="stat-card__icon" :class="{ 'is-live': worker?.running }"><Radio :size="17" /></span>
          <div><span>本机 Worker</span><strong>{{ worker?.running ? '在线' : '离线' }}</strong><em>{{ stats.activeDevices }} 台可用设备</em></div>
        </div>
        <div class="stat-card">
          <span class="stat-card__icon"><Clock3 :size="17" /></span>
          <div><span>正在准备</span><strong>{{ stats.preparing }}</strong><em>已审批或执行中的任务</em></div>
        </div>
        <div class="stat-card">
          <span class="stat-card__icon stat-card__icon--warn"><CircleAlert :size="17" /></span>
          <div><span>待人工处理</span><strong>{{ stats.awaiting + stats.issues }}</strong><em>{{ stats.awaiting }} 待发表 · {{ stats.issues }} 异常</em></div>
        </div>
        <div class="stat-card">
          <span class="stat-card__icon stat-card__icon--ok"><CheckCircle2 :size="17" /></span>
          <div><span>已确认发布</span><strong>{{ stats.published }}</strong><em>公众号自动进入采样</em></div>
        </div>
      </section>

      <div class="publishing-layout">
        <PublishingQueue
          v-model:filter="queueFilter"
          :jobs="jobs"
          :accounts="accounts"
          :details="details"
          :loading="loading"
          :busy="busy"
          @refresh="loadAll"
          @select="openDetail"
          @review="openReview"
          @retry="retryJob"
          @cancel="cancelJob"
          @mark-published="markPublished"
          @requeue-review="requeueReview"
          @recreate="recreateJob"
          @edit="openEditJob"
          @remove="requestRemoveJob"
        />
        <PublishingSetupPanel
          :workspace-id="workspaceId"
          :devices="devices"
          :accounts="accounts"
          :worker="worker"
          @changed="loadAll"
          @worker-updated="worker = $event"
          @notice="notice = $event"
        />
      </div>
    </div>

    <CreatePublishJobModal
      :open="createOpen"
      :workspace-id="workspaceId"
      :accounts="activeAccounts"
      :assets="assets"
      @close="createOpen = false"
      @created="afterJobCreated"
    />
    <PublishApprovalModal
      :open="Boolean(approvalJob)"
      :workspace-id="workspaceId"
      :job="approvalJob"
      :saving="approvalSaving"
      @close="approvalJob = null"
      @confirm="confirmApproval"
    />
    <PublishJobDetailModal
      :open="Boolean(detailJob)"
      :workspace-id="workspaceId"
      :job="detailJob"
      :detail="detail"
      :collections="detailCollections"
      :account="detailAccount"
      :busy="busy || detailLoading"
      @close="detailJob = null"
      @review="openReview"
      @retry="retryJob"
      @cancel="cancelJob"
      @mark-published="markPublished"
      @requeue-review="requeueReview"
      @edit="openEditJob"
      @remove="requestRemoveJob"
      @collections-changed="reloadDetailCollections"
    />
    <EditPublishJobModal
      :open="Boolean(editJob)"
      :job="editJob"
      :accounts="accounts"
      :saving="editSaving"
      :error="editError ?? ''"
      @close="closeEditJob"
      @save="saveEditedJob"
    />
    <ConfirmDialog
      :open="Boolean(removeTarget)"
      title="删除发布任务"
      :body="removeBody"
      confirm-text="确认删除"
      danger
      :on-confirm="confirmRemoveJob"
      @close="removeTarget = null"
    />
  </div>
</template>

<style scoped>
.publishing-page { display: grid; gap: 22px; }
.publishing-banner { padding: 10px 13px; border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface-2); font-size: var(--text-xs); }
.publishing-banner--bad { color: var(--bad); border-color: color-mix(in srgb, var(--bad) 25%, var(--line)); background: var(--bad-soft); }
.publishing-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.stat-card { display: flex; align-items: center; gap: 12px; padding: 14px 15px; border: 1px solid var(--line); border-radius: var(--r-lg); background: var(--surface); box-shadow: var(--shadow-1); }
.stat-card__icon { width: 36px; height: 36px; flex: none; display: grid; place-items: center; border-radius: 11px; color: var(--info); background: var(--info-soft); }
.stat-card__icon.is-live { color: var(--ok); background: var(--ok-soft); }
.stat-card__icon--warn { color: var(--warn); background: var(--warn-soft); }
.stat-card__icon--ok { color: var(--ok); background: var(--ok-soft); }
.stat-card > div { display: grid; gap: 1px; min-width: 0; }
.stat-card span { color: var(--muted); font-size: var(--text-2xs); }
.stat-card strong { font-family: var(--font-display); font-size: var(--text-xl); line-height: 1.15; }
.stat-card em { color: var(--muted); font-size: var(--text-2xs); font-style: normal; }
.publishing-layout { display: grid; grid-template-columns: minmax(0, 1fr) 330px; gap: 20px; align-items: start; }
@media (max-width: 1180px) { .publishing-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); } .publishing-layout { grid-template-columns: 1fr; } }
@media (max-width: 680px) { .publishing-stats { grid-template-columns: 1fr; } }
</style>