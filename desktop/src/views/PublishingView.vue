<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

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
import { queryKeys } from '@/api/queryKeys'
import type { Asset } from '@/api/types'
import { useBrowserWorker } from '@/composables/useBrowserWorker'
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

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()
const wsId = computed(() => app.currentWorkspaceId)
const workspaceId = wsId
const actionError = ref<string | null>(null)
const notice = ref<string | null>(null)
const queueFilter = ref<QueueFilter>('all')
const createOpen = ref(false)
const preselectAssetId = ref('')
const approvalJob = ref<PublishJob | null>(null)
const detailJob = ref<PublishJob | null>(null)
const editJob = ref<PublishJob | null>(null)
const editError = ref<string | null>(null)
const removeTarget = ref<PublishJob | null>(null)

const devicesQuery = useQuery({
  queryKey: computed(() => queryKeys.publishing.devices(wsId.value)),
  queryFn: () => listBrowserDevices(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const accountsQuery = useQuery({
  queryKey: computed(() => queryKeys.publishing.accounts(wsId.value)),
  queryFn: () => listPlatformAccounts(wsId.value),
  enabled: computed(() => !!wsId.value),
})
const jobsQuery = useQuery({
  queryKey: computed(() => queryKeys.publishing.jobs(wsId.value)),
  queryFn: () => listPublishJobs(wsId.value),
  enabled: computed(() => !!wsId.value),
  refetchInterval: (query) =>
    query.state.data?.some((job) => ['QUEUED', 'PREPARING'].includes(job.state)) ? 2400 : false,
})
const assetsQuery = useQuery({
  queryKey: computed(() => queryKeys.publishing.assets(wsId.value)),
  queryFn: () => listAssets(wsId.value, { status: 'READY', limit: 100 }),
  enabled: computed(() => !!wsId.value),
})
const devices = computed<BrowserDevice[]>(() => devicesQuery.data.value ?? [])
const accounts = computed<PlatformAccount[]>(() => accountsQuery.data.value ?? [])
const jobs = computed<PublishJob[]>(() => jobsQuery.data.value ?? [])
const assets = computed<Asset[]>(() => assetsQuery.data.value ?? [])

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

const hasPendingJob = computed(() =>
  jobs.value.some((job) => ['QUEUED', 'PREPARING'].includes(job.state)),
)
const detailIds = computed(() => jobs.value.slice(0, 12).map((job) => job.id))
const listDetailsQuery = useQuery({
  queryKey: computed(() => queryKeys.publishing.details(wsId.value, detailIds.value)),
  queryFn: async () => {
    const entries = await Promise.all(
      detailIds.value.map(async (id) => [id, await getPublishJobDetail(wsId.value, id)] as const),
    )
    return Object.fromEntries(entries) as Record<string, PublishJobDetail>
  },
  enabled: computed(() => !!wsId.value && detailIds.value.length > 0),
  refetchInterval: () => (hasPendingJob.value ? 2400 : false),
})
const details = computed<Record<string, PublishJobDetail>>(() => listDetailsQuery.data.value ?? {})

const activeDetailJob = computed(() => {
  const current = detailJob.value
  if (!current) return null
  return jobs.value.find((row) => row.id === current.id) ?? current
})
const detailQuery = useQuery({
  queryKey: computed(() => queryKeys.publishing.job(wsId.value, detailJob.value?.id ?? '')),
  queryFn: () => getPublishJobDetail(wsId.value, detailJob.value!.id),
  enabled: computed(() => !!wsId.value && !!detailJob.value),
  refetchInterval: () =>
    detailJob.value && ['QUEUED', 'PREPARING'].includes(detailJob.value.state) ? 2400 : false,
})
const collectionsQuery = useQuery({
  queryKey: computed(() => queryKeys.publishing.collections(wsId.value, detailJob.value?.id ?? '')),
  queryFn: () => listPublishJobCollections(wsId.value, detailJob.value!.id),
  enabled: computed(() => !!wsId.value && !!detailJob.value),
  refetchInterval: () =>
    detailJob.value && ['QUEUED', 'PREPARING'].includes(detailJob.value.state) ? 2400 : false,
})
const detail = computed<PublishJobDetail | null>(() => {
  const current = detailJob.value
  if (!current) return null
  return detailQuery.data.value ?? details.value[current.id] ?? null
})
const detailCollections = computed<CollectionJob[]>(() => collectionsQuery.data.value ?? [])
const detailLoading = computed(
  () =>
    Boolean(detailJob.value) &&
    (detailQuery.isLoading.value || collectionsQuery.isLoading.value),
)
const detailAccount = computed(() =>
  detailJob.value
    ? accounts.value.find((row) => row.id === detailJob.value?.platform_account_id) ?? null
    : null,
)
const loading = computed(
  () =>
    devicesQuery.isLoading.value ||
    accountsQuery.isLoading.value ||
    jobsQuery.isLoading.value ||
    assetsQuery.isLoading.value,
)
const loadError = computed(() => {
  const failed = [devicesQuery, accountsQuery, jobsQuery, assetsQuery].find((query) => query.isError.value)
  return failed ? errorMessage(failed.error.value) : null
})
const error = computed(() => actionError.value ?? loadError.value)

const invalidatePublishing = async () => {
  if (!wsId.value) return
  await queryClient.invalidateQueries({ queryKey: queryKeys.publishing.all(wsId.value) })
}

const {
  worker,
  refresh: refreshWorkerStatus,
  startIfNeeded: startWorkerIfNeeded,
} = useBrowserWorker({
  onJobEvent: () => void invalidatePublishing().catch(() => undefined),
})

const approvalMutation = useMutation({
  mutationFn: async (jobId: string) => {
    await approvePublishJob(wsId.value, jobId)
    return enqueuePublishJob(wsId.value, jobId)
  },
})
const recreateMutation = useMutation({
  mutationFn: async (job: PublishJob) => {
    const title = String(job.payload.title ?? '')
    const body = String(job.payload.body ?? '')
    let html: string | undefined
    if (job.platform === 'WECHAT' && wsId.value) {
      const snapshot = await buildWechatSnapshot({
        workspaceId: wsId.value,
        contentId: job.content_id,
        versionNumber: job.content_version_number,
        title,
        summary: assets.value.find((row) => row.id === job.content_id)?.summary ?? null,
        body,
      })
      html = snapshot.html
    }
    return createPublishJob(wsId.value, job.content_id, {
      platform_account_id: job.platform_account_id,
      title,
      body,
      ...(html ? { html } : {}),
    })
  },
})
const editJobMutation = useMutation({
  mutationFn: async (input: { job: PublishJob; payload: PublishJobUpdateInput }) => {
    const { job, payload } = input
    const accountId = payload.platform_account_id ?? job.platform_account_id
    const targetPlatform = accounts.value.find((row) => row.id === accountId)?.platform ?? job.platform
    const nextPayload: PublishJobUpdateInput = { ...payload }
    if (targetPlatform === 'WECHAT' && wsId.value) {
      const snapshot = await buildWechatSnapshot({
        workspaceId: wsId.value,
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
    return updatePublishJob(wsId.value, job.id, nextPayload)
  },
})
const removeJobMutation = useMutation({
  mutationFn: async (job: PublishJob) => deletePublishJob(wsId.value, job.id),
})
type QueueMutationInput =
  | { kind: 'retry'; job: PublishJob }
  | { kind: 'cancel'; job: PublishJob }
  | { kind: 'requeue'; job: PublishJob }
  | { kind: 'mark'; job: PublishJob }
const queueMutation = useMutation({
  mutationFn: async (input: QueueMutationInput) => {
    if (input.kind === 'retry') {
      await enqueuePublishJob(wsId.value, input.job.id)
      return null
    }
    if (input.kind === 'cancel') {
      await cancelPublishJob(wsId.value, input.job.id)
      return null
    }
    if (input.kind === 'requeue') {
      await requeuePublishJobAfterReview(wsId.value, input.job.id)
      return null
    }
    return markPublishJobPublished(wsId.value, input.job.id)
  },
})

const busy = computed(() =>
  [
    approvalMutation,
    recreateMutation,
    editJobMutation,
    removeJobMutation,
    queueMutation,
  ].some((mutation) => mutation.isPending.value),
)
const approvalSaving = computed(() => approvalMutation.isPending.value)
const editSaving = computed(() => editJobMutation.isPending.value)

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
  if (job && detailJob.value?.id !== job.id) openDetail(job)
}

async function loadAll() {
  if (!wsId.value) return
  actionError.value = null
  await Promise.all([
    devicesQuery.refetch(),
    accountsQuery.refetch(),
    jobsQuery.refetch(),
    assetsQuery.refetch(),
  ])
  await refreshWorkerStatus()
  openFromQuery()
}

function openDetail(job: PublishJob) {
  actionError.value = null
  detailJob.value = job
}

function requestCreate() {
  if (!activeAccounts.value.length) {
    actionError.value = '请先在右侧完成设备配对，并为当前活动设备绑定平台账号'
    return
  }
  if (!assets.value.length) {
    actionError.value = '当前工作区还没有 READY 成稿'
    return
  }
  preselectAssetId.value = ''
  createOpen.value = true
}

/** 关闭新建浮弹：清掉深链预选的资产，下次打开回到默认选中。 */
function closeCreate() {
  createOpen.value = false
  preselectAssetId.value = ''
}

/** 从资产详情「去发布」带来的资产 id（?asset=），打开新建浮弹时优先选中它。 */
function assetFromQuery(): string {
  return typeof route.query.asset === 'string' ? route.query.asset : ''
}

/** 消费 ?new=1 / ?asset= 这类一次性深链参数：处理完就清掉，刷新不会重复弹。
 *  数据还在加载时不清参数（否则 watch 会先把参数清掉、数据到了反而没得消费）。 */
function consumeCreateQuery() {
  const fromAsset = assetFromQuery()
  const wantsNew = route.query.new === '1' || Boolean(fromAsset)
  if (!wantsNew) return
  if (loading.value) return
  if (!activeAccounts.value.length) {
    actionError.value = '请先在右侧完成设备配对，并为当前活动设备绑定平台账号'
  } else if (!assets.value.length) {
    actionError.value = '当前工作区还没有 READY 成稿'
  } else {
    preselectAssetId.value = fromAsset
    createOpen.value = true
  }
  const { asset: _a, new: _n, ...rest } = route.query
  void router.replace({ query: rest })
}

/** 深链参数在数据就绪后才消费（资产/账号是异步取回来的）；数据回来后自动重跑。 */
watch([() => route.query.asset, () => route.query.new, assets, activeAccounts, loading], consumeCreateQuery)
// 从别的页带着 ?asset= / ?new=1 切进来时，数据可能已经在 vue-query 缓存里：
// 上面的 watch 不会再触发，所以挂载时补跑一次。
onMounted(consumeCreateQuery)

async function afterJobCreated(job: PublishJob) {
  approvalJob.value = job
  notice.value = '任务已创建，请审核内容后入队'
  await invalidatePublishing()
}

async function confirmApproval() {
  if (!approvalJob.value || approvalSaving.value) return
  actionError.value = null
  try {
    await approvalMutation.mutateAsync(approvalJob.value.id)
    approvalJob.value = null
    notice.value = '内容已批准并加入本机队列'
    await startWorkerIfNeeded()
    await invalidatePublishing()
  } catch (cause) {
    actionError.value = errorMessage(cause)
  }
}

function openReview(job: PublishJob) {
  detailJob.value = null
  approvalJob.value = job
}

async function recreateJob(job: PublishJob) {
  actionError.value = null
  try {
    const created = await recreateMutation.mutateAsync(job)
    approvalJob.value = created
    notice.value = '已根据原任务重新创建，请再次审核内容'
    await invalidatePublishing()
  } catch (cause) {
    actionError.value = errorMessage(cause)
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
  if (!editJob.value || editSaving.value || !wsId.value) return
  editError.value = null
  actionError.value = null
  try {
    await editJobMutation.mutateAsync({ job: editJob.value, payload })
    editJob.value = null
    notice.value = '发布任务已更新，请重新审核内容'
    await invalidatePublishing()
  } catch (cause) {
    editError.value = errorMessage(cause)
  }
}

function requestRemoveJob(job: PublishJob) {
  if (detailJob.value?.id === job.id) detailJob.value = null
  removeTarget.value = job
}

async function confirmRemoveJob() {
  const target = removeTarget.value
  if (!target || !wsId.value || busy.value) return
  actionError.value = null
  try {
    await removeJobMutation.mutateAsync(target)
    removeTarget.value = null
    notice.value = '发布任务已删除'
    await invalidatePublishing()
  } catch (cause) {
    actionError.value = errorMessage(cause)
    removeTarget.value = null
  }
}

async function reloadDetailCollections() {
  if (detailJob.value) await collectionsQuery.refetch()
}

async function retryJob(job: PublishJob) {
  actionError.value = null
  try {
    await queueMutation.mutateAsync({ kind: 'retry', job })
    notice.value = job.state === 'APPROVED' ? '任务已加入本机队列' : '任务已进入安全重试队列'
    await startWorkerIfNeeded()
    await invalidatePublishing()
  } catch (cause) {
    actionError.value = errorMessage(cause)
  }
}

async function cancelJob(job: PublishJob) {
  actionError.value = null
  try {
    await queueMutation.mutateAsync({ kind: 'cancel', job })
    notice.value = job.state === 'AWAITING_FINAL_CLICK' ? '任务已关闭，平台草稿不会被删除' : '任务已取消'
    if (detailJob.value?.id === job.id) detailJob.value = null
    await invalidatePublishing()
  } catch (cause) {
    actionError.value = errorMessage(cause)
  }
}

async function requeueReview(job: PublishJob) {
  const ok = await app.confirm({
    title: '重新入队',
    body: '请确认已检查平台编辑器或草稿，且不存在重复内容。确认后重新执行这个任务？',
    confirmText: '重新执行',
  })
  if (!ok) return
  actionError.value = null
  try {
    await queueMutation.mutateAsync({ kind: 'requeue', job })
    notice.value = '任务已按人工确认重新入队'
    await startWorkerIfNeeded()
    await invalidatePublishing()
  } catch (cause) {
    actionError.value = errorMessage(cause)
  }
}

async function markPublished(job: PublishJob) {
  actionError.value = null
  try {
    const result = await queueMutation.mutateAsync({ kind: 'mark', job })
    if (!result || !('scheduled_collections' in result)) return
    notice.value = `已确认为人工发布；采样计划：${Object.keys(result.scheduled_collections).join(' / ') || '暂无'}`
    await invalidatePublishing()
  } catch (cause) {
    actionError.value = errorMessage(cause)
  }
}

watch([() => route.query.job, jobs], openFromQuery)
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap publishing-page">
        <PageHead
          eyebrow="栏目 / 交付"
          title="发布"
          :sub="`${stats.preparing} 个任务正在准备，${stats.awaiting} 个待审批，${stats.issues} 个异常 · 本机 Worker ${worker?.running ? '在线' : '离线'}`"
        >
          <template #actions>
            <button class="btn btn--text btn--sm" :disabled="loading" @click="loadAll">刷新</button>
            <button class="btn btn--primary" :disabled="busy" @click="requestCreate">新建发布</button>
          </template>
        </PageHead>

        <div v-if="error" class="state-fail" role="alert" style="margin-bottom: var(--s3-5)">
          <p>{{ error }}</p>
          <button class="btn btn--text btn--sm" @click="loadAll">重试</button>
        </div>
        <div v-else-if="notice" class="mono" style="margin-bottom: var(--s3)">{{ notice }}</div>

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
    </div>

    <CreatePublishJobModal
      :open="createOpen"
      :workspace-id="workspaceId"
      :accounts="activeAccounts"
      :assets="assets"
      :preselect-asset-id="preselectAssetId"
      @close="closeCreate"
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
      :job="activeDetailJob"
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
  </section>
</template>

<style scoped>
.publishing-page { display: grid; gap: 0; }
.publishing-layout { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: var(--s7); align-items: start; }
@container viewport (width < 960px) { .publishing-layout { grid-template-columns: 1fr; } }
</style>
