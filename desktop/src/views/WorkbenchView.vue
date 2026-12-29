<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { MoreHorizontal, RotateCcw, Square } from 'lucide-vue-next'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { queryKeys } from '@/api/queryKeys'
import { cancelWork, fetchWorkList, restartWork, type WorkSummary } from '@/api/work'
import BatchActionBar from '@/components/BatchActionBar.vue'
import BatchCheckBox from '@/components/BatchCheckBox.vue'
import PageHead from '@/components/PageHead.vue'
import { useBatchSelection } from '@/composables/useBatchSelection'
import { clearDeskHandlers, setDeskHandlers } from '@/composables/useDesk'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
import type { BatchActionItem } from '@/lib/batch'
import { runBatchItems } from '@/lib/batch'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const wsId = computed(() => app.currentWorkspaceId)

const listQuery = useQuery({
  queryKey: computed(() => queryKeys.works.list(wsId.value)),
  queryFn: () => fetchWorkList(wsId.value),
  enabled: computed(() => !!wsId.value),
})

const works = computed<WorkSummary[]>(() => listQuery.data.value ?? [])
const activeWorks = computed(() =>
  works.value.filter((work) => ['RUNNING', 'WAITING_HUMAN', 'FAILED', 'CANCELLED'].includes(work.run.status)),
)
const doneWorks = computed(() =>
  works.value.filter((work) => work.run.status === 'PASSED' || work.run.stage === 'done'),
)
const loading = computed(() => listQuery.isLoading.value)

function statusOf(work: WorkSummary): { word: string; cls: 'todo' | 'wait' | 'ok' | 'bad' | 'neutral' } {
  if (work.run.status === 'PASSED' || work.run.stage === 'done') return { word: '已完稿', cls: 'ok' }
  if (work.run.status === 'WAITING_HUMAN') return { word: '待你终审', cls: 'todo' }
  if (work.run.status === 'FAILED') return { word: '需要处理', cls: 'bad' }
  if (work.run.status === 'CANCELLED') return { word: '已中断', cls: 'wait' }
  return { word: work.run.stage_label, cls: 'neutral' }
}

function actionOf(work: WorkSummary) {
  if (work.run.status === 'PASSED' || work.run.stage === 'done') return '打开成稿'
  if (work.run.status === 'WAITING_HUMAN') return '进入终审'
  if (work.run.status === 'FAILED') return '处理问题'
  if (work.run.status === 'CANCELLED') return '重新开始'
  return '继续'
}

function stageOf(work: WorkSummary) {
  const idx = ['research', 'draft', 'review', 'revise', 'human', 'done'].indexOf(work.run.stage)
  return `${work.run.stage_label}${idx >= 0 ? ` · ${Math.min(4, idx + 1)}/4` : ''}`
}

function openWork(id: string) {
  void router.push(`/workflows/work_${id}`)
}

function openDraft(id: string) {
  void router.push(`/workflows/work_${id}?stage=human`)
}

const deck = computed(() => {
  if (loading.value) return '正在整理作品…'
  const waiting = works.value.filter((w) => w.run.status === 'WAITING_HUMAN').length
  const parts: string[] = []
  if (activeWorks.value.length) parts.push(`${activeWorks.value.length} 篇正在推进`)
  if (waiting) parts.push(`${waiting} 篇待你终审`)
  if (!parts.length) parts.push('还没有进行中的作品')
  return `${parts.join('，')}。`
})

const canWrite = computed(
  () =>
    app.currentWorkspace?.permissions?.includes('content:write') ||
    app.currentWorkspace?.role === 'OWNER',
)
const allWorks = computed<WorkSummary[]>(() => [...activeWorks.value, ...doneWorks.value])
const batch = useBatchSelection(allWorks, (work) => work.run.id)
const {
  selectedIds,
  selectedRows,
  selectedCount,
  allSelected,
  isSelected,
  toggle: toggleBatch,
  toggleAll: toggleBatchAll,
  clear: clearBatchSelection,
} = batch
const batchBusy = ref<'CANCEL' | 'RESTART' | ''>('')
const cancellableWorks = computed(() =>
  selectedRows.value.filter((work) => ['RUNNING', 'WAITING_HUMAN'].includes(work.run.status)),
)
const restartableWorks = computed(() =>
  selectedRows.value.filter((work) => work.run.status === 'CANCELLED'),
)
const batchActions = computed<BatchActionItem[]>(() => [
  { key: 'CANCEL', label: '中断', icon: Square, danger: true, disabled: Boolean(batchBusy.value) },
  { key: 'RESTART', label: '重新开始', icon: RotateCcw, disabled: Boolean(batchBusy.value) },
])

