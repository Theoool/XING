<script setup lang="ts">
import { useMutation, useQuery } from '@tanstack/vue-query'
import { RefreshCw } from 'lucide-vue-next'
import { NButton, NEmpty, NSkeleton } from 'naive-ui'
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { waitForTask } from '@/api'
import {
  fetchHotlistItems,
  fetchHotlistPlatforms,
  researchHotlistItem,
  type HotlistItem,
} from '@/api/hotlist'
import { getQueueStatus } from '@/api/skills-tasks'
import PageHead from '@/components/PageHead.vue'
import HotItemRow from '@/components/hotlist/HotItemRow.vue'
import PlatformRail from '@/components/hotlist/PlatformRail.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()

const platformsQuery = useQuery({
  queryKey: ['hotlist', 'platforms'],
  queryFn: fetchHotlistPlatforms,
  refetchInterval: 60_000,
})

const platforms = computed(() => platformsQuery.data.value ?? [])
const active = ref('')

watch(platforms, (list) => {
  if (active.value || !list.length) return
  active.value = (list.find((item) => item.item_count > 0) ?? list[0]).platform
})

const current = computed(() => platforms.value.find((item) => item.platform === active.value) ?? null)

const boardQuery = useQuery({
  queryKey: ['hotlist', 'items', active],
  queryFn: () => fetchHotlistItems(active.value),
  enabled: computed(() => Boolean(active.value)),
  refetchInterval: 60_000,
})

const items = computed(() => boardQuery.data.value?.items ?? [])
const updatedAt = computed(() => boardQuery.data.value?.updated_at ?? current.value?.updated_at ?? null)

const researchingId = ref('')
const researchHint = ref('')

const researchMutation = useMutation({
  mutationFn: async (item: HotlistItem) => {
    const workspaceId = app.currentWorkspaceId
    if (!workspaceId) throw new Error('请先选择工作区')
    researchingId.value = item.id
    researchHint.value = '正在创建调研任务…'

    const queue = await getQueueStatus(workspaceId).catch(() => null)
    if (queue?.workers_online === 0) throw new Error('没有 worker 在线，调研任务不会被领取')

    const ref = await researchHotlistItem(workspaceId, item.id)
    researchHint.value = '正在检索材料、抽取立场…'
    const task = await waitForTask(
      workspaceId,
      ref.task_id,
      (status) => {
        researchHint.value =
          status.status === 'RETRYING'
            ? '模型调用失败，正在自动重试…'
            : status.status === 'RUNNING'
              ? '正在检索材料、抽取立场…'
              : '正在收尾…'
      },
      1500,
      240_000,
    )
    if (task.status === 'FAILED') throw new Error(task.error?.message ?? '调研任务失败')
    return task
  },
  onSuccess: (task) => {
    researchingId.value = ''
    researchHint.value = ''
    const ids = Array.isArray(task.output?.topic_ids) ? (task.output.topic_ids as string[]) : []
    if (ids[0]) {
      app.toast('调研完成，候选已进入选题池', 'ok')
      void router.push({ path: '/topics', query: { topic: ids[0] } })
    } else {
      app.toast('调研完成，但没有生成可用的候选选题', 'plain')
    }
  },
  onError: (error) => {
    researchingId.value = ''
    researchHint.value = ''
    app.toast(error instanceof Error ? error.message : '调研失败', 'bad')
  },
})

function openItem(item: HotlistItem) {
  if (window.xing?.openExternal) void window.xing.openExternal(item.url)
  else window.open(item.url, '_blank')
}

function research(item: HotlistItem) {
  researchMutation.mutate(item)
}

async function refresh() {
  await Promise.all([platformsQuery.refetch(), active.value ? boardQuery.refetch() : Promise.resolve()])
  app.toast('热榜已刷新', 'ok')
}

