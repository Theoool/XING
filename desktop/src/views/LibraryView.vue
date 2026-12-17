<script setup lang="ts">
import {
  CheckCheck,
  Copy,
  Download,
  History,
  FileText,
  FileUp,
  FolderClosed,
  FolderPlus,
  Import,
  Link,
  LayoutTemplate,
  Images,
  PenLine,
  MessageSquare,
  Archive,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Tag,
  Trash2,
  Upload,
  X,
} from 'lucide-vue-next'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  archiveCollection,
  cancelImportJob,
  commitKnowledge,
  createCollection,
  deleteCollection,
  emptyTrash,
  exportAssetMarkdown,
  exportWorkspaceZip,
  fetchAssetTags,
  fetchCollections,
  fetchFactCheck,
  fetchTags,
  getAsset,
  getImportJob,
  importAsset,
  importFile,
  importFilesBatch,
  importOpmlBatch,
  importRssItemsBatch,
  importUrl,
  importUrlBatch,
  importZipBatch,
  listAssets,
  listTrash,
  markReady,
  presignKnowledge,
  purgeAsset,
  retryFailedImportItems,
  fetchVariants,
  detachVariant,
  restoreTrash,
  trashAsset,
  updateAsset,
  updateCollection,
  uploadToPresigned,
  waitForTask,
} from '@/api'
import { listRssItems, type RssItem } from '@/api/operations'
import type { ImportJobDetail } from '@/api/types'
import {
  addAssetVersion,
  archiveAsset,
  archiveTag,
  createTag,
  listAssetTags,
  listAssetVersions,
  listTags,
  reindexAsset,
  restoreArchivedAsset,
  setAssetTags,
  type Tag as TagRecord,
} from '@/api/assets-advanced'
import {
  chooseTitle,
  fetchTitleCandidates,
  generateTitles,
  type TitleCandidateSet,
} from '@/api/titles'
import { createRun } from '@/api/editorial'
import type { Asset, Collection, FactCheckItem, TrashedAsset } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ResourcePermissionsModal from '@/components/ResourcePermissionsModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import StatusChip from '@/components/StatusChip.vue'
import ArticleVisualWorkspace from '@/components/ArticleVisualWorkspace.vue'
import PublicationPanel from '@/components/publication/PublicationPanel.vue'
import SocialStudioModal from '@/components/SocialStudioModal.vue'
import WechatExportModal from '@/components/WechatExportModal.vue'
import { on } from '@/lib/bus'
import type { SocialPlatform } from '@/lib/contentStudio'
import { saveBlob } from '@/lib/download'
import { KIND_LABEL, TYPE_LABEL, fullDate, relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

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
const assetVersions = ref<{ id: string; version_number: number; body: string; created_at: string; created_by: string | null }[]>([])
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
onMounted(async () => {
  await load()
  await loadRefs()
  offExport = on('asset:export', () => {
    void exportAll()
  })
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
  if (!window.confirm(`让「${asset.title}」脱离母资产？正文与版本都会保留。`)) return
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

const paragraphs = computed(() => {
  const body = detail.value?.current_version?.body ?? ''
  const blocks = body
    .split(/\n{2,}/)
    .map((p) => p.trim())
    .filter(Boolean)
  const first = blocks[0]
  const heading = first?.startsWith('# ') ? first.replace(/^#\s*/, '').trim() : ''
  const title = (detail.value?.title ?? '').trim()
  if (heading.length >= 6 && (heading === title || title.includes(heading))) {
    blocks.shift()
  }
  return blocks
})

const conflictCount = computed(() => checks.value.filter((c) => c.verdict === 'CONFLICT').length)
</script>

<template>
  <div class="lib">
    <header class="lib__head">
      <div class="lib__title-row">
        <div class="col" style="gap: 2px; min-width: 0">
          <span class="eyebrow">资产库</span>
          <h1 class="page-head__title" style="font-size: var(--text-xl)">所有内容资产</h1>
          <span class="mono muted">{{ rows.length }} 篇 · {{ filteredNote }}</span>
        </div>

        <div class="lib__actions">
          <button class="btn btn--sm btn--ghost" @click="collectionOpen = true" title="集合管理">
            <FolderPlus :size="14" :stroke-width="1.8" />集合
          </button>
          <button class="btn btn--sm btn--ghost" @click="router.push('/library/knowledge')" title="知识条目">
            <FileText :size="14" :stroke-width="1.8" />知识
          </button>
          <button class="btn btn--sm btn--ghost" @click="openTrash" title="回收站">
            <Trash2 :size="14" :stroke-width="1.8" />回收站
          </button>
          <button class="btn btn--sm" :disabled="!!exporting" @click="exportAll" title="导出整库 ZIP">
            <Download :size="14" :stroke-width="1.8" />{{ exporting === 'all' ? '导出中…' : '导出' }}
          </button>
          <button class="btn btn--primary" @click="importOpen = true">
            <Import :size="14" :stroke-width="1.9" />导入
          </button>
        </div>
      </div>

      <div class="lib__filters">
        <div class="lib__search">
          <Search :size="14" :stroke-width="1.7" style="color: var(--muted)" />
          <input v-model="q" placeholder="搜索标题、摘要、标签" spellcheck="false" />
          <button v-if="q" class="icon-btn" style="width: 22px; height: 22px" @click="q = ''">
            <X :size="12" />
          </button>
        </div>

        <div class="segmented">
          <button
            v-for="s in statusOptions"
            :key="s.value"
            class="segmented__item"
            :class="{ 'is-active': status === s.value }"
            @click="status = s.value"
          >
            {{ s.label }}
          </button>
        </div>

        <BaseSelect v-model="type" :options="typeOptions" width="124px" size="sm" />
        <BaseSelect v-model="collectionFilter" :options="collectionFilterOptions" width="136px" size="sm" />
      </div>
    </header>

    <div class="lib__body">
      <div class="lib__list">
        <div class="list-head">
          <span style="width: 22px" />
          <span class="grow">标题</span>
          <span style="width: 62px">形态</span>
          <span style="width: 150px">标签</span>
          <span style="width: 76px">状态</span>
          <span style="width: 78px; text-align: right">更新</span>
        </div>

        <div v-if="loading" class="col gap-2" style="padding: var(--s4)">
          <div v-for="i in 8" :key="i" class="skeleton" style="height: 44px" />
        </div>

        <EmptyState
          v-else-if="!rows.length"
          title="这个范围里没有资产"
          body="换个筛选条件，或者先导入一篇：粘贴正文即可，分块与索引会自动完成。"
        >
          <template #icon><FolderClosed :size="18" :stroke-width="1.6" /></template>
          <template #action>
            <button class="btn btn--primary btn--sm" @click="importOpen = true">导入第一篇</button>
          </template>
        </EmptyState>

        <button
          v-for="a in rows"
          v-else
          :key="a.id"
          class="list-row"
          :class="{ 'is-active': detail?.id === a.id }"
          @click="select(a.id)"
        >
          <span class="list-row__bar" />
          <FileText :size="15" :stroke-width="1.6" style="color: var(--ink-3); flex: none" />
          <span class="grow" style="min-width: 0; text-align: left">
            <span class="list-row__title truncate">{{ a.title }}</span>
            <span class="list-row__sub truncate">{{ a.summary || '暂无摘要' }}</span>
          </span>
          <span class="mono" style="width: 62px; color: var(--ink-3)">{{ TYPE_LABEL[a.asset_type] ?? a.asset_type }}</span>
          <span style="width: 150px; display: flex; gap: 4px; overflow: hidden">
            <span v-for="t in (a.tags ?? []).slice(0, 2)" :key="t" class="tag">{{ t }}</span>
          </span>
          <span style="width: 76px"><StatusChip :status="a.status" /></span>
          <span class="mono" style="width: 78px; text-align: right; color: var(--muted)">{{ relativeTime(a.updated_at) }}</span>
        </button>
        <button
          v-if="!loading && hasMore"
          class="btn btn--sm btn--ghost"
          style="margin: 12px auto"
          :disabled="loadingMore"
          @click="loadMore"
        >
          {{ loadingMore ? '加载中…' : '加载更多' }}
        </button>
      </div>

      <aside class="inspector">
        <template v-if="detail">
          <div class="inspector__head">
            <div class="row gap-2" style="flex-wrap: wrap">
              <span class="chip chip--plain">{{ TYPE_LABEL[detail.asset_type] ?? detail.asset_type }}</span>
              <span class="chip chip--plain">{{ KIND_LABEL[detail.asset_kind] ?? detail.asset_kind }}</span>
              <StatusChip :status="detail.status" />
              <span v-if="conflictCount" class="chip chip--bad"><i class="dot" />{{ conflictCount }} 处冲突</span>
            </div>
            <h2 class="inspector__title display">{{ detail.title }}</h2>
            <p v-if="detail.summary" class="inspector__summary">{{ detail.summary }}</p>
          </div>

          <div class="inspector__tabs">
            <button :class="{ 'is-on': detailTab === 'body' }" @click="detailTab = 'body'">正文</button>
            <button :class="{ 'is-on': detailTab === 'titles' }" @click="detailTab = 'titles'">标题</button>
            <button :class="{ 'is-on': detailTab === 'check' }" @click="detailTab = 'check'">
              事实检查
              <span v-if="checks.length" class="mono">{{ checks.length }}</span>
            </button>
            <button :class="{ 'is-on': detailTab === 'variants' }" @click="openVariants">变体</button>
            <button :class="{ 'is-on': detailTab === 'publish' }" @click="detailTab = 'publish'">发布</button>
            <button :class="{ 'is-on': detailTab === 'meta' }" @click="detailTab = 'meta'">元数据</button>
          </div>

          <div class="inspector__scroll">
            <template v-if="detailTab === 'body'">
              <div class="prose selectable">
                <template v-for="(p, i) in paragraphs" :key="i">
                  <h3 v-if="p.startsWith('## ')" class="prose__h">{{ p.replace(/^##\s*/, '') }}</h3>
                  <p v-else-if="p.startsWith('# ')" class="prose__h prose__h--1">{{ p.replace(/^#\s*/, '') }}</p>
                  <p v-else class="prose__p">{{ p }}</p>
                </template>
                <div v-if="!paragraphs.length" class="muted" style="font-size: var(--text-sm)">这篇还没有正文。</div>
              </div>
            </template>

            <template v-else-if="detailTab === 'titles'">
              <div class="col gap-2">
                <div class="row gap-2" style="align-items: center; margin-bottom: 4px">
                  <span class="mono muted grow">标题候选</span>
                  <button
                    class="btn btn--sm"
                    :disabled="!canWrite || titleBusy || titleCandidates?.status === 'pending'"
                    @click="regenerateTitles"
                  >
                    <RefreshCw
                      :size="12"
                      :class="{ spin: titleBusy || titleCandidates?.status === 'pending' }"
                    />
                    {{
                      titleCandidates?.status === 'pending'
                        ? '生成中…'
                        : titleCandidates?.status === 'ready'
                          ? '重新生成'
                          : '生成标题'
                    }}
                  </button>
                </div>

                <div v-if="titleCandidates?.status === 'pending'" class="card card--pad">
                  <div class="mono muted">正在生成标题候选</div>
                  <p style="margin: 6px 0 0; line-height: 1.7">
                    正在基于当前正文生成 5 个不同风格的标题、摘要和封面文案，通常需要十几秒。
                  </p>
                </div>

                <template v-else>
                  <div v-if="titleCandidates?.status === 'failed'" class="card card--pad">
                    <div class="mono muted">上次生成失败</div>
                    <p style="margin: 6px 0 0; line-height: 1.7">
                      {{ titleCandidates.error || '标题生成任务失败，可以直接重试。' }}
                    </p>
                  </div>
                  <div
                    v-else-if="titleCandidates?.status === 'missing' || !titleCandidates?.titles.length"
                    class="card card--pad"
                  >
                    <div class="mono muted">还没有完整的爆款标题</div>
                    <p style="margin: 6px 0 0; line-height: 1.7">
                      这篇成稿还没有生成标题候选。点右上角「生成标题」，会基于当前正文产出 5 个备选标题、摘要和封面文案。
                    </p>
                  </div>

                  <template v-else>
                    <span
                      v-if="titleCandidates.stale"
                      class="chip chip--warn"
                      style="align-self: flex-start"
                    >
                      正文已更新，这组标题基于旧版生成，建议重新生成
                    </span>

                    <div class="card card--pad">
                      <div class="row" style="gap: 8px; align-items: center">
                        <span class="mono muted grow">推荐标题</span>
                        <span v-if="titleCandidates.degraded" class="chip chip--warn">降级</span>
                        <button
                          class="btn btn--sm btn--ghost"
                          @click="copyTitle(titleCandidates.recommended_title)"
                        >
                          <Copy :size="12" />复制
                        </button>
                      </div>
                      <strong
                        class="selectable"
                        style="display: block; margin-top: 6px; font-size: var(--text-lg); line-height: 1.5"
                      >
                        {{ titleCandidates.recommended_title }}
                      </strong>
                      <div class="mono muted" style="margin-top: 12px">摘要</div>
                      <p style="margin: 6px 0 0; line-height: 1.7">
                        {{ titleCandidates.summary || '尚未生成' }}
                      </p>
                      <div class="mono muted" style="margin-top: 10px">封面文案</div>
                      <p style="margin: 6px 0 0; line-height: 1.7">
                        {{ titleCandidates.cover_copy || '尚未生成' }}
                      </p>
                    </div>

                    <div
                      v-for="(item, index) in titleCandidates.titles"
                      :key="`${index}-${item.title}`"
                      class="card card--pad"
                    >
                      <div class="row" style="gap: 8px; align-items: flex-start">
                        <span class="chip chip--plain">
                          {{ TITLE_STYLE_LABEL[item.style] ?? item.style }}
                        </span>
                        <strong class="grow" style="line-height: 1.5">{{ item.title }}</strong>
                        <span
                          v-if="detail.title === item.title"
                          class="chip chip--ok"
                        >当前</span>
                        <span
                          v-else-if="index === titleCandidates.recommended_index"
                          class="chip chip--accent"
                        >推荐</span>
                      </div>
                      <p class="muted" style="margin: 7px 0 0; font-size: var(--text-sm)">
                        承诺：{{ item.promise || '—' }}
                      </p>
                      <p v-if="item.risk" class="mono muted" style="margin: 4px 0 0">
                        风险：{{ item.risk }}
                      </p>
                      <div class="row gap-2" style="margin-top: 8px">
                        <button
                          class="btn btn--sm"
                          :disabled="!canWrite || detail.title === item.title"
                          @click="selectTitle(item.title)"
                        >
                          {{ detail.title === item.title ? '当前标题' : '设为标题' }}
                        </button>
                        <button class="btn btn--sm btn--ghost" @click="copyTitle(item.title)">
                          <Copy :size="12" />复制
                        </button>
                      </div>
                    </div>
                  </template>
                </template>
              </div>
            </template>

            <template v-else-if="detailTab === 'check'">
              <div v-if="!checks.length" class="empty" style="padding: var(--s8) var(--s4)">
                <ShieldCheck :size="18" :stroke-width="1.6" />
                <span style="font-size: var(--text-sm)">还没有做过事实检查</span>
                <span class="empty__body">在创作台生成初稿后会自动跑一次，检查「有无母文没有的事实」。</span>
              </div>
              <div v-else class="col gap-3">
                <div v-for="(c, i) in checks" :key="i" class="check" :class="`check--${c.verdict.toLowerCase()}`">
                  <div class="row gap-2">
                    <span class="chip" :class="{
                      'chip--ok': c.verdict === 'SUPPORTED',
                      'chip--bad': c.verdict === 'CONFLICT',
                      'chip--warn': c.verdict === 'UNVERIFIED',
                    }">
                      {{ c.verdict === 'SUPPORTED' ? '有据' : c.verdict === 'CONFLICT' ? '冲突' : '无据' }}
                    </span>
                    <span v-if="c.evidence_ref" class="mono muted">证据 [{{ c.evidence_ref }}]</span>
                  </div>
                  <p class="check__claim selectable">{{ c.claim }}</p>
                  <p class="check__note">{{ c.note }}</p>
                </div>
              </div>
            </template>

            <template v-else-if="detailTab === 'variants'">
              <div class="variant-home">
                <p class="variant-home__lead">不再只生成一篇换皮文字。选一个平台，直接得到可发布的 3:4 贴图卡组、发布文案和可下载文件。</p>
                <button class="variant-format" :disabled="!canWrite" @click="openStudio('wechat')">
                  <span class="variant-format__mark is-wechat"><Images :size="17" /></span>
                  <span class="variant-format__copy">
                    <b>微信贴图</b>
                    <em>观点卡组 · 3:4 竖图 · 标题与正文</em>
                  </span>
                  <span class="variant-format__cta">开始制作</span>
                </button>
                <button class="variant-format" :disabled="!canWrite" @click="openStudio('xiaohongshu')">
                  <span class="variant-format__mark is-xhs"><Images :size="17" /></span>
                  <span class="variant-format__copy">
                    <b>小红书贴图</b>
                    <em>封面 + 判断页 + 收尾 · 6 张卡组</em>
                  </span>
                  <span class="variant-format__cta">开始制作</span>
                </button>

                <div class="variant-saved__head">
                  <span>已保存的分发包</span>
                  <button class="link" @click="openVariants">刷新</button>
                </div>
                <div v-if="variantLoading" class="muted" style="font-size: var(--text-xs); padding: 12px 0">读取中…</div>
                <div v-else-if="!variantRows.length" class="variant-empty">
                  <span>还没有保存分发包</span>
                  <em>做完第一套后点「保存到资产库」，它就会出现在这里，后续可以直接打开继续改。</em>
                </div>
                <div v-else class="col gap-2">
                  <article v-for="item in variantRows" :key="item.id" class="variant-row">
                    <div class="row gap-2" style="flex-wrap: wrap">
                      <span class="chip" :class="isSocialVariant(item) ? 'chip--accent' : 'chip--plain'">{{ variantPlatformLabel(item) }}</span>
                      <StatusChip :status="item.status" />
                    </div>
                    <strong>{{ item.title }}</strong>
                    <p v-if="item.summary" class="muted">{{ item.summary }}</p>
                    <div class="row gap-2" style="margin-top: 4px">
                      <button class="btn btn--sm" @click="router.push(`/library/${item.id}`)">打开</button>
                      <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="detachVariantRow(item)">脱钩</button>
                    </div>
                  </article>
                </div>
              </div>
            </template>

            <template v-else-if="detailTab === 'publish'">
              <PublicationPanel :workspace-id="app.currentWorkspaceId" :content-id="detail.id" />
            </template>

            <template v-else>
              <dl class="meta-list">
                <div><dt>ID</dt><dd class="mono">{{ detail.id }}</dd></div>
                <div><dt>来源</dt><dd>{{ detail.source_type }}{{ detail.source_ref ? ` · ${detail.source_ref}` : '' }}</dd></div>
                <div><dt>版本</dt><dd>第 {{ detail.current_version_number }} 版</dd></div>
                <div><dt>创建</dt><dd>{{ fullDate(detail.created_at) }}</dd></div>
                <div><dt>更新</dt><dd>{{ fullDate(detail.updated_at) }}</dd></div>
                <div><dt>定稿</dt><dd>{{ detail.ready_at ? fullDate(detail.ready_at) : '未定稿' }}</dd></div>
                <div><dt>父级</dt><dd class="mono">{{ detail.parent_asset_id ?? '—' }}</dd></div>
                <div><dt>变体组</dt><dd class="mono">{{ detail.variant_group_id ?? '—' }}</dd></div>
              </dl>
              <div class="section" style="margin-top: var(--s5)">
                <div class="section__head"><span class="section__title">集合</span></div>
                <BaseSelect
                  :model-value="detail.collection_id ?? ''"
                  :options="collectionMoveOptions"
                  @update:model-value="moveToCollection"
                />
              </div>

              <div class="section" style="margin-top: var(--s5)">
                <div class="section__head"><span class="section__title">标签</span><span class="spacer" /><button class="link" :disabled="!canWrite" @click="openTags">管理标签</button></div>
                <div class="row gap-2" style="flex-wrap: wrap">
                  <span v-for="t in detail.tags ?? []" :key="t" class="tag"><Tag :size="10" />{{ t }}</span>
                  <span v-if="!(detail.tags ?? []).length" class="muted" style="font-size: var(--text-xs)">还没有标签</span>
                </div>
              </div>
            </template>
          </div>

          <div class="inspector__foot">
            <button v-if="detail.status !== 'READY'" class="btn btn--primary btn--sm" :disabled="!canWrite" @click="doReady">
              <CheckCheck :size="13" />署名定稿
            </button>
            <button class="btn btn--sm" @click="reviseCurrent">
              <MessageSquare :size="13" />对话修订
            </button>
            <button v-if="detail.status === 'READY'" class="btn btn--sm" @click="startWorkFromContent">
              <PenLine :size="13" />用这篇开作品
            </button>
            <button class="btn btn--sm btn--ghost" @click="openVersions">
              <History :size="13" />版本
            </button>
            <button class="btn btn--sm btn--ghost" @click="illustrationOpen = true">
              <LayoutTemplate :size="13" />文中信息图
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="openStudio('wechat')">
              <Images :size="13" />贴图工坊
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="exporting === 'one'" @click="exportOne">
              <Download :size="13" />{{ exporting === 'one' ? '导出中…' : '导出' }}
            </button>
            <button class="btn btn--sm btn--ghost" @click="wechatOpen = true">
              <LayoutTemplate :size="13" />排版导出
            </button>
            <button v-if="detail.status !== 'ARCHIVED'" class="btn btn--sm btn--ghost" :disabled="!canWrite || extraBusy === 'archive'" @click="archiveCurrent">
              <Archive :size="13" />归档
            </button>
            <button v-else class="btn btn--sm btn--ghost" :disabled="!canWrite || extraBusy === 'restore'" @click="restoreCurrent">
              <RotateCcw :size="13" />恢复
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="!canWrite || extraBusy === 'reindex'" @click="reindexCurrent">
              <RefreshCw :size="13" :class="{ spin: extraBusy === 'reindex' }" />重索引
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="openAssetPermissions">
              <ShieldCheck :size="13" />权限
            </button>
            <span class="spacer" />
            <button class="icon-btn" aria-label="移入回收站" @click="doTrash"><Trash2 :size="14" /></button>
          </div>
        </template>

        <div v-else class="inspector__empty">
          <EmptyState title="选一篇看细节" body="左侧点开任意资产，这里会显示正文、事实检查与元数据。">
            <template #icon><FileText :size="18" :stroke-width="1.6" /></template>
          </EmptyState>
        </div>
      </aside>
    </div>

    <BaseModal
      :open="importOpen"
      title="导入资产"
      subtitle="文本、文件、URL、ZIP、OPML 与 RSS 都走同一条解析、切块与索引链路；批量任务可逐条追踪进度。"
      :width="680"
      @close="importOpen = false"
    >
      <div class="col gap-4">
        <div class="segmented" style="align-self: flex-start; flex-wrap: wrap">
          <button
            v-for="m in importModes"
            :key="m.key"
            class="segmented__item"
            :class="{ 'is-active': importMode === m.key }"
            @click="setImportMode(m.key)"
          >
            <component :is="m.icon" :size="13" :stroke-width="1.8" />
            {{ m.label }}
          </button>
        </div>

        <template v-if="importMode === 'text'">
          <div class="field">
            <label class="field__label">标题</label>
            <input v-model="importForm.title" class="input" placeholder="例如：为什么你的 AI 功能没人用" />
          </div>
          <div class="field">
            <label class="field__label">正文</label>
            <textarea
              v-model="importForm.text"
              class="textarea"
              rows="12"
              placeholder="粘贴 Markdown 或纯文本。单篇上限 200 万字符。"
            />
            <span class="field__hint" :class="{ 'text-danger': importForm.text.length > MAX_TEXT_CHARS }">
              {{ importForm.text.length }} / {{ MAX_TEXT_CHARS.toLocaleString() }} 字符 · 分块 512 token，重叠 64
            </span>
          </div>
        </template>

        <template v-else-if="importMode === 'file'">
          <input ref="fileInput" type="file" hidden accept=".pdf,.docx,.md,.markdown,.txt,.html,.htm" @change="onFilePicked" />
          <button class="dropzone" type="button" @click="pickFile" @dragover.prevent @drop.prevent="onDropFile">
            <Upload :size="22" :stroke-width="1.5" />
            <strong>{{ importFileValue ? importFileValue.name : '选择或拖入文件' }}</strong>
            <span v-if="importFileValue" class="mono muted">{{ formatSize(importFileValue.size) }}</span>
            <span v-else>支持 PDF / DOCX / Markdown / 纯文本 / HTML，单篇上限 {{ MAX_UPLOAD_MB }}MB</span>
          </button>
          <div class="field">
            <label class="field__label">标题<em class="muted" style="font-style: normal; font-weight: 400">（默认取文件名）</em></label>
            <input v-model="importForm.title" class="input" placeholder="导入后可以在详情里改" />
          </div>
          <label class="checkline">
            <input v-model="importArchive" type="checkbox" />
            <span>
              同时归档原件到知识库
              <em>使用预签名直传对象存储；失败不影响正文入库</em>
            </span>
          </label>
        </template>

        <template v-else-if="importMode === 'url'">
          <div class="field">
            <label class="field__label">网页地址</label>
            <input v-model="importUrlValue" class="input" placeholder="https://example.com/article" spellcheck="false" />
            <span class="field__hint">服务端会抽取正文与标题，去掉导航和评论后入库。</span>
          </div>
        </template>

        <template v-else-if="importMode === 'urls'">
          <div class="field">
            <label class="field__label">网页地址列表</label>
            <textarea
              v-model="importUrlsText"
              class="textarea"
              rows="8"
              placeholder="每行一个 URL，例如：&#10;https://example.com/article-1&#10;https://example.com/article-2"
              spellcheck="false"
            />
            <span class="field__hint">
              最多 200 个。跟踪参数会被清理；同批次或已导入的地址会标为「跳过」并回填已有资产。
            </span>
          </div>
        </template>

        <template v-else-if="importMode === 'files'">
          <input ref="filesInput" type="file" hidden multiple @change="onFilesPicked" />
          <button class="dropzone" type="button" @click="pickFiles">
            <FileUp :size="22" :stroke-width="1.5" />
            <strong>{{ importFilesValue.length ? `已选择 ${importFilesValue.length} 个文件` : '选择多个文件' }}</strong>
            <span v-if="importFilesValue.length" class="mono muted">
              {{ formatSize(importFilesValue.reduce((sum, file) => sum + file.size, 0)) }}
            </span>
            <span v-else>单文件 ≤ {{ MAX_UPLOAD_MB }}MB，总大小 ≤ 200MB，最多 50 个</span>
          </button>
          <div v-if="importFilesValue.length" class="batch-file-list">
            <span v-for="file in importFilesValue.slice(0, 6)" :key="file.name" class="truncate">
              {{ file.name }} · {{ formatSize(file.size) }}
            </span>
            <span v-if="importFilesValue.length > 6" class="muted">
              还有 {{ importFilesValue.length - 6 }} 个…
            </span>
          </div>
        </template>

        <template v-else-if="importMode === 'zip'">
          <input ref="zipInput" type="file" hidden accept=".zip,application/zip" @change="onZipPicked" />
          <button class="dropzone" type="button" @click="pickZip">
            <Archive :size="22" :stroke-width="1.5" />
            <strong>{{ importZipValue ? importZipValue.name : '选择 ZIP 压缩包' }}</strong>
            <span v-if="importZipValue" class="mono muted">{{ formatSize(importZipValue.size) }}</span>
            <span v-else>最多展开 200 个文件，解压后总大小 ≤ 200MB，拒绝路径穿越</span>
          </button>
        </template>

        <template v-else-if="importMode === 'opml'">
          <input ref="opmlInput" type="file" hidden accept=".opml,.xml,text/xml,application/xml" @change="onOpmlPicked" />
          <button class="dropzone" type="button" @click="pickOpml">
            <FolderClosed :size="22" :stroke-width="1.5" />
            <strong>{{ importOpmlValue ? importOpmlValue.name : '选择 OPML 订阅列表' }}</strong>
            <span v-if="importOpmlValue" class="mono muted">{{ formatSize(importOpmlValue.size) }}</span>
            <span v-else>解析 OPML 里的 feed 地址，已存在的订阅源会自动跳过</span>
          </button>
        </template>

        <template v-else-if="importMode === 'rss'">
          <div class="batch-rss-head">
            <label class="field__label">未导入的 RSS 内容</label>
            <button
              v-if="importRssRows.length"
              class="btn btn--sm btn--ghost"
              type="button"
              @click="selectAllRssItems"
            >
              {{ importRssSelected.length === importRssRows.length ? '取消全选' : '全选' }}
            </button>
          </div>
          <div v-if="importRssLoading" class="import-status"><span class="dot" />正在加载 RSS 条目…</div>
          <div v-else-if="!importRssRows.length" class="field__hint">
            没有待导入的 RSS 内容。请先在「运营 → RSS」采集，或确认是否都已导入。
          </div>
          <div v-else class="batch-rss-list">
            <label v-for="row in importRssRows" :key="row.id" class="batch-rss-row">
              <input
                type="checkbox"
                :checked="importRssSelected.includes(row.id)"
                @change="toggleRssSelection(row.id)"
              />
              <span class="batch-rss-row__text">
                <strong>{{ row.title }}</strong>
                <em>{{ row.source_name || 'RSS' }}<template v-if="row.summary"> · {{ row.summary }}</template></em>
              </span>
            </label>
          </div>
          <span v-if="importRssRows.length" class="field__hint">
            已选 {{ importRssSelected.length }} / {{ importRssRows.length }} 条，最多 200 条。
          </span>
        </template>

        <div
          v-if="['text', 'file', 'url', 'urls', 'files', 'zip'].includes(importMode)"
          class="field"
        >
          <label class="field__label">归入集合<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label>
          <BaseSelect v-model="importForm.collection_id" :options="collectionMoveOptions" />
        </div>

        <div v-if="batchJob" class="batch-panel">
          <div class="batch-panel__head">
            <strong>{{ batchStatusText }}</strong>
            <span class="mono muted">
              {{ batchJob.succeeded_items }} 成功 · {{ batchJob.skipped_items }} 跳过 ·
              {{ batchJob.failed_items }} 失败 · {{ batchJob.cancelled_items }} 取消
            </span>
          </div>
          <div class="batch-bar"><span :style="{ width: `${batchProgressPercent}%` }" /></div>
          <div class="batch-items">
            <div v-for="item in batchJob.items.slice(0, 8)" :key="item.id" class="batch-item">
              <span class="batch-item__dot" :class="`is-${item.status.toLowerCase()}`" />
              <span class="truncate">{{ item.title || item.source_ref }}</span>
              <span class="batch-item__status">{{ itemStatusLabel(item.status) }}</span>
            </div>
            <span v-if="batchJob.items.length > 8" class="field__hint">
              还有 {{ batchJob.items.length - 8 }} 条，完整明细见批次详情。
            </span>
          </div>
          <div class="batch-actions">
            <button
              v-if="!IMPORT_TERMINAL.has(batchJob.status)"
              class="btn btn--sm"
              @click="cancelBatch"
            >
              取消批次
            </button>
            <button
              v-if="batchJob.failed_items && IMPORT_TERMINAL.has(batchJob.status)"
              class="btn btn--sm"
              @click="retryFailedBatch"
            >
              重试失败项
            </button>
            <button
              v-if="IMPORT_TERMINAL.has(batchJob.status)"
              class="btn btn--sm btn--primary"
              @click="closeBatch"
            >
              完成
            </button>
          </div>
        </div>

        <div v-if="importStatus" class="import-status">
          <span class="dot" />
          {{ importStatus }}
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="batchJob ? closeBatch() : (importOpen = false)">
          {{ batchJob ? '关闭' : '取消' }}
        </button>
        <button
          v-if="!batchJob"
          class="btn btn--primary"
          :disabled="importing
            || (importMode === 'text' && (!importForm.title.trim() || !importForm.text.trim() || importForm.text.length > MAX_TEXT_CHARS))
            || (importMode === 'file' && (!importFileValue || importFileValue.size > MAX_UPLOAD_MB * 1024 * 1024))
            || (importMode === 'url' && !importUrlValue.trim())
            || (importMode === 'urls' && !importUrlsText.trim())
            || (importMode === 'files' && !importFilesValue.length)
            || (importMode === 'zip' && !importZipValue)
            || (importMode === 'opml' && !importOpmlValue)
            || (importMode === 'rss' && !importRssSelected.length)"
          @click="submitImport"
        >
          {{ importing
            ? '处理中…'
            : importMode === 'file'
              ? '解析并导入'
              : importMode === 'url'
                ? '抓取并导入'
                : ['urls', 'files', 'zip', 'opml', 'rss'].includes(importMode)
                  ? '创建批次'
                  : '导入并建索引' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal
      :open="collectionOpen"
      title="集合管理"
      subtitle="集合是资产的归属，不改变正文与版本。归档后不再出现在筛选里。"
      :width="640"
      @close="collectionOpen = false"
    >
      <div class="col gap-4">
        <div class="create-row">
          <input v-model="collectionForm.name" class="input" placeholder="新集合名称" />
          <BaseSelect v-model="collectionForm.kind" :options="collectionKindOptions" width="104px" />
          <button class="btn btn--primary" :disabled="collectionBusy || !collectionForm.name.trim()" @click="createNewCollection">
            <FolderPlus :size="14" />创建
          </button>
        </div>
        <input v-model="collectionForm.description" class="input" placeholder="描述（可选）" />

        <div class="mgmt-list">
          <div v-for="c in collections" :key="c.id" class="mgmt-row">
            <div class="grow" style="min-width: 0">
              <div class="row gap-2">
                <input
                  v-if="editingCollection === c.id"
                  v-model="editCollectionName"
                  class="input"
                  style="height: 28px"
                  @keyup.enter="saveRename(c)"
                />
                <strong v-else class="truncate">{{ c.name }}</strong>
                <span class="chip chip--plain">{{ collectionKindLabel[c.kind] }}</span>
                <span v-if="c.status === 'ARCHIVED'" class="chip chip--warn">已归档</span>
              </div>
              <span class="mgmt-row__sub">{{ c.description || '没有描述' }}</span>
            </div>
            <button class="link" @click="filterByCollection(c)">筛选</button>
            <button v-if="editingCollection === c.id" class="link" @click="saveRename(c)">保存</button>
            <button v-else class="link" @click="startRename(c)">重命名</button>
            <button v-if="canWrite" class="link" @click="openCollectionPermissions(c)">权限</button>
            <button v-if="c.status === 'ACTIVE'" class="link" @click="archiveOne(c)">归档</button>
            <button class="link link--danger" @click="deleteOne(c)">删除</button>
          </div>
          <div v-if="!collections.length" class="empty" style="padding: var(--s6)">
            <FolderClosed :size="18" />
            <span>还没有集合</span>
          </div>
        </div>
      </div>
    </BaseModal>

    <BaseModal
      :open="trashOpen"
      title="回收站"
      subtitle="删除的资产保留 30 天；恢复后回到资产库，原版本与引用关系不变。"
      :width="620"
      @close="trashOpen = false"
    >
      <div class="col gap-3">
        <div v-if="trashLoading" class="col gap-2">
          <div v-for="i in 4" :key="i" class="skeleton" style="height: 46px" />
        </div>
        <EmptyState v-else-if="!trashRows.length" title="回收站是空的" body="删除的资产会在这里保留 30 天。">
          <template #icon><Trash2 :size="18" :stroke-width="1.6" /></template>
        </EmptyState>
        <div v-else class="mgmt-list">
          <div v-for="row in trashRows" :key="row.id" class="mgmt-row">
            <FileText :size="15" style="color: var(--ink-3); flex: none" />
            <div class="grow" style="min-width: 0">
              <span class="truncate" style="display: block; font-size: var(--text-sm)">{{ row.title }}</span>
              <span class="mgmt-row__sub">删除于 {{ fullDate(row.deleted_at) }} · {{ row.days_left }} 天后清理</span>
            </div>
            <button class="btn btn--sm" @click="restoreOne(row)">
              <RotateCcw :size="13" />恢复
            </button>
            <button class="btn btn--sm btn--ghost" title="永久删除，无法恢复" @click="askPurge(row)">
              <X :size="13" />彻底删除
            </button>
          </div>
        </div>
      </div>
      <template #footer>
        <span class="muted" style="font-size: var(--text-xs); margin-right: auto">
          彻底删除不可恢复；30 天后系统也会自动清理。
        </span>
        <button class="btn" @click="trashOpen = false">关闭</button>
        <button class="btn btn--danger" :disabled="!trashRows.length" @click="askEmpty">
          清空回收站
        </button>
      </template>
    </BaseModal>

    <WechatExportModal
      :workspace-id="app.currentWorkspaceId"
      :asset-id="detail?.id ?? ''"
      :content-id="detail?.id ?? ''"
      :version-number="detail?.current_version_number ?? 1"
      :title="detail?.title ?? '公众号排版'"
      :summary="detail?.summary ?? ''"
      :body="detail?.current_version?.body ?? ''"
      :open="wechatOpen && !!detail"
      @close="wechatOpen = false"
    />

    <BaseModal
      :open="illustrationOpen && !!detail"
      title="文中信息图"
      subtitle="信息图与自动配图统一在这里管理；选中的视觉内容会显示在正文，信息图可随公众号导出一起复制。"
      :width="1120"
      @close="illustrationOpen = false"
    >
      <ArticleVisualWorkspace
        v-if="detail"
        :workspace-id="app.currentWorkspaceId"
        :content-id="detail.id"
        :version-number="detail.current_version_number"
        :title="detail.title"
        :body="detail.current_version?.body ?? ''"
        :visible="illustrationOpen"
        @changed="illustrationRefreshKey++"
      />
    </BaseModal>

    <SocialStudioModal
      :workspace-id="app.currentWorkspaceId"
      :asset-id="detail?.id ?? ''"
      :platform="studioPlatform"
      :title="detail?.title ?? ''"
      :summary="detail?.summary ?? ''"
      :body="detail?.current_version?.body ?? ''"
      :tags="detail?.tags ?? []"
      :version-number="detail?.current_version_number ?? 1"
      :collection-id="detail?.collection_id ?? null"
      :can-save="canWrite"
      :open="studioOpen && !!detail"
      @close="studioOpen = false"
      @saved="onStudioSaved"
    />

    <ConfirmDialog
      :open="pending !== null"
      :title="pendingCopy.title"
      :body="pendingCopy.body"
      :confirm-text="pendingCopy.confirmText"
      :danger="pendingCopy.danger"
      :on-confirm="runPending"
      @close="closePending"
    />

    <BaseModal :open="versionsOpen" title="版本历史" subtitle="每次人工修改都新增一版，旧版永远保留。" :width="760" @close="versionsOpen = false">
      <div class="version-layout">
        <div class="version-list">
          <button v-for="v in assetVersions" :key="v.id" class="version-item">
            <span class="mono">v{{ v.version_number }}</span>
            <span class="grow">{{ fullDate(v.created_at) }}</span>
          </button>
          <div v-if="!assetVersions.length" class="muted" style="font-size: var(--text-xs)">还没有版本记录</div>
        </div>
        <div class="col gap-3 grow">
          <div class="field"><label class="field__label">标题</label><input v-model="versionForm.title" class="input" /></div>
          <div class="field"><label class="field__label">正文</label><textarea v-model="versionForm.body" class="textarea mono" rows="14" /></div>
          <div class="field"><label class="field__label">变更说明</label><input v-model="versionForm.summary" class="input" placeholder="为什么改？" /></div>
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="versionsOpen = false">关闭</button>
        <button class="btn btn--primary" :disabled="!canWrite || extraBusy === 'version' || !versionForm.body.trim()" @click="saveVersion"><Loader2 v-if="extraBusy === 'version'" :size="14" class="spin" />保存为新版本</button>
      </template>
    </BaseModal>

    <BaseModal :open="tagsOpen" title="管理标签" subtitle="单个资产最多 8 个标签；归档标签不会删除历史。" :width="620" @close="tagsOpen = false">
      <div class="col gap-4">
        <div class="row gap-2"><input v-model="newTagForm.name" class="input grow" placeholder="新标签名称" /><BaseSelect v-model="newTagForm.dimension" :options="TAG_DIMENSION_OPTIONS" width="110px" /><button class="btn btn--sm" :disabled="!canWrite || !newTagForm.name.trim()" @click="createNewTag">创建</button></div>
        <div class="tag-picker">
          <label v-for="tag in tagRows.filter((t) => t.status === 'ACTIVE')" :key="tag.id" class="tag-choice">
            <input v-model="assetTagIds" type="checkbox" :value="tag.id" />
            <span>{{ tag.name }}</span><em>{{ tag.dimension }}</em>
            <button class="link link--danger" type="button" @click.prevent="archiveTagRow(tag)">归档</button>
          </label>
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="tagsOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="!canWrite || extraBusy === 'tags'" @click="saveAssetTags">保存标签</button>
      </template>
    </BaseModal>
  </div>

    <ResourcePermissionsModal
      :open="permissionsOpen"
      :resource-type="permissionTarget?.type ?? 'CONTENT'"
      :resource-id="permissionTarget?.id ?? ''"
      :resource-title="permissionTarget?.title"
      @close="permissionsOpen = false"
    />
</template>

<style scoped>
.lib {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.lib__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--s3);
  padding: var(--s5) var(--s6);
  border-bottom: 1px solid var(--line);
  flex: none;
}

.lib__search {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 7px;
  width: 240px;
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.lib__search:focus-within {
  border-color: var(--accent);
  background: var(--surface);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

.lib__search input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-size: var(--text-sm);
  user-select: text;
}

.lib__body {
  flex: 1;
  min-height: 0;
  display: flex;
}

.lib__list {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding-bottom: var(--s8);
}

.list-head {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: 8px var(--s5);
  border-bottom: 1px solid var(--line);
  position: sticky;
  top: 0;
  background: var(--surface);
  z-index: 2;
  font-size: var(--text-2xs);
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}

.list-row {
  display: flex;
  align-items: center;
  gap: var(--s3);
  width: 100%;
  padding: 9px var(--s5);
  border-bottom: 1px solid var(--line);
  position: relative;
  transition: background var(--t-fast);
}

.list-row:hover {
  background: var(--surface-2);
}

.list-row.is-active {
  background: var(--accent-soft);
}

.list-row__bar {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 2px;
  background: transparent;
}

.list-row.is-active .list-row__bar {
  background: var(--accent);
}

.list-row__title {
  display: block;
  font-size: var(--text-sm);
  font-weight: 500;
}

.list-row__sub {
  display: block;
  font-size: var(--text-2xs);
  color: var(--muted);
  margin-top: 1px;
  max-width: 46ch;
}

.inspector {
  width: 420px;
  flex: none;
  border-left: 1px solid var(--line);
  background: var(--paper);
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.inspector__head {
  padding: var(--s5) var(--s5) var(--s4);
  border-bottom: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex: none;
}

.inspector__title {
  font-size: var(--text-lg);
  line-height: 1.32;
}

.inspector__summary {
  font-size: var(--text-sm);
  line-height: 1.66;
  color: var(--ink-3);
}

.inspector__tabs {
  display: flex;
  gap: var(--s4);
  padding: 0 var(--s5);
  border-bottom: 1px solid var(--line);
  flex: none;
}

.inspector__tabs button {
  height: 34px;
  font-size: var(--text-xs);
  color: var(--muted);
  border-bottom: 2px solid transparent;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-bottom: -1px;
}

.inspector__tabs button.is-on {
  color: var(--ink);
  border-bottom-color: var(--accent);
  font-weight: 500;
}

.inspector__tabs .mono {
  color: var(--muted);
  font-size: 10px;
}

.inspector__scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--s5);
}

.inspector__foot {
  flex: none;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: var(--s3) var(--s4);
  border-top: 1px solid var(--line);
  background: var(--surface);
}

.inspector__empty {
  margin: auto;
}

.prose__h {
  font-family: var(--font-display);
  font-size: var(--text-md);
  margin: var(--s5) 0 var(--s2);
  color: var(--ink);
}

.prose__h--1 {
  font-size: var(--text-lg);
  margin-top: 0;
}

.prose__p {
  font-size: var(--text-base);
  line-height: 1.85;
  color: var(--ink-2);
  margin-bottom: var(--s3);
}

.check {
  padding: var(--s3);
  border-radius: var(--r-sm);
  border: 1px solid var(--line);
  background: var(--surface);
  border-left-width: 2px;
}

.check--supported { border-left-color: var(--ok); }
.check--conflict { border-left-color: var(--bad); }
.check--unverified { border-left-color: var(--warn); }

.check__claim {
  margin-top: 8px;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--ink);
}

.check__note {
  margin-top: 6px;
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--ink-3);
}

.meta-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 0;
}

.meta-list > div {
  display: flex;
  gap: var(--s3);
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}

.meta-list dt {
  width: 62px;
  flex: none;
  font-size: var(--text-2xs);
  color: var(--muted);
  padding-top: 1px;
}

.meta-list dd {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--ink-2);
  word-break: break-all;
}


.dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 7px;
  min-height: 150px;
  padding: var(--s5);
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-md);
  background: var(--surface-2);
  color: var(--ink-3);
  cursor: pointer;
  transition: border-color 160ms var(--ease), background 160ms var(--ease);
}

.dropzone:hover {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.dropzone strong {
  font-size: var(--text-sm);
  color: var(--ink);
}

.dropzone span {
  font-size: var(--text-xs);
}

.checkline {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  cursor: pointer;
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.checkline input {
  margin-top: 2px;
  accent-color: var(--accent);
}

.checkline em {
  display: block;
  margin-top: 2px;
  font-style: normal;
  color: var(--muted);
}

.import-status {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 10px;
  border-radius: var(--r-sm);
  background: var(--surface-2);
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.import-status .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent);
  animation: pulse-dot 1.2s ease-in-out infinite;
}

.batch-file-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  max-height: 96px;
  overflow: auto;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  color: var(--ink-3);
  font-size: var(--text-xs);
}

.batch-rss-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.batch-rss-list {
  display: flex;
  flex-direction: column;
  max-height: 240px;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
}

.batch-rss-row {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 9px 11px;
  border-bottom: 1px solid var(--line);
  cursor: pointer;
}

.batch-rss-row:last-child {
  border-bottom: 0;
}

.batch-rss-row input {
  margin-top: 2px;
  accent-color: var(--accent);
}

.batch-rss-row__text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.batch-rss-row__text em {
  overflow: hidden;
  color: var(--muted);
  font-size: var(--text-xs);
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.batch-panel {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}

.batch-panel__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--s3);
  font-size: var(--text-sm);
}

.batch-bar {
  height: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--line);
}

.batch-bar span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--accent);
  transition: width 0.3s ease;
}

