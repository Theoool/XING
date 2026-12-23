import { Archive, FileText, FileUp, FolderClosed, Link, RefreshCw } from 'lucide-vue-next'
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { archiveCollection, cancelImportJob, commitKnowledge, createCollection, deleteCollection, emptyTrash, exportAssetMarkdown, exportWorkspaceZip, fetchAssetTags, fetchCollections, fetchFactCheck, fetchTags, getAsset, getImportJob, importAsset, importFile, importFilesBatch, importOpmlBatch, importRssItemsBatch, importUrl, importUrlBatch, importZipBatch, listAssets, listTrash, markReady, presignKnowledge, purgeAsset, retryFailedImportItems, fetchVariants, detachVariant, restoreTrash, trashAsset, updateAsset, updateCollection, uploadToPresigned, waitForTask } from '@/api'
import { listRssItems, type RssItem } from '@/api/operations'
import type { ImportJobDetail } from '@/api/types'
import { addAssetVersion, archiveAsset, archiveTag, createTag, listAssetTags, listAssetVersions, listTags, reindexAsset, restoreArchivedAsset, setAssetTags, type Tag as TagRecord } from '@/api/assets-advanced'
import { chooseTitle, fetchTitleCandidates, generateTitles, type TitleCandidateSet } from '@/api/titles'
import { createRun } from '@/api/editorial'
import type { Asset, Collection, FactCheckItem, TrashedAsset } from '@/api/types'
import { segmentsFromMetadata } from '@/lib/articleMarkdown'
import { on } from '@/lib/bus'
import type { ContentSegment, SocialPlatform } from '@/lib/contentStudio'
import { saveBlob } from '@/lib/download'
import { KIND_LABEL, TYPE_LABEL, fullDate, relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

export function useLibraryController() {
const app = useAppStore()
const route = useRoute()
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

const rows = ref<Asset[]>([])
const tags = ref<{ id: string; name: string }[]>([])
const collections = ref<Collection[]>([])
const detail = ref<Asset | null>(null)
const checks = ref<FactCheckItem[]>([])
const loading = ref(true)
const detailTab = ref<'body' | 'titles' | 'meta' | 'check' | 'variants' | 'publish'>('body')
const titleCandidates = ref<TitleCandidateSet | null>(null)
const titleBusy = ref(false)
let titlePollTimer: ReturnType<typeof setInterval> | null = null
let titlePollStarted = 0
let titlePollContentId: string | null = null
const TITLE_POLL_MS = 2000
const TITLE_POLL_MAX_MS = 120_000
const TITLE_STYLE_LABEL: Record<string, string> = {
  OPINION: '观点',
  NUMBER: '数字',
  CONTRAST: '反差',
  QUESTION: '提问',
  HOWTO: '方法',
}

const q = ref('')
const status = ref<'ALL' | 'DRAFT' | 'READY' | 'ARCHIVED'>('ALL')
const type = ref<'ALL' | 'ARTICLE' | 'NOTE' | 'POST' | 'BRIEF'>('ALL')
const collectionFilter = ref('')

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

const collectionOpen = ref(false)
const collectionForm = ref({ name: '', description: '', kind: 'SERIES' as Collection['kind'] })
const editingCollection = ref('')
const editCollectionName = ref('')
const collectionBusy = ref(false)

const hasMore = ref(false)
const loadingMore = ref(false)

const trashOpen = ref(false)
const trashLoading = ref(false)
const trashRows = ref<TrashedAsset[]>([])
const exporting = ref('')

const wechatOpen = ref(false)
const illustrationOpen = ref(false)
const illustrationRefreshKey = ref(0)
const studioOpen = ref(false)
const studioPlatform = ref<SocialPlatform>('wechat')
const extraBusy = ref('')
const canWrite = computed(
  () => app.currentWorkspace?.permissions?.includes('content:write') || app.currentWorkspace?.role === 'OWNER',
)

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

const versionsOpen = ref(false)
const variantRows = ref<Asset[]>([])
const variantLoading = ref(false)
const assetVersions = ref<{ id: string; version_number: number; title?: string | null; body: string; created_at: string; created_by: string | null }[]>([])
const versionForm = ref({ title: '', body: '', summary: '' })

const tagsOpen = ref(false)
const tagRows = ref<TagRecord[]>([])
const assetTagIds = ref<string[]>([])
const newTagForm = ref({ dimension: 'TOPIC', name: '' })
const permissionsOpen = ref(false)
const permissionTarget = ref<{ type: 'CONTENT' | 'COLLECTION'; id: string; title: string } | null>(null)

const statusOptions = [
  { value: 'ALL', label: '全部' },
  { value: 'DRAFT', label: '草稿' },
  { value: 'READY', label: '已定稿' },
  { value: 'ARCHIVED', label: '已归档' },
] as const

const typeOptions = [
  { value: 'ALL', label: '全部形态' },
  { value: 'ARTICLE', label: '长文' },
  { value: 'NOTE', label: '笔记' },
  { value: 'POST', label: '帖子' },
  { value: 'BRIEF', label: '简报' },
] as const

const collectionKindLabel: Record<Collection['kind'], string> = {
  SERIES: '系列',
  PROJECT: '项目',
  CLIENT: '客户',
  TOPIC: '主题',
}

const collectionKindOptions = Object.entries(collectionKindLabel).map(([value, label]) => ({ value, label }))
const activeCollections = computed(() => collections.value.filter((x) => x.status === 'ACTIVE'))
const collectionFilterOptions = computed(() => [
  { value: '', label: '全部集合' },
  ...activeCollections.value.map((c) => ({ value: c.id, label: c.name })),
])
const collectionMoveOptions = computed(() => [
  { value: '', label: '不归入集合' },
  ...activeCollections.value.map((c) => ({ value: c.id, label: c.name })),
])
const TAG_DIMENSION_OPTIONS = [
  { value: 'TOPIC', label: '主题' },
  { value: 'AUDIENCE', label: '受众' },
  { value: 'FUNNEL', label: '漏斗' },
  { value: 'GENRE', label: '体裁' },
  { value: 'CHANNEL', label: '渠道' },
  { value: 'SENSITIVITY', label: '敏感度' },
]

const PAGE_SIZE = 100

function assetQuery(offset = 0) {
  return {
    limit: PAGE_SIZE,
    offset,
    q: q.value || undefined,
    status: status.value === 'ALL' ? undefined : status.value,
    asset_type: type.value === 'ALL' ? undefined : type.value,
    collection_id: collectionFilter.value || undefined,
  }
}

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) {
    loading.value = false
    return
  }
  loading.value = true
  const fetched = await listAssets(wsId, assetQuery()).catch(() => [])
  rows.value = fetched
  hasMore.value = fetched.length === PAGE_SIZE
  loading.value = false
}

