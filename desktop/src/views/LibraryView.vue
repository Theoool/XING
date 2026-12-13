<script setup lang="ts">
import {
  CheckCheck,
  Download,
  GitBranch,
  History,
  FileText,
  FileUp,
  FolderClosed,
  FolderPlus,
  Import,
  Link,
  Copy,
  LayoutTemplate,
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
  importAsset,
  importFile,
  importUrl,
  listAssets,
  listTrash,
  markReady,
  presignKnowledge,
  purgeAsset,
  fetchVariants,
  detachVariant,
  restoreTrash,
  trashAsset,
  updateAsset,
  updateCollection,
  uploadToPresigned,
  waitForTask,
} from '@/api'
import {
  addAssetVersion,
  archiveAsset,
  archiveTag,
  createTag,
  generateVariant,
  listAssetTags,
  listAssetVersions,
  listTags,
  reindexAsset,
  restoreArchivedAsset,
  setAssetTags,
  type Tag as TagRecord,
} from '@/api/assets-advanced'
import { chooseTitle, fetchTitleCandidates, type TitleCandidateSet } from '@/api/titles'
import { createRun } from '@/api/editorial'
import type { Asset, Collection, FactCheckItem, TrashedAsset } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ResourcePermissionsModal from '@/components/ResourcePermissionsModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import StatusChip from '@/components/StatusChip.vue'
import PublicationPanel from '@/components/publication/PublicationPanel.vue'
import WechatExportModal from '@/components/WechatExportModal.vue'
import { on } from '@/lib/bus'
import { copyHtmlToClipboard, saveBlob } from '@/lib/download'
import { KIND_LABEL, TYPE_LABEL, fullDate, relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'
import { WECHAT_THEMES, getWechatTheme, type WechatTemplate } from '@/wechat/themes'
import { buildArticleHtml, buildExportDocument, buildPreviewDocument, inlineWechatHtml } from '@/wechat/render'

const app = useAppStore()
const route = useRoute()
const router = useRouter()

type ImportMode = 'text' | 'file' | 'url'
const importModes: { key: ImportMode; label: string; icon: typeof FileText }[] = [
  { key: 'text', label: '文本', icon: FileText },
  { key: 'file', label: '文件', icon: FileUp },
  { key: 'url', label: 'URL', icon: Link },
]

const rows = ref<Asset[]>([])
const tags = ref<{ id: string; name: string }[]>([])
const collections = ref<Collection[]>([])
const detail = ref<Asset | null>(null)
const checks = ref<FactCheckItem[]>([])
const loading = ref(true)
const detailTab = ref<'body' | 'titles' | 'meta' | 'check' | 'variants' | 'publish'>('body')
const titleCandidates = ref<TitleCandidateSet | null>(null)

const q = ref('')
const status = ref<'ALL' | 'DRAFT' | 'READY' | 'ARCHIVED'>('ALL')
const type = ref<'ALL' | 'ARTICLE' | 'NOTE' | 'POST' | 'BRIEF'>('ALL')
const collectionFilter = ref('')

const importOpen = ref(false)
const importMode = ref<ImportMode>('text')
const importForm = ref({ title: '', text: '', collection_id: '' })
const importUrlValue = ref('')
const importFileValue = ref<File | null>(null)
const importArchive = ref(false)
const importStatus = ref('')
const importing = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const collectionOpen = ref(false)
const collectionForm = ref({ name: '', description: '', kind: 'SERIES' as Collection['kind'] })
const editingCollection = ref('')
const editCollectionName = ref('')
const collectionBusy = ref(false)

const trashOpen = ref(false)
const trashLoading = ref(false)
const trashRows = ref<TrashedAsset[]>([])
const exporting = ref('')

const wechatOpen = ref(false)
const wechatTemplates: WechatTemplate[] = WECHAT_THEMES
const wechatTemplate = ref(
  getWechatTheme(
    (typeof localStorage === 'undefined' ? '' : localStorage.getItem('xing:wechat-theme')) ?? '',
  ).id,
)
const wechatPreview = ref('')
const wechatPreviewLoading = ref(false)
const wechatBusy = ref<'' | 'copy' | 'download'>('')
const wechatWithTitle = ref(true)
const wechatFrame = ref<HTMLIFrameElement | null>(null)
const wechatFrameHeight = ref(520)
const wechatCache = new Map<string, string>()
const currentWechat = computed(() => getWechatTheme(wechatTemplate.value))
const wechatPreviewDoc = computed(() =>
  wechatPreview.value ? buildPreviewDocument(wechatPreview.value, currentWechat.value.css) : '',
)
const extraBusy = ref('')
const canWrite = computed(
  () => app.currentWorkspace?.permissions?.includes('content:write') || app.currentWorkspace?.role === 'OWNER',
)

const versionsOpen = ref(false)
const variantRows = ref<Asset[]>([])
const variantLoading = ref(false)
const backendWechatOpen = ref(false)
const assetVersions = ref<{ id: string; version_number: number; body: string; created_at: string; created_by: string | null }[]>([])
const versionForm = ref({ title: '', body: '', summary: '' })

const variantOpen = ref(false)
const variantForm = ref({ asset_type: 'POST', skill_key: 'variant.post', instruction: '', audience: '', params: '{}' })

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
const VARIANT_TYPE_OPTIONS = [
  { value: 'POST', label: '帖子' },
  { value: 'SCRIPT', label: '脚本' },
  { value: 'NOTE', label: '清单/笔记' },
  { value: 'SUMMARY', label: '摘要' },
]
const TAG_DIMENSION_OPTIONS = [
  { value: 'TOPIC', label: '主题' },
  { value: 'AUDIENCE', label: '受众' },
  { value: 'FUNNEL', label: '漏斗' },
  { value: 'GENRE', label: '体裁' },
  { value: 'CHANNEL', label: '渠道' },
  { value: 'SENSITIVITY', label: '敏感度' },
]

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) {
    loading.value = false
    return
  }
  loading.value = true
  rows.value = await listAssets(wsId, {
    limit: 100,
    q: q.value || undefined,
    status: status.value === 'ALL' ? undefined : status.value,
    asset_type: type.value === 'ALL' ? undefined : type.value,
    collection_id: collectionFilter.value || undefined,
  }).catch(() => [])
  loading.value = false
}

