<script setup lang="ts">
import { ArrowUpRight, FileDown, Inbox, Loader2, Plus, Radio, RefreshCw, Search, Trash2 } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'

import {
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
  type RssItem,
  type RssRun,
  type RssSource,
  type RssStats,
} from '@/api/operations'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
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
const visibleSources = computed(() => sources.value.filter((row) => {
  if (categoryFilter.value && row.category !== categoryFilter.value) return false
  const q = search.value.trim().toLowerCase()
  if (!q) return true
  return row.name.toLowerCase().includes(q) || row.url.toLowerCase().includes(q) || (row.feed_title ?? '').toLowerCase().includes(q)
}))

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

function switchView(next: 'sources' | 'items') {
  view.value = next
  if (next === 'items' && !items.value.length) void loadItems()
}

async function importOne(row: RssItem) {
  if (importing.value) return
  importing.value = row.id
  try {
    const out = await importRssItem(app.currentWorkspaceId, row.id)
    row.imported_content_id = out.asset.id
    if (detailItem.value?.id === row.id) detailItem.value = { ...row }
    app.toast(
      out.chunks > 0
        ? `已导入《${out.asset.title}》，切了 ${out.chunks} 个索引块`
        : `已导入《${out.asset.title}》，正文太短暂未切块`,
      'ok',
    )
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
    <div class="seg">
      <button class="seg__btn" :class="{ 'is-on': view === 'sources' }" @click="switchView('sources')">
        <Radio :size="13" />订阅源
        <span class="mono">{{ sources.length }}</span>
      </button>
      <button class="seg__btn" :class="{ 'is-on': view === 'items' }" @click="switchView('items')">
        <Inbox :size="13" />抓到什么
        <span class="mono">{{ itemsTotal }}</span>
      </button>
    </div>

    <template v-if="view === 'sources'">
    <div class="rss-stats">
      <div class="card stat-card"><span class="mono">{{ stats?.sources_total ?? '—' }}</span><em>源总数</em></div>
      <div class="card stat-card"><span class="mono">{{ stats?.sources_active ?? '—' }}</span><em>启用</em></div>
      <div class="card stat-card"><span class="mono">{{ stats?.sources_due ?? '—' }}</span><em>到期</em></div>
      <div class="card stat-card"><span class="mono">{{ stats?.sources_failing ?? '—' }}</span><em>失败</em></div>
    </div>

    <div class="row gap-2">
      <span class="section__title">新闻源</span>
      <span class="mono muted">{{ visibleSources.length }} / {{ sources.length }}</span>
      <span class="muted" style="font-size: var(--text-2xs)">同一账号的订阅会在你的可编辑工作区之间自动互通</span>
      <input v-model="search" class="input" style="width: 220px; height: 30px" placeholder="搜索名称或 URL" />
      <BaseSelect v-model="categoryFilter" :options="categoryOptions" width="120px" size="sm" />
      <span class="spacer" />
      <button class="btn btn--sm" :disabled="!canWrite || busy === 'due'" @click="collectAllDue"><RefreshCw :size="13" />采集到期</button>
      <button class="btn btn--sm btn--primary" :disabled="!canWrite" @click="openCreate"><Plus :size="13" />添加源</button>
    </div>

    <div class="card">
      <div v-if="loading" class="col gap-2" style="padding: 12px"><div v-for="i in 4" :key="i" class="skeleton" style="height: 48px" /></div>
      <EmptyState v-else-if="!sources.length" title="还没有 RSS 源" body="添加一个公开 Feed，热点池才会有持续输入。"><template #icon><Radio :size="18" /></template></EmptyState>
      <EmptyState v-else-if="!visibleSources.length" title="没有匹配的 RSS 源" body="换个关键词或分类。"><template #icon><Radio :size="18" /></template></EmptyState>
      <div v-for="s in visibleSources" v-else :key="s.id" class="rss-row">
        <div class="grow" style="min-width: 0">
          <div class="row gap-2"><strong class="truncate">{{ s.name }}</strong><span class="chip" :class="s.status === 'ACTIVE' ? 'chip--ok' : 'chip--warn'">{{ s.status }}</span><span v-if="s.auto_paused" class="chip chip--bad">自动暂停</span></div>
          <span class="rss-url mono truncate">{{ s.url }}</span>
          <span class="mono muted">上次 {{ s.last_run_at ? relativeTime(s.last_run_at) : '—' }} · 每 {{ s.fetch_interval_minutes }} 分钟<template v-if="s.last_error"> · {{ s.last_error }}</template></span>
        </div>
        <button class="btn btn--sm" :disabled="!canWrite || busy === `collect-${s.id}`" @click="collect(s)"><Loader2 v-if="busy === `collect-${s.id}`" :size="13" class="spin" /><RefreshCw v-else :size="13" />采集</button>
        <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="openEdit(s)">编辑</button>
        <button class="icon-btn" :disabled="!canWrite" @click="remove(s)"><Trash2 :size="13" /></button>
      </div>
    </div>

    <div class="section">
      <div class="section__head"><span class="section__title">最近采集</span><span class="mono muted">{{ runs.length }}</span></div>
      <div class="card">
        <div v-for="r in runs" :key="r.id" class="run-row">
          <span class="chip" :class="r.status === 'SUCCEEDED' ? 'chip--ok' : r.status === 'FAILED' ? 'chip--bad' : 'chip--warn'">{{ r.status }}</span>
          <span class="grow">{{ r.source_name }}</span>
          <span class="mono muted">{{ r.inserted_count }} 新增 / {{ r.item_count }} 条</span>
          <span class="mono muted">{{ fullDate(r.started_at) }}</span>
        </div>
        <div v-if="!runs.length" class="muted" style="padding: 18px; font-size: var(--text-xs)">还没有采集记录</div>
      </div>
    </div>

    </template>

    <template v-else>
      <div class="row gap-2">
        <span class="section__title">采集到的内容</span>
        <span class="mono muted">{{ items.length }} / {{ itemsTotal }}</span>
        <span class="spacer" />
        <input v-model="itemQuery" class="input" style="width: 200px; height: 30px" placeholder="搜标题或摘要" @keyup.enter="loadItems" />
        <BaseSelect v-model="itemSource" :options="itemSourceOptions" width="150px" size="sm" />
        <label class="check">
          <input v-model="onlyUnimported" type="checkbox" @change="loadItems" />
          只看未导入
        </label>
        <button class="btn btn--sm" :disabled="itemsLoading" @click="loadItems">
          <Loader2 v-if="itemsLoading" :size="13" class="spin" /><Search v-else :size="13" />刷新
        </button>
      </div>

      <div class="card">
        <div v-if="itemsLoading && !items.length" class="col gap-2" style="padding: 12px">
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
              <span v-if="row.imported_content_id" class="chip chip--ok">已入库</span>
            </div>
            <p class="item-row__sum">{{ row.summary || '这条没有摘要，点开看原文。' }}</p>
            <span class="mono muted" style="font-size: var(--text-2xs)">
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
        <div class="row gap-2 muted" style="font-size: var(--text-xs)">
          <span>{{ detailItem.source_name || '未知来源' }}</span>
          <span>·</span>
          <span>{{ fullDate(detailItem.published_at || detailItem.discovered_at) }}</span>
          <span v-if="detailItem.imported_content_id" class="chip chip--ok">已入库</span>
        </div>
        <p class="detail-body">{{ detailItem.summary || '源站没有提供摘要。导入时会尝试抓取原文；抓不到就只保留标题与链接。' }}</p>
        <p class="muted" style="font-size: var(--text-xs); line-height: 1.7">
          RSS 只给摘要，正文要点开原文读。导入资产时会先尝试抓全文，抓不到则退回顾摘要并在正文里标明来源。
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
      :open="sourceToDelete !== null"
      title="删除订阅源"
      :body="`删除「${sourceToDelete?.name ?? ''}」后会同时从你的其他可编辑工作区移除这份共享订阅，不再采集新内容。已经采集到的内容与已导入的资产都会保留。`"
      confirm-text="删除源"
      danger
      :on-confirm="confirmRemove"
      @close="sourceToDelete = null"
    />

    <BaseModal :open="modalOpen" :title="editing ? '编辑 RSS 源' : '添加 RSS 源'" subtitle="同一账号的多个可编辑工作区会互通这份订阅配置。只支持公开 Feed，不支持 URL 内嵌账号密码。" :width="620" @close="modalOpen = false">
      <div class="col gap-4">
        <div class="grid-2"><div class="field"><label class="field__label">名称</label><input v-model="form.name" class="input" /></div><div class="field"><label class="field__label">分类</label><input v-model="form.category" class="input" placeholder="AI / 产品 / 行业" /></div></div>
        <div class="field"><label class="field__label">Feed URL</label><input v-model="form.url" class="input mono" placeholder="https://example.com/feed.xml" /></div>
        <div class="field"><label class="field__label">站点 URL<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label><input v-model="form.site_url" class="input mono" /></div>
        <div class="grid-2"><div class="field"><label class="field__label">采集间隔（分钟）</label><input v-model.number="form.fetch_interval_minutes" class="input" type="number" min="60" max="1440" /></div><div class="field"><label class="field__label">状态</label><BaseSelect v-model="form.status" :options="[{ value: 'ACTIVE', label: '启用' }, { value: 'PAUSED', label: '暂停' }]" /></div></div>
        <div class="field"><label class="field__label">包含关键词</label><input v-model="form.include_keywords" class="input" placeholder="AI，产品，模型" /></div>
        <div class="field"><label class="field__label">排除关键词</label><input v-model="form.exclude_keywords" class="input" placeholder="招聘，广告" /></div>
      </div>
      <template #footer><button class="btn" @click="modalOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'save' || !form.name.trim() || !form.url.trim()" @click="save">保存</button></template>
    </BaseModal>
  </div>
</template>

<style scoped>
.rss-stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: var(--s3); }
.stat-card { padding: 14px 16px; }
.stat-card span { display: block; font-size: var(--text-xl); color: var(--ink); }
.stat-card em { display: block; margin-top: 2px; font-style: normal; font-size: var(--text-2xs); color: var(--muted); }
.rss-row { display: flex; align-items: center; gap: 10px; padding: 11px 14px; border-bottom: 1px solid var(--line); }
.rss-row:last-child { border-bottom: 0; }
.rss-url { display: block; margin: 3px 0; font-size: var(--text-2xs); color: var(--ink-3); max-width: 560px; }
.seg { display: inline-flex; gap: 2px; padding: 2px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface-2); width: fit-content; }
.seg__btn { display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; border: 0; border-radius: 6px; background: transparent; color: var(--ink-3); font-size: var(--text-xs); cursor: pointer; }
.seg__btn:hover { color: var(--ink); }
.seg__btn.is-on { background: var(--surface); color: var(--ink); box-shadow: 0 1px 2px rgb(0 0 0 / 8%); }
.seg__btn .mono { font-size: var(--text-2xs); color: var(--muted); }
.item-row { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--line); cursor: pointer; }
.item-row:last-child { border-bottom: 0; }
.item-row:hover { background: var(--surface-2); }
.item-row__sum { margin: 3px 0 4px; font-size: var(--text-xs); color: var(--ink-3); line-height: 1.6; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.detail-body { font-size: var(--text-sm); line-height: 1.85; color: var(--ink-2); white-space: pre-wrap; }
.check { display: inline-flex; align-items: center; gap: 5px; font-size: var(--text-xs); color: var(--ink-3); cursor: pointer; }
.run-row { display: flex; align-items: center; gap: 10px; padding: 9px 14px; border-bottom: 1px solid var(--line); font-size: var(--text-xs); }
.run-row:last-child { border-bottom: 0; }
</style>
