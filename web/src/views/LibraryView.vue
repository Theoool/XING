<script setup lang="ts">
import { Archive, CheckCircle2, FileText, Layers, Loader2, Plus, Search, X } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'

import { assetsApi, collectionsApi, taxonomyApi } from '@/api'
import { errorMessage } from '@/api/client'
import type { Asset, AssetCreate, AssetTag, Collection, ContentTag } from '@/api/types'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const toast = useToastStore()

const assets = ref<Asset[]>([])
const selected = ref<Asset | null>(null)
const loading = ref(false)
const error = ref('')
const query = ref('')
const typeFilter = ref('')
const creating = ref(false)
const saving = ref(false)
const importing = ref(false)
const urlInput = ref('')
const collections = ref<Collection[]>([])
const allTags = ref<ContentTag[]>([])
const assetTags = ref<AssetTag[]>([])
const collectionFilter = ref('')
const tagPick = ref('')
const variants = ref<Asset[]>([])
const creatingVariant = ref('')
const form = ref<AssetCreate>({
  title: '',
  body: '',
  asset_type: 'NOTE',
  asset_kind: 'SOURCE',
  summary: '',
  source_type: 'PASTE',
  language: 'zh',
})

const typeOptions = [
  { value: '', label: '全部类型' },
  { value: 'NOTE', label: '笔记' },
  { value: 'ARTICLE', label: '文章' },
  { value: 'POST', label: '帖子' },
  { value: 'SCRIPT', label: '脚本' },
  { value: 'SUMMARY', label: '摘要' },
  { value: 'BRIEF', label: '简报' },
  { value: 'FAQ', label: '问答' },
]

const counts = computed(() => {
  const total = assets.value.length
  const ready = assets.value.filter((row) => row.status === 'READY').length
  const draft = assets.value.filter((row) => row.status === 'DRAFT').length
  return { total, ready, draft }
})

const selectedBody = computed(() => selected.value?.current_version?.body ?? '')

const variantOptions = [
  { type: 'ARTICLE', label: '文章版' },
  { type: 'POST', label: '帖子版' },
  { type: 'SCRIPT', label: '脚本版' },
] as const

const availableTags = computed(() =>
  allTags.value.filter((tag) => !assetTags.value.some((current) => current.id === tag.id)),
)

function collectionName(id: string | null): string {
  return collections.value.find((row) => row.id === id)?.name ?? ''
}

async function load(): Promise<void> {
  if (!ws.currentId) return
  loading.value = true
  error.value = ''
  try {
    assets.value = await assetsApi.list(ws.currentId, {
      q: query.value.trim() || undefined,
      asset_type: typeFilter.value || undefined,
      collection_id: collectionFilter.value || undefined,
      limit: 100,
    })
    if (selected.value) {
      selected.value = assets.value.find((row) => row.id === selected.value?.id) ?? null
    }
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
  }
}

