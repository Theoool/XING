import { http } from './client'
import { withDemo, ws } from './index'

export interface BrowserDevice {
  id: string
  workspace_id: string
  name: string
  status: 'PENDING' | 'ACTIVE' | 'REVOKED'
  token_prefix: string | null
  agent_version: string | null
  os: string | null
  capabilities: Record<string, unknown>
  last_seen_at: string | null
  paired_at: string | null
  pairing_expires_at: string | null
  revoked_at: string | null
  created_at: string
}

export interface PairingCodeResult {
  device_id: string
  code: string
  expires_at: string
}

export interface PlatformAccount {
  id: string
  workspace_id: string
  device_id: string
  platform: string
  profile_key: string
  display_name: string
  status: string
  last_checked_at: string | null
  created_at: string
}

export interface PublishAttempt {
  id: string
  job_id: string
  device_id: string
  attempt_number: number
  status: string
  fencing_token: number
  adapter_version: string | null
  phase: string | null
  message: string | null
  outcome: string | null
  result: Record<string, unknown>
  error: Record<string, unknown> | null
  heartbeat_at: string
  lease_expires_at: string
  started_at: string
  finished_at: string | null
}

export interface PublishJob {
  id: string
  workspace_id: string
  content_id: string
  content_version_number: number
  platform_account_id: string
  device_id: string
  platform: string
  job_kind: string
  state: string
  payload: { title?: string; body?: string; html?: string; [key: string]: unknown }
  payload_hash: string
  idempotency_key: string
  submit_policy: string
  approved_at: string | null
  publication_id: string | null
  failure_category: string | null
  max_attempts: number
  retryable: boolean
  scheduled_at: string | null
  error_code: string | null
  error_message: string | null
  enqueued_at: string | null
  prepared_at: string | null
  finished_at: string | null
  created_at: string
  updated_at: string
}

export interface CollectionJob {
  id: string
  workspace_id: string
  publication_id: string
  publish_job_id: string | null
  platform_account_id: string
  device_id: string
  platform: string
  age_bucket: string
  collection_kind: string
  state: string
  due_at: string
  attempt_count: number
  fencing_token: number
  result_summary: Record<string, unknown>
  error_code: string | null
  error_message: string | null
  completed_at: string | null
  created_at: string
  updated_at: string
}

export interface CollectionJobInput {
  publication_id: string
  platform_account_id: string
  age_bucket: '1H' | '6H' | '24H' | '72H' | '7D' | '30D'
  due_at?: string | null
}

export interface PublishJobDetail extends PublishJob {
  attempts: PublishAttempt[]
}

/* 演示模式的种子：一台已配对的本机 + 两个已就绪的平台账号。
 *  没有它们，发布页永远停在「请先在右侧完成设备配对」，新建发布浮弹也打不开，
 *  「通过终审 → 去发布」这条主链路在演示模式里走不通。 */
const demoNow = '2026-12-05T10:24:00+08:00'
const demoDevices: BrowserDevice[] = [
  {
    id: 'demo-device-1',
    workspace_id: 'ws-1',
    name: '本机',
    status: 'ACTIVE',
    token_prefix: 'demo',
    agent_version: '0.1.0',
    os: 'win32',
    capabilities: {},
    last_seen_at: demoNow,
    paired_at: demoNow,
    pairing_expires_at: null,
    revoked_at: null,
    created_at: demoNow,
  },
]
const demoAccounts: PlatformAccount[] = [
  {
    id: 'demo-account-1',
    workspace_id: 'ws-1',
    device_id: 'demo-device-1',
    platform: 'WECHAT',
    profile_key: 'main',
    display_name: '晚风与算法 · 公众号',
    status: 'READY',
    last_checked_at: demoNow,
    created_at: demoNow,
  },
  {
    id: 'demo-account-2',
    workspace_id: 'ws-1',
    device_id: 'demo-device-1',
    platform: 'XIAOHONGSHU',
    profile_key: 'main',
    display_name: '晚风与算法 · 小红书',
    status: 'READY',
    last_checked_at: demoNow,
    created_at: demoNow,
  },
]
const demoJobs: PublishJob[] = []
const demoAttempts = new Map<string, PublishAttempt[]>()
const demoCollections: CollectionJob[] = []

