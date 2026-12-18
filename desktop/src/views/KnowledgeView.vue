<script setup lang="ts">
import { Archive, ArrowLeft, Check, FileText, Loader2, Plus, Search, Trash2, X } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  bulkArchiveKnowledgeItems,
  deleteOriginal,
  getKnowledgeItem,
  getKnowledgeUsage,
  listKnowledgeItems,
  listOriginals,
  searchKnowledge,
  updateKnowledgeItem,
  type KnowledgeItem,
  type KnowledgeItemBrief,
  type KnowledgeLibrary,
  type SearchHit,
  type UsageSummary,
} from '@/api/knowledge'
import { createPillar } from '@/api/profile-advanced'
import type { KnowledgeAsset } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import EmptyState from '@/components/EmptyState.vue'
import PageHead from '@/components/PageHead.vue'
import { fullDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()
const items = ref<KnowledgeItemBrief[]>([])
const selected = ref<KnowledgeItem | null>(null)
const originals = ref<KnowledgeAsset[]>([])
const usage = ref<UsageSummary | null>(null)
const loading = ref(true)
const busy = ref('')
const kindFilter = ref('')
const libraryFilter = ref<KnowledgeLibrary | ''>('')
const view = ref<'ALL' | 'UNARCHIVED' | 'UNUSED'>('ALL')
const KIND_OPTIONS = [
  { value: 'OPINION', label: '观点' },
  { value: 'CASE', label: '案例' },
  { value: 'KNOWLEDGE', label: '知识' },
  { value: 'EXPERIENCE', label: '经验' },
  { value: 'PRODUCT', label: '产品' },
  { value: 'BRAND', label: '品牌' },
]
const kindFilterOptions = [{ value: '', label: '全部类型' }, ...KIND_OPTIONS]
const LIBRARY_OPTIONS = [
  { value: 'INBOX', label: '收件箱' },
  { value: 'OPINION', label: '观点库' },
  { value: 'MATERIAL', label: '素材库' },
  { value: 'FACT', label: '事实库' },
]
const libraryChips: { value: KnowledgeLibrary | ''; label: string }[] = [
  { value: '', label: '全部分区' },
  ...LIBRARY_OPTIONS.map((o) => ({ value: o.value as KnowledgeLibrary, label: o.label })),
]
const VISIBILITY_OPTIONS = [
  { value: 'PRIVATE', label: '私有' },
  { value: 'WORKSPACE', label: '工作区' },
  { value: 'PUBLIC', label: '公开' },
]
const onlyConfirmed = ref(false)
const q = ref('')
const hits = ref<SearchHit[]>([])
const editForm = ref({
  kind: 'OPINION',
  title: '',
  body: '',
  visibility: 'PRIVATE',
  confirmed: false,
  library: 'OPINION' as KnowledgeLibrary,
  pillar_id: '',
})
const originalsOpen = ref(false)
const selectedIds = ref<string[]>([])
const archivePillar = ref('')
const newPillarName = ref('')

const canWrite = computed(() => app.currentWorkspace?.permissions?.includes('knowledge:write') || app.currentWorkspace?.role === 'OWNER')
const archivedTotal = computed(() => usage.value?.by_library.reduce((sum, row) => sum + row.archived, 0) ?? 0)
const unarchivedTotal = computed(() => Math.max(0, (usage.value?.total_items ?? 0) - archivedTotal.value))
const pillarNameMap = computed(() => new Map((usage.value?.pillars ?? []).map((p) => [p.id, p.name])))
const pillarSelectOptions = computed(() => [
  { value: '', label: '未归档' },
  ...(usage.value?.pillars ?? []).map((p) => ({ value: p.id, label: p.name })),
])
const usageLabel = computed(() => {
  const u = usage.value
  // eligible = 0 表示还没有一条素材进入「本可以被用」的状态，不是 0%。
  if (!u || u.eligible === 0) return '暂无数据'
  return `${Math.round(u.usage_rate * 100)}%`
})
/**
 * 「可评估 0」有两种完全不同的意思：一条都没归档，或者归档了但还不满 30 天。
 * 前者是数据问题，后者只是时间没到 —— 不区分，人会去重复归档已经归好的东西。
 */
const eligibleHint = computed(() => {
  const u = usage.value
  if (!u) return ''
  if (u.eligible > 0) return `可评估（≥${u.stale_days} 天）`
  if (u.maturing > 0 && u.oldest_archived_days !== null) {
    const wait = Math.max(0, u.stale_days - u.oldest_archived_days)
    return `满 ${u.stale_days} 天后才可评估，还差 ${wait} 天`
  }
  return `可评估（≥${u.stale_days} 天）`
})
const tabs = computed(() => [
  { key: 'ALL' as const, label: '全部', count: usage.value?.total_items ?? 0 },
  { key: 'UNARCHIVED' as const, label: '待归档', count: unarchivedTotal.value },
  { key: 'UNUSED' as const, label: '零调用', count: usage.value?.unused_total ?? 0 },
])
const visibleItems = computed(() => (view.value === 'UNUSED' ? usage.value?.unused ?? [] : items.value))
/** 列表被 limit 截断时明说。截断而不说，人会以为素材少了。 */
const truncatedHint = computed(() => {
  const u = usage.value
  if (view.value === 'UNUSED' && u && u.unused_total > (u.unused?.length ?? 0)) {
    return `只显示前 ${u.unused.length} / ${u.unused_total} 条`
  }
  if (view.value !== 'UNUSED' && u && u.total_items > items.value.length) {
    return `只显示前 ${items.value.length} / ${u.total_items} 条`
  }
  return ''
})

function pillarName(id: string | null) {
  if (!id) return '未归档'
  return pillarNameMap.value.get(id) ?? '未知栏目'
}

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    await Promise.all([loadItems(), loadUsage(), loadOriginals()])
    if (!selected.value && items.value[0]) await pick(items.value[0].id)
  } finally { loading.value = false }
}