const statusText = computed(() => {
  const status = current.value?.status
  if (status === 'ERROR') return '采集失败'
  if (status === 'PAUSED') return '已暂停'
  if (status === 'STALE') return '数据偏旧'
  return '正常'
})
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead title="热榜" sub="各平台实时热搜。公共数据，每 15 分钟采集一次；挑中哪条，点「调研」才进入你的选题管线。">
        <template #actions>
          <NButton size="small" quaternary :loading="platformsQuery.isFetching.value" @click="refresh">
            <template #icon><RefreshCw :size="14" /></template>
            刷新
          </NButton>
        </template>
      </PageHead>

      <div v-if="researchHint" class="hot-research-bar">
        <span class="hot-research-bar__spinner" />
        <span>{{ researchHint }}</span>
      </div>

      <div class="hot-layout">
        <PlatformRail
          :platforms="platforms"
          :active="active"
          :loading="platformsQuery.isPending.value"
          @select="active = $event"
        />

        <section class="hot-board">
          <header class="hot-board__head">
            <div>
              <h2 class="hot-board__title">{{ current?.name ?? '选择平台' }}</h2>
              <p class="hot-board__meta">
                {{ items.length }} 条 · 更新于 {{ relativeTime(updatedAt) }}
                <span v-if="current" class="hot-board__status" :data-status="current.status">
                  {{ statusText }}
                </span>
              </p>
            </div>
          </header>

          <div v-if="boardQuery.isPending.value" class="hot-board__skeleton">
            <NSkeleton v-for="i in 8" :key="i" text style="height: 32px; margin-bottom: 8px" />
          </div>

          <div v-else-if="boardQuery.isError.value" class="hot-board__state">
            <NEmpty description="这个平台暂时取不到数据">
              <template #extra>
                <span class="hot-board__hint">{{ current?.last_error ?? '等一下再刷新，或检查 newsnow 是否在线。' }}</span>
              </template>
            </NEmpty>
          </div>

          <ol v-else-if="items.length" class="hot-list">
            <HotItemRow
              v-for="item in items"
              :key="item.id"
              :item="item"
              :busy="researchingId === item.id"
              @research="research"
              @open="openItem"
            />
          </ol>

          <div v-else class="hot-board__state">
            <NEmpty description="这个榜单还没有数据" />
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.hot-layout {
  display: flex;
  gap: var(--s5);
  align-items: flex-start;
  min-height: 60vh;
}

.hot-board {
  flex: 1;
  min-width: 0;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface);
}

.hot-board__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: var(--s3) var(--s4);
  border-bottom: 1px solid var(--line);
}

.hot-board__title {
  font-family: var(--font-display);
  font-size: var(--text-lg);
}

.hot-board__meta {
  margin-top: 4px;
  font-size: var(--text-2xs);
  color: var(--muted);
}

.hot-board__status {
  margin-left: 8px;
  padding: 0 6px;
  border-radius: 4px;
  background: var(--surface-3);
}

.hot-board__status[data-status='ERROR'] { color: var(--bad); background: var(--bad-soft); }
.hot-board__status[data-status='STALE'] { color: var(--warn); background: var(--warn-soft); }
.hot-board__status[data-status='PAUSED'] { color: var(--muted); }

.hot-list {
  margin: 0;
  padding: 0;
}

.hot-board__skeleton {
  padding: var(--s4);
}

.hot-board__state {
  padding: var(--s10) var(--s4);
  text-align: center;
}

.hot-board__hint {
  font-size: var(--text-xs);
  color: var(--muted);
}

.hot-research-bar {
  display: flex;
  align-items: center;
  gap: var(--s2);
  margin-bottom: var(--s4);
  padding: 10px var(--s4);
  border: 1px solid var(--info);
  border-radius: 8px;
  background: var(--info-soft);
  color: var(--info);
  font-size: var(--text-sm);
}

.hot-research-bar__spinner {
  width: 10px;
  height: 10px;
  border: 2px solid var(--info);
  border-right-color: transparent;
  border-radius: 50%;
  animation: hot-spin 0.8s linear infinite;
}

@keyframes hot-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 900px) {
  .hot-layout { flex-direction: column; }
  .hot-rail { width: 100%; border-right: none; border-bottom: 1px solid var(--line); padding: 0 0 var(--s3); display: flex; gap: var(--s4); overflow-x: auto; }
}
</style>