export function listBrowserDevices(workspaceId: string): Promise<BrowserDevice[]> {
  return withDemo(
    () => http.get<BrowserDevice[]>(`${ws(workspaceId)}/browser-devices`),
    () => demoDevices.filter((row) => row.workspace_id === workspaceId),
  )
}

export function createPairingCode(
  workspaceId: string,
  deviceNameHint: string,
  installationId?: string,
): Promise<PairingCodeResult> {
  return withDemo(
    () =>
      http.post<PairingCodeResult>(`${ws(workspaceId)}/browser-devices/pairing-codes`, {
        device_name_hint: deviceNameHint || null,
        installation_id: installationId || null,
      }),
    () => ({
      device_id: `demo-device-${Date.now()}`,
      code: 'DEMO-PAIR-CODE',
      expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
    }),
  )
}

export function revokeBrowserDevice(workspaceId: string, deviceId: string): Promise<BrowserDevice> {
  return withDemo(
    () => http.post<BrowserDevice>(`${ws(workspaceId)}/browser-devices/${deviceId}/revoke`),
    () => {
      const device = demoDevices.find((row) => row.id === deviceId)
      if (!device) throw new Error('设备不存在')
      device.status = 'REVOKED'
      return device
    },
  )
}

export function listPlatformAccounts(workspaceId: string): Promise<PlatformAccount[]> {
  return withDemo(
    () => http.get<PlatformAccount[]>(`${ws(workspaceId)}/platform-accounts`),
    () => demoAccounts.filter((row) => row.workspace_id === workspaceId),
  )
}

export function createPlatformAccount(
  workspaceId: string,
  payload: {
    device_id: string
    platform: 'WECHAT' | 'XIAOHONGSHU' | 'DOUYIN'
    profile_key: string
    display_name: string
  },
): Promise<PlatformAccount> {
  return withDemo(
    () => http.post<PlatformAccount>(`${ws(workspaceId)}/platform-accounts`, payload),
    () => {
      const row: PlatformAccount = {
        id: `demo-account-${Date.now()}`,
        workspace_id: workspaceId,
        device_id: payload.device_id,
        platform: payload.platform,
        profile_key: payload.profile_key,
        display_name: payload.display_name,
        status: 'UNKNOWN',
        last_checked_at: null,
        created_at: new Date().toISOString(),
      }
      demoAccounts.unshift(row)
      return row
    },
  )
}

export function listPublishJobs(workspaceId: string, contentId?: string): Promise<PublishJob[]> {
  return withDemo(
    () =>
      http.get<PublishJob[]>(
        `${ws(workspaceId)}/publish-jobs?limit=100${contentId ? `&content_id=${encodeURIComponent(contentId)}` : ''}`,
      ),
    () =>
      demoJobs.filter(
        (row) =>
          row.workspace_id === workspaceId && (!contentId || row.content_id === contentId),
      ),
  )
}