async function loadMore() {
  const wsId = app.currentWorkspaceId
  if (!wsId || loadingMore.value || !hasMore.value) return
  loadingMore.value = true
  try {
    const fetched = await listAssets(wsId, assetQuery(rows.value.length))
    rows.value = [...rows.value, ...fetched]
    hasMore.value = fetched.length === PAGE_SIZE
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '加载失败', 'bad')
  } finally {
    loadingMore.value = false
  }
}

async function loadRefs() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  ;[tags.value, collections.value] = await Promise.all([
    fetchTags(wsId).catch(() => []),
    fetchCollections(wsId).catch(() => []),
  ])
}

function stopTitlePolling() {
  if (titlePollTimer !== null) {
    clearInterval(titlePollTimer)
    titlePollTimer = null
  }
  titlePollContentId = null
}

/** 仅暂停计时器，保留正在轮询的资产，回到页面时可续上。 */
function pauseTitlePolling() {
  if (titlePollTimer !== null) {
    clearInterval(titlePollTimer)
    titlePollTimer = null
  }
}

function resumeTitlePolling() {
  if (titlePollTimer !== null || !titlePollContentId) return
  if (titleCandidates.value?.status !== 'pending') return
  const contentId = titlePollContentId
  titlePollTimer = setInterval(() => void pollTitles(contentId), TITLE_POLL_MS)
}

