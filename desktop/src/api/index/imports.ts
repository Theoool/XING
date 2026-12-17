import { http } from '../client'
import * as demo from '../demo'
import type { ImportJob, ImportJobDetail, ImportJobItem, ImportSourceKind, ImportedAsset } from '../types'
import { withDemo, ws } from './shared'

/* ── 导入：文本 / 文件 / URL / 预签名原件 ─────────────────────── */

/** 直接上传文件，由后端解析 PDF / DOCX / Markdown / 纯文本并建索引。 */
export async function importFile(
  workspaceId: string,
  file: File,
  collectionId?: string,
  title?: string,
): Promise<ImportedAsset> {
  return withDemo(
    async () => {
      const form = new FormData()
      form.append('file', file, file.name)
      // collection_id 与 title 一起随表单提交，由后端一次事务写入；
      // 不再导入后再 PATCH：第二步失败会留下未归集合的资产并让用户误以为导入失败。
      if (collectionId) form.append('collection_id', collectionId)
      if (title?.trim()) form.append('title', title.trim())
      return http.upload<ImportedAsset>(`${ws(workspaceId)}/assets/import-file`, form)
    },
    () => ({
      asset: {
        ...demo.demoAssets[0],
        id: `a-local-${Date.now()}`,
        title: title?.trim() || file.name.replace(/\.[^.]+$/, ''),
        asset_type: 'ARTICLE',
        status: 'DRAFT',
        summary: `${file.name} · ${Math.ceil(file.size / 1024)} KB`,
        collection_id: collectionId ?? null,
        updated_at: new Date().toISOString(),
        tags: [],
      },
      chunks: 1,
    }),
  )
}

export async function importUrl(
  workspaceId: string,
  url: string,
  collectionId?: string,
  title?: string,
): Promise<ImportedAsset> {
  return withDemo(
    async () => {
      const payload: { url: string; collection_id?: string; title?: string } = { url }
      if (collectionId) payload.collection_id = collectionId
      if (title?.trim()) payload.title = title.trim()
      return http.post<ImportedAsset>(`${ws(workspaceId)}/assets/import-url`, payload)
    },
    () => ({
      asset: {
        ...demo.demoAssets[0],
        id: `a-local-${Date.now()}`,
        title: title?.trim() || '网页导入',
        asset_type: 'ARTICLE',
        status: 'DRAFT',
        summary: url,
        collection_id: collectionId ?? null,
        updated_at: new Date().toISOString(),
        tags: [],
      },
      chunks: 1,
    }),
  )
}

/* ── 批量导入：批次进度 / URL / 文件 / ZIP / OPML / RSS ─────────── */

export interface ImportBatchOptions {
  collection_id?: string
  parent_asset_id?: string
  visibility?: string
  language?: string
  asset_type?: string
  asset_kind?: string
}

const demoImportJobs = new Map<string, ImportJobDetail>()

function demoImportJob(
  workspaceId: string,
  kind: ImportJobDetail['kind'],
  refs: { ref: string; title?: string; kind?: ImportSourceKind }[],
  sourceName?: string,
): ImportJobDetail {
  const now = new Date().toISOString()
  const id = `import-local-${Date.now()}`
  const items: ImportJobItem[] = refs.map((entry, index) => ({
    id: `${id}-item-${index}`,
    job_id: id,
    source_kind: entry.kind ?? 'URL',
    source_ref: entry.ref,
    title: entry.title ?? null,
    status: 'SUCCEEDED',
    content_id: `asset-local-${Date.now()}-${index}`,
    mime: null,
    size_bytes: null,
    sha256: null,
    meta: {},
    result: { asset_id: `asset-local-${Date.now()}-${index}` },
    error_code: null,
    error_message: null,
    attempt: 1,
    task_id: null,
    created_at: now,
    started_at: now,
    finished_at: now,
  }))
  const job: ImportJobDetail = {
    id,
    workspace_id: workspaceId,
    kind,
    status: 'COMPLETED',
    created_by: 'demo',
    source_name: sourceName ?? null,
    options: {},
    total_items: items.length,
    succeeded_items: items.length,
    skipped_items: 0,
    failed_items: 0,
    cancelled_items: 0,
    started_at: now,
    finished_at: now,
    cancelled_at: null,
    created_at: now,
    updated_at: now,
    items,
  }
  demoImportJobs.set(id, job)
  return job
}

function appendBatchOptions(form: FormData, options: ImportBatchOptions): void {
  if (options.collection_id) form.append('collection_id', options.collection_id)
  if (options.parent_asset_id) form.append('parent_asset_id', options.parent_asset_id)
  if (options.visibility) form.append('visibility', options.visibility)
  if (options.language) form.append('language', options.language)
  if (options.asset_type) form.append('asset_type', options.asset_type)
  if (options.asset_kind) form.append('asset_kind', options.asset_kind)
}