.batch-items {
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 180px;
  overflow: auto;
  font-size: var(--text-xs);
}

.batch-item {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  color: var(--ink-2);
}

.batch-item > .truncate {
  flex: 1;
}

.batch-item__dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--muted);
}

.batch-item__dot.is-succeeded { background: var(--ok, #3f9d68); }
.batch-item__dot.is-running { background: var(--accent); animation: pulse-dot 1.2s ease-in-out infinite; }
.batch-item__dot.is-failed { background: var(--danger, #c94a4a); }
.batch-item__dot.is-skipped { background: var(--warn, #c89b3c); }

.batch-item__status {
  flex: none;
  color: var(--muted);
}

.batch-actions {
  display: flex;
  justify-content: flex-end;
  gap: 7px;
}

@keyframes pulse-dot {
  50% { opacity: 0.25; }
}

.create-row {
  display: flex;
  align-items: center;
  gap: var(--s2);
}

.mgmt-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 380px;
  overflow: auto;
}

.mgmt-row {
  display: flex;
  align-items: center;
  gap: var(--s3);
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
}

.mgmt-row__sub {
  display: block;
  margin-top: 3px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.link--danger {
  color: var(--bad);
}



.version-layout {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: var(--s4);
}

.version-list {
  border-right: 1px solid var(--line);
  padding-right: var(--s3);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.version-item {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 7px;
  border: 0;
  border-radius: var(--r-sm);
  background: var(--surface-2);
  text-align: left;
  font-size: var(--text-xs);
}

.tag-picker {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.tag-choice {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  font-size: var(--text-xs);
}

.tag-choice em {
  font-style: normal;
  color: var(--muted);
  font-size: var(--text-2xs);
}



.variant-home {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.variant-home__lead {
  margin: 0 0 3px;
  color: var(--ink-3);
  font-size: var(--text-xs);
  line-height: 1.65;
}

.variant-format {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  text-align: left;
  transition: border-color var(--t-fast), background var(--t-fast), transform var(--t-fast);
}

.variant-format:hover:not(:disabled) {
  border-color: var(--line-strong);
  background: var(--surface-2);
  transform: translateY(-1px);
}

.variant-format:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.variant-format__mark {
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  width: 38px;
  height: 46px;
  border-radius: 7px;
}

.variant-format__mark.is-wechat {
  background: #e2efe7;
  color: #236348;
}

.variant-format__mark.is-xhs {
  background: var(--accent-soft);
  color: var(--accent);
}

.variant-format__copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  flex: 1;
}

.variant-format__copy b {
  color: var(--ink);
  font-size: var(--text-sm);
  font-weight: 600;
}

.variant-format__copy em {
  color: var(--muted);
  font-size: var(--text-2xs);
  font-style: normal;
  line-height: 1.45;
}

.variant-format__cta {
  color: var(--accent);
  font-size: var(--text-2xs);
  font-weight: 600;
  white-space: nowrap;
}

.variant-saved__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 9px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  color: var(--ink-3);
  font-size: var(--text-2xs);
  font-weight: 600;
}

.variant-empty {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px;
  border: 1px dashed var(--line);
  border-radius: var(--r-sm);
  color: var(--muted);
  font-size: var(--text-xs);
  line-height: 1.55;
}

.variant-empty em {
  font-size: var(--text-2xs);
  font-style: normal;
}

.variant-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.variant-row strong {
  color: var(--ink);
  font-size: var(--text-xs);
  font-weight: 600;
  line-height: 1.45;
}

.variant-row p {
  margin: 0;
  font-size: var(--text-2xs);
  line-height: 1.5;
}

/* ── v2 视觉升级 ─────────────────────────────────────────────── */
.lib {
  background:
    radial-gradient(760px 420px at 92% -8%, color-mix(in srgb, var(--accent) 6%, transparent), transparent 62%),
    var(--surface);
}

.lib__head {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 14px;
  padding: 22px 24px 16px;
  border-bottom: 1px solid var(--line);
}

.lib__title-row {
  display: flex;
  align-items: flex-end;
  gap: 16px;
}

.lib__title-row .eyebrow {
  color: var(--accent);
  letter-spacing: 0.18em;
}

.lib__title-row .page-head__title {
  font-weight: 600;
  letter-spacing: -0.02em;
}

.lib__actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.lib__filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.lib__search {
  margin-left: 0;
  flex: 1 1 260px;
  max-width: 360px;
  width: auto;
  height: 34px;
  padding: 0 10px;
  border-radius: var(--r-sm);
  border-color: var(--line);
  background: var(--surface-2);
}

.lib__search:focus-within {
  background: var(--surface);
}

.lib__body {
  background: var(--surface);
}

.lib__list {
  background: var(--surface);
}

.list-head {
  padding: 10px 24px;
  background: color-mix(in srgb, var(--surface) 92%, transparent);
  backdrop-filter: blur(8px);
  letter-spacing: 0.1em;
  border-bottom-color: var(--line);
}

.list-row {
  padding: 11px 24px;
  gap: 12px;
  transition: background var(--t-fast), box-shadow var(--t-fast);
}

.list-row:hover {
  background: var(--surface-2);
}

.list-row.is-active {
  background: var(--accent-soft);
}

.list-row__bar {
  width: 3px;
}

.list-row > span:not(.list-row__bar):not(.grow) {
  flex: none;
}

.list-row__title {
  font-weight: 550;
  letter-spacing: -0.005em;
}

.list-row__sub {
  margin-top: 2px;
  font-size: 11px;
}

.inspector {
  width: 408px;
  background: var(--paper);
}

.inspector__head {
  padding: 20px 20px 16px;
}

.inspector__title {
  font-size: var(--text-xl);
  letter-spacing: -0.015em;
}

.inspector__summary {
  line-height: 1.68;
}

.inspector__tabs {
  gap: 18px;
  padding: 0 20px;
}

.inspector__tabs button {
  transition: color var(--t-fast), border-color var(--t-fast);
}

.inspector__tabs button:hover {
  color: var(--ink);
}

.inspector__scroll {
  padding: 20px;
}

@media (max-width: 1180px) {
  .inspector {
    width: 348px;
  }
}
</style>