async function pollTitles(contentId: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId || detail.value?.id !== contentId) {
    stopTitlePolling()
    return
  }
  if (Date.now() - titlePollStarted > TITLE_POLL_MAX_MS) {
    stopTitlePolling()
    return
  }
  try {
    const next = await fetchTitleCandidates(wsId, contentId)
    if (detail.value?.id !== contentId) return
    const wasPending = titleCandidates.value?.status === 'pending'
    titleCandidates.value = next
    if (next.status !== 'pending') {
      stopTitlePolling()
      if (next.status === 'ready' && wasPending) {
        app.toast('标题候选已生成', 'ok')
        if (detail.value) {
          detail.value = {
            ...detail.value,
            title: next.recommended_title,
            summary: next.summary || detail.value.summary,
          }
          rows.value = rows.value.map((row) =>
            row.id === contentId ? { ...row, title: next.recommended_title } : row,
          )
        }
      }
    }
  } catch {
    // 轮询偶发失败不打断页面，下一拍再试；超过上限自然停止。
  }
}

function startTitlePolling(contentId: string) {
  stopTitlePolling()
  titlePollStarted = Date.now()
  titlePollContentId = contentId
  titlePollTimer = setInterval(() => void pollTitles(contentId), TITLE_POLL_MS)
}

async function openAsset(id: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  stopTitlePolling()
  const [asset, checkRows, assetTags, titles] = await Promise.all([
    getAsset(wsId, id).catch(() => null),
    fetchFactCheck(wsId, id).catch(() => []),
    fetchAssetTags(wsId, id).catch(() => []),
    fetchTitleCandidates(wsId, id).catch(() => null),
  ])
  detail.value = asset ? { ...asset, tags: assetTags.map((t) => t.name) } : null
  checks.value = checkRows
  titleCandidates.value = titles
  detailTab.value = 'body'
  if (titles?.status === 'pending' && detail.value?.id === id) startTitlePolling(id)
}

async function regenerateTitles() {
  const wsId = app.currentWorkspaceId
  const contentId = detail.value?.id
  if (!wsId || !contentId || titleBusy.value) return
  titleBusy.value = true
  try {
    const next = await generateTitles(wsId, contentId)
    if (detail.value?.id !== contentId) return
    titleCandidates.value = next
    if (next.status === 'pending') {
      app.toast('已开始生成标题候选', 'ok')
      startTitlePolling(contentId)
    } else {
      app.toast('标题候选已就绪', 'ok')
    }
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '生成标题失败', 'bad')
  } finally {
    titleBusy.value = false
  }
}

async function copyTitle(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    app.toast('已复制标题', 'ok')
  } catch {
    app.toast('复制失败，请手动选择文字复制', 'bad')
  }
}

async function selectTitle(title: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId || !detail.value) return
  try {
    const updated = await chooseTitle(wsId, detail.value.id, title)
    detail.value = { ...detail.value, title: updated.title }
    rows.value = rows.value.map((row) =>
      row.id === updated.id ? { ...row, title: updated.title } : row,
    )
    app.toast('标题已切换', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '切换标题失败', 'bad')
  }
}

watch(
  () => route.params.id,
  (id) => {
    stopTitlePolling()
    if (typeof id === 'string' && id) void openAsset(id)
    else detail.value = null
  },
  { immediate: true },
)

watch([q, status, type, collectionFilter], () => {
  void load()
})

watch(
  () => route.query.import,
  (v) => {
    if (v === '1') {
      importOpen.value = true
      void router.replace({ path: '/library', query: {} })
    }
  },
  { immediate: true },
)

let offExport: (() => void) | null = null
let libraryActivated = false
onMounted(async () => {
  await load()
  await loadRefs()
  offExport = on('asset:export', () => {
    void exportAll()
  })
})
// 页面被缓存：离开时停掉后台轮询，回来时重新取列表并续上未结束的批次 / 标题轮询。
onDeactivated(() => {
  stopBatchPolling()
  pauseTitlePolling()
})
onActivated(() => {
  if (!libraryActivated) {
    libraryActivated = true
    return
  }
  void load()
  void loadRefs()
  const job = batchJob.value
  if (job && !IMPORT_TERMINAL.has(job.status)) startBatchPolling(job)
  resumeTitlePolling()
})
onBeforeUnmount(() => {
  offExport?.()
  stopBatchPolling()
  stopTitlePolling()
})