async function loadItems() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  items.value = await listKnowledgeItems(wsId, {
    kind: kindFilter.value || undefined,
    library: libraryFilter.value || undefined,
    unarchived: view.value === 'UNARCHIVED' || undefined,
    confirmed: onlyConfirmed.value || undefined,
    limit: 500,
  }).catch(() => [])
}

async function loadUsage() {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  usage.value = await getKnowledgeUsage(wsId).catch(() => null)
}

async function loadOriginals() {
  originals.value = await listOriginals(app.currentWorkspaceId).catch(() => [])
}

async function switchView(next: 'ALL' | 'UNARCHIVED' | 'UNUSED') {
  view.value = next
  selectedIds.value = []
  if (next !== 'UNUSED') await loadItems()
}

async function switchLibrary(next: KnowledgeLibrary | '') {
  libraryFilter.value = next
  if (view.value === 'UNUSED') view.value = 'ALL'
  await loadItems()
}

async function pick(itemId: string) {
  selected.value = await getKnowledgeItem(app.currentWorkspaceId, itemId).catch(() => null)
  if (selected.value) {
    editForm.value = {
      kind: selected.value.kind,
      title: selected.value.title ?? '',
      body: selected.value.body,
      visibility: selected.value.visibility,
      confirmed: selected.value.confirmed_by_user,
      library: selected.value.library,
      pillar_id: selected.value.pillar_id ?? '',
    }
  }
}

async function runSearch() {
  if (!q.value.trim()) { hits.value = []; return }
  busy.value = 'search'
  try { hits.value = await searchKnowledge(app.currentWorkspaceId, q.value.trim()) }
  catch (e) { app.toast(e instanceof Error ? e.message : '检索失败', 'bad') }
  finally { busy.value = '' }
}