export function createPublishJob(
  workspaceId: string,
  contentId: string,
  payload: { platform_account_id: string; title?: string; body?: string; html?: string },
): Promise<PublishJob> {
  return withDemo(
    () =>
      http.post<PublishJob>(`${ws(workspaceId)}/contents/${contentId}/publish-jobs`, payload),
    () => {
      const row: PublishJob = {
        id: `demo-job-${Date.now()}`,
        workspace_id: workspaceId,
        content_id: contentId,
        content_version_number: 1,
        platform_account_id: payload.platform_account_id,
        device_id: 'demo-device-1',
        platform: demoAccounts.find((row) => row.id === payload.platform_account_id)?.platform ?? 'WECHAT',
        job_kind: 'WECHAT_DRAFT',
        state: 'DRAFT',
        payload: {
          title: payload.title ?? '演示发布任务',
          ...(payload.body !== undefined ? { body: payload.body } : {}),
          ...(payload.html ? { html: payload.html } : {}),
        },
        payload_hash: 'demo',
        idempotency_key: `demo-${Date.now()}`,
        submit_policy: 'MANUAL_FINAL',
        approved_at: null,
        publication_id: null,
        failure_category: null,
        max_attempts: 3,
        retryable: false,
        scheduled_at: null,
        error_code: null,
        error_message: null,
        enqueued_at: null,
        prepared_at: null,
        finished_at: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      }
      demoJobs.unshift(row)
      return row
    },
  )
}

export function approvePublishJob(workspaceId: string, jobId: string): Promise<PublishJob> {
  return withDemo(
    () => http.post<PublishJob>(`${ws(workspaceId)}/publish-jobs/${jobId}/approve`),
    () => {
      const job = demoJobs.find((row) => row.id === jobId)
      if (!job) throw new Error('发布任务不存在')
      job.state = 'APPROVED'
      job.approved_at = new Date().toISOString()
      return job
    },
  )
}

export interface PublishJobUpdateInput {
  title?: string
  body?: string
  html?: string | null
  platform_account_id?: string
  max_attempts?: number
  scheduled_at?: string | null
}

export function updatePublishJob(
  workspaceId: string,
  jobId: string,
  payload: PublishJobUpdateInput,
): Promise<PublishJob> {
  return withDemo(
    () => http.patch<PublishJob>(`${ws(workspaceId)}/publish-jobs/${jobId}`, payload),
    () => {
      const job = demoJobs.find((row) => row.id === jobId)
      if (!job) throw new Error('发布任务不存在')
      if (payload.title !== undefined) job.payload.title = payload.title
      if (payload.body !== undefined) job.payload.body = payload.body
      if (payload.html !== undefined) {
        if (payload.html) job.payload.html = payload.html
        else delete job.payload.html
      }
      return job
    },
  )
}

export function deletePublishJob(workspaceId: string, jobId: string): Promise<void> {
  return withDemo(
    () => http.delete(`${ws(workspaceId)}/publish-jobs/${jobId}`),
    () => {
      const index = demoJobs.findIndex((row) => row.id === jobId)
      if (index >= 0) demoJobs.splice(index, 1)
      for (let i = demoCollections.length - 1; i >= 0; i -= 1) {
        if (demoCollections[i].publish_job_id === jobId) demoCollections.splice(i, 1)
      }
    },
  )
}

export function enqueuePublishJob(workspaceId: string, jobId: string): Promise<PublishJob> {
  return withDemo(
    () => http.post<PublishJob>(`${ws(workspaceId)}/publish-jobs/${jobId}/enqueue`),
    () => {
      const job = demoJobs.find((row) => row.id === jobId)
      if (!job) throw new Error('发布任务不存在')
      job.state = 'PREPARING'
      job.enqueued_at = new Date().toISOString()
      return job
    },
  )
}

export function requeuePublishJobAfterReview(
  workspaceId: string,
  jobId: string,
): Promise<PublishJob> {
  return withDemo(
    () => http.post<PublishJob>(`${ws(workspaceId)}/publish-jobs/${jobId}/requeue-review`),
    () => {
      const job = demoJobs.find((row) => row.id === jobId)
      if (!job) throw new Error('发布任务不存在')
      job.state = 'QUEUED'
      job.error_code = null
      job.error_message = null
      job.failure_category = null
      return job
    },
  )
}

export function cancelPublishJob(workspaceId: string, jobId: string): Promise<PublishJob> {
  return withDemo(
    () => http.post<PublishJob>(`${ws(workspaceId)}/publish-jobs/${jobId}/cancel`),
    () => {
      const job = demoJobs.find((row) => row.id === jobId)
      if (!job) throw new Error('发布任务不存在')
      job.state = 'CANCELLED'
      return job
    },
  )
}