const filteredNote = computed(() => {
  const parts: string[] = []
  if (q.value) parts.push(`关键词「${q.value}」`)
  if (status.value !== 'ALL') parts.push(statusOptions.find((s) => s.value === status.value)?.label ?? '')
  if (type.value !== 'ALL') parts.push(typeOptions.find((t) => t.value === type.value)?.label ?? '')
  if (collectionFilter.value) {
    const name = collections.value.find((c) => c.id === collectionFilter.value)?.name
    if (name) parts.push(`集合「${name}」`)
  }
  return parts.filter(Boolean).length ? parts.join(' · ') : '全部资产'
})

function select(id: string) {
  void router.push(`/library/${id}`)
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
      await load()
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
    await load()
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
  void load()
}

async function finishImport(asset: Asset, message: string) {
  const id = asset.id
  app.toast(message, 'ok')
  importOpen.value = false
  resetImport()
  await load()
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

async function doReady() {
  if (!detail.value) return
  const wsId = app.currentWorkspaceId
  const updated = await markReady(wsId, detail.value.id).catch(() => null)
  if (updated) {
    app.toast('已署名定稿', 'ok')
    detail.value = { ...detail.value, status: 'READY' }
    await load()
  }
}

/**
 * 删除相关动作统一走 ConfirmDialog。
 *
 * 用 ``pending`` 描述「要确认什么」，而不是给每个动作一个布尔量：三个动作
 * （移入回收站 / 彻底删除 / 清空）共用同一个对话框，少三个状态变量，也不会
 * 出现「两个框同时打开」。
 */
type PendingKind = 'trash' | 'purge' | 'empty'

const pending = ref<PendingKind | null>(null)
const pendingAsset = ref<TrashedAsset | Asset | null>(null)

const pendingCopy = computed(() => {
  if (pending.value === 'trash') {
    return {
      title: '移入回收站',
      body: `《${pendingAsset.value?.title ?? ''}》将移入回收站，30 天内可以恢复。恢复后版本、标签与引用关系都不变。`,
      confirmText: '移入回收站',
      danger: false,
    }
  }
  if (pending.value === 'purge') {
    return {
      title: '彻底删除',
      body: `《${pendingAsset.value?.title ?? ''}》将被永久删除，正文、版本、标签一起消失，**无法恢复**。确认不再需要它了？`,
      confirmText: '永久删除',
      danger: true,
    }
  }
  return {
    title: '清空回收站',
    body: `回收站里的 ${trashRows.value.length} 篇资产将被永久删除，**无法恢复**。想留的请先恢复。`,
    confirmText: '全部删除',
    danger: true,
  }
})

async function runPending() {
  const wsId = app.currentWorkspaceId
  if (pending.value === 'trash' && pendingAsset.value) {
    await trashAsset(wsId, pendingAsset.value.id)
    app.toast('已移入回收站，30 天内可恢复')
    detail.value = null
    await load()
    void router.push('/library')
  } else if (pending.value === 'purge' && pendingAsset.value) {
    await purgeAsset(wsId, pendingAsset.value.id)
    app.toast(`已彻底删除《${pendingAsset.value.title}》`, 'ok')
    trashRows.value = trashRows.value.filter((r) => r.id !== pendingAsset.value?.id)
    await load()
  } else if (pending.value === 'empty') {
    const result = await emptyTrash(wsId)
    if (result.skipped > 0) {
      app.toast(
        `已删除 ${result.purged} 篇，${result.skipped} 篇仍有下游产物引用未删除`,
        'bad',
      )
    } else {
      app.toast(result.purged ? `已清空回收站，删除 ${result.purged} 篇` : '回收站已经是空的', 'ok')
    }
    trashRows.value = await listTrash(wsId).catch(() => [])
    await load()
  }
}

function doTrash() {
  if (!detail.value) return
  pendingAsset.value = detail.value
  pending.value = 'trash'
}

function askPurge(row: TrashedAsset) {
  pendingAsset.value = row
  pending.value = 'purge'
}

function askEmpty() {
  pending.value = 'empty'
}

function closePending() {
  pending.value = null
  pendingAsset.value = null
}

async function exportOne() {
  if (!detail.value) return
  const wsId = app.currentWorkspaceId
  exporting.value = 'one'
  try {
    const { blob, filename } = await exportAssetMarkdown(wsId, detail.value.id)
    const saved = await saveBlob(blob, filename)
    app.toast(saved ? `已导出：${saved}` : '已取消导出', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '导出失败', 'bad')
  } finally {
    exporting.value = ''
  }
}

async function exportAll() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  exporting.value = 'all'
  try {
    const { blob, filename } = await exportWorkspaceZip(wsId)
    const saved = await saveBlob(blob, filename)
    app.toast(saved ? `整库已导出：${saved}` : '已取消导出', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '整库导出失败', 'bad')
  } finally {
    exporting.value = ''
  }
}

