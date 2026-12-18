<script setup lang="ts">
import { Brain, RefreshCw, Search, Sparkles, Trash2 } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'

import {
  createMemory,
  deleteMemory,
  fetchActivity,
  fetchDigests,
  fetchMemories,
  fetchToday,
  rebuildDigest,
  searchMemories,
  type ActivityEvent,
  type Digest,
  type MemoryHit,
  type MemoryItem,
  type MemoryKind,
  type TodaySummary,
} from '@/api/memory'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const loading = ref(true)
const busy = ref(false)
const today = ref<TodaySummary | null>(null)
const activity = ref<ActivityEvent[]>([])
const digest = ref<Digest | null>(null)
const memories = ref<MemoryItem[]>([])
const hits = ref<MemoryHit[]>([])
const query = ref('')
const showForm = ref(false)
const KIND_LABEL: Record<string, string> = {
  PREFERENCE: '偏好',
  DECISION: '决策',
  GOAL: '目标',
  FACT: '事实',
  ENTITY: '实体',
}
const form = ref<{ title: string; content: string; kind: MemoryKind; importance: number }>({
  title: '',
  content: '',
  kind: 'PREFERENCE',
  importance: 4,
})

const memoryRows = computed(() =>
  hits.value.length ? hits.value.map((hit) => hit.memory) : memories.value,
)

async function load() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const [todayRow, activityRows, digestRows, memoryRowsRaw] = await Promise.all([
      fetchToday(workspaceId).catch(() => null),
      fetchActivity(workspaceId, 60).catch(() => []),
      fetchDigests(workspaceId, 1).catch(() => []),
      fetchMemories(workspaceId).catch(() => []),
    ])
    today.value = todayRow
    activity.value = activityRows
    digest.value = digestRows[0] ?? null
    memories.value = memoryRowsRaw
    hits.value = []
  } finally {
    loading.value = false
  }
}

async function rebuild() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) return
  busy.value = true
  try {
    digest.value = await rebuildDigest(workspaceId)
    app.toast('摘要已重建', 'ok')
    await load()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '重建失败', 'bad')
  } finally {
    busy.value = false
  }
}

async function runSearch() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) return
  if (!query.value.trim()) {
    hits.value = []
    return
  }
  busy.value = true
  try {
    hits.value = await searchMemories(workspaceId, query.value.trim(), 10)
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '搜索失败', 'bad')
  } finally {
    busy.value = false
  }
}

async function addMemory() {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) return
  if (!form.value.title.trim() || !form.value.content.trim()) {
    app.toast('标题和内容都要填', 'bad')
    return
  }
  busy.value = true
  try {
    await createMemory(workspaceId, form.value)
    form.value = { title: '', content: '', kind: 'PREFERENCE', importance: 4 }
    showForm.value = false
    app.toast('已记住', 'ok')
    await load()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '保存失败', 'bad')
  } finally {
    busy.value = false
  }
}

