<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { BookOpen, Check, Plus, Search, Trash2, X } from 'lucide-vue-next'

import AsyncStatePanel from '@/components/AsyncStatePanel.vue'
import BaseModal from '@/components/BaseModal.vue'
import InspectorDrawer from '@/components/InspectorDrawer.vue'
import { errorMessage } from '@/api/client'
import {
  listKnowledgeItems,
  searchKnowledge,
  type KnowledgeItemBrief,
  type SearchHit,
} from '@/api/knowledge'
import {
  attachTopicKnowledge,
  listTopicKnowledge,
  unlinkTopicKnowledge,
  updateTopicKnowledge,
  type TopicKnowledge,
  type TopicKnowledgeRelation,
  type TopicKnowledgeState,
} from '@/api/topic-knowledge'

const props = defineProps<{ workspaceId: string; topicId: string }>()

const open = ref(false)
const rows = ref<TopicKnowledge[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const busyId = ref('')
const addOpen = ref(false)
const addBusy = ref(false)
const query = ref('')
const hits = ref<Array<{ item_id: string; title: string | null; excerpt: string; library: string }>>([])
const searching = ref(false)
const addForm = ref<{ item_id: string; relation: TopicKnowledgeRelation; weight: number; note: string }>({
  item_id: '',
  relation: 'SUPPORTS',
  weight: 1,
  note: '',
})

const relationLabel: Record<TopicKnowledgeRelation, string> = {
  SUPPORTS: '支持',
  CONTRASTS: '反证',
  CONTEXT: '背景',
  SOURCE: '来源',
}
const stateLabel: Record<TopicKnowledgeState, string> = {
  PENDING: '待确认',
  CONFIRMED: '已确认',
  REJECTED: '已否决',
}

const grouped = computed(() => ({
  confirmed: rows.value.filter((row) => row.state === 'CONFIRMED'),
  pending: rows.value.filter((row) => row.state === 'PENDING'),
  rejected: rows.value.filter((row) => row.state === 'REJECTED'),
}))

async function load() {
  if (!props.workspaceId || !props.topicId) return
  loading.value = true
  error.value = null
  try {
    rows.value = await listTopicKnowledge(props.workspaceId, props.topicId)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function search() {
  if (!props.workspaceId) return
  searching.value = true
  error.value = null
  try {
    if (!query.value.trim()) {
      const items = await listKnowledgeItems(props.workspaceId, { limit: 30 })
      hits.value = items.map((item: KnowledgeItemBrief) => ({
        item_id: item.id,
        title: item.title,
        excerpt: item.excerpt,
        library: (item as KnowledgeItemBrief & { library?: string }).library ?? 'INBOX',
      }))
    } else {
      const found = await searchKnowledge(props.workspaceId, query.value.trim(), 20)
      const seen = new Set<string>()
      hits.value = found
        .filter((hit: SearchHit) => {
          if (seen.has(hit.item_id)) return false
          seen.add(hit.item_id)
          return true
        })
        .map((hit: SearchHit) => ({
          item_id: hit.item_id,
          title: hit.item_title,
          excerpt: hit.content.slice(0, 220),
          library: 'SEARCH',
        }))
    }
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    searching.value = false
  }
}

async function add() {
  if (!addForm.value.item_id) return
  addBusy.value = true
  error.value = null
  try {
    await attachTopicKnowledge(props.workspaceId, props.topicId, {
      item_id: addForm.value.item_id,
      relation: addForm.value.relation,
      weight: addForm.value.weight,
      note: addForm.value.note.trim() || null,
    })
    addOpen.value = false
    addForm.value = { item_id: '', relation: 'SUPPORTS', weight: 1, note: '' }
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    addBusy.value = false
  }
}

async function setState(row: TopicKnowledge, state: TopicKnowledgeState) {
  busyId.value = row.item_id
  try {
    await updateTopicKnowledge(props.workspaceId, props.topicId, row.item_id, {
      state,
      relation: row.relation,
      note: row.note,
    })
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busyId.value = ''
  }
}

async function remove(row: TopicKnowledge) {
  if (!window.confirm(`从这条选题移除「${row.item_title ?? '这条知识'}」？`)) return
  busyId.value = row.item_id
  try {
    await unlinkTopicKnowledge(props.workspaceId, props.topicId, row.item_id, row.relation)
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busyId.value = ''
  }
}

function openAdd() {
  addOpen.value = true
  query.value = ''
  hits.value = []
  void search()
}

watch(open, (value) => {
  if (value) void load()
})
</script>

<template>
  <section class="evidence-block">
    <div class="row" style="justify-content: space-between; align-items: flex-start; gap: 12px">
      <div>
        <span class="eyebrow">证据</span>
        <h3>{{ rows.length }} 条关联知识</h3>
      </div>
      <button class="btn btn--sm" @click="open = true">
        <BookOpen :size="13" />管理证据
      </button>
    </div>
    <p v-if="!rows.length" class="muted" style="font-size: var(--text-xs)">
      还没有关联知识。证据确认后才算选题的写作依据。
    </p>
    <div v-else class="evidence-mini">
      <span
        v-for="row in rows.slice(0, 4)"
        :key="row.item_id"
        class="chip"
        :class="row.state === 'CONFIRMED' ? 'chip--ok' : row.state === 'REJECTED' ? 'chip--bad' : 'chip--warn'"
      >
        {{ row.item_title ?? '知识条目' }} · {{ relationLabel[row.relation] }}
      </span>
    </div>

    <InspectorDrawer
      :open="open"
      title="选题证据"
      subtitle="确认哪些知识真正支撑这条选题"
      :width="460"
      @close="open = false"
    >
      <div class="col gap-4">
        <div class="row" style="justify-content: space-between">
          <span class="muted" style="font-size: var(--text-xs)">
            已确认 {{ grouped.confirmed.length }} · 待确认 {{ grouped.pending.length }} · 否决 {{ grouped.rejected.length }}
          </span>
          <button class="btn btn--sm btn--primary" @click="openAdd"><Plus :size="13" />关联知识</button>
        </div>

        <AsyncStatePanel
          :loading="loading"
          :error="error"
          :empty="!rows.length"
          empty-title="还没有证据"
          empty-body="从知识库挑一条观点、事实或案例，确认后作为写作依据。"
          @retry="load"
        >
          <template #empty-action>
            <button class="btn btn--sm btn--primary" @click="openAdd">关联第一条知识</button>
          </template>
          <div class="col gap-3">
            <article
              v-for="row in rows"
              :key="row.item_id"
              class="evidence-row"
              :class="{ 'is-muted': row.state === 'REJECTED' }"
            >
              <div class="row gap-2" style="flex-wrap: wrap">
                <span class="chip chip--plain">{{ relationLabel[row.relation] }}</span>
                <span
                  class="chip"
                  :class="row.state === 'CONFIRMED' ? 'chip--ok' : row.state === 'REJECTED' ? 'chip--bad' : 'chip--warn'"
                >
                  {{ stateLabel[row.state] }}
                </span>
                <span class="chip chip--plain">{{ row.item_library }}</span>
                <span v-if="row.source_grade" class="chip chip--plain">{{ row.source_grade }}</span>
              </div>
              <strong>{{ row.item_title ?? '未命名知识' }}</strong>
              <blockquote v-if="row.quote">{{ row.quote }}</blockquote>
              <p v-if="row.note" class="muted">{{ row.note }}</p>
              <div class="row gap-2">
                <button class="btn btn--sm btn--ghost" :disabled="busyId === row.item_id" @click="setState(row, 'CONFIRMED')">
                  <Check :size="12" />确认
                </button>
                <button class="btn btn--sm btn--ghost" :disabled="busyId === row.item_id" @click="setState(row, 'REJECTED')">
                  <X :size="12" />否决
                </button>
                <button class="btn btn--sm btn--ghost" :disabled="busyId === row.item_id" @click="remove(row)">
                  <Trash2 :size="12" />移除
                </button>
              </div>
            </article>
          </div>
        </AsyncStatePanel>
      </div>
    </InspectorDrawer>

    <BaseModal
      :open="addOpen"
      title="关联知识"
      subtitle="搜索或浏览知识库，选择一条挂到这条选题上。"
      :width="620"
      @close="addOpen = false"
    >
      <div class="col gap-4">
        <div class="row gap-2">
          <input
            v-model="query"
            class="input grow"
            placeholder="搜知识标题、正文或引用…"
            @keydown.enter="search"
          />
          <button class="btn btn--sm" :disabled="searching" @click="search">
            <Search :size="13" />{{ searching ? '搜索中…' : '搜索' }}
          </button>
        </div>
        <div class="hit-list">
          <button
            v-for="hit in hits"
            :key="hit.item_id"
            class="hit-row"
            :class="{ 'is-on': addForm.item_id === hit.item_id }"
            @click="addForm.item_id = hit.item_id"
          >
            <span class="mono muted">{{ hit.library }}</span>
            <strong>{{ hit.title ?? '未命名知识' }}</strong>
            <p>{{ hit.excerpt }}</p>
          </button>
          <p v-if="!hits.length && !searching" class="muted" style="font-size: var(--text-xs)">
            没有匹配的知识条目。先到资产 → 知识里导入或整理资料。
          </p>
        </div>
        <div class="grid-2">
          <label class="field">
            <span class="field__label">关系</span>
            <select v-model="addForm.relation" class="input">
              <option v-for="(label, value) in relationLabel" :key="value" :value="value">{{ label }}</option>
            </select>
          </label>
          <label class="field">
            <span class="field__label">权重 0–1</span>
            <input v-model.number="addForm.weight" class="input" type="number" min="0" max="1" step="0.1" />
          </label>
        </div>
        <label class="field">
          <span class="field__label">备注</span>
          <textarea v-model="addForm.note" class="textarea" rows="3" placeholder="这条知识为什么支撑/反证选题？" />
        </label>
      </div>
      <template #footer>
        <button class="btn" @click="addOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="addBusy || !addForm.item_id" @click="add">
          {{ addBusy ? '关联中…' : '关联到选题' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>

<style scoped>
.evidence-block { display: grid; gap: 10px; }
.evidence-block h3 { margin: 3px 0 0; font-family: var(--font-display); font-size: var(--text-md); }
.evidence-mini { display: flex; flex-wrap: wrap; gap: 6px; }
.evidence-row { padding: 12px; border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); display: grid; gap: 8px; }
.evidence-row.is-muted { opacity: 0.58; }
.evidence-row strong { font-size: var(--text-sm); }
.evidence-row blockquote { margin: 0; padding-left: 10px; border-left: 2px solid var(--accent-line); color: var(--ink-2); font-size: var(--text-xs); line-height: 1.7; }
.evidence-row p { margin: 0; font-size: var(--text-xs); }
.hit-list { display: grid; gap: 6px; max-height: 300px; overflow: auto; }
.hit-row { text-align: left; padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); display: grid; gap: 4px; }
.hit-row:hover, .hit-row.is-on { border-color: var(--accent); background: var(--accent-soft); }
.hit-row strong { font-size: var(--text-sm); }
.hit-row p { margin: 0; color: var(--muted); font-size: var(--text-xs); line-height: 1.6; }
</style>