async function openTrash() {
  trashOpen.value = true
  trashLoading.value = true
  try {
    trashRows.value = await listTrash(app.currentWorkspaceId)
  } finally {
    trashLoading.value = false
  }
}

async function restoreOne(row: TrashedAsset) {
  try {
    await restoreTrash(app.currentWorkspaceId, row.id)
    app.toast(`已恢复《${row.title}》`, 'ok')
    trashRows.value = trashRows.value.filter((r) => r.id !== row.id)
    await load()
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '恢复失败', 'bad')
  }
}

async function createNewCollection() {
  const name = collectionForm.value.name.trim()
  if (!name) return
  collectionBusy.value = true
  try {
    const created = await createCollection(app.currentWorkspaceId, {
      name,
      description: collectionForm.value.description.trim() || undefined,
      kind: collectionForm.value.kind,
    })
    collectionForm.value = { name: '', description: '', kind: 'SERIES' }
    collections.value = await fetchCollections(app.currentWorkspaceId)
    collectionFilter.value = created.id
    collectionOpen.value = false
    app.toast(`集合「${created.name}」已创建并筛选`, 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '创建集合失败', 'bad')
  } finally {
    collectionBusy.value = false
  }
}

function startRename(c: Collection) {
  editingCollection.value = c.id
  editCollectionName.value = c.name
}

async function saveRename(c: Collection) {
  const name = editCollectionName.value.trim()
  if (!name || name === c.name) {
    editingCollection.value = ''
    return
  }
  try {
    await updateCollection(app.currentWorkspaceId, c.id, { name })
    collections.value = await fetchCollections(app.currentWorkspaceId)
    app.toast('集合名已更新', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '重命名失败', 'bad')
  } finally {
    editingCollection.value = ''
  }
}

async function archiveOne(c: Collection) {
  try {
    await archiveCollection(app.currentWorkspaceId, c.id)
    collections.value = await fetchCollections(app.currentWorkspaceId)
    if (collectionFilter.value === c.id) collectionFilter.value = ''
    app.toast(`集合「${c.name}」已归档`, 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '归档失败', 'bad')
  }
}

async function deleteOne(c: Collection) {
  try {
    await deleteCollection(app.currentWorkspaceId, c.id)
    collections.value = await fetchCollections(app.currentWorkspaceId)
    if (collectionFilter.value === c.id) collectionFilter.value = ''
    app.toast(`已删除集合「${c.name}」，里面的资产还在库里`, 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '删除失败', 'bad')
  }
}

function filterByCollection(c: Collection) {
  collectionFilter.value = c.id
  collectionOpen.value = false
}

async function moveToCollection(value: string) {
  if (!detail.value) return
  try {
    const updated = await updateAsset(app.currentWorkspaceId, detail.value.id, {
      collection_id: value || null,
    })
    detail.value = updated
    await load()
    app.toast(value ? '已移入集合' : '已移出集合', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '移动失败', 'bad')
  }
}