async function createAsset(): Promise<void> {
  if (!ws.currentId || !form.value.title.trim()) return
  saving.value = true
  try {
    const body = form.value.body?.trim() || ''
    const payload = {
      ...form.value,
      title: form.value.title.trim(),
      body: body || null,
      summary: form.value.summary?.trim() || null,
      source_ref: form.value.source_ref?.trim() || null,
    }
    const created = body
      ? (await assetsApi.importText(ws.currentId, { ...payload, text: body })).asset
      : await assetsApi.create(ws.currentId, payload)
    toast.push('资产已创建', 'success')
    creating.value = false
    form.value = {
      title: '',
      body: '',
      asset_type: 'NOTE',
      asset_kind: 'SOURCE',
      summary: '',
      source_type: 'PASTE',
      language: 'zh',
    }
    await load()
    selected.value = created
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

async function markReady(): Promise<void> {
  if (!ws.currentId || !selected.value) return
  try {
    selected.value = await assetsApi.ready(ws.currentId, selected.value.id)
    toast.push('已标记 READY', 'success')
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function archive(): Promise<void> {
  if (!ws.currentId || !selected.value) return
  try {
    selected.value = await assetsApi.archive(ws.currentId, selected.value.id)
    toast.push('已归档', 'success')
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function restore(): Promise<void> {
  if (!ws.currentId || !selected.value) return
  try {
    selected.value = await assetsApi.restore(ws.currentId, selected.value.id)
    toast.push('已恢复，重新参与检索', 'success')
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function importUrl(): Promise<void> {
  if (!ws.currentId || !urlInput.value.trim()) return
  importing.value = true
  try {
    const result = await assetsApi.importUrl(ws.currentId, urlInput.value.trim())
    toast.push(`已导入网页，${result.chunks} 个检索块`, 'success')
    creating.value = false
    urlInput.value = ''
    await load()
    selected.value = result.asset
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    importing.value = false
  }
}

async function importFile(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!ws.currentId || !file) return
  importing.value = true
  try {
    const result = await assetsApi.importFile(ws.currentId, file)
    toast.push(`已导入文件，${result.chunks} 个检索块`, 'success')
    creating.value = false
    input.value = ''
    await load()
    selected.value = result.asset
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    importing.value = false
  }
}

async function loadMeta(): Promise<void> {
  if (!ws.currentId) return
  try {
    const [collectionRows, tagRows] = await Promise.all([
      collectionsApi.list(ws.currentId),
      taxonomyApi.list(ws.currentId),
    ])
    collections.value = collectionRows
    allTags.value = tagRows
  } catch {
    collections.value = []
    allTags.value = []
  }
}

async function select(asset: Asset): Promise<void> {
  selected.value = asset
  tagPick.value = ''
  variants.value = []
  if (!ws.currentId) return
  try {
    const [tags, children] = await Promise.all([
      taxonomyApi.assetTags(ws.currentId, asset.id),
      assetsApi.variants(ws.currentId, asset.id),
    ])
    assetTags.value = tags
    variants.value = children
  } catch {
    assetTags.value = []
    variants.value = []
  }
}

async function createVariant(type: 'ARTICLE' | 'POST' | 'SCRIPT'): Promise<void> {
  if (!ws.currentId || !selected.value) return
  creatingVariant.value = type
  const label = variantOptions.find((item) => item.type === type)?.label ?? type
  try {
    const created = await assetsApi.createVariant(ws.currentId, selected.value.id, {
      title: `${selected.value.title} · ${label}`,
      asset_type: type,
    })
    toast.push(`${label}已生成`, 'success')
    await load()
    await select(created)
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    creatingVariant.value = ''
  }
}

async function addTag(): Promise<void> {
  if (!ws.currentId || !selected.value || !tagPick.value) return
  try {
    assetTags.value = await taxonomyApi.setAssetTags(ws.currentId, selected.value.id, [
      ...assetTags.value.map((tag) => tag.id),
      tagPick.value,
    ])
    tagPick.value = ''
    toast.push('标签已添加', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function removeTag(tagId: string): Promise<void> {
  if (!ws.currentId || !selected.value) return
  try {
    assetTags.value = await taxonomyApi.setAssetTags(
      ws.currentId,
      selected.value.id,
      assetTags.value.filter((tag) => tag.id !== tagId).map((tag) => tag.id),
    )
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function createCollection(): Promise<void> {
  if (!ws.currentId) return
  const name = window.prompt('新集合名称')
  if (!name?.trim()) return
  try {
    await collectionsApi.create(ws.currentId, { name: name.trim() })
    await loadMeta()
    toast.push('集合已创建', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function createTag(): Promise<void> {
  if (!ws.currentId) return
  const name = window.prompt('新标签名称（默认维度 TOPIC）')
  if (!name?.trim()) return
  try {
    await taxonomyApi.create(ws.currentId, { dimension: 'TOPIC', name: name.trim() })
    await loadMeta()
    toast.push('标签已创建', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

function formatDate(value: string | null): string {
  if (!value) return '—'
  return new Date(value).toLocaleDateString('zh-CN')
}

onMounted(async () => {
  await Promise.all([load(), loadMeta()])
})
watch(typeFilter, () => void load())
watch(collectionFilter, () => void load())
watch(
  () => ws.currentId,
  async () => {
    await Promise.all([load(), loadMeta()])
  },
)
</script>

<template>
  <div class="mx-auto max-w-[1280px] px-8 py-9 lg:px-10">
    <header class="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div>
        <p class="eyebrow">Library · 内容库</p>
        <h1 class="display mt-2 text-[29px] leading-tight">先有资产，再谈生成。</h1>
        <p class="mt-2 max-w-[620px] text-[13px] leading-relaxed text-ink-2">
          导入、整理、检索和复用你的内容。所有生成结果都会回到这里，成为下一次写作的上下文。
        </p>
      </div>
      <div class="flex items-center gap-2">
        <span class="rounded-full border border-line bg-white/60 px-3 py-1.5 text-[11.5px] text-ink-2">
          {{ counts.total }} 个资产
        </span>
        <span class="rounded-full border border-line bg-white/60 px-3 py-1.5 text-[11.5px] text-ink-2">
          {{ counts.ready }} READY
        </span>
        <span class="rounded-full border border-line bg-white/60 px-3 py-1.5 text-[11.5px] text-ink-2">
          {{ counts.draft }} 草稿
        </span>
      </div>
    </header>

    <section class="surface mb-4 p-4">
      <div class="flex flex-wrap items-center gap-2">
        <form class="flex min-w-[260px] flex-1 items-center gap-2" @submit.prevent="load">
          <div class="relative flex-1">
            <Search :size="14" class="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
            <input
              v-model="query"
              class="field h-10 pl-9"
              placeholder="搜索标题或摘要…"
              @keydown.enter.prevent="load"
            />
          </div>
          <button class="btn-ghost h-10 px-3" type="submit">搜索</button>
        </form>

        <select v-model="typeFilter" class="field h-10 w-[130px]">
          <option v-for="item in typeOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>

        <select v-model="collectionFilter" class="field h-10 w-[150px]">
          <option value="">全部集合</option>
          <option v-for="collection in collections" :key="collection.id" :value="collection.id">
            {{ collection.name }}
          </option>
        </select>
        <button class="btn-ghost h-10 px-3" @click="createCollection">+ 集合</button>

        <button class="btn-primary h-10 px-4" @click="creating = true">
          <Plus :size="14" /> 新建资产
        </button>
      </div>
      <p v-if="error" class="mt-3 text-[12px] text-bad">{{ error }}</p>
    </section>

    <div class="grid gap-4 lg:grid-cols-[minmax(0,1fr)_380px]">
      <section class="min-w-0">
        <div v-if="loading" class="surface flex items-center gap-2 p-6 text-[12.5px] text-muted">
          <Loader2 :size="14" class="animate-spin" /> 正在读取资产…
        </div>
        <div v-else-if="!assets.length" class="surface p-10 text-center">
          <Layers :size="28" class="mx-auto text-muted" />
          <p class="mt-3 text-[14px] text-ink">还没有资产</p>
          <p class="mt-1 text-[12px] text-muted">先导入一篇笔记、文章或旧稿，系统会把它变成可检索的资产。</p>
          <button class="btn-primary mt-4" @click="creating = true"><Plus :size="14" /> 新建第一个资产</button>
        </div>
        <div v-else class="grid gap-2">
          <button
            v-for="asset in assets"
            :key="asset.id"
            class="surface group w-full p-4 text-left transition hover:border-[#cfc6b6]"
            :class="selected?.id === asset.id ? 'border-accent/60 bg-[#fbf7ef]' : ''"
            @click="select(asset)"
          >
            <div class="flex items-start gap-3">
              <span class="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded bg-[#f1eee7] text-ink-2">
                <FileText :size="15" />
              </span>
              <span class="min-w-0 flex-1">
                <span class="flex flex-wrap items-center gap-2">
                  <span class="truncate text-[14px] font-medium text-ink">{{ asset.title }}</span>
                  <span class="rounded-full border border-line px-2 py-0.5 text-[10px] text-muted">{{ asset.asset_type }}</span>
                  <span
                    class="rounded-full px-2 py-0.5 text-[10px]"
                    :class="asset.status === 'READY' ? 'bg-ok-soft text-ok' : asset.status === 'ARCHIVED' ? 'bg-[#f1eee7] text-muted' : 'bg-warn-soft text-warn'"
                  >{{ asset.status }}</span>
                </span>
                <span class="mt-1 block truncate text-[12px] text-ink-2">{{ asset.summary || asset.current_version?.body?.slice(0, 90) || '暂无摘要' }}</span>
                <span class="mt-2 flex items-center gap-3 text-[10.5px] text-muted">
                  <span>{{ asset.asset_kind }} · v{{ asset.current_version_number }}</span>
                  <span v-if="asset.collection_id">{{ collectionName(asset.collection_id) }}</span>
                  <span>{{ formatDate(asset.updated_at) }}</span>
                  <span v-if="asset.ready_at">READY {{ formatDate(asset.ready_at) }}</span>
                </span>
              </span>
            </div>
          </button>
        </div>
      </section>

      <aside class="surface h-fit p-5 lg:sticky lg:top-6">
        <template v-if="selected">
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="eyebrow">Asset · {{ selected.asset_type }}</p>
              <h2 class="mt-2 text-[19px] leading-snug text-ink">{{ selected.title }}</h2>
              <p class="mt-1 text-[11px] text-muted">v{{ selected.current_version_number }} · {{ selected.status }}</p>
            </div>
            <button class="rounded p-1 text-muted hover:bg-[#f1eee7]" @click="selected = null"><X :size="15" /></button>
          </div>

          <p v-if="selected.summary" class="mt-4 rounded bg-[#f7f4ed] p-3 text-[12px] leading-relaxed text-ink-2">{{ selected.summary }}</p>

          <div class="mt-4 border-t border-line-soft pt-4">
            <p class="eyebrow mb-2">标签</p>
            <div class="flex flex-wrap gap-1.5">
              <span
                v-for="tag in assetTags"
                :key="tag.id"
                class="inline-flex items-center gap-1 rounded-full border border-line bg-[#f7f4ed] px-2 py-0.5 text-[10.5px] text-ink-2"
              >
                {{ tag.dimension }} · {{ tag.name }}
                <button class="text-muted hover:text-bad" @click="removeTag(tag.id)">×</button>
              </span>
              <span v-if="!assetTags.length" class="text-[11px] text-muted">还没有标签</span>
            </div>
            <div class="mt-2 flex gap-1.5">
              <select v-model="tagPick" class="field h-8 text-[11px]">
                <option value="">添加标签…</option>
                <option v-for="tag in availableTags" :key="tag.id" :value="tag.id">
                  {{ tag.dimension }} · {{ tag.name }}
                </option>
              </select>
              <button class="btn-ghost btn-sm" :disabled="!tagPick" @click="addTag">添加</button>
              <button class="btn-ghost btn-sm" @click="createTag">+ 标签</button>
            </div>
          </div>

          <div class="mt-4 border-t border-line-soft pt-4">
            <p class="eyebrow mb-2">变体</p>
            <div class="flex flex-wrap gap-1.5">
              <button
                v-for="item in variantOptions"
                :key="item.type"
                class="btn-ghost btn-sm"
                :disabled="Boolean(creatingVariant)"
                @click="createVariant(item.type)"
              >
                <Loader2 v-if="creatingVariant === item.type" :size="12" class="animate-spin" />
                {{ item.label }}
              </button>
            </div>
            <div v-if="variants.length" class="mt-2 grid gap-1">
              <button
                v-for="variant in variants"
                :key="variant.id"
                class="rounded border border-line bg-white/50 px-2.5 py-1.5 text-left text-[11px] text-ink-2 hover:border-[#cfc6b6]"
                @click="select(variant)"
              >
                {{ variant.title }} · {{ variant.asset_type }}
              </button>
            </div>
            <p v-else class="mt-2 text-[10.5px] text-muted">还没有变体。</p>
          </div>

          <div class="mt-4 max-h-[420px] overflow-y-auto border-t border-line-soft pt-4 text-[12.5px] leading-[1.9] whitespace-pre-wrap text-ink-2">
            {{ selectedBody || '还没有正文版本。' }}
          </div>

          <div class="mt-4 flex flex-wrap gap-2 border-t border-line-soft pt-4">
            <button class="btn-primary btn-sm" :disabled="selected.status === 'READY' || !selected.current_version" @click="markReady">
              <CheckCircle2 :size="13" /> 标记 READY
            </button>
            <button v-if="selected.status === 'ARCHIVED'" class="btn-ghost btn-sm" @click="restore">
              恢复
            </button>
            <button v-else class="btn-ghost btn-sm" @click="archive">
              <Archive :size="13" /> 归档
            </button>
          </div>
          <p v-if="selected.status === 'ARCHIVED'" class="mt-2 text-[10.5px] leading-relaxed text-muted">
            归档资产不参与对话检索；恢复后会重新进入检索范围。
          </p>
        </template>
        <template v-else>
          <p class="eyebrow">Asset · 预览</p>
          <p class="mt-3 text-[13px] leading-relaxed text-ink-2">
            从左侧选择一个资产，查看正文、版本和状态。
          </p>
          <p class="mt-2 text-[11.5px] leading-relaxed text-muted">
            下一步会在这里接入「与这篇资产对话」和「生成变体」。
          </p>
        </template>
      </aside>
    </div>

    <!-- 新建资产 -->
    <div v-if="creating" class="fixed inset-0 z-50 grid place-items-center bg-ink/20 p-6" @click.self="creating = false">
      <div class="w-full max-w-[560px] rounded-[var(--radius-card)] border border-line bg-warm p-6 shadow-[0_24px_60px_rgba(30,25,20,0.18)]">
        <div class="flex items-start justify-between">
          <div>
            <p class="eyebrow">New Asset</p>
            <h2 class="display mt-1 text-[22px]">新建资产</h2>
          </div>
          <button class="rounded p-1 text-muted hover:bg-[#f1eee7]" @click="creating = false"><X :size="16" /></button>
        </div>

        <div class="mt-5 grid gap-3">
          <label class="text-[11.5px] text-muted">
            标题
            <input v-model="form.title" class="field mt-1" placeholder="例如：我为什么不再追 AI 热点" />
          </label>
          <div class="grid grid-cols-2 gap-3">
            <label class="text-[11.5px] text-muted">
              类型
              <select v-model="form.asset_type" class="field mt-1">
                <option value="NOTE">笔记</option>
                <option value="ARTICLE">文章</option>
                <option value="POST">帖子</option>
                <option value="SCRIPT">脚本</option>
                <option value="SUMMARY">摘要</option>
                <option value="BRIEF">简报</option>
                <option value="FAQ">问答</option>
              </select>
            </label>
            <label class="text-[11.5px] text-muted">
              来源
              <select v-model="form.asset_kind" class="field mt-1">
                <option value="SOURCE">原始</option>
                <option value="DERIVED">派生</option>
                <option value="COMPOSED">生成</option>
              </select>
            </label>
          </div>
          <label class="text-[11.5px] text-muted">
            集合（可选）
            <select v-model="form.collection_id" class="field mt-1">
              <option :value="null">不放入集合</option>
              <option v-for="collection in collections" :key="collection.id" :value="collection.id">
                {{ collection.name }}
              </option>
            </select>
          </label>
          <label class="text-[11.5px] text-muted">
            摘要（可选）
            <input v-model="form.summary" class="field mt-1" placeholder="一句话说明这条资产是什么" />
          </label>
          <label class="text-[11.5px] text-muted">
            正文（可选）
            <textarea v-model="form.body" rows="8" class="field mt-1 resize-none leading-relaxed" placeholder="粘贴笔记、旧稿或素材…" />
          </label>
        </div>

        <div class="mt-4 border-t border-line-soft pt-4">
          <p class="eyebrow mb-2">或者从链接 / 文件导入</p>
          <div class="flex gap-2">
            <input v-model="urlInput" class="field h-9 flex-1 text-[12px]" placeholder="https://example.com/article" />
            <button class="btn-ghost btn-sm" :disabled="importing || !urlInput.trim()" @click="importUrl">
              <Loader2 v-if="importing" :size="12" class="animate-spin" />
              导入链接
            </button>
          </div>
          <label class="mt-2 flex cursor-pointer items-center justify-between rounded border border-dashed border-line px-3 py-2 text-[11.5px] text-muted hover:border-[#cfc6b6]">
            <span>上传 PDF / DOCX / MD / TXT</span>
            <input type="file" class="hidden" accept=".pdf,.docx,.md,.txt" @change="importFile" />
            <span class="text-accent">选择文件</span>
          </label>
        </div>

        <div class="mt-5 flex justify-end gap-2">
          <button class="btn-ghost" @click="creating = false">取消</button>
          <button class="btn-primary" :disabled="saving || !form.title.trim()" @click="createAsset">
            <Loader2 v-if="saving" :size="14" class="animate-spin" />
            {{ saving ? '保存中…' : '保存资产' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
