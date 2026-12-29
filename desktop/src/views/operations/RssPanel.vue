<script setup lang="ts">
import { ArrowUpRight, FileDown, Inbox, Loader2, Pause, Play, Plus, Radio, RefreshCw, Search, Trash2 } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'

import {
  batchRssSources,
  collectDueRss,
  collectRssSource,
  createRssSource,
  deleteRssSource,
  getRssStats,
  importRssItem,
  listRssItems,
  listRssRuns,
  listRssSources,
  updateRssSource,
  type RssBatchAction,
  type RssItem,
  type RssRun,
  type RssSource,
  type RssSourceState,
  type RssStats,
} from '@/api/operations'
import BatchActionBar from '@/components/BatchActionBar.vue'
import BatchCheckBox from '@/components/BatchCheckBox.vue'
import BaseModal from '@/components/BaseModal.vue'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useBatchSelection } from '@/composables/useBatchSelection'
import type { BatchActionItem } from '@/lib/batch'
import { fullDate, relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const sources = ref<RssSource[]>([])
const runs = ref<RssRun[]>([])
const stats = ref<RssStats | null>(null)
const loading = ref(true)
const busy = ref('')
const modalOpen = ref(false)
const editing = ref<RssSource | null>(null)
const search = ref('')
const categoryFilter = ref('')
const stateFilter = ref<'ALL' | RssSourceState>('ALL')
const batchBusy = ref('')
const batchDeleteOpen = ref(false)
const form = ref({
  name: '',
  url: '',
  site_url: '',
  category: '',
  fetch_interval_minutes: 60,
  include_keywords: '',
  exclude_keywords: '',
  status: 'ACTIVE' as 'ACTIVE' | 'PAUSED',
})

const categories = computed(() => [...new Set(sources.value.map((s) => s.category).filter((c): c is string => Boolean(c)))].sort())
const categoryOptions = computed(() => [
  { value: '', label: '全部分类' },
  ...categories.value.map((c) => ({ value: c, label: c })),
])
const stateOptions = [
  { value: 'ALL', label: '全部状态' },
  { value: 'ACTIVE', label: '启用中' },
  { value: 'FAILING', label: '异常' },
  { value: 'INVALID', label: '失效' },
  { value: 'PAUSED', label: '已暂停' },
]
const visibleSources = computed(() => sources.value.filter((row) => {
  if (stateFilter.value !== 'ALL' && row.state !== stateFilter.value) return false
  if (categoryFilter.value && row.category !== categoryFilter.value) return false
  const q = search.value.trim().toLowerCase()
  if (!q) return true
  return (
    row.name.toLowerCase().includes(q) ||
    row.url.toLowerCase().includes(q) ||
    (row.feed_title ?? '').toLowerCase().includes(q) ||
    (row.last_error ?? '').toLowerCase().includes(q)
  )
}))
const batch = useBatchSelection(visibleSources)
const { selectedIds, allSelected, someSelected, isSelected, toggle, toggleAll, clear: clearSelection } = batch

const batchActions = computed<BatchActionItem[]>(() => [
  { key: 'PAUSE', label: '暂停', icon: Pause, disabled: Boolean(batchBusy.value) },
  { key: 'RESUME', label: '恢复启用', icon: Play, disabled: Boolean(batchBusy.value) },
  {
    key: 'COLLECT',
    label: '刷新选中',
    icon: RefreshCw,
    disabled: Boolean(batchBusy.value),
    busy: batchBusy.value === 'COLLECT',
  },
  { key: 'DELETE', label: '删除', icon: Trash2, danger: true, disabled: Boolean(batchBusy.value) },
])

function onBatchAction(key: string) {
  void runBatch(key as RssBatchAction)
}

function stateLabel(state: RssSourceState) {
  if (state === 'INVALID') return '失效'
  if (state === 'FAILING') return '异常'
  if (state === 'PAUSED') return '已暂停'
  return '启用中'
}

function stateChipClass(state: RssSourceState) {
  if (state === 'ACTIVE') return 'chip--ok'
  if (state === 'FAILING' || state === 'INVALID') return 'chip--bad'
  return 'chip--warn'
}

const canWrite = computed(() => app.currentWorkspace?.permissions?.includes('event:write') || app.currentWorkspace?.role === 'OWNER')

/**
 * 两个视图：管源 / 读内容。
 *
 * 订阅的价值一半在「抓到什么」，把内容藏进另一个页面等于让人相信源的质量
 * 而不给他核对的入口。放在同一个面板里，看到一条烂标题就能当场删源。
 */
const view = ref<'sources' | 'items'>('sources')
const items = ref<RssItem[]>([])
const itemsTotal = ref(0)
const itemsLoading = ref(false)
const itemSource = ref('')
const itemQuery = ref('')
const onlyUnimported = ref(false)
const detailItem = ref<RssItem | null>(null)
const importing = ref('')
const sourceToDelete = ref<RssSource | null>(null)

const itemSourceOptions = computed(() => [
  { value: '', label: '全部来源' },
  ...sources.value.map((row) => ({ value: row.id, label: row.name })),
])

async function loadItems() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  itemsLoading.value = true
  try {
    const page = await listRssItems(wsId, {
      source_id: itemSource.value || undefined,
      q: itemQuery.value.trim() || undefined,
      only_unimported: onlyUnimported.value,
      limit: 100,
    })
    items.value = page.items
    itemsTotal.value = page.total
  } finally {
    itemsLoading.value = false
  }
}