function onBatchAction(key: string) {
  if (key === 'CANCEL') void batchCancel()
  else if (key === 'RESTART') void batchRestart()
}

async function batchCancel() {
  if (!canWrite.value || batchBusy.value) return
  const list = cancellableWorks.value
  if (!list.length) {
    app.toast('选中的作品里没有正在推进的作品', 'ok')
    return
  }
  const ok = await app.confirm({
    title: `中断 ${list.length} 篇作品`,
    body: '正在运行或等待终审的作品会中断，已生成的内容保留，选题仍在「进行中」；之后可以对已中断的作品重新开始。',
    confirmText: '中断',
    danger: true,
  })
  if (!ok) return
  batchBusy.value = 'CANCEL'
  try {
    const out = await runBatchItems(list, (work) =>
      cancelWork(wsId.value, work.run.id, '批量中断创作'),
    )
    clearBatchSelection()
    await listQuery.refetch()
    app.toast(
      out.failed ? `已中断 ${out.succeeded} 篇，${out.failed} 篇失败` : `已中断 ${out.succeeded} 篇`,
      out.failed ? 'bad' : 'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '批量中断失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

async function batchRestart() {
  if (!canWrite.value || batchBusy.value) return
  const list = restartableWorks.value
  if (!list.length) {
    app.toast('选中的作品里没有已中断的作品', 'ok')
    return
  }
  const ok = await app.confirm({
    title: `重新开始 ${list.length} 篇作品`,
    body: '会为每篇已中断的作品新开一条创作流程，从调研阶段重新跑；旧流程保留在历史里。',
    confirmText: '重新开始',
  })
  if (!ok) return
  batchBusy.value = 'RESTART'
  try {
    const out = await runBatchItems(list, (work) => restartWork(wsId.value, work.run.id))
    clearBatchSelection()
    await listQuery.refetch()
    app.toast(
      out.failed
        ? `已重新开始 ${out.succeeded} 篇，${out.failed} 篇失败`
        : `已重新开始 ${out.succeeded} 篇`,
      out.failed ? 'bad' : 'ok',
    )
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '批量重新开始失败', 'bad')
  } finally {
    batchBusy.value = ''
  }
}

watch(
  () => route.query.tab,
  async (value) => {
    if (value !== 'done') return
    await nextTick()
    document.getElementById('done-works')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  },
  { immediate: true },
)

function registerDesk() {
  setDeskHandlers({
    open: (id) => openWork(id),
    advance: (id) => openWork(id),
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
// 页面被缓存：离开时交还键盘处理器与勾选，回到本页时重新登记并刷新作品列表。
onActivated(registerDesk)
onDeactivated(releaseDesk)
onBeforeUnmount(releaseDesk)
useActivateRefresh(() => listQuery.refetch())
</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead eyebrow="栏目 / 落笔" title="创作" :sub="deck">
          <template #actions>
            <button class="btn btn--text btn--sm" @click="router.push('/topics')">去选题池</button>
            <button class="btn btn--primary" @click="router.push('/topics')">从选题开始</button>
          </template>
        </PageHead>

        <BatchActionBar
          class="works-batch"
          :selected-count="selectedIds.length"
          :visible-count="allWorks.length"
          :all-selected="allSelected"
          :actions="batchActions"
          :disabled="!canWrite"
          unit="篇作品"
          label="作品批量操作"
          @action="onBatchAction"
          @toggle-all="toggleBatchAll"
          @clear="clearBatchSelection"
        />

        <section>
          <div class="sec-head">
            <h2 class="sec-title">进行中</h2>
            <span class="sec-meta">{{ activeWorks.length }} 篇</span>
          </div>
          <div class="sheet-block">
            <div v-if="loading" class="state-stack">
              <div v-for="i in 3" :key="i" class="state-row">
                <span class="state-line" :style="{ width: `${66 - i * 6}%` }" />
                <span class="state-line state-line--sub" :style="{ width: '30%' }" />
              </div>
            </div>
            <div v-else-if="!activeWorks.length" class="empty-manuscript">
              <h3>还没有进行中的作品</h3>
              <p>从选题池挑一条判断完的选题开始写，工作流会出现在这里。</p>
              <div style="margin-top: var(--s3-5)">
                <button class="btn btn--primary" @click="router.push('/topics')">从选题开始</button>
              </div>
            </div>
            <div v-else class="ledger">
              <div
                v-for="(work, i) in activeWorks"
                :key="work.run.id"
                class="ledger-row lg-works"
                :class="{ 'is-checked': isSelected(work.run.id) }"
                :data-row-id="work.run.id"
                tabindex="0"
                @click="openWork(work.run.id)"
                @keydown.enter="openWork(work.run.id)"
              >
                <span class="row-chk" :class="{ 'is-on': isSelected(work.run.id) }">
                  <BatchCheckBox
                    :checked="isSelected(work.run.id)"
                    :label="`选择 ${work.title}`"
                    @toggle="toggleBatch(work.run.id)"
                  />
                </span>
                <span class="seq">{{ String(i + 1).padStart(2, '0') }}</span>
                <div class="row-main">
                  <div class="entry-title clamp-2">{{ work.title }}</div>
                  <div class="row-sub">
                    <span v-if="statusOf(work).cls !== 'neutral'" class="sm" :class="`sm--${statusOf(work).cls}`"><i />{{ statusOf(work).word }}</span>
                    <span class="mono">{{ stageOf(work) }}</span>
                  </div>
                </div>
                <span class="cell-time">{{ relativeTime(work.run.updated_at) }}</span>
                <div class="row-action">
                  <button class="btn btn--inline" @click.stop="openWork(work.run.id)">
                    {{ actionOf(work) }} <span class="kbd">1</span>
                  </button>
                  <button class="row-more" aria-label="更多" @click.stop="openWork(work.run.id)">
                    <MoreHorizontal :size="16" :stroke-width="1.5" />
                  </button>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section id="done-works" class="section">
          <div class="sec-head">
            <h2 class="sec-title">已完成</h2>
            <span class="sec-meta">{{ doneWorks.length }} 篇</span>
          </div>
          <div class="sheet-block">
            <div v-if="!doneWorks.length && !loading" class="empty-manuscript" style="min-height: 180px">
              <h3>还没有完成的作品</h3>
              <p>终审通过的成稿会归档在这里，并可以一键去发布。</p>
            </div>
            <div v-else class="ledger">
              <div
                v-for="(work, i) in doneWorks"
                :key="work.run.id"
                class="ledger-row lg-works"
                :class="{ 'is-checked': isSelected(work.run.id) }"
                :data-row-id="work.run.id"
                tabindex="0"
                @click="openWork(work.run.id)"
                @keydown.enter="openWork(work.run.id)"
              >
                <span class="row-chk" :class="{ 'is-on': isSelected(work.run.id) }">
                  <BatchCheckBox
                    :checked="isSelected(work.run.id)"
                    :label="`选择 ${work.title}`"
                    @toggle="toggleBatch(work.run.id)"
                  />
                </span>
                <span class="seq">{{ String(activeWorks.length + i + 1).padStart(2, '0') }}</span>
                <div class="row-main">
                  <div class="entry-title clamp-2">{{ work.title }}</div>
                </div>
                <span class="cell-time">{{ relativeTime(work.run.updated_at) }}</span>
                <div class="row-action">
                  <button class="btn btn--inline" @click.stop="openWork(work.run.id)">打开成稿</button>
                  <button class="row-more" aria-label="更多" @click.stop="openDraft(work.run.id)">
                    <MoreHorizontal :size="16" :stroke-width="1.5" />
                  </button>
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.works-batch { margin-bottom: var(--s6); }
.state-stack { display: grid; gap: 0; }
.state-row { padding: var(--s3-5) 0; border-top: 1px solid var(--rule); display: grid; gap: var(--s2); }
.state-line { display: block; height: 10px; background: var(--sheet-2); animation: breathe2 2.4s ease-in-out infinite; }
.state-line--sub { height: 8px; opacity: 0.7; }
</style>
