<script setup lang="ts">
import { RefreshCw } from 'lucide-vue-next'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { advanceRun, createRun, fetchRuns, type EditorialRun } from '@/api/editorial'
import { listTopics, type Topic } from '@/api/topics'
import PageHead from '@/components/PageHead.vue'
import RunSummary from '@/components/studio/RunSummary.vue'
import StageRail from '@/components/studio/StageRail.vue'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const runs = ref<EditorialRun[]>([])
const topics = ref<Topic[]>([])
const selectedId = ref<string | null>(null)
const topicId = ref('')
const busy = ref(false)
const loading = ref(false)
const error = ref('')

const current = computed(() => runs.value.find((run) => run.id === selectedId.value) ?? null)

/** 轮询间隔。流程推进由 worker 完成，前端只负责「别让用户手动刷新」。 */
const POLL_INTERVAL_MS = 5000
let timer: ReturnType<typeof setInterval> | null = null

async function load(silent = false) {
  const wsId = app.currentWorkspaceId
  if (!wsId) return
  // 页面被切到后台时不发请求：定时器还在，但没人看这份数据。
  if (silent && document.visibilityState !== 'visible') return
  if (silent && busy.value) return
  if (!silent) loading.value = true
  error.value = ''
  try {
    runs.value = await fetchRuns(wsId)
    if (!selectedId.value && runs.value.length) selectedId.value = runs.value[0].id
    if (!selectedId.value || !runs.value.some((run) => run.id === selectedId.value)) {
      selectedId.value = runs.value[0]?.id ?? null
    }
    topics.value = await listTopics(wsId, { limit: 50 }).catch(() => [])
  } catch (err) {
    error.value = err instanceof Error ? err.message : '加载失败'
  } finally {
    if (!silent) loading.value = false
  }
}

function startPolling() {
  stopPolling()
  timer = setInterval(() => void load(true), POLL_INTERVAL_MS)
}

function stopPolling() {
  if (timer !== null) {
    clearInterval(timer)
    timer = null
  }
}

async function start() {
  const wsId = app.currentWorkspaceId
  if (!wsId || !topicId.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await createRun(wsId, { topic_id: topicId.value })
    selectedId.value = result.run.id
    await load()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '创建流程失败'
  } finally {
    busy.value = false
  }
}

async function advance() {
  const wsId = app.currentWorkspaceId
  if (!wsId || !current.value) return
  busy.value = true
  error.value = ''
  try {
    await advanceRun(wsId, current.value.id)
    await load()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '推进失败'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void load()
  startPolling()
})

onBeforeUnmount(stopPolling)
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead
        eyebrow="流程"
        title="一篇稿子走到哪"
        sub="从研究到终审的单一状态：每一步谁在做、卡在哪、下一步建议是什么。"
      >
        <template #actions>
          <button class="btn btn--ghost" :disabled="loading" @click="load()">
            <RefreshCw :size="13" :stroke-width="1.8" />刷新
          </button>
        </template>
      </PageHead>

      <div class="editorial">
        <aside class="editorial__list">
          <div class="editorial__start">
            <select v-model="topicId" class="editorial__select">
              <option value="">选择一个选题…</option>
              <option v-for="topic in topics" :key="topic.id" :value="topic.id">
                {{ topic.title }}
              </option>
            </select>
            <button class="btn" :disabled="!topicId || busy" @click="start">开始流程</button>
          </div>

          <p v-if="error" class="editorial__error">{{ error }}</p>
          <p v-if="!runs.length && !loading" class="editorial__empty">还没有流程。选一个选题开始。</p>

          <ul class="editorial__runs">
            <li
              v-for="run in runs"
              :key="run.id"
              class="editorial__run"
              :class="{ 'is-active': run.id === selectedId }"
              @click="selectedId = run.id"
            >
              <span class="editorial__run-title">{{ run.stage_label }}</span>
              <span class="editorial__run-meta">{{ run.origin === 'TOPIC' ? '选题' : '稿件' }} · {{ run.status }}</span>
              <span class="editorial__run-reason">{{ run.reason }}</span>
            </li>
          </ul>
        </aside>

        <main v-if="current" class="editorial__detail">
          <StageRail :run="current" />
          <RunSummary :run="current" :busy="busy" @advance="advance" />
        </main>
        <main v-else class="editorial__detail editorial__detail--empty">
          左侧选一条流程，或从选题开始一条。
        </main>
      </div>
    </div>
  </div>
</template>

<style scoped>
.editorial {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}
.editorial__list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.editorial__start {
  display: flex;
  gap: 8px;
}
.editorial__select {
  flex: 1;
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid var(--line, #e5e5e5);
  border-radius: 8px;
  background: var(--surface, #fff);
  font-size: 12px;
}
.editorial__runs {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.editorial__run {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  border: 1px solid var(--line, #e5e5e5);
  border-radius: 8px;
  cursor: pointer;
  background: var(--surface, #fff);
}
.editorial__run.is-active {
  border-color: var(--fg, #1f2328);
}
.editorial__run-title {
  font-size: 13px;
  font-weight: 600;
}
.editorial__run-meta {
  font-size: 11px;
  color: var(--muted);
}
.editorial__run-reason {
  font-size: 11px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.editorial__detail {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.editorial__detail--empty {
  color: var(--muted);
  font-size: 13px;
  padding: 40px 0;
}
.editorial__error {
  color: var(--danger, #b4453c);
  font-size: 12px;
}
.editorial__empty {
  color: var(--muted);
  font-size: 12px;
}
</style>