/* 视图切换标签：名称 + 计数；active 类沿用原来的 .is-on。 */
const VIEW_TABS = computed(() => [
  { value: 'sources', label: '订阅源', count: sources.value.length },
  { value: 'items', label: '抓到什么', count: itemsTotal.value },
])
function onViewTab(value: string) {
  if (value === 'sources' || value === 'items') switchView(value)
}
function switchView(next: 'sources' | 'items') {
  view.value = next
  if (next === 'items' && !items.value.length) void loadItems()
}

function runStatusLabel(status: string) {
  if (status === 'SUCCEEDED') return '已完成'
  if (status === 'FAILED') return '失败'
  return '进行中'
}

async function importOne(row: RssItem) {
  if (importing.value) return
  importing.value = row.id
  try {
    const out = await importRssItem(app.currentWorkspaceId, row.id)
    row.imported_content_id = out.asset.id
    if (detailItem.value?.id === row.id) detailItem.value = { ...row }
    app.toast(`已导入《${out.asset.title}》`, 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '导入失败', 'bad')
  } finally {
    importing.value = ''
  }
}

function openItem(row: RssItem) {
  detailItem.value = row
}

function resetForm(row?: RssSource) {
  editing.value = row ?? null
  form.value = row
    ? {
        name: row.name,
        url: row.url,
        site_url: row.site_url ?? '',
        category: row.category ?? '',
        fetch_interval_minutes: row.fetch_interval_minutes,
        include_keywords: row.include_keywords.join('，'),
        exclude_keywords: row.exclude_keywords.join('，'),
        status: row.status,
      }
    : { name: '', url: '', site_url: '', category: '', fetch_interval_minutes: 60, include_keywords: '', exclude_keywords: '', status: 'ACTIVE' }
}

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    // listRssSources 会先幂等补齐同账号其他工作区的订阅，再拉统计，避免首屏数字落后一拍。
    const list = await listRssSources(wsId).catch(() => [])
    const [page, s] = await Promise.all([
      listRssRuns(wsId).catch(() => ({ items: [], next_cursor: null })),
      getRssStats(wsId).catch(() => null),
    ])
    sources.value = list
    runs.value = page.items
    stats.value = s
  } finally { loading.value = false }
}

function openCreate() { resetForm(); modalOpen.value = true }
function openEdit(row: RssSource) { resetForm(row); modalOpen.value = true }