async function save() {
  if (!selected.value) return
  busy.value = 'save'
  try {
    selected.value = await updateKnowledgeItem(app.currentWorkspaceId, selected.value.id, {
      kind: editForm.value.kind as KnowledgeItem['kind'],
      title: editForm.value.title,
      body: editForm.value.body,
      visibility: editForm.value.visibility,
      confirmed: editForm.value.confirmed || undefined,
      library: editForm.value.library,
      // 选「未归档」时不提交 pillar_id：后端把 null 当「不改」，
      // 这一版不支持取消归档（设计如此）。
      ...(editForm.value.pillar_id ? { pillar_id: editForm.value.pillar_id } : {}),
    })
    await Promise.all([loadItems(), loadUsage()])
    app.toast('知识条目已保存', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { busy.value = '' }
}

function toggle(id: string) {
  selectedIds.value = selectedIds.value.includes(id)
    ? selectedIds.value.filter((x) => x !== id)
    : [...selectedIds.value, id]
}

function toggleAll() {
  const ids = visibleItems.value.map((item) => item.id)
  const allPicked = ids.length > 0 && ids.every((id) => selectedIds.value.includes(id))
  selectedIds.value = allPicked ? [] : ids
}

async function applyArchive() {
  if (!archivePillar.value) { app.toast('先选一个栏目', 'bad'); return }
  if (!selectedIds.value.length) return
  busy.value = 'archive'
  try {
    const res = await bulkArchiveKnowledgeItems(app.currentWorkspaceId, {
      item_ids: selectedIds.value.slice(0, 200),
      pillar_id: archivePillar.value,
    })
    selectedIds.value = []
    await Promise.all([loadItems(), loadUsage()])
    app.toast(res.missing ? `已归档 ${res.updated} 条，${res.missing} 条未找到` : `已归档 ${res.updated} 条`, 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '归档失败', 'bad') }
  finally { busy.value = '' }
}

async function createPillarThenArchive() {
  const name = newPillarName.value.trim()
  const profileId = usage.value?.profile_id
  if (!name) return
  if (!profileId) { app.toast('还没有定位档案，先去定位页创建', 'bad'); return }
  busy.value = 'pillar'
  try {
    const pillar = await createPillar(app.currentWorkspaceId, profileId, { name })
    newPillarName.value = ''
    await loadUsage()
    archivePillar.value = pillar.id
    app.toast(`已创建栏目「${pillar.name}」`, 'ok')
    if (selectedIds.value.length) await applyArchive()
  } catch (e) { app.toast(e instanceof Error ? e.message : '创建栏目失败', 'bad') }
  finally { busy.value = '' }
}

const originalToDelete = ref<KnowledgeAsset | null>(null)

function removeOriginal(row: KnowledgeAsset) {
  originalToDelete.value = row
}

async function confirmRemoveOriginal() {
  const row = originalToDelete.value
  if (!row) return
  try {
    await deleteOriginal(app.currentWorkspaceId, row.id)
    await load()
    app.toast('已删除原件', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '删除失败', 'bad')
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead title="知识条目">
        <template #actions>
          <button class="btn btn--sm" @click="router.push('/library')"><ArrowLeft :size="13" />回资产库</button>
          <button class="btn btn--sm" @click="originalsOpen = true"><FileText :size="13" />原件 {{ originals.length }}</button>
        </template>
      </PageHead>

      <div class="usage-strip">
        <div class="stat"><span class="mono">{{ usage?.total_items ?? 0 }}</span><span class="muted">条知识</span></div>
        <div class="stat"><span class="mono">{{ archivedTotal }}</span><span class="muted">已归栏目</span></div>
        <div class="stat"><span class="mono">{{ usage?.eligible ?? 0 }}</span><span class="muted">{{ eligibleHint }}</span></div>
        <div class="stat"><span class="mono">{{ usageLabel }}</span><span class="muted">调用率</span></div>
      </div>

      <div class="knowledge-layout">
        <aside class="card knowledge-list">
          <div class="views">
            <button
              v-for="tab in tabs"
              :key="tab.key"
              class="view-btn"
              :class="{ 'is-on': view === tab.key }"
              @click="switchView(tab.key)"
            >
              {{ tab.label }}<span v-if="tab.count" class="mono">{{ tab.count }}</span>
            </button>
          </div>
          <div class="filters">
            <div class="search"><Search :size="13" /><input v-model="q" placeholder="搜索知识…" @keyup.enter="runSearch" /></div>
            <details class="more-filters">
              <summary>筛选</summary>
              <div class="more-filters__body">
                <div class="library-chips">
                  <button
                    v-for="chip in libraryChips"
                    :key="chip.value || 'all'"
                    class="chip chip--plain"
                    :class="{ 'is-on': libraryFilter === chip.value }"
                    @click="switchLibrary(chip.value)"
                  >
                    {{ chip.label }}
                  </button>
                </div>
                <div class="row gap-2">
                  <BaseSelect v-model="kindFilter" :options="kindFilterOptions" style="flex: 1" @update:model-value="loadItems()" />
                  <label class="checkline" style="padding: 4px 7px"><input v-model="onlyConfirmed" type="checkbox" @change="loadItems()" />已确认</label>
                </div>
              </div>
            </details>
          </div>
          <div v-if="hits.length" class="search-hits">
            <div class="section__head"><span class="section__title">检索结果</span><button class="link" @click="hits = []">清除</button></div>
            <button v-for="h in hits" :key="h.chunk_id" class="hit" @click="pick(h.item_id)">
              <span class="mono">{{ h.hit_path }} · {{ h.score.toFixed(3) }}</span>
              <strong>{{ h.item_title || h.filename }}</strong>
              <p>{{ h.content }}</p>
            </button>
          </div>
          <div v-if="loading" class="col gap-2" style="padding: 10px"><div v-for="i in 5" :key="i" class="skeleton" style="height: 52px" /></div>
          <EmptyState
            v-else-if="!visibleItems.length"
            :title="view === 'UNUSED' ? '没有零调用的素材' : view === 'UNARCHIVED' ? '全部已归栏目' : '还没有知识条目'"
            :body="view === 'UNUSED' ? '到期后仍未被使用的素材会显示在这里。' : view === 'UNARCHIVED' ? '每一条都已经有栏目归属。' : '导入文件并完成解析后，条目会出现在这里。'"
          >
            <template #icon><FileText :size="18" /></template>
          </EmptyState>
          <template v-else>
            <div class="list-head">
              <label class="checkline"><input type="checkbox" :checked="visibleItems.length > 0 && visibleItems.every((i) => selectedIds.includes(i.id))" @change="toggleAll()" />全选当前 {{ visibleItems.length }} 条</label>
              <span v-if="truncatedHint" class="mono muted">{{ truncatedHint }}</span>
            </div>
            <div
              v-for="item in visibleItems"
              :key="item.id"
              class="knowledge-row"
              :class="{ 'is-on': selected?.id === item.id, 'is-picked': selectedIds.includes(item.id) }"
              @click="pick(item.id)"
            >
              <div class="row gap-2">
                <input type="checkbox" :checked="selectedIds.includes(item.id)" @click.stop="toggle(item.id)" />
                <span class="chip chip--plain">{{ LIBRARY_OPTIONS.find((o) => o.value === item.library)?.label ?? item.library }}</span>
                <span class="chip" :class="item.pillar_id ? 'chip--ok' : 'chip--plain muted'">{{ pillarName(item.pillar_id) }}</span>
                <span class="spacer" />
                <span class="mono muted">{{ item.char_count }} 字</span>
              </div>
              <strong class="truncate">{{ item.title || item.excerpt }}</strong>
              <span class="clamp-2 muted">{{ item.excerpt }}</span>
            </div>
          </template>

          <div v-if="selectedIds.length" class="archive-bar">
            <div class="row gap-2"><Archive :size="13" /><strong>已选 {{ selectedIds.length }} 条</strong><span class="spacer" /><button class="icon-btn" @click="selectedIds = []"><X :size="12" /></button></div>
            <div class="row gap-2" style="margin-top: 7px">
              <BaseSelect v-model="archivePillar" :options="pillarSelectOptions" style="flex: 1" />
              <button class="btn btn--primary btn--sm" :disabled="busy === 'archive' || !archivePillar" @click="applyArchive">归到栏目</button>
            </div>
            <div v-if="!(usage?.pillars ?? []).length" class="row gap-2" style="margin-top: 7px">
              <input v-model="newPillarName" class="input" placeholder="还没有栏目，先起一个名字" @keyup.enter="createPillarThenArchive" />
              <button class="btn btn--sm" :disabled="busy === 'pillar' || !newPillarName.trim()" @click="createPillarThenArchive"><Plus :size="12" />创建并归档</button>
            </div>
          </div>
        </aside>

        <section v-if="selected" class="card knowledge-detail">
          <div class="row gap-2"><span class="eyebrow">条目详情</span><span class="spacer" /><span class="mono muted">{{ fullDate(selected.created_at) }}</span></div>
          <div class="grid-2" style="margin-top: 12px">
            <div class="field"><label class="field__label">类型</label><BaseSelect v-model="editForm.kind" :options="KIND_OPTIONS" /></div>
            <div class="field"><label class="field__label">可见性</label><BaseSelect v-model="editForm.visibility" :options="VISIBILITY_OPTIONS" /></div>
            <div class="field"><label class="field__label">分区</label><BaseSelect v-model="editForm.library" :options="LIBRARY_OPTIONS" /></div>
            <div class="field"><label class="field__label">栏目</label><BaseSelect v-model="editForm.pillar_id" :options="pillarSelectOptions" /></div>
          </div>
          <div class="field" style="margin-top: 10px"><label class="field__label">标题</label><input v-model="editForm.title" class="input" /></div>
          <div class="field" style="margin-top: 10px"><label class="field__label">正文</label><textarea v-model="editForm.body" class="textarea" rows="12" /></div>
          <div class="row gap-2" style="margin-top: 10px">
            <label class="checkline"><input v-model="editForm.confirmed" type="checkbox" />人工确认这条为真</label>
            <span class="spacer" />
            <span class="mono muted">{{ selected.granularity }}<template v-if="selected.source_grade"> · {{ selected.source_grade }}</template></span>
            <button class="btn btn--primary" :disabled="!canWrite || busy === 'save'" @click="save"><Loader2 v-if="busy === 'save'" :size="14" class="spin" /><Check v-else :size="14" />保存</button>
          </div>
          <p v-if="selected.evidence_quote" class="quote-box">原文引用：「{{ selected.evidence_quote }}」</p>
        </section>
        <EmptyState v-else class="card" title="选一个知识条目" body="左侧点开查看正文、置信度和来源。"><template #icon><FileText :size="18" /></template></EmptyState>
      </div>
    </div>

    <BaseModal :open="originalsOpen" title="知识库原件" subtitle="删除原件不会删除已解析的条目。" :width="700" @close="originalsOpen = false">
      <div class="col gap-2">
        <div v-for="o in originals" :key="o.id" class="original-row">
          <FileText :size="14" />
          <div class="grow"><strong>{{ o.filename }}</strong><span class="mono muted">{{ Math.ceil(o.size_bytes / 1024) }} KB · {{ o.status }}<template v-if="o.error"> · {{ o.error }}</template></span></div>
          <button class="icon-btn" :disabled="!canWrite" @click="removeOriginal(o)"><Trash2 :size="13" /></button>
        </div>
        <EmptyState v-if="!originals.length" title="还没有原件" body="在资产库导入文件时勾选「同时归档原件到知识库」。"><template #icon><FileText :size="18" /></template></EmptyState>
      </div>
    </BaseModal>
  </div>
  <ConfirmDialog
    :open="originalToDelete !== null"
    title="删除知识库原件"
    :body="`「${originalToDelete?.filename ?? ''}」的原始文件会被删除。从它解析出的知识条目保留，但无法再回到原件重新解析。`"
    confirm-text="删除原件"
    danger
    :on-confirm="confirmRemoveOriginal"
    @close="originalToDelete = null"
  />
</template>

<style scoped>
.usage-strip { display: flex; align-items: baseline; gap: var(--s5); padding: 0 0 10px; margin-bottom: var(--s4); border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.usage-strip .stat { display: flex; align-items: baseline; gap: 6px; }
.usage-strip .stat .mono { font-size: var(--text-md); }
.usage-strip .muted { font-size: var(--text-2xs); }
.knowledge-layout { display: grid; grid-template-columns: minmax(280px, 320px) minmax(0, 1fr); gap: var(--s4); min-height: 620px; }
.knowledge-list, .knowledge-detail { min-height: 0; overflow: auto; }
.views { display: flex; gap: 4px; padding: 9px 12px 0; flex-wrap: wrap; }
.view-btn { display: inline-flex; align-items: center; gap: 4px; padding: 4px 9px; border: 1px solid var(--line); border-radius: 999px; background: transparent; font-size: var(--text-2xs); cursor: pointer; }
.view-btn.is-on { border-color: var(--accent); background: var(--surface-2); }
.library-chips { display: flex; gap: 4px; margin-bottom: 8px; flex-wrap: wrap; }
.chip.is-on { border-color: var(--accent); }
.filters { padding: 10px 12px; border-bottom: 1px solid var(--line); }
.more-filters { margin-top: 7px; }
.more-filters summary { cursor: pointer; color: var(--muted); font-size: var(--text-2xs); }
.more-filters__body { padding-top: 8px; }
.search { display: flex; align-items: center; gap: 7px; height: 30px; padding: 0 8px; border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface-2); }
.search input { flex: 1; border: 0; outline: 0; background: transparent; font-size: var(--text-xs); }
.search-hits { padding: 10px; border-bottom: 1px solid var(--line); background: var(--surface-2); }
.hit { display: flex; flex-direction: column; gap: 3px; width: 100%; text-align: left; padding: 8px 0; border: 0; border-bottom: 1px solid var(--line); background: transparent; cursor: pointer; }
.hit strong { font-size: var(--text-xs); }
.hit p { font-size: var(--text-2xs); line-height: 1.5; color: var(--muted); }
.list-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 12px; border-bottom: 1px solid var(--line); font-size: var(--text-2xs); }
.knowledge-row { display: flex; flex-direction: column; gap: 4px; width: 100%; padding: 10px 12px; border-top: 1px solid var(--line); text-align: left; background: transparent; cursor: pointer; }
.knowledge-row input[type='checkbox'] { margin: 0; }
.knowledge-row:hover, .knowledge-row.is-on { background: var(--surface-2); }
.knowledge-row.is-picked { background: color-mix(in srgb, var(--accent) 8%, transparent); }
.archive-bar { position: sticky; bottom: 0; padding: 10px 12px; border-top: 1px solid var(--line); background: var(--surface); }
.knowledge-detail { padding: var(--s5); }
.quote-box { margin-top: var(--s5); padding: 10px 12px; border-left: 2px solid var(--accent); background: var(--surface-2); font-size: var(--text-xs); line-height: 1.7; color: var(--ink-2); }
.original-row { display: flex; align-items: center; gap: 9px; padding: 9px 10px; border: 1px solid var(--line); border-radius: var(--r-sm); }
.original-row strong { display: block; font-size: var(--text-xs); }
.original-row .mono { display: block; margin-top: 2px; font-size: var(--text-2xs); }
@media (max-width: 1200px) { .knowledge-layout { grid-template-columns: 280px minmax(0, 1fr); } }
@media (max-width: 920px) { .knowledge-layout { grid-template-columns: 1fr; } }
</style>
