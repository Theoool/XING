<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { MoreHorizontal } from 'lucide-vue-next'
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { queryKeys } from '@/api/queryKeys'
import { fetchWorkList, type WorkSummary } from '@/api/work'
import PageHead from '@/components/PageHead.vue'
import { clearDeskHandlers, setDeskHandlers } from '@/composables/useDesk'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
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
  })
}

onMounted(registerDesk)
// 页面被缓存：离开时交还键盘处理器，回到本页时重新登记并刷新作品列表。
onActivated(registerDesk)
onDeactivated(clearDeskHandlers)
onBeforeUnmount(clearDeskHandlers)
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
              <div style="margin-top: 14px">
                <button class="btn btn--primary" @click="router.push('/topics')">从选题开始</button>
              </div>
            </div>
            <div v-else class="ledger">
              <div
                v-for="(work, i) in activeWorks"
                :key="work.run.id"
                class="ledger-row lg-works"
                :data-row-id="work.run.id"
                tabindex="0"
                @click="openWork(work.run.id)"
                @keydown.enter="openWork(work.run.id)"
              >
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
                :data-row-id="work.run.id"
                tabindex="0"
                @click="openWork(work.run.id)"
                @keydown.enter="openWork(work.run.id)"
              >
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
.state-stack { display: grid; gap: 0; }
.state-row { padding: 14px 0; border-top: 1px solid var(--rule); display: grid; gap: 8px; }
.state-line { display: block; height: 10px; background: var(--sheet-2); animation: breathe2 2.4s ease-in-out infinite; }
.state-line--sub { height: 8px; opacity: 0.7; }
</style>
