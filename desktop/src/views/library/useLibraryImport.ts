import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Archive, FileText, FileUp, FolderClosed, Link, RefreshCw } from 'lucide-vue-next'

import { cancelImportJob, commitKnowledge, getImportJob, importAsset, importFile, importFilesBatch, importOpmlBatch, importRssItemsBatch, importUrl, importUrlBatch, importZipBatch, presignKnowledge, retryFailedImportItems, uploadToPresigned } from '@/api'
import { listRssItems, type RssItem } from '@/api/operations'
import type { Asset, ImportJobDetail } from '@/api/types'
import { useAppStore } from '@/stores/app'

/** 资产库「导入」弹窗的完整状态机：8 种导入模式、文件选择、批量任务轮询。
 *  从 useLibraryController 拆出（行为不变）：控制器把这里返回的状态与动作原样透传，
 *  弹窗与模板不需要知道它们住在哪个文件里。 */
export function useLibraryImport(options: { reload: () => Promise<void> }) {
const app = useAppStore()
const router = useRouter()

type ImportMode =
  | 'text'
  | 'file'
  | 'url'
  | 'urls'
  | 'files'
  | 'zip'
  | 'opml'
  | 'rss'
const importModes: { key: ImportMode; label: string; icon: typeof FileText }[] = [
  { key: 'text', label: '文本', icon: FileText },
  { key: 'file', label: '文件', icon: FileUp },
  { key: 'url', label: 'URL', icon: Link },
  { key: 'urls', label: '批量 URL', icon: Link },
  { key: 'files', label: '批量文件', icon: FileUp },
  { key: 'zip', label: 'ZIP', icon: Archive },
  { key: 'opml', label: 'OPML', icon: FolderClosed },
  { key: 'rss', label: 'RSS 批量', icon: RefreshCw },
]

const importOpen = ref(false)
const importMode = ref<ImportMode>('text')
const MAX_TEXT_CHARS = 2_000_000
const MAX_UPLOAD_MB = 50
const importForm = ref({ title: '', text: '', collection_id: '' })
const importUrlValue = ref('')
const importFileValue = ref<File | null>(null)
const importArchive = ref(false)
const importStatus = ref('')
const importing = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const filesInput = ref<HTMLInputElement | null>(null)
const zipInput = ref<HTMLInputElement | null>(null)
const opmlInput = ref<HTMLInputElement | null>(null)

const importUrlsText = ref('')
const importFilesValue = ref<File[]>([])
const importZipValue = ref<File | null>(null)
const importOpmlValue = ref<File | null>(null)
const importRssRows = ref<RssItem[]>([])
const importRssSelected = ref<string[]>([])
const importRssLoading = ref(false)
const batchJob = ref<ImportJobDetail | null>(null)
let batchPollTimer: ReturnType<typeof setInterval> | null = null

const IMPORT_TERMINAL = new Set(['COMPLETED', 'PARTIAL', 'FAILED', 'CANCELLED'])
const batchProgressPercent = computed(() => {
  const job = batchJob.value
  if (!job || !job.total_items) return 0
  const done = job.succeeded_items + job.skipped_items + job.failed_items + job.cancelled_items
  return Math.min(100, Math.round((done / job.total_items) * 100))
})
const batchStatusText = computed(() => {
  const job = batchJob.value
  if (!job) return ''
  const map: Record<string, string> = {
    QUEUED: '排队中',
    RUNNING: '导入中',
    COMPLETED: '已完成',
    PARTIAL: '部分完成',
    FAILED: '失败',
    CANCELLED: '已取消',
  }
  return map[job.status] ?? job.status
})

function itemStatusLabel(status: string): string {
  const map: Record<string, string> = {
    PENDING: '排队',
    RUNNING: '处理中',
    SUCCEEDED: '成功',
    SKIPPED: '跳过',
    FAILED: '失败',
    CANCELLED: '已取消',
  }
  return map[status] ?? status
}

function setImportMode(mode: ImportMode) {
  importMode.value = mode
  importStatus.value = ''
  if (mode === 'rss') void loadImportRssItems()
}

async function loadImportRssItems() {
  const wsId = app.currentWorkspaceId
  if (!wsId || importRssLoading.value) return
  importRssLoading.value = true
  try {
    const page = await listRssItems(wsId, { only_unimported: true, limit: 100 })
    importRssRows.value = page.items
    importRssSelected.value = importRssSelected.value.filter((id) =>
      page.items.some((row) => row.id === id),
    )
  } catch (e) {
    importRssRows.value = []
    app.toast(e instanceof Error ? e.message : '加载 RSS 条目失败', 'bad')
  } finally {
    importRssLoading.value = false
  }
}

function toggleRssSelection(id: string) {
  importRssSelected.value = importRssSelected.value.includes(id)
    ? importRssSelected.value.filter((value) => value !== id)
    : [...importRssSelected.value, id]
}

function selectAllRssItems() {
  importRssSelected.value =
    importRssSelected.value.length === importRssRows.value.length
      ? []
      : importRssRows.value.map((row) => row.id)
}

function pickFile() {
  fileInput.value?.click()
}

function pickFiles() {
  filesInput.value?.click()
}

function pickZip() {
  zipInput.value?.click()
}

function pickOpml() {
  opmlInput.value?.click()
}

function onFilePicked(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  importFileValue.value = file
  if (file && !importForm.value.title.trim()) {
    importForm.value.title = file.name.replace(/\.[^.]+$/, '')
  }
  importStatus.value = ''
}

function onFilesPicked(event: Event) {
  const input = event.target as HTMLInputElement
  importFilesValue.value = Array.from(input.files ?? []).slice(0, 50)
  importStatus.value = ''
}

function onZipPicked(event: Event) {
  const input = event.target as HTMLInputElement
  importZipValue.value = input.files?.[0] ?? null
  importStatus.value = ''
}

function onOpmlPicked(event: Event) {
  const input = event.target as HTMLInputElement
  importOpmlValue.value = input.files?.[0] ?? null
  importStatus.value = ''
}

function onDropFile(event: DragEvent) {
  const file = event.dataTransfer?.files?.[0] ?? null
  if (!file) return
  importFileValue.value = file
  if (!importForm.value.title.trim()) importForm.value.title = file.name.replace(/\.[^.]+$/, '')
  importStatus.value = ''
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function stopBatchPolling() {
  if (batchPollTimer !== null) {
    clearInterval(batchPollTimer)
    batchPollTimer = null
  }
}

function resetImport() {
  stopBatchPolling()
  importForm.value = { title: '', text: '', collection_id: '' }
  importUrlValue.value = ''
  importFileValue.value = null
  importArchive.value = false
  importStatus.value = ''
  importMode.value = 'text'
  importUrlsText.value = ''
  importFilesValue.value = []
  importZipValue.value = null
  importOpmlValue.value = null
  importRssRows.value = []
  importRssSelected.value = []
  batchJob.value = null
}

async function pollBatch(jobId: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  try {
    const job = await getImportJob(wsId, jobId)
    batchJob.value = job
    if (IMPORT_TERMINAL.has(job.status)) {
      stopBatchPolling()
      importing.value = false
      importStatus.value = ''
      await options.reload()
    } else {
      importing.value = true
      importStatus.value = `批量导入进行中：已完成 ${
        job.succeeded_items + job.skipped_items + job.failed_items + job.cancelled_items
      } / ${job.total_items}`
    }
  } catch (e) {
    stopBatchPolling()
    importing.value = false
    app.toast(e instanceof Error ? e.message : '查询导入进度失败', 'bad')
  }
}

function startBatchPolling(job: ImportJobDetail) {
  stopBatchPolling()
  batchJob.value = job
  if (IMPORT_TERMINAL.has(job.status)) {
    importing.value = false
    return
  }
  importing.value = true
  batchPollTimer = setInterval(() => void pollBatch(job.id), 1500)
}

async function cancelBatch() {
  const wsId = app.currentWorkspaceId
  const job = batchJob.value
  if (!wsId || !job) return
  try {
    const updated = await cancelImportJob(wsId, job.id)
    stopBatchPolling()
    batchJob.value = updated
    importing.value = false
    app.toast('批次已取消', 'ok')
    await options.reload()
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '取消批次失败', 'bad')
  }
}

async function retryFailedBatch() {
  const wsId = app.currentWorkspaceId
  const job = batchJob.value
  if (!wsId || !job) return
  try {
    const updated = await retryFailedImportItems(wsId, job.id)
    app.toast('已重新排入失败项', 'ok')
    startBatchPolling(updated)
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '重试失败项失败', 'bad')
  }
}

