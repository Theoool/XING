<script setup lang="ts">
import { ArrowLeft, Check, FileText, Loader2, Search, Trash2 } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  deleteOriginal,
  getKnowledgeItem,
  listKnowledgeItems,
  listOriginals,
  searchKnowledge,
  updateKnowledgeItem,
  type KnowledgeItem,
  type KnowledgeItemBrief,
  type SearchHit,
} from '@/api/knowledge'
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
const loading = ref(true)
const busy = ref('')
const kindFilter = ref('')
const KIND_OPTIONS = [
  { value: 'OPINION', label: '观点' },
  { value: 'CASE', label: '案例' },
  { value: 'KNOWLEDGE', label: '知识' },
  { value: 'EXPERIENCE', label: '经验' },
  { value: 'PRODUCT', label: '产品' },
  { value: 'BRAND', label: '品牌' },
]
const kindFilterOptions = [{ value: '', label: '全部类型' }, ...KIND_OPTIONS]
const VISIBILITY_OPTIONS = [
  { value: 'PRIVATE', label: '私有' },
  { value: 'WORKSPACE', label: '工作区' },
  { value: 'PUBLIC', label: '公开' },
]
const onlyConfirmed = ref(false)
const q = ref('')
const hits = ref<SearchHit[]>([])
const editForm = ref({ kind: 'OPINION', title: '', body: '', visibility: 'PRIVATE', confirmed: false })
const originalsOpen = ref(false)

const canWrite = computed(() => app.currentWorkspace?.permissions?.includes('knowledge:write') || app.currentWorkspace?.role === 'OWNER')

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    const [list, orig] = await Promise.all([
      listKnowledgeItems(wsId, { kind: kindFilter.value || undefined, confirmed: onlyConfirmed.value || undefined, limit: 200 }).catch(() => []),
      listOriginals(wsId).catch(() => []),
    ])
    items.value = list
    originals.value = orig
    if (!selected.value && list[0]) await pick(list[0].id)
  } finally { loading.value = false }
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
    })
    await load()
    app.toast('知识条目已保存', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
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
      <PageHead eyebrow="资产库 / 知识" title="知识条目" sub="从文件解析出的原子、人工校订后的判断，以及原始文件归档。">
        <template #actions>
          <button class="btn btn--sm" @click="router.push('/library')"><ArrowLeft :size="13" />回资产库</button>
          <button class="btn btn--sm" @click="originalsOpen = true"><FileText :size="13" />原件 {{ originals.length }}</button>
        </template>
      </PageHead>

      <div class="knowledge-layout">
        <aside class="card knowledge-list">
          <div class="filters">
            <div class="search"><Search :size="13" /><input v-model="q" placeholder="检索知识库…" @keyup.enter="runSearch" /></div>
            <div class="row gap-2" style="margin-top: 8px">
              <BaseSelect v-model="kindFilter" :options="kindFilterOptions" style="flex: 1" @update:model-value="load()" />
              <label class="checkline" style="padding: 4px 7px"><input v-model="onlyConfirmed" type="checkbox" @change="load()" />已确认</label>
            </div>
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
          <EmptyState v-else-if="!items.length" title="还没有知识条目" body="导入文件并完成解析后，条目会出现在这里。"><template #icon><FileText :size="18" /></template></EmptyState>
          <button v-for="item in items" v-else :key="item.id" class="knowledge-row" :class="{ 'is-on': selected?.id === item.id }" @click="pick(item.id)">
            <div class="row gap-2"><span class="chip chip--plain">{{ item.kind }}</span><span v-if="item.confirmed_by_user" class="chip chip--ok">已确认</span><span class="spacer" /><span class="mono muted">{{ item.char_count }} 字</span></div>
            <strong class="truncate">{{ item.title || item.excerpt }}</strong>
            <span class="clamp-2 muted">{{ item.excerpt }}</span>
          </button>
        </aside>

        <section v-if="selected" class="card knowledge-detail">
          <div class="row gap-2"><span class="eyebrow">条目详情</span><span class="spacer" /><span class="mono muted">{{ fullDate(selected.created_at) }}</span></div>
          <div class="grid-2" style="margin-top: 12px">
            <div class="field"><label class="field__label">类型</label><BaseSelect v-model="editForm.kind" :options="KIND_OPTIONS" /></div>
            <div class="field"><label class="field__label">可见性</label><BaseSelect v-model="editForm.visibility" :options="VISIBILITY_OPTIONS" /></div>
          </div>
          <div class="field" style="margin-top: 10px"><label class="field__label">标题</label><input v-model="editForm.title" class="input" /></div>
          <div class="field" style="margin-top: 10px"><label class="field__label">正文</label><textarea v-model="editForm.body" class="textarea" rows="12" /></div>
          <div class="row gap-2" style="margin-top: 10px">
            <label class="checkline"><input v-model="editForm.confirmed" type="checkbox" />人工确认这条为真</label>
            <span class="spacer" />
            <button class="btn btn--primary" :disabled="!canWrite || busy === 'save'" @click="save"><Loader2 v-if="busy === 'save'" :size="14" class="spin" /><Check v-else :size="14" />保存</button>
          </div>
          <p v-if="selected.evidence_quote" class="quote-box">原文引用：「{{ selected.evidence_quote }}」</p>
        </section>
        <EmptyState v-else class="card" title="选一个知识条目" body="左侧点开查看正文、置信度和来源。"><template #icon><FileText :size="18" /></template></EmptyState>
      </div>
    </div>

    <BaseModal :open="originalsOpen" title="知识库原件" subtitle="预签名上传的原始文件；删除会连带删除解析条目与切片。" :width="700" @close="originalsOpen = false">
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
.knowledge-layout { display: grid; grid-template-columns: 340px minmax(0, 1fr); gap: var(--s4); min-height: 620px; }
.knowledge-list, .knowledge-detail { min-height: 0; overflow: auto; }
.filters { padding: 12px; border-bottom: 1px solid var(--line); }
.search { display: flex; align-items: center; gap: 7px; height: 30px; padding: 0 8px; border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface-2); }
.search input { flex: 1; border: 0; outline: 0; background: transparent; font-size: var(--text-xs); }
.search-hits { padding: 10px; border-bottom: 1px solid var(--line); background: var(--surface-2); }
.hit { display: flex; flex-direction: column; gap: 3px; width: 100%; text-align: left; padding: 8px 0; border: 0; border-bottom: 1px solid var(--line); background: transparent; cursor: pointer; }
.hit strong { font-size: var(--text-xs); }
.hit p { font-size: var(--text-2xs); line-height: 1.5; color: var(--muted); }
.knowledge-row { display: flex; flex-direction: column; gap: 4px; width: 100%; padding: 10px 12px; border: 0; border-top: 1px solid var(--line); text-align: left; background: transparent; cursor: pointer; }
.knowledge-row:hover, .knowledge-row.is-on { background: var(--surface-2); }
.knowledge-detail { padding: var(--s5); }
.quote-box { margin-top: var(--s5); padding: 10px 12px; border-left: 2px solid var(--accent); background: var(--surface-2); font-size: var(--text-xs); line-height: 1.7; color: var(--ink-2); }
.original-row { display: flex; align-items: center; gap: 9px; padding: 9px 10px; border: 1px solid var(--line); border-radius: var(--r-sm); }
.original-row strong { display: block; font-size: var(--text-xs); }
.original-row .mono { display: block; margin-top: 2px; font-size: var(--text-2xs); }
@media (max-width: 1100px) { .knowledge-layout { grid-template-columns: 1fr; } }
</style>
