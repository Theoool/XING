<script setup lang="ts">
import { Check, Loader2, Plus, Scale, X } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'

import { createDecision, getDecision, listDecisions, reviewDecision, type Decision } from '@/api/operations'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import EmptyState from '@/components/EmptyState.vue'
import StatusChip from '@/components/StatusChip.vue'
import { fullDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const rows = ref<Decision[]>([])
const selected = ref<Decision | null>(null)
const loading = ref(true)
const busy = ref('')
const createOpen = ref(false)
const form = ref({ decision_type: 'TOPIC_SELECTION', selected_option: '', rationale: '', score: 0.8, traces: '' })
const DECISION_TYPE_OPTIONS = [
  { value: 'TOPIC_SELECTION', label: '选题' },
  { value: 'ANGLE_SELECTION', label: '角度' },
  { value: 'CONTENT_DIRECTION', label: '内容方向' },
  { value: 'PUBLISHING', label: '发布' },
  { value: 'STRATEGY', label: '战略' },
]

const canWrite = computed(() => app.currentWorkspace?.permissions?.includes('content:write') || app.currentWorkspace?.role === 'OWNER')
const canApprove = computed(() => app.currentWorkspace?.permissions?.includes('content:approve') || app.currentWorkspace?.role === 'OWNER')

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    rows.value = await listDecisions(wsId, { limit: 100 }).catch(() => [])
    if (!selected.value && rows.value[0]) await pick(rows.value[0])
  } finally { loading.value = false }
}

async function pick(row: Decision) {
  selected.value = await getDecision(app.currentWorkspaceId, row.id).catch(() => row)
}

async function review(approve: boolean) {
  if (!selected.value) return
  const comment = await app.prompt({
    title: approve ? '批准决策' : '否决决策',
    body: approve ? '可以留一句批准备注（可选）。' : '写下否决原因，方便之后回看为什么。',
    placeholder: approve ? '例如：与本周战略一致' : '例如：证据不足，等补充',
    confirmText: approve ? '批准' : '否决',
    multiline: true,
  })
  if (comment === null) return
  busy.value = approve ? 'approve' : 'reject'
  try {
    selected.value = await reviewDecision(
      app.currentWorkspaceId,
      selected.value.id,
      approve,
      comment.trim() || undefined,
    )
    await load(); app.toast(approve ? '已批准' : '已否决', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '操作失败', 'bad') }
  finally { busy.value = '' }
}

async function createNew() {
  if (!form.value.selected_option.trim()) return
  busy.value = 'create'
  try {
    let traces: Record<string, unknown>[] = []
    if (form.value.traces.trim()) {
      const parsed = JSON.parse(form.value.traces)
      if (!Array.isArray(parsed)) throw new Error('traces 必须是数组')
      traces = parsed
    }
    const created = await createDecision(app.currentWorkspaceId, {
      decision_type: form.value.decision_type,
      selected_option: form.value.selected_option.trim(),
      rationale: form.value.rationale.trim() || undefined,
      score: Number(form.value.score),
      traces,
    })
    createOpen.value = false
    form.value = { decision_type: 'TOPIC_SELECTION', selected_option: '', rationale: '', score: 0.8, traces: '' }
    await load(); await pick(created)
    app.toast('决策已记录', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '记录失败', 'bad') }
  finally { busy.value = '' }
}

onMounted(load)
</script>