async function loadRefs() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  ;[tags.value, collections.value] = await Promise.all([
    fetchTags(wsId).catch(() => []),
    fetchCollections(wsId).catch(() => []),
  ])
}

async function openAsset(id: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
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
}

async function selectTitle(title: string) {
  const wsId = app.currentWorkspaceId
  if (!wsId || !detail.value) return
  try {
    const updated = await chooseTitle(wsId, detail.value.id, title)
    detail.value = { ...detail.value, title: updated.title }
    app.toast('标题已切换', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '切换标题失败', 'bad')
  }
}

watch(
  () => detail.value?.id,
  () => {
    wechatCache.clear()
    wechatPreview.value = ''
  },
)

watch(
  () => route.params.id,
  (id) => {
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
onBeforeUnmount(() => offExport?.())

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
}

function pickFile() {
  fileInput.value?.click()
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

function resetImport() {
  importForm.value = { title: '', text: '', collection_id: '' }
  importUrlValue.value = ''
  importFileValue.value = null
  importArchive.value = false
  importStatus.value = ''
  importMode.value = 'text'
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

    const file = importFileValue.value
    if (!file) return
    importStatus.value = '正在解析文件并建立索引…'
    const out = await importFile(wsId, file, collectionId)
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
    const count = await emptyTrash(wsId)
    app.toast(count ? `已清空回收站，删除 ${count} 篇` : '回收站已经是空的', 'ok')
    trashRows.value = []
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

function wechatBody(): string {
  return detail.value?.current_version?.body ?? ''
}

async function openWechat() {
  if (!detail.value) {
    app.toast('先打开一篇成稿', 'bad')
    return
  }
  wechatOpen.value = true
  wechatCache.clear()
  wechatFrameHeight.value = 520
  loadWechatPreview()
}

function loadWechatPreview() {
  const asset = detail.value
  if (!asset) {
    wechatPreview.value = ''
    return
  }
  const key = `${asset.id}:${asset.current_version_number}:${wechatTemplate.value}:${wechatWithTitle.value ? 1 : 0}`
  const cached = wechatCache.get(key)
  if (cached !== undefined) {
    wechatPreview.value = cached
    return
  }
  wechatPreviewLoading.value = true
  try {
    const html = buildArticleHtml({
      title: asset.title,
      summary: asset.summary,
      body: wechatBody(),
      themeId: wechatTemplate.value,
      withTitle: wechatWithTitle.value,
    })
    wechatCache.set(key, html)
    wechatPreview.value = html
  } finally {
    wechatPreviewLoading.value = false
  }
}

function pickWechatTemplate(id: string) {
  if (wechatTemplate.value === id) return
  wechatTemplate.value = id
  try {
    localStorage.setItem('xing:wechat-theme', id)
  } catch {
    // localStorage 不可用就不记忆，不影响排版
  }
  wechatFrameHeight.value = 520
  wechatPreview.value = ''
  loadWechatPreview()
}

function reloadWechatPreview() {
  wechatCache.clear()
  wechatFrameHeight.value = 520
  wechatPreview.value = ''
  loadWechatPreview()
}

function resizeWechatFrame() {
  const doc = wechatFrame.value?.contentDocument
  if (!doc) return
  wechatFrameHeight.value = Math.max(420, doc.documentElement.scrollHeight)
  wechatFrame.value?.contentWindow?.scrollTo(0, 0)
}

async function copyWechat() {
  if (!detail.value) return
  if (!wechatPreview.value) loadWechatPreview()
  if (!wechatPreview.value) {
    app.toast('这篇成稿还没有正文', 'bad')
    return
  }
  wechatBusy.value = 'copy'
  try {
    const inlined = inlineWechatHtml(wechatPreview.value, currentWechat.value.css)
    const ok = await copyHtmlToClipboard(inlined)
    if (!ok) throw new Error('系统拒绝了剪贴板写入，请改用「下载 HTML」')
    app.toast(`已复制「${currentWechat.value.name}」排版，去公众号编辑器 Ctrl/⌘+V 粘贴`, 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '复制失败', 'bad')
  } finally {
    wechatBusy.value = ''
  }
}

async function downloadWechat() {
  if (!detail.value) return
  if (!wechatPreview.value) loadWechatPreview()
  if (!wechatPreview.value) return
  wechatBusy.value = 'download'
  try {
    const inlined = inlineWechatHtml(wechatPreview.value, currentWechat.value.css)
    const doc = buildExportDocument(inlined, detail.value.title)
    const safe = detail.value.title.replace(/[\\/:*?"<>|]/g, '_').slice(0, 60) || '公众号排版'
    const saved = await saveBlob(new Blob([doc], { type: 'text/html;charset=utf-8' }), `${safe}.html`)
    app.toast(saved ? `已下载：${saved}` : '已取消下载', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '下载失败', 'bad')
  } finally {
    wechatBusy.value = ''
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
    router.push(`/work/${result.run.id}`)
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

function openVariant() {
  if (!detail.value) return
  variantForm.value = { asset_type: 'POST', skill_key: 'variant.post', instruction: '', audience: '', params: '{}' }
  variantOpen.value = true
}

async function submitVariant() {
  if (!detail.value) return
  extraBusy.value = 'variant'
  try {
    let params: Record<string, unknown> = {}
    if (variantForm.value.params.trim()) {
      const parsed = JSON.parse(variantForm.value.params)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Skill 参数必须是 JSON 对象')
      }
      params = parsed as Record<string, unknown>
    }
    const ref = await generateVariant(app.currentWorkspaceId, detail.value.id, {
      asset_type: variantForm.value.asset_type,
      skill_key: variantForm.value.skill_key,
      instruction: variantForm.value.instruction || undefined,
      audience: variantForm.value.audience || undefined,
      params,
      collection_id: detail.value.collection_id,
    })
    // 入队即关：变体生成要几十秒到几分钟，弹窗没必要一直挂着。
    variantOpen.value = false
    await waitForTask(app.currentWorkspaceId, ref.task_id, () => undefined, 1500, 180000)
    app.toast('变体已生成，可在创作台或资产库查看', 'ok')
    await load()
    if (detailTab.value === 'variants') await openVariants()
  } catch (e) { app.toast(e instanceof Error ? e.message : '生成失败', 'bad') }
  finally { extraBusy.value = '' }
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
      <div class="col" style="gap: 2px; min-width: 0">
        <h1 class="page-head__title" style="font-size: var(--text-xl)">资产库</h1>
        <span class="mono muted">{{ rows.length }} 篇 · {{ filteredNote }}</span>
      </div>

      <div class="lib__search">
        <Search :size="14" :stroke-width="1.7" style="color: var(--muted)" />
        <input v-model="q" placeholder="搜索标题、摘要、标签" spellcheck="false" />
        <button v-if="q" class="icon-btn" style="width: 20px; height: 20px" @click="q = ''">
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

      <BaseSelect v-model="type" :options="typeOptions" width="116px" size="sm" />

      <BaseSelect v-model="collectionFilter" :options="collectionFilterOptions" width="128px" size="sm" />

      <button class="btn btn--sm btn--ghost" @click="collectionOpen = true" title="集合管理">
        <FolderPlus :size="14" :stroke-width="1.8" />集合
      </button>
      <button class="btn btn--sm btn--ghost" @click="router.push('/library/knowledge')" title="知识条目">
        <FileText :size="14" :stroke-width="1.8" />知识
      </button>
      <button class="btn btn--sm btn--ghost" @click="openTrash" title="回收站">
        <Trash2 :size="14" :stroke-width="1.8" />回收站
      </button>
      <button class="btn btn--sm btn--ghost" :disabled="!!exporting" @click="exportAll" title="导出整库 ZIP">
        <Download :size="14" :stroke-width="1.8" />{{ exporting === 'all' ? '导出中…' : '导出' }}
      </button>
      <button class="btn btn--primary" @click="importOpen = true">
        <Import :size="14" :stroke-width="1.9" />导入
      </button>
    </header>

    <div class="lib__body">
      <div class="lib__list">
        <div class="list-head">
          <span style="width: 22px" />
          <span class="grow">标题</span>
          <span style="width: 62px">形态</span>
          <span style="width: 150px">标签</span>
          <span style="width: 76px">状态</span>
          <span style="width: 64px; text-align: right">更新</span>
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
          <span class="mono" style="width: 64px; text-align: right; color: var(--muted)">{{ relativeTime(a.updated_at) }}</span>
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
              <div v-if="!titleCandidates?.titles.length" class="empty" style="padding: var(--s8) var(--s4)">
                <span style="font-size: var(--text-sm)">还没有标题候选</span>
                <span class="empty__body">初稿完成后会自动生成 5 个备选；也可以在创作台重新触发。</span>
              </div>
              <div v-else class="col gap-2">
                <div class="mono muted" style="margin-bottom: 4px">
                  推荐：{{ titleCandidates.recommended_title }}
                  <span v-if="titleCandidates.degraded" class="chip chip--warn" style="margin-left: 8px">降级</span>
                </div>
                <div class="card card--pad" style="margin-bottom: 6px">
                  <div class="mono muted">摘要 120 字</div>
                  <p style="margin: 6px 0 0; line-height: 1.7">{{ titleCandidates.summary || '尚未生成' }}</p>
                  <div class="mono muted" style="margin-top: 10px">封面文案</div>
                  <p style="margin: 6px 0 0; line-height: 1.7">{{ titleCandidates.cover_copy || '尚未生成' }}</p>
                </div>
                <button
                  v-for="(item, index) in titleCandidates.titles"
                  :key="item.title"
                  class="card card--pad"
                  style="text-align: left; cursor: pointer"
                  @click="selectTitle(item.title)"
                >
                  <div class="row" style="gap: 8px">
                    <span class="chip chip--plain">{{ item.style }}</span>
                    <strong class="grow">{{ item.title }}</strong>
                    <span v-if="index === titleCandidates.recommended_index" class="chip chip--accent">推荐</span>
                  </div>
                  <p class="muted" style="margin: 7px 0 0; font-size: var(--text-sm)">承诺：{{ item.promise }}</p>
                  <p v-if="item.risk" class="mono muted" style="margin: 4px 0 0">风险：{{ item.risk }}</p>
                </button>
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
              <div v-if="variantLoading" class="muted" style="font-size: var(--text-xs)">读取变体中…</div>
              <div v-else-if="!variantRows.length" class="empty" style="padding: var(--s8) var(--s4)">
                <GitBranch :size="18" :stroke-width="1.6" />
                <span style="font-size: var(--text-sm)">还没有派生变体</span>
                <span class="empty__body">用「派生变体」把这篇长文压成帖子、脚本或清单。</span>
                <button class="btn btn--sm" :disabled="!canWrite" @click="openVariant">派生第一个变体</button>
              </div>
              <div v-else class="col gap-2">
                <article v-for="item in variantRows" :key="item.id" class="card card--pad">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <span class="chip chip--plain">{{ TYPE_LABEL[item.asset_type] ?? item.asset_type }}</span>
                    <StatusChip :status="item.status" />
                    <span class="mono muted">第 {{ item.current_version_number }} 版</span>
                  </div>
                  <strong style="display: block; margin-top: 8px">{{ item.title }}</strong>
                  <p v-if="item.summary" class="muted" style="font-size: var(--text-xs); margin: 6px 0 0">{{ item.summary }}</p>
                  <div class="row gap-2" style="margin-top: 10px">
                    <button class="btn btn--sm" @click="router.push(`/library/${item.id}`)">打开</button>
                    <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="detachVariantRow(item)">脱钩</button>
                  </div>
                </article>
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
            <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="openVariant">
              <GitBranch :size="13" />派生变体
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="exporting === 'one'" @click="exportOne">
              <Download :size="13" />{{ exporting === 'one' ? '导出中…' : '导出' }}
            </button>
            <button class="btn btn--sm btn--ghost" @click="openWechat">
              <LayoutTemplate :size="13" />排版导出
            </button>
            <button class="btn btn--sm btn--ghost" @click="backendWechatOpen = true">
              <LayoutTemplate :size="13" />服务端公众号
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
      subtitle="文本、文件、URL 都会走同一条解析、切块与索引链路。"
      :width="680"
      @close="importOpen = false"
    >
      <div class="col gap-4">
        <div class="segmented" style="align-self: flex-start">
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
              placeholder="粘贴 Markdown 或纯文本。单篇上限 50MB。"
            />
            <span class="field__hint">{{ importForm.text.length }} 字 · 分块 512 token，重叠 64</span>
          </div>
        </template>

        <template v-else-if="importMode === 'file'">
          <input ref="fileInput" type="file" hidden accept=".pdf,.docx,.md,.markdown,.txt,.html,.htm" @change="onFilePicked" />
          <button class="dropzone" type="button" @click="pickFile" @dragover.prevent @drop.prevent="onDropFile">
            <Upload :size="22" :stroke-width="1.5" />
            <strong>{{ importFileValue ? importFileValue.name : '选择或拖入文件' }}</strong>
            <span v-if="importFileValue" class="mono muted">{{ formatSize(importFileValue.size) }}</span>
            <span v-else>支持 PDF / DOCX / Markdown / 纯文本 / HTML，单篇上限 50MB</span>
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

        <template v-else>
          <div class="field">
            <label class="field__label">网页地址</label>
            <input v-model="importUrlValue" class="input" placeholder="https://example.com/article" spellcheck="false" />
            <span class="field__hint">服务端会抽取正文与标题，去掉导航和评论后入库。</span>
          </div>
        </template>

        <div class="field">
          <label class="field__label">归入集合<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label>
          <BaseSelect v-model="importForm.collection_id" :options="collectionMoveOptions" />
        </div>

        <div v-if="importStatus" class="import-status">
          <span class="dot" />
          {{ importStatus }}
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="importOpen = false">取消</button>
        <button
          class="btn btn--primary"
          :disabled="importing
            || (importMode === 'text' && (!importForm.title.trim() || !importForm.text.trim()))
            || (importMode === 'file' && !importFileValue)
            || (importMode === 'url' && !importUrlValue.trim())"
          @click="submitImport"
        >
          {{ importing ? '处理中…' : importMode === 'file' ? '解析并导入' : importMode === 'url' ? '抓取并导入' : '导入并建索引' }}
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

    <BaseModal
      :open="wechatOpen"
      title="公众号排版"
      subtitle="左侧为文颜开源主题，点一下右侧立刻换版；复制后到公众号编辑器粘贴，图片需在编辑器里重新上传。"
      :width="1040"
      @close="wechatOpen = false"
    >
      <div class="wechat-layout">
        <div class="wechat-list">
          <div class="wechat-list__head">
            <span>选择模板</span>
            <span>{{ wechatTemplates.length }} 套</span>
          </div>
          <button
            v-for="tpl in wechatTemplates"
            :key="tpl.id"
            class="wechat-card"
            :class="{ 'is-active': wechatTemplate === tpl.id }"
            :style="
              wechatTemplate === tpl.id
                ? { borderColor: tpl.accent, boxShadow: `inset 0 0 0 1px ${tpl.accent}` }
                : undefined
            "
            @click="pickWechatTemplate(tpl.id)"
          >
            <span class="wechat-card__swatch" :style="{ background: tpl.paper, borderColor: tpl.accent }">
              <b :style="{ color: tpl.accent }">Aa</b>
            </span>
            <span class="wechat-card__meta">
              <strong>{{ tpl.name }}</strong>
              <em>{{ tpl.tagline }}</em>
            </span>
          </button>
        </div>
        <div class="wechat-preview">
          <div class="wechat-preview__bar">
            <span>{{ currentWechat?.name ?? '模板' }} · 预览</span>
            <label class="wechat-toggle">
              <input v-model="wechatWithTitle" type="checkbox" @change="reloadWechatPreview" />
              正文含标题
            </label>
          </div>
          <div class="wechat-preview__stage">
            <div class="wechat-preview__paper" :style="{ borderTop: `4px solid ${currentWechat?.accent ?? '#d9d4c8'}` }">
              <div v-if="wechatPreviewLoading" class="wechat-empty">正在生成排版…</div>
              <iframe
                v-else-if="wechatPreview"
                :key="`${wechatTemplate}:${wechatWithTitle ? 1 : 0}`"
                ref="wechatFrame"
                :srcdoc="wechatPreviewDoc"
                sandbox="allow-same-origin"
                :style="{ height: `${wechatFrameHeight}px` }"
                title="公众号排版预览"
                @load="resizeWechatFrame"
              />
              <div v-else class="wechat-empty">选择模板后生成预览</div>
            </div>
          </div>
        </div>
      </div>
      <template #footer>
        <span class="muted" style="font-size: var(--text-xs); margin-right: auto">
          复制后到编辑器里 Ctrl/⌘+V；链接会保留，图片需重新上传。
        </span>
        <button
          class="btn btn--sm btn--ghost"
          :disabled="wechatBusy !== '' || wechatPreviewLoading"
          @click="downloadWechat"
        >
          <Download :size="13" />下载 HTML
        </button>
        <button
          class="btn btn--sm btn--primary"
          :disabled="wechatBusy !== '' || wechatPreviewLoading || !wechatPreview"
          @click="copyWechat"
        >
          <Copy :size="13" />{{ wechatBusy === 'copy' ? '复制中…' : '复制到公众号' }}
        </button>
      </template>
    </BaseModal>

    <ConfirmDialog
      :open="pending !== null"
      :title="pendingCopy.title"
      :body="pendingCopy.body"
      :confirm-text="pendingCopy.confirmText"
      :danger="pendingCopy.danger"
      :on-confirm="runPending"
      @close="closePending"
    />

    <WechatExportModal
      :workspace-id="app.currentWorkspaceId"
      :asset-id="detail?.id ?? ''"
      :title="detail?.title ?? '公众号导出'"
      :open="backendWechatOpen && !!detail"
      @close="backendWechatOpen = false"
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

    <BaseModal :open="variantOpen" title="派生变体" subtitle="用 Skill 从母文生成帖子、脚本、清单或摘要。" :width="560" @close="variantOpen = false">
      <div class="col gap-4">
        <div class="grid-2">
          <div class="field"><label class="field__label">目标形态</label><BaseSelect v-model="variantForm.asset_type" :options="VARIANT_TYPE_OPTIONS" /></div>
          <div class="field"><label class="field__label">Skill</label><input v-model="variantForm.skill_key" class="input mono" /></div>
        </div>
        <div class="field"><label class="field__label">受众</label><input v-model="variantForm.audience" class="input" placeholder="例如：产品负责人" /></div>
        <div class="field"><label class="field__label">额外要求</label><textarea v-model="variantForm.instruction" class="textarea" rows="4" placeholder="例如：保留原文引用，开头更直接" /></div>
        <div class="field"><label class="field__label">Skill 参数（JSON，可选）</label><textarea v-model="variantForm.params" class="textarea mono" rows="4" placeholder='{"tone":"更直接","max_length":800}' /></div>
      </div>
      <template #footer>
        <button class="btn" @click="variantOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="extraBusy === 'variant'" @click="submitVariant"><Loader2 v-if="extraBusy === 'variant'" :size="14" class="spin" /><GitBranch v-else :size="14" />生成变体</button>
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



.wechat-layout {
  display: grid;
  grid-template-columns: 250px minmax(0, 1fr);
  gap: var(--s4);
  min-height: 500px;
}

.wechat-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 520px;
  overflow: auto;
  padding-right: 4px;
}


.wechat-list__head {
  display: flex;
  justify-content: space-between;
  padding: 0 2px 3px;
  color: var(--muted);
  font-size: var(--text-2xs);
}

.wechat-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  text-align: left;
  cursor: pointer;
  transition: border-color var(--t-fast), background var(--t-fast);
}

.wechat-card:hover {
  border-color: var(--line-strong);
}

.wechat-card.is-active {
  border-color: var(--accent);
  background: var(--surface-2);
}

.wechat-card__swatch {
  display: flex;
  align-items: flex-end;
  justify-content: center;
  flex: 0 0 auto;
  width: 34px;
  height: 44px;
  padding-bottom: 7px;
  border: 1px solid var(--line-strong);
  border-radius: 3px;
}

.wechat-card__swatch b {
  font-family: Georgia, 'Songti SC', serif;
  font-size: 18px;
  font-weight: 700;
  line-height: 1;
  letter-spacing: -0.5px;
}

.wechat-card__meta {
  min-width: 0;
}

.wechat-card__meta strong {
  display: block;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--ink);
}

.wechat-card__meta em {
  display: block;
  margin-top: 2px;
  overflow: hidden;
  color: var(--muted);
  font-size: var(--text-2xs);
  font-style: normal;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.wechat-preview {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.wechat-preview__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--s2);
  padding: 7px 10px;
  border-bottom: 1px solid var(--line);
  color: var(--muted);
  font-size: var(--text-2xs);
}


.wechat-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  color: var(--ink-3);
  font-size: var(--text-2xs);
}

.wechat-toggle input {
  accent-color: var(--accent);
}

.wechat-preview__stage {
  display: flex;
  flex: 1;
  align-items: flex-start;
  justify-content: center;
  padding: 16px;
  background: #ece9e2;
}

.wechat-preview__paper {
  width: min(100%, 677px);
  min-height: 460px;
  background: #fff;
  box-shadow: 0 2px 12px rgb(23 19 15 / 0.12);
}

.wechat-preview__paper iframe {
  display: block;
  width: 100%;
  height: 470px;
  border: 0;
  background: #fff;
}

.wechat-empty {
  padding: 80px 20px;
  color: var(--muted);
  font-size: var(--text-xs);
  text-align: center;
}



@media (max-width: 820px) {
  .wechat-layout {
    grid-template-columns: 1fr;
  }

  .wechat-list {
    flex-direction: row;
    max-height: none;
    padding-bottom: 4px;
    overflow-x: auto;
  }

  .wechat-list__head {
    display: none;
  }

  .wechat-card {
    flex: 0 0 200px;
  }

  .wechat-preview__stage {
    padding: 12px;
  }
}

</style>