async function save() {
  if (!form.value.name.trim() || !form.value.url.trim()) return
  busy.value = 'save'
  try {
    const payload = {
      name: form.value.name.trim(),
      url: form.value.url.trim(),
      site_url: form.value.site_url.trim() || null,
      category: form.value.category.trim() || null,
      fetch_interval_minutes: Number(form.value.fetch_interval_minutes),
      include_keywords: form.value.include_keywords.split(/[，,]/).map((s) => s.trim()).filter(Boolean),
      exclude_keywords: form.value.exclude_keywords.split(/[，,]/).map((s) => s.trim()).filter(Boolean),
      status: form.value.status,
    }
    if (editing.value) await updateRssSource(app.currentWorkspaceId, editing.value.id, payload)
    else await createRssSource(app.currentWorkspaceId, payload)
    modalOpen.value = false
    await load()
    app.toast(editing.value ? 'RSS 源已更新并同步' : 'RSS 源已添加并同步', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { busy.value = '' }
}

async function collect(row: RssSource) {
  busy.value = `collect-${row.id}`
  try {
    await collectRssSource(app.currentWorkspaceId, row.id)
    app.toast('已排入采集队列', 'ok')
    setTimeout(() => void load(), 1500)
  } catch (e) { app.toast(e instanceof Error ? e.message : '采集失败', 'bad') }
  finally { busy.value = '' }
}

async function collectAllDue() {
  busy.value = 'due'
  try {
    const out = await collectDueRss(app.currentWorkspaceId)
    app.toast(`已排队 ${out.enqueued} 个源`, 'ok')
    setTimeout(() => void load(), 1500)
  } catch (e) { app.toast(e instanceof Error ? e.message : '采集失败', 'bad') }
  finally { busy.value = '' }
}

function remove(row: RssSource) {
  sourceToDelete.value = row
}

async function confirmRemove() {
  const row = sourceToDelete.value
  if (!row) return
  try {
    await deleteRssSource(app.currentWorkspaceId, row.id)
    await load()
    if (itemSource.value === row.id) {
      itemSource.value = ''
      void loadItems()
    }
    app.toast('已删除源', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '删除失败', 'bad')
  }
}

async function toggleStatus(row: RssSource) {
  const next = row.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE'
  busy.value = `status-${row.id}`
  try {
    await updateRssSource(app.currentWorkspaceId, row.id, { status: next })
    await load()
    app.toast(next === 'ACTIVE' ? '已恢复并重新启用' : '已暂停订阅', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '操作失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function runBatch(action: RssBatchAction) {
  const ids = [...selectedIds.value]
  if (!ids.length || batchBusy.value) return
  if (action === 'DELETE') {
    batchDeleteOpen.value = true
    return
  }
  batchBusy.value = action
  try {
    const out = await batchRssSources(app.currentWorkspaceId, { action, source_ids: ids })
    const label: Record<string, string> = {
      PAUSE: '已暂停',
      RESUME: '已恢复启用',
      COLLECT: '已排入采集队列',
      DELETE: '已删除',
    }
    const skipped = out.skipped ? `（跳过 ${out.skipped} 个）` : ''
    app.toast(`${label[action]} ${out.affected} 个源${skipped}`, 'ok')
    if (action !== 'COLLECT') clearSelection()
    await load()
    if (action === 'COLLECT') setTimeout(() => void load(), 1500)
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '批量操作失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

async function confirmBatchRemove() {
  const ids = [...selectedIds.value]
  if (!ids.length) return
  batchBusy.value = 'DELETE'
  try {
    const out = await batchRssSources(app.currentWorkspaceId, { action: 'DELETE', source_ids: ids })
    batchDeleteOpen.value = false
    clearSelection()
    await load()
    if (itemSource.value && !sources.value.some((row) => row.id === itemSource.value)) {
      itemSource.value = ''
      void loadItems()
    }
    app.toast(`已删除 ${out.affected} 个源`, 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '批量删除失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

watch(itemSource, () => {
  if (view.value === 'items') void loadItems()
})

onMounted(() => {
  void load()
  void loadItems()
})
</script>

<template>
  <div class="col gap-4">
    <BaseTabs
      :model-value="view"
      :items="VIEW_TABS"
      list-class="seg"
      item-class="seg__btn"
      active-class="is-on"
      aria-label="RSS 视图"
      @update:model-value="onViewTab"
    >
      <template #item="{ item }">
        <component :is="item.value === 'sources' ? Radio : Inbox" :size="13" />
        {{ item.label }}
        <span class="mono">{{ item.count ?? 0 }}</span>
      </template>
    </BaseTabs>

    <template v-if="view === 'sources'">
    <div class="rss-stats">
      <button class="card stat-card" :class="{ 'is-on': stateFilter === 'ALL' }" @click="stateFilter = 'ALL'"><span class="mono">{{ stats?.sources_total ?? '—' }}</span><em>源总数</em></button>
      <button class="card stat-card" :class="{ 'is-on': stateFilter === 'ACTIVE' }" @click="stateFilter = 'ACTIVE'"><span class="mono">{{ stats?.sources_active ?? '—' }}</span><em>启用</em></button>
      <div class="card stat-card"><span class="mono">{{ stats?.sources_due ?? '—' }}</span><em>到期</em></div>
      <button class="card stat-card" :class="{ 'is-on': stateFilter === 'FAILING' }" @click="stateFilter = 'FAILING'"><span class="mono">{{ stats?.sources_failing ?? '—' }}</span><em>异常</em></button>
      <button class="card stat-card" :class="{ 'is-on': stateFilter === 'INVALID' }" @click="stateFilter = 'INVALID'"><span class="mono">{{ stats?.sources_invalid ?? '—' }}</span><em>失效</em></button>
    </div>

    <div class="row gap-2" style="flex-wrap: wrap">
      <span class="section__title">新闻源</span>
      <span class="mono muted">{{ visibleSources.length }} / {{ sources.length }}</span>
      <input v-model="search" class="input" style="width: 200px; height: 30px" placeholder="搜索名称、URL 或错误" />
      <BaseSelect v-model="stateFilter" :options="stateOptions" width="108px" size="sm" />
      <BaseSelect v-model="categoryFilter" :options="categoryOptions" width="108px" size="sm" />
      <span class="spacer" />
      <button class="btn btn--sm" :disabled="!canWrite || busy === 'due'" @click="collectAllDue"><RefreshCw :size="13" />刷新全部</button>
      <button class="btn btn--sm btn--primary" :disabled="!canWrite" @click="openCreate"><Plus :size="13" />添加订阅</button>
    </div>

    <BatchActionBar
      :selected-count="selectedIds.length"
      :visible-count="visibleSources.length"
      :all-selected="allSelected"
      :actions="batchActions"
      :disabled="!canWrite"
      unit="个源"
      label="RSS 源批量操作"
      @action="onBatchAction"
      @toggle-all="toggleAll"
      @clear="clearSelection"
    />

    <div class="card">
      <div v-if="loading" class="col gap-2" style="padding: var(--s3)"><div v-for="i in 4" :key="i" class="skeleton" style="height: 48px" /></div>
      <EmptyState v-else-if="!sources.length" title="还没有订阅源" body="添加订阅源，自动收集更新。"><template #icon><Radio :size="18" /></template></EmptyState>
      <EmptyState v-else-if="!visibleSources.length" title="没有匹配的订阅源" body="换个关键词、状态或分类。"><template #icon><Radio :size="18" /></template></EmptyState>
      <template v-else>
        <div v-if="visibleSources.length" class="rss-row rss-row--head">
          <BatchCheckBox
            :checked="allSelected"
            :indeterminate="someSelected"
            label="全选当前订阅源"
            @toggle="toggleAll"
          />
          <span class="mono muted">全选当前 {{ visibleSources.length }} 个</span>
        </div>
        <div v-for="s in visibleSources" :key="s.id" class="rss-row" :class="{ 'is-checked': isSelected(s.id) }">
          <BatchCheckBox :checked="isSelected(s.id)" :label="`选择 ${s.name}`" @toggle="toggle(s.id)" />
          <div class="grow" style="min-width: 0">
            <div class="row gap-2">
              <strong class="truncate">{{ s.name }}</strong>
              <span class="chip" :class="stateChipClass(s.state)">{{ stateLabel(s.state) }}</span>
              <span v-if="s.state === 'FAILING' || s.state === 'INVALID'" class="mono muted">连续失败 {{ s.consecutive_failures }} 次</span>
            </div>
            <span class="rss-url mono truncate">{{ s.url }}</span>
            <span class="mono muted">上次 {{ s.last_run_at ? relativeTime(s.last_run_at) : '—' }} · 每 {{ s.fetch_interval_minutes }} 分钟<template v-if="s.last_error"> · {{ s.last_error }}</template></span>
          </div>
          <button v-if="s.state === 'INVALID' || s.state === 'PAUSED'" class="btn btn--sm" :disabled="!canWrite || busy === `status-${s.id}`" @click="toggleStatus(s)"><Play :size="13" />恢复</button>
          <button v-else class="btn btn--sm" :disabled="!canWrite || busy === `status-${s.id}`" @click="toggleStatus(s)"><Pause :size="13" />暂停</button>
          <button class="btn btn--sm" :disabled="!canWrite || busy === `collect-${s.id}`" @click="collect(s)"><Loader2 v-if="busy === `collect-${s.id}`" :size="13" class="spin" /><RefreshCw v-else :size="13" />刷新</button>
          <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="openEdit(s)">编辑</button>
          <button class="icon-btn" :disabled="!canWrite" @click="remove(s)"><Trash2 :size="13" /></button>
        </div>
      </template>
    </div>

    <div class="section">
      <div class="section__head"><span class="section__title">最近更新</span><span class="mono muted">{{ runs.length }}</span></div>
      <div class="card">
        <div v-for="r in runs" :key="r.id" class="run-row">
          <span class="chip" :class="r.status === 'SUCCEEDED' ? 'chip--ok' : r.status === 'FAILED' ? 'chip--bad' : 'chip--warn'">{{ runStatusLabel(r.status) }}</span>
          <span class="grow">{{ r.source_name }}</span>
          <span class="mono muted">{{ r.inserted_count }} 新增 / {{ r.item_count }} 条</span>
          <span class="mono muted">{{ fullDate(r.started_at) }}</span>
        </div>
        <div v-if="!runs.length" class="muted" style="padding: var(--s4-5); font-size: var(--text-caption)">还没有采集记录</div>
      </div>
    </div>

    </template>

    <template v-else>
      <div class="row gap-2">
        <span class="section__title">已收集内容</span>
        <span class="mono muted">{{ items.length }} / {{ itemsTotal }}</span>
        <span class="spacer" />
        <input v-model="itemQuery" class="input" style="width: 200px; height: 30px" placeholder="搜标题或摘要" @keyup.enter="loadItems" />
        <BaseSelect v-model="itemSource" :options="itemSourceOptions" width="150px" size="sm" />
        <label class="check">
          <BaseCheckbox v-model="onlyUnimported" aria-label="只看未导入" @update:model-value="loadItems" />
          只看未导入
        </label>
        <button class="btn btn--sm" :disabled="itemsLoading" @click="loadItems">
          <Loader2 v-if="itemsLoading" :size="13" class="spin" /><Search v-else :size="13" />刷新
        </button>
      </div>

      <div class="card">
        <div v-if="itemsLoading && !items.length" class="col gap-2" style="padding: var(--s3)">
          <div v-for="i in 4" :key="i" class="skeleton" style="height: 54px" />
        </div>
        <EmptyState
          v-else-if="!items.length"
          title="还没有采集到内容"
          body="回到「订阅源」，对某个源点一次「采集」，或者等定时任务跑过一轮。"
        >
          <template #icon><Inbox :size="18" /></template>
        </EmptyState>
        <div v-for="row in items" v-else :key="row.id" class="item-row" @click="openItem(row)">
          <div class="grow" style="min-width: 0">
            <div class="row gap-2">
              <strong class="truncate">{{ row.title }}</strong>
              <span v-if="row.imported_content_id" class="chip chip--ok">已导入</span>
            </div>
            <p class="item-row__sum">{{ row.summary || '这条没有摘要，点开看原文。' }}</p>
            <span class="mono muted" style="font-size: var(--text-label)">
              {{ row.source_name || '未知来源' }} · {{ relativeTime(row.published_at || row.discovered_at) }}
            </span>
          </div>
          <a v-if="row.url" class="icon-btn" :href="row.url" target="_blank" rel="noreferrer" title="打开原文" @click.stop>
            <ArrowUpRight :size="14" />
          </a>
          <button
            class="btn btn--sm"
            :disabled="Boolean(row.imported_content_id) || importing === row.id"
            @click.stop="importOne(row)"
          >
            <Loader2 v-if="importing === row.id" :size="13" class="spin" /><FileDown v-else :size="13" />
            {{ row.imported_content_id ? '已导入' : '导入资产' }}
          </button>
        </div>
      </div>
    </template>

    <BaseModal :open="detailItem !== null" :title="detailItem?.title || ''" :width="680" @close="detailItem = null">
      <div v-if="detailItem" class="col gap-3">
        <div class="row gap-2 muted" style="font-size: var(--text-caption)">
          <span>{{ detailItem.source_name || '未知来源' }}</span>
          <span>·</span>
          <span>{{ fullDate(detailItem.published_at || detailItem.discovered_at) }}</span>
          <span v-if="detailItem.imported_content_id" class="chip chip--ok">已导入</span>
        </div>
        <p class="detail-body">{{ detailItem.summary || '源站没有提供摘要。导入时会尝试抓取原文；抓不到就只保留标题与链接。' }}</p>
        <p class="muted" style="font-size: var(--text-caption); line-height: 1.7">
          导入时会尝试抓取全文，抓不到时保留摘要。
        </p>
      </div>
      <template #footer>
        <a v-if="detailItem?.url" class="btn" :href="detailItem.url" target="_blank" rel="noreferrer">
          <ArrowUpRight :size="13" />打开原文
        </a>
        <span class="spacer" />
        <button class="btn" @click="detailItem = null">关闭</button>
        <button
          class="btn btn--primary"
          :disabled="Boolean(detailItem?.imported_content_id) || importing === detailItem?.id"
          @click="detailItem && importOne(detailItem)"
        >
          {{ detailItem?.imported_content_id ? '已导入资产库' : '导入资产库' }}
        </button>
      </template>
    </BaseModal>

    <ConfirmDialog
      :open="batchDeleteOpen"
      :title="`批量删除 ${selectedIds.length} 个订阅源`"
      :body="`将删除选中的 ${selectedIds.length} 个订阅源，并从你的其他可编辑工作区同步移除对应配置；已采集的内容与已导入的资产会保留。`"
      :confirm-text="`删除 ${selectedIds.length} 个源`"
      danger
      :on-confirm="confirmBatchRemove"
      @close="batchDeleteOpen = false"
    />

    <ConfirmDialog
      :open="sourceToDelete !== null"
      title="删除订阅源"
      :body="`删除「${sourceToDelete?.name ?? ''}」后会同时从你的其他可编辑工作区移除这份共享订阅，不再采集新内容。已经采集到的内容与已导入的资产都会保留。`"
      confirm-text="删除源"
      danger
      :on-confirm="confirmRemove"
      @close="sourceToDelete = null"
    />

    <BaseModal :open="modalOpen" :title="editing ? '编辑订阅源' : '添加订阅源'" subtitle="只支持公开订阅地址。" :width="620" @close="modalOpen = false">
      <div class="col gap-4">
        <div class="grid-2"><div class="field"><label class="field__label">名称</label><input v-model="form.name" class="input" /></div><div class="field"><label class="field__label">分类</label><input v-model="form.category" class="input" placeholder="AI / 产品 / 行业" /></div></div>
        <div class="field"><label class="field__label">订阅地址</label><input v-model="form.url" class="input mono" placeholder="https://example.com/feed.xml" /></div>
        <div class="field"><label class="field__label">站点 URL<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（可选）</em></label><input v-model="form.site_url" class="input mono" /></div>
        <div class="grid-2"><div class="field"><label class="field__label">采集间隔（分钟）</label><input v-model.number="form.fetch_interval_minutes" class="input" type="number" min="60" max="1440" /></div><div class="field"><label class="field__label">状态</label><BaseSelect v-model="form.status" :options="[{ value: 'ACTIVE', label: '启用' }, { value: 'PAUSED', label: '暂停' }]" /></div></div>
        <div class="field"><label class="field__label">包含关键词</label><input v-model="form.include_keywords" class="input" placeholder="AI，产品，模型" /></div>
        <div class="field"><label class="field__label">排除关键词</label><input v-model="form.exclude_keywords" class="input" placeholder="招聘，广告" /></div>
      </div>
      <template #footer><button class="btn" @click="modalOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'save' || !form.name.trim() || !form.url.trim()" @click="save">保存</button></template>
    </BaseModal>
  </div>
</template>

<style scoped>
.rss-stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 110px), 1fr)); gap: var(--s3); }
.stat-card { padding: var(--s3-5) var(--s4); text-align: left; cursor: pointer; border: 1px solid var(--line); background: var(--surface); color: inherit; font: inherit; }
.stat-card:hover { border-color: var(--ink-3); }
.stat-card.is-on { border-color: var(--ink); box-shadow: inset 0 0 0 1px var(--ink); }
.stat-card span { display: block; font-size: var(--text-title); color: var(--ink); }
.stat-card em { display: block; margin-top: var(--s-half); font-style: normal; font-size: var(--text-label); color: var(--muted); }
.rss-row { display: flex; align-items: center; gap: var(--s2-5); padding: var(--s3) var(--s3-5); border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.rss-row:last-child { border-bottom: 0; }
.rss-row.is-checked { background: var(--cinnabar-wash); }
.rss-row--head { padding: var(--s2) var(--s3-5); background: var(--surface-2); }
.rss-url { display: block; margin: var(--s1) 0; font-size: var(--text-label); color: var(--ink-3); max-width: 560px; }
:deep(.seg) { display: inline-flex; gap: var(--s-half); padding: var(--s-half); border: 1px solid var(--line); border-radius: var(--r-none); background: var(--surface-2); width: fit-content; }
:deep(.seg__btn) { display: inline-flex; align-items: center; gap: var(--s1-5); padding: var(--s1-5) var(--s3); border: 0; border-radius: var(--r-none); background: transparent; color: var(--ink-3); font-size: var(--text-caption); cursor: pointer; }
:deep(.seg__btn:hover) { color: var(--ink); }
:deep(.seg__btn.is-on) { background: var(--surface); color: var(--ink); box-shadow: 0 1px 2px rgb(0 0 0 / 8%); }
:deep(.seg__btn .mono) { font-size: var(--text-label); color: var(--muted); }
.item-row { display: flex; align-items: center; gap: var(--s2-5); padding: var(--s3) var(--s3-5); border-bottom: 1px solid var(--line); cursor: pointer; }
.item-row:last-child { border-bottom: 0; }
.item-row:hover { background: var(--surface-2); }
.item-row__sum { margin: var(--s1) 0 var(--s1); font-size: var(--text-caption); color: var(--ink-3); line-height: 1.6; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.detail-body { font-size: var(--text-body-sm); line-height: 1.85; color: var(--ink-2); white-space: pre-wrap; }
.check { display: inline-flex; align-items: center; gap: var(--s1-5); font-size: var(--text-caption); color: var(--ink-3); cursor: pointer; }
.run-row { display: flex; align-items: center; gap: var(--s2-5); padding: var(--s2-5) var(--s3-5); border-bottom: 1px solid var(--line); font-size: var(--text-caption); }
.run-row:last-child { border-bottom: 0; }
</style>
