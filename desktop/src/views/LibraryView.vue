<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, provide, ref } from 'vue'
import {
  Archive, Copy, Download, History, Images, LayoutTemplate, MessageSquare,
  PenLine, RefreshCw, RotateCcw, Search, ShieldCheck, Trash2, X,
} from 'lucide-vue-next'

import { trashAsset, updateAsset } from '@/api'
import { archiveAsset } from '@/api/assets-advanced'
import { getKnowledgeItem, listKnowledgeItems, type KnowledgeItemBrief } from '@/api/knowledge'
import { useRoute } from 'vue-router'
import BatchActionBar from '@/components/BatchActionBar.vue'
import BatchCheckBox from '@/components/BatchCheckBox.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import ArticleReader from '@/components/article/ArticleReader.vue'
import PageHead from '@/components/PageHead.vue'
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
  KIND_LABEL, TITLE_STYLE_LABEL, TYPE_LABEL, app, archiveCurrent, canWrite, checks, collectionFilter,
  collectionFilterOptions, collectionMoveOptions, collectionOpen, conflictCount, copyTitle, detachVariantRow,
  detail, detailTab, doReady, doTrash, exportAll, exportOne, exporting, extraBusy, filteredNote, fullDate,
  hasMore, contentSegments, illustrationOpen, illustrationRefreshKey, importOpen, isSocialVariant, loadMore,
  loading, loadingMore, moveToCollection, openAssetPermissions, openStudio, openTags, openTrash, openVariants,
  openVersions, q, regenerateTitles, reindexCurrent, relativeTime, restoreCurrent, reviseCurrent, router, rows,
  select, selectTitle, startWorkFromContent, status, statusOptions, titleBusy, titleCandidates, type, typeOptions,
  variantLoading, variantPlatformLabel, variantRows, wechatOpen,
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

        <div class="tabs" role="tablist">
          <button
            v-for="s in statusOptions"
            :key="s.value"
            class="tab"
            :class="{ active: !knowledgeTab && status === s.value }"
            role="tab"
            :aria-selected="!knowledgeTab && status === s.value"
            @click="setStatus(s.value)"
          >
            {{ s.label }}
          </button>
          <button class="tab" :class="{ active: knowledgeTab }" role="tab" :aria-selected="knowledgeTab" @click="showKnowledge">
            知识条目
          </button>
          <div v-if="!knowledgeTab" class="tabs-right">
            <BaseSelect v-model="type" :options="typeOptions" width="118px" size="sm" />
            <BaseSelect v-model="collectionFilter" :options="collectionFilterOptions" width="136px" size="sm" />
          </div>
        </div>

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
              <div v-if="q" style="margin-top: 14px"><button class="btn btn--text" @click="q = ''">清除筛选</button></div>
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
              <div style="margin-top: 14px">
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
                          style="height: 30px; padding: 0 8px; font-size: 16px; width: 100%"
                          @click.stop
                          @dblclick.stop
                          @keydown.enter.prevent="commitRename(a)"
                          @keydown.esc.stop.prevent="cancelRename"
                          @blur="commitRename(a)"
                        />
                        <div v-if="renameError" class="field__error" style="margin-top: 4px">{{ renameError }}</div>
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

          <!-- 阅读纸页（A 型）：左旁批 / 正文 / 右信息 -->
          <aside v-if="detail" class="lib-detail" :data-asset-id="detail.id" aria-label="资产详情">
            <div class="lib-detail__head">
              <div class="row gap-2" style="flex-wrap: wrap">
                <span class="mono">{{ TYPE_LABEL[detail.asset_type] ?? detail.asset_type }} · {{ KIND_LABEL[detail.asset_kind] ?? detail.asset_kind }}</span>
                <span class="sm" :class="`sm--${detail.status === 'READY' ? 'ok' : detail.status === 'ARCHIVED' ? 'neutral' : 'wait'}`">
                  <i />{{ detail.status === 'READY' ? '可发布' : detail.status === 'ARCHIVED' ? '已归档' : '草稿' }}
                </span>
                <span v-if="conflictCount" class="sm sm--bad"><i />{{ conflictCount }} 处冲突</span>
              </div>
              <div class="row" style="align-items: flex-start; gap: 12px">
                <h2 class="lib-detail__title">{{ detail.title }}</h2>
                <button class="icon-btn" aria-label="关闭详情" @click="router.push('/library')">
                  <X :size="16" :stroke-width="1.5" />
                </button>
              </div>
              <p v-if="detail.summary" class="lib-detail__summary">{{ detail.summary }}</p>
            </div>

            <div class="tabs" style="margin-bottom: 0; padding: 0 24px">
              <button class="tab" :class="{ active: detailTab === 'body' }" @click="detailTab = 'body'">正文</button>
              <button class="tab" :class="{ active: detailTab === 'titles' }" @click="detailTab = 'titles'">标题</button>
              <button class="tab" :class="{ active: detailTab === 'check' }" @click="detailTab = 'check'">检查</button>
              <button class="tab" :class="{ active: detailTab === 'variants' }" @click="openVariants">变体</button>
              <button class="tab" :class="{ active: detailTab === 'meta' }" @click="detailTab = 'meta'">元数据</button>
            </div>

            <div class="lib-detail__scroll">
              <template v-if="detailTab === 'body'">
                <ArticleReader
                  v-if="detail.current_version?.body"
                  :workspace-id="app.currentWorkspaceId"
                  :content-id="detail.id"
                  :version-number="detail.current_version_number"
                  :title="detail.title"
                  :summary="detail.summary"
                  :body="detail.current_version.body"
                  :segments="contentSegments"
                  :refresh-key="illustrationRefreshKey"
                  density="compact"
                  show-meta
                  drop-leading-title
                />
                <p v-else class="mono" style="padding: 20px 0">这篇还没有正文。</p>
              </template>

              <template v-else-if="detailTab === 'titles'">
                <div class="row gap-2" style="align-items: center; margin-bottom: 12px">
                  <span class="mono grow">标题候选</span>
                  <button class="btn btn--secondary btn--sm" :disabled="!canWrite || titleBusy || titleCandidates?.status === 'pending'" @click="regenerateTitles">
                    <RefreshCw :size="12" :class="{ spin: titleBusy || titleCandidates?.status === 'pending' }" />
                    {{ titleCandidates?.status === 'pending' ? '生成中…' : titleCandidates?.status === 'ready' ? '重新生成' : '生成标题' }}
                  </button>
                </div>
                <div v-if="titleCandidates?.status === 'pending'" class="typeset" aria-busy="true" aria-live="polite">
                  <div class="typeset-head">
                    <span class="sm sm--todo"><i />排字中</span>
                    <span class="mono">标题候选 · 5 个 · 通常十几秒</span>
                  </div>
                  <div class="typeset-rows">
                    <div v-for="i in 3" :key="i" class="typeset-row">
                      <span class="skeleton" :style="{ width: `${70 - i * 10}%` }" />
                      <span class="skeleton" style="width: 38%; height: 8px" />
                    </div>
                  </div>
                </div>
                <template v-else>
                  <div v-if="titleCandidates?.status === 'failed'" class="state-fail" role="alert">
                    <p>{{ titleCandidates.error || '标题生成任务失败，可以直接重试。' }}</p>
                  </div>
                  <div v-else-if="titleCandidates?.status === 'missing' || !titleCandidates?.titles.length" class="mono">
                    这篇成稿还没有生成标题候选。点「生成标题」，会基于当前正文产出 5 个备选标题、摘要和封面文案。
                  </div>
                  <template v-else>
                    <p v-if="titleCandidates.stale" class="sm sm--wait" style="margin-bottom: 10px"><i />正文已更新，这组标题基于旧版生成</p>
                    <div class="titles-rec">
                      <div class="row gap-2" style="align-items: center">
                        <span class="mono grow">推荐标题</span>
                        <button class="btn btn--text btn--sm" @click="copyTitle(titleCandidates.recommended_title)"><Copy :size="12" />复制</button>
                      </div>
                      <strong>{{ titleCandidates.recommended_title }}</strong>
                      <div class="mono" style="margin-top: 10px">摘要</div>
                      <p>{{ titleCandidates.summary || '尚未生成' }}</p>
                      <div class="mono" style="margin-top: 8px">封面文案</div>
                      <p>{{ titleCandidates.cover_copy || '尚未生成' }}</p>
                    </div>
                    <div v-for="(item, index) in titleCandidates.titles" :key="`${index}-${item.title}`" class="title-item">
                      <div class="row gap-2" style="align-items: flex-start">
                        <span class="chip">{{ TITLE_STYLE_LABEL[item.style] ?? item.style }}</span>
                        <strong class="grow">{{ item.title }}</strong>
                        <span v-if="detail.title === item.title" class="sm sm--ok"><i />当前</span>
                        <span v-else-if="index === titleCandidates.recommended_index" class="sm sm--todo"><i />推荐</span>
                      </div>
                      <p class="entry-meta">承诺：{{ item.promise || '—' }}</p>
                      <div class="row gap-2" style="margin-top: 8px">
                        <button class="btn btn--text btn--sm" :disabled="!canWrite || detail.title === item.title" @click="selectTitle(item.title)">
                          {{ detail.title === item.title ? '当前标题' : '设为标题' }}
                        </button>
                        <button class="btn btn--text btn--sm" @click="copyTitle(item.title)"><Copy :size="12" />复制</button>
                      </div>
                    </div>
                  </template>
                </template>
              </template>

              <template v-else-if="detailTab === 'check'">
                <p v-if="!checks.length" class="mono">还没有做过事实检查：在创作台生成初稿后会自动跑一次。</p>
                <div v-for="(c, i) in checks" :key="i" class="check" :class="`check--${c.verdict.toLowerCase()}`">
                  <div class="row gap-2">
                    <span class="sm" :class="c.verdict === 'SUPPORTED' ? 'sm--ok' : c.verdict === 'CONFLICT' ? 'sm--bad' : 'sm--wait'">
                      <i />{{ c.verdict === 'SUPPORTED' ? '有据' : c.verdict === 'CONFLICT' ? '冲突' : '无据' }}
                    </span>
                    <span v-if="c.evidence_ref" class="mono">证据 [{{ c.evidence_ref }}]</span>
                  </div>
                  <p class="selectable" style="margin-top: 6px; font-size: 14px; line-height: 1.7; color: var(--ink)">{{ c.claim }}</p>
                  <p class="entry-sub">{{ c.note }}</p>
                </div>
              </template>

              <template v-else-if="detailTab === 'variants'">
                <p class="mono" style="margin-bottom: 12px">选择发布平台，生成贴图卡组和发布文案。</p>
                <div class="row gap-2" style="margin-bottom: 18px; flex-wrap: wrap">
                  <button class="btn btn--secondary btn--sm" :disabled="!canWrite" @click="openStudio('wechat')"><Images :size="13" />微信贴图</button>
                  <button class="btn btn--secondary btn--sm" :disabled="!canWrite" @click="openStudio('xiaohongshu')"><Images :size="13" />小红书贴图</button>
                  <button class="btn btn--text btn--sm" @click="openVariants">刷新</button>
                </div>
                <div class="mono" style="margin-bottom: 8px">已保存的分发包</div>
                <div v-if="variantLoading" class="mono">读取中…</div>
                <p v-else-if="!variantRows.length" class="mono">还没有保存分发包：做完第一套后点「保存到资产库」，它就会出现在这里。</p>
                <div v-else>
                  <article v-for="item in variantRows" :key="item.id" class="title-item">
                    <div class="row gap-2" style="flex-wrap: wrap">
                      <span class="chip">{{ variantPlatformLabel(item) }}</span>
                      <span class="sm sm--ok"><i />{{ isSocialVariant(item) ? '分发包' : item.status }}</span>
                    </div>
                    <strong style="display: block; margin-top: 6px">{{ item.title }}</strong>
                    <p v-if="item.summary" class="entry-sub">{{ item.summary }}</p>
                    <div class="row gap-2" style="margin-top: 8px">
                      <button class="btn btn--inline" @click="router.push(`/library/${item.id}`)">打开</button>
                      <button class="btn btn--text btn--sm" :disabled="!canWrite" @click="detachVariantRow(item)">脱钩</button>
                    </div>
                  </article>
                </div>
              </template>

              <template v-else>
                <div class="kv"><span class="k">ID</span><span class="v mono">{{ detail.id }}</span></div>
                <div class="kv"><span class="k">来源</span><span class="v">{{ detail.source_type }}{{ detail.source_ref ? ` · ${detail.source_ref}` : '' }}</span></div>
                <div class="kv"><span class="k">版本</span><span class="v">第 {{ detail.current_version_number }} 版</span></div>
                <div class="kv"><span class="k">创建</span><span class="v">{{ fullDate(detail.created_at) }}</span></div>
                <div class="kv"><span class="k">更新</span><span class="v">{{ fullDate(detail.updated_at) }}</span></div>
                <div class="kv"><span class="k">定稿</span><span class="v">{{ detail.ready_at ? fullDate(detail.ready_at) : '未定稿' }}</span></div>

                <div class="section" style="margin-top: 22px">
                  <div class="sec-head"><span class="sec-title" style="font-size: 14px">集合</span></div>
                  <BaseSelect :model-value="detail.collection_id ?? ''" :options="collectionMoveOptions" @update:model-value="moveToCollection" />
                </div>
                <div class="section" style="margin-top: 22px">
                  <div class="sec-head">
                    <span class="sec-title" style="font-size: 14px">标签</span>
                    <button class="btn btn--text btn--sm" style="margin-left: auto" :disabled="!canWrite" @click="openTags">管理标签</button>
                  </div>
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <span v-for="t in detail.tags ?? []" :key="t" class="chip">{{ t }}</span>
                    <span v-if="!(detail.tags ?? []).length" class="mono">还没有标签</span>
                  </div>
                </div>
              </template>
            </div>

            <div class="lib-detail__foot">
              <button v-if="detail.status === 'READY'" class="btn btn--inline" @click="router.push(`/publishing?asset=${detail.id}`)">去发布</button>
              <span class="spacer" />
              <button v-if="detail.status !== 'READY'" class="btn btn--primary btn--sm" :disabled="!canWrite" @click="doReady">署名定稿</button>
              <button class="btn btn--text btn--sm" @click="reviseCurrent"><MessageSquare :size="13" />对话修订</button>
              <button class="btn btn--text btn--sm" @click="openVersions"><History :size="13" />版本</button>
              <button class="btn btn--text btn--sm" @click="illustrationOpen = true"><LayoutTemplate :size="13" />信息图</button>
              <button class="btn btn--text btn--sm" @click="wechatOpen = true"><LayoutTemplate :size="13" />排版导出</button>
              <button class="btn btn--text btn--sm" :disabled="exporting === 'one'" @click="exportOne"><Download :size="13" />{{ exporting === 'one' ? '导出中…' : '导出' }}</button>
              <button v-if="detail.status !== 'ARCHIVED'" class="btn btn--text btn--sm" :disabled="!canWrite || extraBusy === 'archive'" @click="archiveCurrent"><Archive :size="13" />归档</button>
              <button v-else class="btn btn--text btn--sm" :disabled="!canWrite || extraBusy === 'restore'" @click="restoreCurrent"><RotateCcw :size="13" />恢复</button>
              <button class="btn btn--text btn--sm" :disabled="!canWrite || extraBusy === 'reindex'" @click="reindexCurrent"><RefreshCw :size="13" :class="{ spin: extraBusy === 'reindex' }" />{{ extraBusy === 'reindex' ? '整理中…' : '重新整理' }}</button>
              <button class="btn btn--text btn--sm" :disabled="!canWrite" @click="doTrash">移入回收站</button>
              <button class="btn btn--text btn--sm" :disabled="!canWrite" @click="openAssetPermissions"><ShieldCheck :size="13" />权限</button>
              <button v-if="detail.status === 'READY'" class="btn btn--text btn--sm" @click="startWorkFromContent"><PenLine :size="13" />用这篇开作品</button>
            </div>
          </aside>
        </div>
      </div>
    </div>
    <LibraryModals />
  </section>