export function getPublishJobDetail(workspaceId: string, jobId: string): Promise<PublishJobDetail> {
  return withDemo(
    () => http.get<PublishJobDetail>(`${ws(workspaceId)}/publish-jobs/${jobId}`),
    () => {
      const job = demoJobs.find((row) => row.id === jobId)
      if (!job) throw new Error('发布任务不存在')
      return { ...job, attempts: demoAttempts.get(jobId) ?? [] }
    },
  )
}

export interface MarkPublishedResult {
  job: PublishJob
  publication_id: string
  scheduled_collections: Record<string, string>
}

export function markPublishJobPublished(
  workspaceId: string,
  jobId: string,
  payload: { publish_url?: string | null; external_post_id?: string | null } = {},
): Promise<MarkPublishedResult> {
  return withDemo(
    () =>
      http.post<MarkPublishedResult>(
        `${ws(workspaceId)}/publish-jobs/${jobId}/mark-published`,
        payload,
      ),
    () => {
      const job = demoJobs.find((row) => row.id === jobId)
      if (!job) throw new Error('发布任务不存在')
      const now = Date.now()
      job.state = 'PUBLISHED'
      job.finished_at = new Date(now).toISOString()
      job.publication_id = `demo-pub-${now}`
      const scheduled: Record<string, string> = {}
      const buckets: Array<[string, number]> = [
        ['1H', 3_600_000],
        ['24H', 86_400_000],
        ['72H', 3 * 86_400_000],
        ['7D', 7 * 86_400_000],
      ]
      for (const [bucket, delta] of buckets) {
        const dueAt = new Date(now + delta).toISOString()
        scheduled[bucket] = dueAt
        demoCollections.push({
          id: `demo-collection-${bucket}-${now}`,
          workspace_id: workspaceId,
          publication_id: job.publication_id,
          publish_job_id: job.id,
          platform_account_id: job.platform_account_id,
          device_id: job.device_id,
          platform: job.platform,
          age_bucket: bucket,
          collection_kind: 'WECHAT_POST_METRICS',
          state: 'SCHEDULED',
          due_at: dueAt,
          attempt_count: 0,
          fencing_token: 0,
          result_summary: {},
          error_code: null,
          error_message: null,
          completed_at: null,
          created_at: new Date(now).toISOString(),
          updated_at: new Date(now).toISOString(),
        })
      }
      return { job, publication_id: job.publication_id, scheduled_collections: scheduled }
    },
  )
}

export function listPublishJobCollections(
  workspaceId: string,
  jobId: string,
): Promise<CollectionJob[]> {
  return withDemo(
    () => http.get<CollectionJob[]>(`${ws(workspaceId)}/publish-jobs/${jobId}/collections`),
    () =>
      demoCollections
        .filter((row) => row.workspace_id === workspaceId && row.publish_job_id === jobId)
        .sort((a, b) => a.due_at.localeCompare(b.due_at)),
  )
}

export function createCollectionJob(
  workspaceId: string,
  payload: CollectionJobInput,
): Promise<CollectionJob> {
  return withDemo(
    () => http.post<CollectionJob>(`${ws(workspaceId)}/collection-jobs`, payload),
    () => {
      const duplicate = demoCollections.find(
        (row) =>
          row.workspace_id === workspaceId &&
          row.publication_id === payload.publication_id &&
          row.age_bucket === payload.age_bucket,
      )
      if (duplicate) throw new Error('该发布记录已存在相同时间桶的采样任务')
      const now = new Date().toISOString()
      const job = demoJobs.find((row) => row.publication_id === payload.publication_id)
      const row: CollectionJob = {
        id: `demo-collection-${Date.now()}`,
        workspace_id: workspaceId,
        publication_id: payload.publication_id,
        publish_job_id: job?.id ?? null,
        platform_account_id: payload.platform_account_id,
        device_id: job?.device_id ?? 'demo-device',
        platform: 'WECHAT',
        age_bucket: payload.age_bucket,
        collection_kind: 'WECHAT_POST_METRICS',
        state: 'SCHEDULED',
        due_at: payload.due_at ?? now,
        attempt_count: 0,
        fencing_token: 0,
        result_summary: {},
        error_code: null,
        error_message: null,
        completed_at: null,
        created_at: now,
        updated_at: now,
      }
      demoCollections.push(row)
      return row
    },
  )
}

