<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, provide, ref } from 'vue'
import { Archive, Search, Trash2, X } from 'lucide-vue-next'

import { trashAsset, updateAsset } from '@/api'
import { archiveAsset } from '@/api/assets-advanced'
import { getKnowledgeItem, listKnowledgeItems, type KnowledgeItemBrief } from '@/api/knowledge'
import { useRoute } from 'vue-router'
import BatchActionBar from '@/components/BatchActionBar.vue'
import BatchCheckBox from '@/components/BatchCheckBox.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import PageHead from '@/components/PageHead.vue'
import LibraryDetailPanel from './library/LibraryDetailPanel.vue'
import LibraryModals from './library/LibraryModals.vue'
import { useBatchSelection } from '@/composables/useBatchSelection'
import { clearDeskHandlers, setDeskHandlers } from '@/composables/useDesk'
import { openInspector } from '@/composables/useInspector'
import type { BatchActionItem } from '@/lib/batch'
import { runBatchItems } from '@/lib/batch'
import { LIBRARY_CONTEXT } from './library/context'
import { useLibraryController } from './library/useLibraryController'

const controller = useLibraryController()
const route = useRoute()
provide(LIBRARY_CONTEXT, controller)
const {
  TYPE_LABEL, app, canWrite, collectionFilter, collectionFilterOptions, collectionOpen, detail, exportAll,
  exporting, filteredNote, hasMore, importOpen, loadMore, loading, loadingMore, openTrash,
  q, relativeTime, router, rows, select, status, statusOptions, type,
  typeOptions,
} = controller

/* ── 知识条目标签：/library?tab=knowledge（原独立页面并入资产库） ── */
type LibStatus = (typeof statusOptions)[number]['value']
const knowledgeTab = computed(() => route.query.tab === 'knowledge')
function setStatus(next: LibStatus) {
  if (knowledgeTab.value) void router.replace({ path: '/library', query: {} })
  status.value = next
}
function showKnowledge() {
  void router.replace({ path: '/library', query: { ...route.query, tab: 'knowledge' } })
}
/* 状态筛选 + 「知识条目」共用一个标签条：BaseTabs 吃字符串，切知识条目走路由。 */
const libraryTabItems = computed(() => [
  ...statusOptions.map((s) => ({ value: s.value as string, label: s.label })),
  { value: 'knowledge', label: '知识条目' },
])
const libraryTab = computed({
  get: () => (knowledgeTab.value ? 'knowledge' : status.value),
  set: (value: string) => {
    if (value === 'knowledge') {
      showKnowledge()
      return
    }
    const hit = statusOptions.find((s) => s.value === value)
    if (hit) setStatus(hit.value)
  },
})
const knowledgeQuery = useQuery({
  queryKey: computed(() => ['knowledge', 'list', app.currentWorkspaceId]),
  queryFn: () => listKnowledgeItems(app.currentWorkspaceId, { limit: 100 }).catch(() => []),
  enabled: computed(() => !!app.currentWorkspaceId && knowledgeTab.value),
})
const knowledgeRows = computed<KnowledgeItemBrief[]>(() => knowledgeQuery.data.value ?? [])
const knowledgeFiltered = computed(() => {
  const needle = q.value.trim().toLowerCase()
  if (!needle) return knowledgeRows.value
  return knowledgeRows.value.filter((k) => `${k.title ?? ''} ${k.excerpt}`.toLowerCase().includes(needle))
})
async function openKnowledge(k: KnowledgeItemBrief) {
  const detail = await getKnowledgeItem(app.currentWorkspaceId, k.id).catch(() => null)
  openInspector({
    id: k.id,
    kicker: '知识条目 · 检查器',
    title: k.title || k.excerpt.slice(0, 36) || '未命名条目',
    statusWord: k.confirmed_by_user ? '已确认' : '待确认',
    statusCls: k.confirmed_by_user ? 'ok' : 'wait',
    meta: `${k.kind} · ${k.char_count} 字 · ${relativeTime(k.created_at)}`,
    sections: [
      { label: '摘要', text: k.excerpt || '（无摘要）' },
      { label: '正文', text: detail?.body || '（正文尚未载入）' },
    ],
    actions: k.asset_id
      ? [{ label: '打开来源资产', kind: 'text' as const, run: () => void router.push(`/library/${k.asset_id}`) }]
      : [],
  })
}
/* ── 批量管理：资产列表共用 BatchActionBar，只对当前可见资产生效 ── */
const batch = useBatchSelection(computed(() => (knowledgeTab.value ? [] : rows.value)))
const {
  selectedIds,
  selectedRows,
  selectedCount,
  allSelected,
  someSelected,
  isSelected,
  toggle: toggleBatch,
  toggleAll: toggleBatchAll,
  clear: clearBatchSelection,
} = batch
const batchBusy = ref<'ARCHIVE' | 'TRASH' | ''>('')
const batchActions = computed<BatchActionItem[]>(() => [
  { key: 'ARCHIVE', label: '归档', icon: Archive, disabled: Boolean(batchBusy.value) },
  { key: 'TRASH', label: '移入回收站', icon: Trash2, danger: true, disabled: Boolean(batchBusy.value) },
])