function closeBatch() {
  importOpen.value = false
  resetImport()
  void options.reload()
}

async function finishImport(asset: Asset, message: string) {
  const id = asset.id
  app.toast(message, 'ok')
  importOpen.value = false
  resetImport()
  await options.reload()
  await router.push(`/library/${id}`)
}

async function archiveOriginal(wsId: string, file: File) {
  const presign = await presignKnowledge(wsId, file)
  await uploadToPresigned(presign.upload_url, file, presign.headers)
  const committed = await commitKnowledge(wsId, presign.asset_id)
  return committed.asset
}

async function submitImport() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  const collectionId = importForm.value.collection_id || undefined
  importing.value = true
  importStatus.value = ''
  try {
    if (importMode.value === 'text') {
      if (!importForm.value.title.trim() || !importForm.value.text.trim()) return
      if (importForm.value.text.length > MAX_TEXT_CHARS) {
        app.toast(`文本超过 ${MAX_TEXT_CHARS.toLocaleString()} 字符上限，请拆分后导入`, 'bad')
        return
      }
      importStatus.value = '正在分块并建立索引…'
      const out = await importAsset(wsId, {
        title: importForm.value.title.trim(),
        text: importForm.value.text.trim(),
        collection_id: collectionId,
      })
      // 后端返回 { asset, chunks }。文本导入的索引是同步建好的，
      // 所以这里能直接说「已建立索引」，与 url/file 两条路径的说法保持一致。
      await finishImport(out.asset, out.chunks ? `已导入并建立索引，切成 ${out.chunks} 块` : '已导入；正文太短，暂未切块（可补足后重建索引）')
      return
    }

    if (importMode.value === 'url') {
      if (!importUrlValue.value.trim()) return
      importStatus.value = '正在抓取网页正文并建立索引…'
      const out = await importUrl(wsId, importUrlValue.value.trim(), collectionId)
      await finishImport(out.asset, out.chunks ? `已抓取并导入，切成 ${out.chunks} 块` : '已抓取；正文太短，暂未切块')
      return
    }

    if (importMode.value === 'urls') {
      const urls = importUrlsText.value
        .split(/[\s,，]+/)
        .map((value) => value.trim())
        .filter(Boolean)
      if (!urls.length) return
      if (urls.length > 200) {
        app.toast('一次最多导入 200 个 URL', 'bad')
        return
      }
      importStatus.value = '正在创建批量导入批次…'
      const job = await importUrlBatch(wsId, urls, { collection_id: collectionId })
      startBatchPolling(job)
      return
    }

    if (importMode.value === 'files') {
      const files = importFilesValue.value
      if (!files.length) return
      if (files.length > 50) {
        app.toast('一次最多导入 50 个文件', 'bad')
        return
      }
      if (files.some((file) => file.size > MAX_UPLOAD_MB * 1024 * 1024)) {
        app.toast(`单个文件不能超过 ${MAX_UPLOAD_MB}MB`, 'bad')
        return
      }
      if (files.reduce((sum, file) => sum + file.size, 0) > 200 * 1024 * 1024) {
        app.toast('本批文件总大小不能超过 200MB', 'bad')
        return
      }
      importStatus.value = '正在上传文件并创建批次…'
      const job = await importFilesBatch(wsId, files, { collection_id: collectionId })
      startBatchPolling(job)
      return
    }

    if (importMode.value === 'zip') {
      const zip = importZipValue.value
      if (!zip) return
      if (zip.size > MAX_UPLOAD_MB * 1024 * 1024) {
        app.toast(`ZIP 文件不能超过 ${MAX_UPLOAD_MB}MB`, 'bad')
        return
      }
      importStatus.value = '正在展开 ZIP 并创建批次…'
      const job = await importZipBatch(wsId, zip, { collection_id: collectionId })
      startBatchPolling(job)
      return
    }

    if (importMode.value === 'opml') {
      const opml = importOpmlValue.value
      if (!opml) return
      if (opml.size > 5 * 1024 * 1024) {
        app.toast('OPML 文件不能超过 5MB', 'bad')
        return
      }
      importStatus.value = '正在解析 OPML 订阅列表…'
      const job = await importOpmlBatch(wsId, opml)
      startBatchPolling(job)
      return
    }

    if (importMode.value === 'rss') {
      if (!importRssSelected.value.length) return
      if (importRssSelected.value.length > 200) {
        app.toast('一次最多导入 200 条 RSS 内容', 'bad')
        return
      }
      const titles = importRssRows.value
        .filter((row) => importRssSelected.value.includes(row.id))
        .map((row) => row.title)
      importStatus.value = '正在创建 RSS 批量导入批次…'
      const job = await importRssItemsBatch(wsId, importRssSelected.value, titles)
      startBatchPolling(job)
      return
    }

    const file = importFileValue.value
    if (!file) return
    if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
      app.toast(`文件超过 ${MAX_UPLOAD_MB}MB 上限`, 'bad')
      return
    }
    importStatus.value = '正在解析文件并建立索引…'
    const out = await importFile(wsId, file, collectionId, importForm.value.title.trim() || undefined)
    if (importArchive.value) {
      importStatus.value = '正文已入库，正在用预签名上传归档原件…'
      try {
        await archiveOriginal(wsId, file)
        app.toast('原件已归档到知识库', 'ok')
      } catch (err) {
        app.toast(`资产已导入，但原件归档失败：${err instanceof Error ? err.message : '对象存储不可达'}`, 'bad')
      }
    }
    await finishImport(out.asset, out.chunks ? `已解析并导入，切成 ${out.chunks} 块` : '已解析；正文太短，暂未切块')
  } catch (e) {
    importStatus.value = ''
    app.toast(e instanceof Error ? e.message : '导入失败', 'bad')
  } finally {
    importing.value = false
  }
}

return {
  IMPORT_TERMINAL, MAX_TEXT_CHARS, MAX_UPLOAD_MB, batchJob, batchProgressPercent, batchStatusText,
  cancelBatch, closeBatch, formatSize, importArchive, importFileValue, importFilesValue, importForm,
  importMode, importModes, importOpen, importOpmlValue, importRssLoading, importRssRows, importRssSelected,
  importStatus, importUrlValue, importUrlsText, importZipValue, importing, itemStatusLabel, onDropFile,
  onFilePicked, onFilesPicked, onOpmlPicked, onZipPicked, pickFile, pickFiles, pickOpml, pickZip,
  retryFailedBatch, selectAllRssItems, setImportMode, startBatchPolling, stopBatchPolling, submitImport,
  toggleRssSelection,
  // 四个 file input 的模板 ref：弹窗里的 `ref="fileInput"` 绑的是当前组件作用域，
  // 必须从这里导出，pickFile() 里的 fileInput.value?.click() 才拿得到元素。
  fileInput, filesInput, zipInput, opmlInput,
}
}