<template>
  <div class="ops-layout">
    <aside class="card ops-list">
      <div class="row" style="padding: var(--s3)"><span class="section__title">决策记录</span><span class="spacer" /><button class="btn btn--sm btn--secondary" :disabled="!canWrite" @click="createOpen = true"><Plus :size="13" />记录</button></div>
      <div v-if="loading" class="col gap-2" style="padding: var(--s2-5)"><div v-for="i in 4" :key="i" class="skeleton" style="height: 54px" /></div>
      <EmptyState v-else-if="!rows.length" title="还没有决策" body="选题、角度、发布方向都可以留下为什么。"><template #icon><Scale :size="18" /></template></EmptyState>
      <button v-for="d in rows" v-else :key="d.id" class="decision-row" :class="{ 'is-on': selected?.id === d.id }" @click="pick(d)">
        <div class="row gap-2"><strong class="truncate">{{ d.selected_option || d.decision_type }}</strong><span class="spacer" /><StatusChip :status="d.status" /></div>
        <span class="mono muted">{{ d.decision_type }} · {{ fullDate(d.created_at) }}</span>
      </button>
    </aside>

    <section class="card ops-detail">
      <template v-if="selected">
        <div class="row gap-2"><span class="eyebrow">决策详情</span><span class="spacer" /><span class="chip chip--plain">{{ selected.decision_type }}</span><StatusChip :status="selected.status" /></div>
        <h2 class="display" style="font-size: var(--text-title); margin-top: var(--s2)">{{ selected.selected_option || '未记录选项' }}</h2>
        <p class="muted" style="font-size: var(--text-body-sm); line-height: 1.7; margin-top: var(--s2-5)">{{ selected.rationale || '没有记录理由' }}</p>
        <div class="decision-meta">
          <div><span class="mono">{{ selected.score == null ? '—' : Math.round(selected.score * 100) }}</span><em>评分</em></div>
          <div><span class="mono">{{ (selected.strategy_version_id ?? '').slice(0, 8) }}</span><em>战略版本</em></div>
          <div><span class="mono">{{ fullDate(selected.created_at) }}</span><em>记录时间</em></div>
        </div>
        <div class="row gap-2" style="margin-top: var(--s3)">
          <button v-if="selected.status !== 'APPROVED'" class="btn btn--sm btn--primary" :disabled="!canApprove || busy === 'approve'" @click="review(true)"><Check :size="13" />批准</button>
          <button v-if="selected.status !== 'REJECTED'" class="btn btn--sm" :disabled="!canApprove || busy === 'reject'" @click="review(false)"><X :size="13" />否决</button>
        </div>
        <div class="section" style="margin-top: var(--s5)">
          <div class="section__head"><span class="section__title">证据与轨迹</span><span class="mono muted">{{ selected.traces.length }}</span></div>
          <pre v-if="selected.traces.length" class="trace-pre">{{ JSON.stringify(selected.traces, null, 2) }}</pre>
          <p v-else class="muted" style="font-size: var(--text-caption)">没有附加轨迹</p>
        </div>
      </template>
      <EmptyState v-else title="选一条决策" body="左侧点开查看理由与证据。"><template #icon><Scale :size="18" /></template></EmptyState>
    </section>

    <BaseModal :open="createOpen" title="记录决策" subtitle="决策会绑定当前生效战略版本。" :width="620" @close="createOpen = false">
      <div class="col gap-4">
        <div class="grid-2">
          <div class="field"><label class="field__label">类型</label><BaseSelect v-model="form.decision_type" :options="DECISION_TYPE_OPTIONS" /></div>
          <div class="field"><label class="field__label">评分（0–1）</label><input v-model.number="form.score" class="input" type="number" min="0" max="1" step="0.01" /></div>
        </div>
        <div class="field"><label class="field__label">选定选项</label><input v-model="form.selected_option" class="input" /></div>
        <div class="field"><label class="field__label">理由</label><textarea v-model="form.rationale" class="textarea" rows="4" /></div>
        <div class="field"><label class="field__label">轨迹 JSON<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（可选，数组）</em></label><textarea v-model="form.traces" class="textarea mono" rows="5" placeholder='[{"trace_type":"EVIDENCE","data":{"quote":"..."}}]' /></div>
      </div>
      <template #footer><button class="btn" @click="createOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'create' || !form.selected_option.trim()" @click="createNew"><Loader2 v-if="busy === 'create'" :size="14" class="spin" />记录</button></template>
    </BaseModal>
  </div>
</template>

<style scoped>
.ops-layout { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: var(--s4); min-height: 620px; }
.ops-list, .ops-detail { min-height: 0; overflow: auto; }
@container viewport (width < 960px) { .ops-list { max-height: 280px; border-bottom: 1px solid var(--rule); } }
.decision-row { display: flex; flex-direction: column; gap: var(--s1-5); width: 100%; padding: var(--s3) var(--s3); border: 0; border-top: 1px solid var(--line); text-align: left; background: transparent; cursor: pointer; }
.decision-row:hover, .decision-row.is-on { background: var(--surface-2); }
.ops-detail { padding: var(--s5); }
.decision-meta { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 120px), 1fr)); gap: var(--s2-5); margin-top: var(--s5); }
.decision-meta > div { padding: var(--s3); border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface-2); }
.decision-meta span { display: block; font-size: var(--text-body-sm); }
.decision-meta em { display: block; margin-top: var(--s1); font-style: normal; font-size: var(--text-label); color: var(--muted); }
.trace-pre { white-space: pre-wrap; font-family: var(--font-mono); font-size: var(--text-label); line-height: 1.6; color: var(--ink-2); background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--r-sm); padding: var(--s3); max-height: 360px; overflow: auto; }
@container viewport (width < 960px) { .ops-layout { grid-template-columns: 1fr; } }
</style>