</template>

<style scoped>
.lib-batch { margin-bottom: 14px; }
.lib { display: grid; grid-template-columns: minmax(0, 1fr); gap: 0; }
.lib:has(.lib-detail) { grid-template-columns: minmax(0, 1fr) 560px; gap: 24px; align-items: start; }
.lib__list { min-width: 0; }
.lib-tags { display: flex; gap: 4px; overflow: hidden; }
.lib-detail {
  border: 1px solid var(--rule-strong); background: var(--paper);
  display: flex; flex-direction: column; max-height: calc(100dvh - 190px); position: sticky; top: 16px;
}
.lib-detail__head { padding: 20px 24px 14px; border-bottom: 1px solid var(--rule); }
.lib-detail__title { font-family: var(--font-serif); font-stretch: 112%; font-size: 24px; line-height: 1.3; font-weight: 800; letter-spacing: -0.015em; color: var(--ink); margin-top: 8px; flex: 1; }
.lib-detail__summary { margin-top: 8px; font-size: 13.5px; line-height: 1.7; color: var(--ink-3); }
.lib-detail__scroll { flex: 1; min-height: 0; overflow-y: auto; padding: 20px 24px 24px; }
.lib-detail__foot { flex: none; border-top: 1px solid var(--rule); padding: 10px 16px; display: flex; align-items: center; gap: 2px; flex-wrap: wrap; }
.titles-rec { border: 1px solid var(--rule); padding: 12px 14px; margin-bottom: 12px; }
.titles-rec strong { display: block; margin-top: 6px; font-family: var(--font-serif); font-size: 17px; line-height: 1.45; font-weight: 600; }
.titles-rec p { font-size: 13px; line-height: 1.65; color: var(--ink-2); margin-top: 4px; }
.title-item { border-top: 1px solid var(--rule); padding: 12px 0; }
.title-item strong { font-family: var(--font-serif); font-size: 15px; line-height: 1.45; font-weight: 500; }
.check { border-top: 1px solid var(--rule); padding: 12px 0; }
.state-stack { display: grid; gap: 0; }
.state-row { padding: 14px 0; border-top: 1px solid var(--rule); display: grid; gap: 8px; }
.state-line { display: block; height: 10px; background: var(--sheet-2); animation: breathe2 2.4s ease-in-out infinite; }
.state-line--sub { height: 8px; opacity: 0.7; }
@container viewport (width < 1040px) {
  .lib:has(.lib-detail) { grid-template-columns: minmax(0, 1fr); }
  .lib-detail { position: fixed; top: 0; right: 0; bottom: 0; width: min(560px, 100vw); max-width: 100vw; max-height: none; z-index: 120; border: 0; border-left: 2px solid var(--ink); }
}
@container viewport (width < 720px) {
  .lib-detail { width: 100vw; border-left: 0; }
}
.typeset { border-left: 2px solid var(--rule-strong); padding-left: 14px; }
.typeset-head { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; }
.typeset-rows { display: grid; gap: 0; }
.typeset-row { display: grid; gap: 8px; padding: 12px 0; border-top: 1px solid var(--rule); }
.typeset-row .skeleton { display: block; height: 10px; }
/* 详情打开时列表变窄：隐藏「标签」「更新时间」两列，避免标题被挤成竖排 */
.lib:has(.lib-detail) .lg-library { grid-template-columns: 22px minmax(0, 1fr) 88px auto; column-gap: 12px; }
.lib:has(.lib-detail) .lg-library > :nth-child(3),
.lib:has(.lib-detail) .lg-library > :nth-child(5) { display: none; }
@container viewport (width < 1040px) {
  .lib:has(.lib-detail) .lg-library { grid-template-columns: 22px minmax(0, 1fr) 88px 92px auto; column-gap: 12px; }
  .lib:has(.lib-detail) .lg-library > :nth-child(3) { display: none; }
  .lib:has(.lib-detail) .lg-library > :nth-child(5) { display: inline; }
}</style>