export async function importUrlBatch(
  workspaceId: string,
  urls: string[],
  options: ImportBatchOptions = {},
): Promise<ImportJobDetail> {
  return withDemo(
    () =>
      http.post<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/urls`, {
        urls,
        ...options,
      }),
    () => demoImportJob(workspaceId, 'URL_BATCH', urls.map((url) => ({ ref: url }))),
  )
}

export async function importFilesBatch(
  workspaceId: string,
  files: File[],
  options: ImportBatchOptions = {},
): Promise<ImportJobDetail> {
  return withDemo(
    async () => {
      const form = new FormData()
      for (const file of files) form.append('files', file, file.name)
      appendBatchOptions(form, options)
      return http.upload<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/files`, form)
    },
    () =>
      demoImportJob(
        workspaceId,
        'FILE_BATCH',
        files.map((file) => ({ ref: file.name, title: file.name, kind: 'FILE' as const })),
      ),
  )
}

export async function importZipBatch(
  workspaceId: string,
  file: File,
  options: ImportBatchOptions = {},
): Promise<ImportJobDetail> {
  return withDemo(
    async () => {
      const form = new FormData()
      form.append('file', file, file.name)
      appendBatchOptions(form, options)
      return http.upload<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/zip`, form)
    },
    () => demoImportJob(workspaceId, 'ZIP', [{ ref: file.name, title: file.name, kind: 'FILE' }], file.name),
  )
}

export async function importOpmlBatch(
  workspaceId: string,
  file: File,
): Promise<ImportJobDetail> {
  return withDemo(
    async () => {
      const form = new FormData()
      form.append('file', file, file.name)
      return http.upload<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/opml`, form)
    },
    () =>
      demoImportJob(
        workspaceId,
        'OPML',
        [{ ref: file.name, title: file.name, kind: 'RSS_FEED' }],
        file.name,
      ),
  )
}

export async function importRssItemsBatch(
  workspaceId: string,
  eventIds: string[],
  titles: string[] = [],
): Promise<ImportJobDetail> {
  return withDemo(
    () =>
      http.post<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/rss-items`, {
        event_ids: eventIds,
      }),
    () =>
      demoImportJob(
        workspaceId,
        'RSS_ITEMS',
        eventIds.map((id, index) => ({
          ref: id,
          title: titles[index],
          kind: 'RSS_ITEM' as const,
        })),
      ),
  )
}

export async function listImportJobs(
  workspaceId: string,
  params: { kind?: string; status?: string; limit?: number; offset?: number } = {},
): Promise<ImportJob[]> {
  const qs = new URLSearchParams()
  if (params.kind) qs.set('kind', params.kind)
  if (params.status) qs.set('status', params.status)
  qs.set('limit', String(params.limit ?? 20))
  qs.set('offset', String(params.offset ?? 0))
  return withDemo(
    () => http.get<ImportJob[]>(`${ws(workspaceId)}/import-jobs?${qs.toString()}`),
    () => Array.from(demoImportJobs.values()).slice(0, params.limit ?? 20),
  )
}

export async function getImportJob(
  workspaceId: string,
  jobId: string,
): Promise<ImportJobDetail> {
  return withDemo(
    () => http.get<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/${jobId}`),
    () =>
      demoImportJobs.get(jobId) ??
      demoImportJob(workspaceId, 'URL_BATCH', [{ ref: jobId }]),
  )
}

export async function cancelImportJob(
  workspaceId: string,
  jobId: string,
): Promise<ImportJobDetail> {
  return withDemo(
    () => http.post<ImportJobDetail>(`${ws(workspaceId)}/import-jobs/${jobId}/cancel`, {}),
    () => {
      const job = demoImportJobs.get(jobId)
      if (!job) return demoImportJob(workspaceId, 'URL_BATCH', [{ ref: jobId }])
      job.status = 'CANCELLED'
      job.cancelled_at = new Date().toISOString()
      job.cancelled_items = job.items.filter((item) => item.status !== 'SUCCEEDED').length
      return job
    },
  )
}

export async function retryFailedImportItems(
  workspaceId: string,
  jobId: string,
): Promise<ImportJobDetail> {
  return withDemo(
    () =>
      http.post<ImportJobDetail>(
        `${ws(workspaceId)}/import-jobs/${jobId}/retry-failed`,
        {},
      ),
    () => demoImportJobs.get(jobId) ?? demoImportJob(workspaceId, 'URL_BATCH', [{ ref: jobId }]),
  )
}