export function listCollectionJobs(
  workspaceId: string,
  params: { publication_id?: string; publish_job_id?: string; state?: string } = {},
): Promise<CollectionJob[]> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, value)
  }
  const suffix = query.toString() ? `?${query.toString()}` : ''
  return withDemo(
    () => http.get<CollectionJob[]>(`${ws(workspaceId)}/collection-jobs${suffix}`),
    () =>
      demoCollections
        .filter(
          (row) =>
            row.workspace_id === workspaceId &&
            (!params.publication_id || row.publication_id === params.publication_id) &&
            (!params.publish_job_id || row.publish_job_id === params.publish_job_id) &&
            (!params.state || row.state === params.state),
        )
        .sort((a, b) => a.due_at.localeCompare(b.due_at)),
  )
}

export function getCollectionJob(workspaceId: string, collectionId: string): Promise<CollectionJob> {
  return withDemo(
    () => http.get<CollectionJob>(`${ws(workspaceId)}/collection-jobs/${collectionId}`),
    () => {
      const row = demoCollections.find(
        (item) => item.workspace_id === workspaceId && item.id === collectionId,
      )
      if (!row) throw new Error('采样任务不存在')
      return row
    },
  )
}

export function updateCollectionJob(
  workspaceId: string,
  collectionId: string,
  payload: { due_at?: string; state?: 'SCHEDULED' | 'CANCELLED' },
): Promise<CollectionJob> {
  return withDemo(
    () => http.patch<CollectionJob>(`${ws(workspaceId)}/collection-jobs/${collectionId}`, payload),
    () => {
      const row = demoCollections.find(
        (item) => item.workspace_id === workspaceId && item.id === collectionId,
      )
      if (!row) throw new Error('采样任务不存在')
      if (row.state === 'COLLECTING') throw new Error('采样任务正在执行，不能修改')
      if (payload.due_at !== undefined) {
        if (row.state === 'SUCCEEDED') throw new Error('已完成的采样任务不能再改期')
        row.due_at = payload.due_at
      }
      if (payload.state === 'CANCELLED') {
        if (row.state === 'SUCCEEDED') throw new Error('已完成的采样任务不能取消')
        row.state = 'CANCELLED'
        row.completed_at = new Date().toISOString()
      } else if (payload.state === 'SCHEDULED') {
        if (row.state === 'SUCCEEDED') throw new Error('已完成的采样任务不能重新排期')
        row.state = 'SCHEDULED'
        row.completed_at = null
        row.error_code = null
        row.error_message = null
      }
      row.updated_at = new Date().toISOString()
      return row
    },
  )
}

export function deleteCollectionJob(workspaceId: string, collectionId: string): Promise<void> {
  return withDemo(
    () => http.delete(`${ws(workspaceId)}/collection-jobs/${collectionId}`),
    () => {
      const row = demoCollections.find(
        (item) => item.workspace_id === workspaceId && item.id === collectionId,
      )
      if (row?.state === 'COLLECTING') throw new Error('采样任务正在执行，不能删除')
      const index = demoCollections.findIndex(
        (item) => item.workspace_id === workspaceId && item.id === collectionId,
      )
      if (index >= 0) demoCollections.splice(index, 1)
    },
  )
}