async function startWorkFromContent() {
  if (!detail.value) return
  try {
    const result = await createRun(app.currentWorkspaceId, { content_id: detail.value.id })
    router.push(`/workflows/work_${result.run.id}`)
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '创建作品失败', 'bad')
  }
}

async function openVariants() {
  if (!detail.value) return
  detailTab.value = 'variants'
  variantLoading.value = true
  try {
    variantRows.value = await fetchVariants(app.currentWorkspaceId, detail.value.id)
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '读取变体失败', 'bad')
  } finally {
    variantLoading.value = false
  }
}

async function detachVariantRow(asset: Asset) {
  if (!detail.value) return
  const ok = await app.confirm({
    title: '脱离母资产',
    body: `让「${asset.title}」脱离母资产？正文与版本都会保留。`,
    confirmText: '脱离',
  })
  if (!ok) return
  try {
    await detachVariant(app.currentWorkspaceId, asset.id)
    await openVariants()
    app.toast('变体已脱钩', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '脱钩失败', 'bad')
  }
}

async function openVersions() {
  if (!detail.value) return
  versionsOpen.value = true
  assetVersions.value = await listAssetVersions(app.currentWorkspaceId, detail.value.id).catch(() => [])
  versionForm.value = {
    title: detail.value.title,
    body: detail.value.current_version?.body ?? '',
    summary: '',
  }
}