function onBatchAction(key: string) {
  if (key === 'ARCHIVE') void batchArchive()
  else if (key === 'TRASH') void batchTrash()
}

async function batchArchive() {
  if (!canWrite.value || batchBusy.value) return
  const list = selectedRows.value.filter((row) => row.status !== 'ARCHIVED')
  if (!list.length) {
    app.toast('选中的资产已经归档', 'ok')
    return
  }
  batchBusy.value = 'ARCHIVE'
  try {
    const out = await runBatchItems(list, (row) => archiveAsset(app.currentWorkspaceId, row.id))
    clearBatchSelection()
    await controller.reload()
    app.toast(
      out.failed
        ? `已归档 ${out.succeeded} 项，${out.failed} 项失败`
        : `已归档 ${out.succeeded} 项`,
      out.failed ? 'bad' : 'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '归档失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

async function batchTrash() {
  const ids = [...selectedIds.value]
  if (!ids.length || batchBusy.value || !canWrite.value) return
  const ok = await app.confirm({
    title: `移入回收站 ${ids.length} 项`,
    body: '它们会在回收站保留 30 天，期间可以随时恢复；版本、标签与引用关系都不变。',
    confirmText: '移入回收站',
    danger: true,
  })
  if (!ok) return
  batchBusy.value = 'TRASH'
  try {
    const out = await runBatchItems(ids, (id) => trashAsset(app.currentWorkspaceId, id))
    clearBatchSelection()
    await controller.reload()
    app.toast(
      out.failed
        ? `已移入回收站 ${out.succeeded} 项，${out.failed} 项失败`
        : `已移入回收站 ${out.succeeded} 项`,
      out.failed ? 'bad' : 'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '移入回收站失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

/* ── 行内编辑：双击标题 → 底线输入，Enter 保存 / Esc 取消 / 失焦保存 ── */
const renameId = ref('')
const renameDraft = ref('')
const renameBusy = ref(false)
const renameError = ref('')

function beginRename(a: { id: string; title: string }) {
  renameId.value = a.id
  renameDraft.value = a.title
  renameError.value = ''
  void nextTick(() => {
    const el = document.querySelector<HTMLInputElement>('.lib .rename-input')
    el?.focus()
    el?.select()
  })
}

function cancelRename() {
  renameId.value = ''
  renameError.value = ''
}

async function commitRename(a: { id: string; title: string }) {
  if (renameBusy.value || renameId.value !== a.id) return
  const title = renameDraft.value.trim()
  if (!title) {
    renameError.value = '标题不能为空'
    return
  }
  if (title === a.title) return cancelRename()
  renameBusy.value = true
  try {
    await updateAsset(app.currentWorkspaceId, a.id, { title })
    const prev = a.title
    cancelRename()
    await controller.reload()
    app.showSlip('已重命名', {
      action: {
        label: '撤销',
        run: () => {
          void updateAsset(app.currentWorkspaceId, a.id, { title: prev }).then(() => controller.reload())
        },
      },
    })
  } catch (e) {
    renameError.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    renameBusy.value = false
  }
}

function registerDesk() {
  setDeskHandlers({
    open: (id) => select(id),
    advance: (id) => select(id),
    toggleCheck: (id) => toggleBatch(id),
    checkedCount: () => selectedCount.value,
    clearChecks: () => clearBatchSelection(),
  })
}

function releaseDesk() {
  clearDeskHandlers()
  clearBatchSelection()
}

onMounted(registerDesk)
// 页面被缓存：离开时交还 Enter / X 桌面处理器与勾选，回到本页时重新登记。
onActivated(registerDesk)
onDeactivated(releaseDesk)
onBeforeUnmount(releaseDesk)
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead eyebrow="栏目 / 沉淀" title="资产" :sub="knowledgeTab ? `${knowledgeRows.length} 条知识条目 · 已确认 ${knowledgeRows.filter((k) => k.confirmed_by_user).length} 条` : `${rows.length} 项 · ${filteredNote}`">
          <template #actions>
            <button class="btn btn--text btn--sm" :disabled="!!exporting" @click="exportAll">
              {{ exporting === 'all' ? '导出中…' : '导出整库' }}
            </button>
            <button class="btn btn--text btn--sm" @click="collectionOpen = true">集合</button>
            <button class="btn btn--text btn--sm" @click="openTrash">回收站</button>
            <button class="btn btn--primary" @click="importOpen = true">导入</button>
          </template>
        </PageHead>

        <BaseTabs v-model="libraryTab" :items="libraryTabItems" aria-label="资产状态">
          <template #right>
            <div v-if="!knowledgeTab" class="tabs-right">
              <BaseSelect v-model="type" :options="typeOptions" width="118px" size="sm" />
              <BaseSelect v-model="collectionFilter" :options="collectionFilterOptions" width="136px" size="sm" />
            </div>
          </template>
        </BaseTabs>

        <template v-if="knowledgeTab">
          <div class="query">
            <label class="search">
              <Search :size="14" :stroke-width="1.5" style="color: var(--ink-3); flex: none" />
              <input v-model="q" data-search placeholder="搜索知识条目的标题或摘要…" spellcheck="false" />
              <button v-if="q" class="icon-btn" style="width: 24px; height: 24px" aria-label="清除搜索" @click.prevent="q = ''">
                <X :size="12" :stroke-width="1.5" />
              </button>
              <span v-else class="kbd">/</span>
            </label>
            <div class="query-right">
              <span class="keys-hint">{{ knowledgeFiltered.length }} 条 · 引用与要点都在这里</span>
            </div>
          </div>
          <div class="sheet-block">
            <div v-if="knowledgeQuery.isLoading.value" class="state-stack">
              <div v-for="i in 4" :key="i" class="state-row">
                <span class="state-line" :style="{ width: `${66 - i * 6}%` }" />
                <span class="state-line state-line--sub" :style="{ width: '30%' }" />
              </div>
            </div>
            <div v-else-if="!knowledgeFiltered.length" class="empty-manuscript">
              <h3>{{ q ? '没有符合条件的知识条目' : '还没有知识条目' }}</h3>
              <p>{{ q ? '换个关键词，或清除筛选看全部。' : '在创作台确认事实后，要点会沉淀成可检索、可引用的知识条目。' }}</p>
              <div v-if="q" style="margin-top: var(--s3-5)"><button class="btn btn--text" @click="q = ''">清除筛选</button></div>
            </div>
            <div v-else class="ledger">
              <div class="ledger-head lg-library">
                <span /><span>条目</span><span>类型</span><span>状态</span><span>更新时间</span><span />
              </div>
              <div
                v-for="k in knowledgeFiltered"
                :key="k.id"
                class="ledger-row lg-library"
                :data-row-id="k.id"
                tabindex="0"
                @click="openKnowledge(k)"
                @keydown.enter="openKnowledge(k)"
              >
                <span />
                <div class="row-main">
                  <div class="entry-title ellip">{{ k.title || k.excerpt.slice(0, 36) || '未命名条目' }}</div>
                  <div class="entry-meta"><span class="ellip">{{ k.excerpt }}</span></div>
                </div>
                <span class="cell-13">{{ k.kind }}</span>
                <span class="sm" :class="k.confirmed_by_user ? 'sm--ok' : 'sm--wait'"><i />{{ k.confirmed_by_user ? '已确认' : '待确认' }}</span>
                <span class="cell-time">{{ relativeTime(k.created_at) }}</span>
                <div class="row-action"><button class="btn btn--inline" @click.stop="openKnowledge(k)">查看</button></div>
              </div>
            </div>
          </div>
        </template>

        <div v-if="!knowledgeTab" class="query">
          <label class="search">
            <Search :size="14" :stroke-width="1.5" style="color: var(--ink-3); flex: none" />
            <input v-model="q" data-search placeholder="搜索标题、摘要、标签…" spellcheck="false" />
            <button v-if="q" class="icon-btn" style="width: 24px; height: 24px" aria-label="清除搜索" @click.prevent="q = ''">
              <X :size="12" :stroke-width="1.5" />
            </button>
            <span v-else class="kbd">/</span>
          </label>
          <div class="query-right">
            <span class="keys-hint">X 勾选 · 双击打开</span>
          </div>
        </div>

        <BatchActionBar
          v-if="!knowledgeTab"
          class="lib-batch"
          :selected-count="selectedIds.length"
          :visible-count="rows.length"
          :all-selected="allSelected"
          :actions="batchActions"
          :disabled="!canWrite"
          unit="项资产"
          label="资产批量操作"
          @action="onBatchAction"
          @toggle-all="toggleBatchAll"
          @clear="clearBatchSelection"
        />

        <div v-if="!knowledgeTab" class="lib">
          <div class="lib__list">
            <div v-if="loading" class="sheet-block">
              <div class="state-stack">
                <div v-for="i in 8" :key="i" class="state-row">
                  <span class="state-line" :style="{ width: `${64 - (i % 4) * 8}%` }" />
                  <span class="state-line state-line--sub" :style="{ width: '28%' }" />
                </div>
              </div>
            </div>

            <div v-else-if="!rows.length" class="empty-manuscript">
              <h3>这个范围里没有资产</h3>
              <p>换个筛选条件，或者先导入一篇。</p>
              <div style="margin-top: var(--s3-5)">
                <button class="btn btn--primary" @click="importOpen = true">导入第一篇</button>
              </div>
            </div>

            <template v-else>
              <div class="sheet-block">
                <div class="ledger">
                  <div class="ledger-head lg-library">
                    <BatchCheckBox
                      :checked="allSelected"
                      :indeterminate="someSelected"
                      label="全选当前资产"
                      @toggle="toggleBatchAll"
                    />
                    <span>标题</span><span>标签</span><span>状态</span><span>更新时间</span><span />
                  </div>
                  <div
                    v-for="a in rows"
                    :key="a.id"
                    class="ledger-row lg-library"
                    :class="{ selected: detail?.id === a.id, 'is-checked': isSelected(a.id) }"
                    :data-row-id="a.id"
                    tabindex="0"
                    @click="select(a.id)"
                    @keydown.enter="select(a.id)"
                  >
                    <span class="row-chk" :class="{ 'is-on': isSelected(a.id) }">
                      <BatchCheckBox
                        :checked="isSelected(a.id)"
                        :label="`选择 ${a.title}`"
                        @toggle="toggleBatch(a.id)"
                      />
                    </span>
                    <div class="row-main">
                      <template v-if="renameId === a.id">
                        <input
                          v-model="renameDraft"
                          class="input rename-input"
                          style="height: 30px; padding: 0 var(--s2); font-size: var(--text-prose); width: 100%"
                          @click.stop
                          @dblclick.stop
                          @keydown.enter.prevent="commitRename(a)"
                          @keydown.esc.stop.prevent="cancelRename"
                          @blur="commitRename(a)"
                        />
                        <div v-if="renameError" class="field__error" style="margin-top: var(--s1)">{{ renameError }}</div>
                      </template>
                      <div v-else class="entry-title ellip" :title="a.title" @dblclick.stop="beginRename(a)">{{ a.title }}</div>
                      <div class="entry-meta">
                        <span>{{ TYPE_LABEL[a.asset_type] ?? a.asset_type }}</span>
                        <span class="sep">·</span>
                        <span class="ellip">{{ a.summary || '暂无摘要' }}</span>
                      </div>
                    </div>
                    <span class="lib-tags">
                      <span v-for="t in (a.tags ?? []).slice(0, 2)" :key="t" class="chip">{{ t }}</span>
                    </span>
                    <span class="sm" :class="`sm--${a.status === 'READY' ? 'ok' : a.status === 'ARCHIVED' ? 'neutral' : 'wait'}`">
                      <i />{{ a.status === 'READY' ? '已定稿' : a.status === 'ARCHIVED' ? '已归档' : '草稿' }}
                    </span>
                    <span class="cell-time">{{ relativeTime(a.updated_at) }}</span>
                    <div class="row-action">
                      <button class="btn btn--inline" @click.stop="select(a.id)">打开</button>
                    </div>
                  </div>
                </div>
                <div v-if="hasMore" class="ledger-foot">
                  <button class="load-more" :disabled="loadingMore" @click="loadMore">{{ loadingMore ? '载入中…' : '加载更多' }}</button>
                </div>
              </div>
            </template>
          </div>

          <LibraryDetailPanel />
        </div>
      </div>
    </div>
    <LibraryModals />
  </section>
</template>

<style scoped>
.lib-batch { margin-bottom: var(--s3-5); }
.lib { display: grid; grid-template-columns: minmax(0, 1fr); gap: 0; }
.lib:has(.lib-detail) { grid-template-columns: minmax(0, 1fr) 560px; gap: var(--s6); align-items: start; }
.lib__list { min-width: 0; }
.lib-tags { display: flex; gap: var(--s1); overflow: hidden; }
/* 详情打开时列表变窄：联动 .lib:has(.lib-detail) 的父级样式 */
@container viewport (width < 1040px) {
  .lib:has(.lib-detail) { grid-template-columns: minmax(0, 1fr); }
}
.state-stack { display: grid; gap: 0; }
.state-row { padding: var(--s3-5) 0; border-top: 1px solid var(--rule); display: grid; gap: var(--s2); }
.state-line { display: block; height: 10px; background: var(--sheet-2); animation: breathe2 2.4s ease-in-out infinite; }
.state-line--sub { height: 8px; opacity: 0.7; }
/* 详情打开时列表变窄：隐藏「标签」「更新时间」两列，避免标题被挤成竖排 */
.lib:has(.lib-detail) .lg-library { grid-template-columns: 22px minmax(0, 1fr) 88px auto; column-gap: var(--s3); }
.lib:has(.lib-detail) .lg-library > :nth-child(3),
.lib:has(.lib-detail) .lg-library > :nth-child(5) { display: none; }
@container viewport (width < 1040px) {
  .lib:has(.lib-detail) .lg-library { grid-template-columns: 22px minmax(0, 1fr) 88px 92px auto; column-gap: var(--s3); }
  .lib:has(.lib-detail) .lg-library > :nth-child(3) { display: none; }
  .lib:has(.lib-detail) .lg-library > :nth-child(5) { display: inline; }
}</style>