async function removeMemory(id: string) {
  const workspaceId = app.currentWorkspaceId
  if (!workspaceId) return
  busy.value = true
  try {
    await deleteMemory(workspaceId, id)
    memories.value = memories.value.filter((row) => row.id !== id)
    hits.value = hits.value.filter((hit) => hit.memory.id !== id)
    app.toast('已删除', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '删除失败', 'bad')
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead title="记忆">
        <template #actions>
          <button class="btn btn--ghost" :disabled="busy" @click="rebuild">
            <RefreshCw :size="14" :class="{ spin: busy }" />重建今日摘要
          </button>
        </template>
      </PageHead>

      <div class="memory-layout">
        <section class="section">
          <div class="section__head">
            <h2 class="section__title">今日摘要</h2>
            <span class="mono muted">{{ digest?.digest_date ?? today?.day ?? '—' }}</span>
          </div>
          <div class="card card--pad">
            <div v-if="loading" class="skeleton" style="height: 80px" />
            <template v-else-if="digest">
              <p style="line-height: 1.8">{{ digest.summary_md }}</p>
              <div v-if="digest.open_loops.length" class="row" style="flex-wrap: wrap; gap: 8px; margin-top: 12px">
                <span v-for="loop in digest.open_loops" :key="loop" class="chip chip--warn">{{ loop }}</span>
              </div>
              <div class="mono muted" style="margin-top: 12px">
                {{ digest.event_count }} 条事件 · {{ digest.highlights.length }} 个重点
              </div>
            </template>
            <p v-else class="muted">还没有摘要。点右上角重建，或先产生一些活动。</p>
          </div>

          <div class="section__head" style="margin-top: var(--s6)">
            <h2 class="section__title">活动时间线</h2>
            <span class="mono muted">{{ today?.event_count ?? activity.length }} 条</span>
          </div>
          <div class="card">
            <div v-if="!activity.length" class="empty" style="padding: var(--s6)">
              <Brain :size="22" />
              <span class="empty__body">今天还没有活动。导入资产、生成初稿或问一个问题都会记在这里。</span>
            </div>
            <div
              v-for="row in activity"
              :key="row.id"
              class="row"
              style="padding: 11px 14px; border-bottom: 1px solid var(--line); gap: 10px"
            >
              <span class="chip chip--plain" style="min-width: 66px; justify-content: center">{{ row.source }}</span>
              <div class="grow" style="min-width: 0">
                <div style="font-size: var(--text-sm)">{{ row.event_type }}</div>
                <div class="mono muted truncate">
                  {{ String(row.payload.task_type ?? row.payload.title ?? row.payload.decision_type ?? row.entity_type ?? '') }}
                </div>
              </div>
              <span class="mono muted" style="white-space: nowrap">{{ relativeTime(row.occurred_at) }}</span>
            </div>
          </div>
        </section>

        <section class="section">
          <div class="section__head">
            <div class="row gap-2">
              <h2 class="section__title">长期记忆</h2>
              <span class="mono muted">{{ memoryRows.length }} 条</span>
            </div>
            <button class="btn btn--sm" @click="showForm = !showForm">{{ showForm ? '收起' : '新增记忆' }}</button>
          </div>

          <div v-if="memories.length || hits.length || query" class="card card--pad" style="margin-bottom: var(--s4)">
            <div class="row" style="gap: 8px">
              <input
                v-model="query"
                class="input grow"
                placeholder="搜索记忆"
                @keydown.enter="runSearch"
              />
              <button class="btn btn--ghost" :disabled="busy" aria-label="搜索记忆" @click="runSearch">
                <Search :size="14" />
              </button>
            </div>
          </div>

          <div v-if="showForm" class="card card--pad" style="margin-bottom: var(--s4)">
            <div class="row" style="gap: 8px; margin-bottom: 8px">
              <input v-model="form.title" class="input grow" placeholder="标题，例如：写作语气" />
              <select v-model="form.kind" class="input" style="width: 120px">
                <option value="PREFERENCE">偏好</option>
                <option value="DECISION">决策</option>
                <option value="GOAL">目标</option>
                <option value="FACT">事实</option>
                <option value="ENTITY">实体</option>
              </select>
            </div>
            <textarea
              v-model="form.content"
              class="input"
              rows="3"
              placeholder="一句可被推翻的事实，例如：写作语气要直接，不要客套"
            />
            <div class="row" style="margin-top: 8px; gap: 8px">
              <span class="mono muted grow">重要度 {{ form.importance }}</span>
              <input v-model.number="form.importance" type="range" min="1" max="5" />
              <button class="btn btn--primary btn--sm" :disabled="busy" @click="addMemory">
                <Sparkles :size="13" />记住
              </button>
            </div>
          </div>

          <div v-if="!memoryRows.length" class="empty card" style="padding: var(--s6)">
            <Brain :size="22" />
            <span class="empty__body">还没有长期记忆。</span>
          </div>

          <div v-for="memory in memoryRows" :key="memory.id" class="card card--pad" style="margin-bottom: 10px">
            <div class="row" style="gap: 8px">
              <span class="chip chip--plain">{{ KIND_LABEL[memory.kind] ?? memory.kind }}</span>
              <strong class="grow truncate">{{ memory.title }}</strong>
              <span class="mono muted">I{{ memory.importance }}</span>
              <button class="btn btn--ghost btn--sm" :disabled="busy" @click="removeMemory(memory.id)">
                <Trash2 :size="13" />
              </button>
            </div>
            <p style="margin: 8px 0 0; line-height: 1.7">{{ memory.content }}</p>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.memory-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(300px, 0.85fr);
  gap: var(--s5);
  align-items: start;
}

@media (max-width: 1080px) {
  .memory-layout {
    grid-template-columns: 1fr;
  }
}
</style>