async function saveVersion() {
  if (!detail.value || !versionForm.value.body.trim()) return
  extraBusy.value = 'version'
  try {
    await addAssetVersion(app.currentWorkspaceId, detail.value.id, {
      title: versionForm.value.title || undefined,
      body: versionForm.value.body,
      change_summary: versionForm.value.summary || '人工新增版本',
      source: 'human:edit',
    })
    await openAsset(detail.value.id)
    await openVersions()
    app.toast('新版本已保存', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { extraBusy.value = '' }
}

async function archiveCurrent() {
  if (!detail.value) return
  extraBusy.value = 'archive'
  try {
    detail.value = await archiveAsset(app.currentWorkspaceId, detail.value.id)
    await load()
    app.toast('已归档', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '归档失败', 'bad') }
  finally { extraBusy.value = '' }
}

async function restoreCurrent() {
  if (!detail.value) return
  extraBusy.value = 'restore'
  try {
    detail.value = await restoreArchivedAsset(app.currentWorkspaceId, detail.value.id)
    await load()
    app.toast('已恢复', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '恢复失败', 'bad') }
  finally { extraBusy.value = '' }
}

async function reindexCurrent() {
  if (!detail.value) return
  extraBusy.value = 'reindex'
  try {
    const ref = await reindexAsset(app.currentWorkspaceId, detail.value.id)
    await waitForTask(app.currentWorkspaceId, ref.task_id, () => undefined, 1200, 120000)
    app.toast('已重新索引', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '重索引失败', 'bad') }
  finally { extraBusy.value = '' }
}

function openAssetPermissions() {
  if (!detail.value) return
  permissionTarget.value = { type: 'CONTENT', id: detail.value.id, title: detail.value.title }
  permissionsOpen.value = true
}

function openCollectionPermissions(c: Collection) {
  permissionTarget.value = { type: 'COLLECTION', id: c.id, title: c.name }
  permissionsOpen.value = true
}

function openStudio(platform: SocialPlatform = 'wechat') {
  if (!detail.value) {
    app.toast('先打开一篇成稿', 'bad')
    return
  }
  studioPlatform.value = platform
  studioOpen.value = true
}

async function onStudioSaved() {
  await load()
  if (detailTab.value === 'variants') await openVariants()
  app.toast('分发包已保存到资产库', 'ok')
}

function isSocialVariant(item: Asset): boolean {
  return item.title.startsWith('【微信贴图】') || item.title.startsWith('【小红书】')
}

function variantPlatformLabel(item: Asset): string {
  return item.title.startsWith('【小红书】') ? '小红书贴图' : item.title.startsWith('【微信贴图】') ? '微信贴图' : TYPE_LABEL[item.asset_type] ?? item.asset_type
}

async function openTags() {
  if (!detail.value) return
  tagsOpen.value = true
  const [all, current] = await Promise.all([
    listTags(app.currentWorkspaceId).catch(() => []),
    listAssetTags(app.currentWorkspaceId, detail.value.id).catch(() => []),
  ])
  tagRows.value = all
  assetTagIds.value = current.map((t) => t.id)
}

async function createNewTag() {
  if (!newTagForm.value.name.trim()) return
  try {
    const tag = await createTag(app.currentWorkspaceId, {
      dimension: newTagForm.value.dimension,
      name: newTagForm.value.name.trim(),
    })
    tagRows.value.unshift(tag)
    newTagForm.value.name = ''
    app.toast('标签已创建', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '创建失败', 'bad') }
}

async function archiveTagRow(tag: TagRecord) {
  try {
    const updated = await archiveTag(app.currentWorkspaceId, tag.id)
    Object.assign(tag, updated)
    assetTagIds.value = assetTagIds.value.filter((id) => id !== tag.id)
    app.toast('标签已归档', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '归档失败', 'bad') }
}

async function saveAssetTags() {
  if (!detail.value) return
  extraBusy.value = 'tags'
  try {
    await setAssetTags(app.currentWorkspaceId, detail.value.id, assetTagIds.value.slice(0, 8))
    await openAsset(detail.value.id)
    tagsOpen.value = false
    app.toast('标签已保存', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { extraBusy.value = '' }
}

function reviseCurrent() {
  if (detail.value) void router.push(`/revise/${detail.value.id}`)
}

const contentSegments = computed<ContentSegment[]>(() =>
  segmentsFromMetadata(detail.value?.current_version?.metadata),
)

const conflictCount = computed(() => checks.value.filter((c) => c.verdict === 'CONFLICT').length)

  return { IMPORT_TERMINAL, KIND_LABEL, MAX_TEXT_CHARS, MAX_UPLOAD_MB, TAG_DIMENSION_OPTIONS, TITLE_STYLE_LABEL, TYPE_LABEL, app, archiveCurrent, archiveOne, archiveTagRow, askEmpty, askPurge, assetTagIds, assetVersions, batchJob, batchProgressPercent, batchStatusText, canWrite, cancelBatch, checks, closeBatch, closePending, collectionBusy, collectionFilter, collectionFilterOptions, collectionForm, collectionKindLabel, collectionKindOptions, collectionMoveOptions, collectionOpen, collections, conflictCount, copyTitle, createNewCollection, createNewTag, deleteOne, detachVariantRow, detail, detailTab, doReady, doTrash, editCollectionName, editingCollection, exportAll, exportOne, exporting, extraBusy, filterByCollection, filteredNote, formatSize, fullDate, hasMore, illustrationOpen, illustrationRefreshKey, importArchive, importFileValue, importFilesValue, importForm, importMode, importModes, importOpen, importOpmlValue, importRssLoading, importRssRows, importRssSelected, importStatus, importUrlValue, importUrlsText, importZipValue, importing, isSocialVariant, itemStatusLabel, reload: load, loadMore, loading, loadingMore, moveToCollection, newTagForm, onDropFile, onFilePicked, onFilesPicked, onOpmlPicked, onStudioSaved, onZipPicked, openAssetPermissions, openCollectionPermissions, openStudio, openTags, openTrash, openVariants, openVersions, contentSegments, pending, pendingCopy, permissionTarget, permissionsOpen, pickFile, pickFiles, pickOpml, pickZip, q, regenerateTitles, reindexCurrent, relativeTime, restoreCurrent, restoreOne, retryFailedBatch, reviseCurrent, router, rows, runPending, saveAssetTags, saveRename, saveVersion, select, selectAllRssItems, selectTitle, setImportMode, startRename, startWorkFromContent, status, statusOptions, studioOpen, studioPlatform, submitImport, tagRows, tagsOpen, titleBusy, titleCandidates, toggleRssSelection, trashLoading, trashOpen, trashRows, type, typeOptions, variantLoading, variantPlatformLabel, variantRows, versionForm, versionsOpen, wechatOpen }
}
