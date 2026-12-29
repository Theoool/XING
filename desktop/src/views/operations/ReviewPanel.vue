<script setup lang="ts">
import { Check, FileText, Loader2, Plus, RefreshCw, Sparkles, X } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'

import { waitForTask } from '@/api'
import {
  addContentVersion,
  approveContent,
  createContent,
  getContent,
  humanizeContent,
  listApprovals,
  listContents,
  listContentVersions,
  rejectContent,
  reviseContent,
  type Approval,
  type ContentItem,
  type ContentVersion,
} from '@/api/operations'
import BaseModal from '@/components/BaseModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import StatusChip from '@/components/StatusChip.vue'
import { fullDate, relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const rows = ref<ContentItem[]>([])
const selected = ref<ContentItem | null>(null)
const versions = ref<ContentVersion[]>([])
const approvals = ref<Approval[]>([])
const loading = ref(true)
const busy = ref('')
const filter = ref<'PENDING' | 'ALL'>('PENDING')
const createOpen = ref(false)
const reviseOpen = ref(false) 
const humanizeOpen = ref(false)
const createForm = ref({ title: '', body: '' })
const reviseInstruction = ref('')
const humanizeInstruction = ref('')
const versionBody = ref('')
const versionSummary = ref('')

const canApprove = computed(() => app.currentWorkspace?.permissions?.includes('content:approve') || app.currentWorkspace?.role === 'OWNER')
const canWrite = computed(() => app.currentWorkspace?.permissions?.includes('content:write') || app.currentWorkspace?.role === 'OWNER')

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    rows.value = await listContents(wsId, { status: filter.value === 'PENDING' ? 'REVIEW' : undefined, limit: 100 }).catch(() => [])
    if (!selected.value && rows.value[0]) await pick(rows.value[0])
    else if (selected.value) await pick(selected.value)
  } finally { loading.value = false }
}

async function pick(row: ContentItem) {
  const wsId = app.currentWorkspaceId
  selected.value = await getContent(wsId, row.id).catch(() => row)
  versions.value = await listContentVersions(wsId, row.id).catch(() => [])
  approvals.value = await listApprovals(wsId, row.id).catch(() => [])
  versionBody.value = selected.value.current_version?.body ?? ''
  versionSummary.value = ''
}

async function doApprove() {
  if (!selected.value) return
  busy.value = 'approve'
  try {
    selected.value = await approveContent(app.currentWorkspaceId, selected.value.id)
    await load(); app.toast('已审核通过', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '审核失败', 'bad') }
  finally { busy.value = '' }
}

async function doReject() {
  if (!selected.value) return
  const comment = await app.prompt({
    title: '驳回稿件',
    body: '写下驳回原因（可选），作者会在修订里看到。',
    placeholder: '例如：第二节缺少数据支撑',
    confirmText: '驳回',
    multiline: true,
  })
  if (comment === null) return
  busy.value = 'reject'
  try {
    selected.value = await rejectContent(
      app.currentWorkspaceId,
      selected.value.id,
      comment.trim() || undefined,
    )
    await load(); app.toast('已驳回', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '驳回失败', 'bad') }
  finally { busy.value = '' }
}

async function doRevise() {
  if (!selected.value || !reviseInstruction.value.trim()) return
  busy.value = 'revise'
  try {
    const ref = await reviseContent(app.currentWorkspaceId, selected.value.id, {
      instruction: reviseInstruction.value.trim(),
      base_version: selected.value.current_version_number,
    })
    await waitForTask(app.currentWorkspaceId, ref.task_id, () => undefined, 1500, 180000)
    reviseOpen.value = false
    reviseInstruction.value = ''
    await load()
    app.toast('改写完成', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '改写失败', 'bad') }
  finally { busy.value = '' }
}

async function doHumanize() {
  if (!selected.value) return
  busy.value = 'humanize'
  try {
    const ref = await humanizeContent(app.currentWorkspaceId, selected.value.id, {
      instruction: humanizeInstruction.value.trim() || undefined,
    })
    const done = await waitForTask(app.currentWorkspaceId, ref.task_id, () => undefined, 1500, 180000)
    if (done.status !== 'SUCCEEDED') {
      throw new Error(done.error?.message ?? '去 AI 味任务失败')
    }
    humanizeOpen.value = false
    humanizeInstruction.value = ''
    await load()
    const output = done.output ?? {}
    const factCheck = output.fact_check
    if (output.changed === false) {
      app.toast('扫描完成，当前版本不需要改写', 'plain')
    } else if (
      factCheck &&
      typeof factCheck === 'object' &&
      (factCheck as { passed?: boolean }).passed === false
    ) {
      app.toast('新版本已生成，但事实校验存在冲突，请人工复核', 'bad')
    } else {
      app.toast('已生成更自然的版本，旧版保留', 'ok')
    }
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '去 AI 味失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function addVersion() {
  if (!selected.value || !versionBody.value.trim()) return
  busy.value = 'version'
  try {
    selected.value = await addContentVersion(app.currentWorkspaceId, selected.value.id, { body: versionBody.value, change_summary: versionSummary.value || '人工新增版本' })
    await pick(selected.value); app.toast('新版本已保存', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '保存失败', 'bad') }
  finally { busy.value = '' }
}

async function createNew() {
  if (!createForm.value.title.trim() || !createForm.value.body.trim()) return
  busy.value = 'create'
  try {
    const created = await createContent(app.currentWorkspaceId, {
      title: createForm.value.title.trim(),
      content_type: 'ARTICLE',
      body: createForm.value.body,
    })
    createOpen.value = false
    createForm.value = { title: '', body: '' }
    await load(); await pick(created)
    app.toast('内容已创建', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '创建失败', 'bad') }
  finally { busy.value = '' }
}

onMounted(load)
</script>

<template>
  <div class="ops-layout">
    <aside class="card ops-list">
      <div class="row" style="padding: var(--s3); gap: var(--s2)"><span class="section__title">内容</span><span class="spacer" /><button class="btn btn--sm btn--ghost" @click="filter = filter === 'PENDING' ? 'ALL' : 'PENDING'; load()">{{ filter === 'PENDING' ? '全部' : '待审' }}</button><button class="btn btn--sm btn--secondary" :disabled="!canWrite" @click="createOpen = true"><Plus :size="13" />新建</button></div>
      <div v-if="loading" class="col gap-2" style="padding: var(--s2-5)"><div v-for="i in 4" :key="i" class="skeleton" style="height: 54px" /></div>
      <EmptyState v-else-if="!rows.length" title="没有待审内容" body="切换“全部”或从创作台生成初稿。"><template #icon><FileText :size="18" /></template></EmptyState>
      <button v-for="row in rows" v-else :key="row.id" class="review-row" :class="{ 'is-on': selected?.id === row.id }" @click="pick(row)">
        <div class="row gap-2"><strong class="truncate">{{ row.title }}</strong><span class="spacer" /><StatusChip :status="row.status" /></div>
        <span class="mono muted">v{{ row.current_version_number }} · {{ relativeTime(row.updated_at) }}</span>
      </button>
    </aside>

    <section class="card ops-detail">
      <template v-if="selected">
        <div class="row gap-2"><span class="eyebrow">内容审核</span><span class="spacer" /><span class="chip chip--plain">v{{ selected.current_version_number }}</span><StatusChip :status="selected.status" /><span v-if="selected.pending_approval" class="chip chip--warn">待审批</span></div>
        <h2 class="display" style="font-size: var(--text-title); margin-top: var(--s2)">{{ selected.title }}</h2>
        <div class="row gap-2" style="margin-top: var(--s3)">
          <button v-if="selected.pending_approval" class="btn btn--sm btn--primary" :disabled="!canApprove || busy === 'approve'" @click="doApprove"><Check :size="13" />通过</button>
          <button v-if="selected.pending_approval" class="btn btn--sm" :disabled="!canApprove || busy === 'reject'" @click="doReject"><X :size="13" />驳回</button>
          <button class="btn btn--sm" :disabled="!canWrite" @click="reviseOpen = true">AI 改写</button>
          <button class="btn btn--sm" :disabled="!canWrite" @click="humanizeOpen = true"><Sparkles :size="13" />去 AI 味</button>
          <button class="btn btn--sm btn--ghost" @click="load"><RefreshCw :size="13" />刷新</button>
        </div>

        <div class="review-grid">
          <div class="review-body">
            <div class="section__head"><span class="section__title">当前版本</span><span class="mono muted">{{ selected.current_version?.title }}</span></div>
            <pre class="review-pre">{{ selected.current_version?.body || '暂无正文' }}</pre>
          </div>
          <aside class="review-side">
            <div class="section__head"><span class="section__title">审批历史</span></div>
            <div v-for="a in approvals" :key="a.id" class="version-row"><span class="chip chip--plain">{{ a.stage }}</span><span class="grow">{{ a.status }}</span><span class="mono muted">{{ fullDate(a.created_at) }}</span></div>
            <div v-if="!approvals.length" class="muted" style="font-size: var(--text-caption)">还没有审批记录</div>
            <div class="section__head" style="margin-top: var(--s5)"><span class="section__title">版本历史</span></div>
            <div v-for="v in versions" :key="v.id" class="version-row"><span class="mono">v{{ v.version_number }}</span><span class="grow">{{ v.change_summary || '无说明' }}</span><span class="mono muted">{{ fullDate(v.created_at) }}</span></div>
          </aside>
        </div>

        <div class="section" style="margin-top: var(--s5)">
          <div class="section__head"><span class="section__title">人工新增版本</span></div>
          <textarea v-model="versionBody" class="textarea mono" rows="5" />
          <div class="row gap-2" style="margin-top: var(--s2)"><input v-model="versionSummary" class="input grow" placeholder="变更说明" /><button class="btn btn--secondary btn--sm" :disabled="!canWrite || busy === 'version' || !versionBody.trim()" @click="addVersion">保存版本</button></div>
        </div>
      </template>
      <EmptyState v-else title="选一篇内容" body="左侧选择待审内容。"><template #icon><FileText :size="18" /></template></EmptyState>
    </section>

    <BaseModal :open="createOpen" title="新建内容" :width="620" @close="createOpen = false">
      <div class="col gap-4"><div class="field"><label class="field__label">标题</label><input v-model="createForm.title" class="input" /></div><div class="field"><label class="field__label">正文</label><textarea v-model="createForm.body" class="textarea" rows="10" /></div></div>
      <template #footer><button class="btn" @click="createOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'create'" @click="createNew">创建</button></template>
    </BaseModal>

    <BaseModal :open="reviseOpen" title="AI 改写" subtitle="生成新版本，旧版本保留。" :width="520" @close="reviseOpen = false">
      <textarea v-model="reviseInstruction" class="textarea" rows="5" placeholder="例如：把开头改得更具体，保留所有引用" />
      <template #footer><button class="btn" @click="reviseOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'revise' || !reviseInstruction.trim()" @click="doRevise"><Loader2 v-if="busy === 'revise'" :size="14" class="spin" />开始改写</button></template>
    </BaseModal>

    <BaseModal :open="humanizeOpen" title="去 AI 味" subtitle="扫描模板化表达，生成更自然的新版本；旧版本保留，不会自动发布。" :width="560" @close="humanizeOpen = false">
      <div class="col gap-4">
        <p class="muted" style="margin: 0; font-size: var(--text-caption); line-height: 1.7">
          会保留事实、数字、引用、语气和作者立场。结果以草稿版本保存，事实校验有冲突时会提示人工复核。
        </p>
        <div class="field">
          <label class="field__label">补充要求<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（可选）</em></label>
          <textarea v-model="humanizeInstruction" class="textarea" rows="4" maxlength="1000" placeholder="例如：更直接一些，保留所有数字和引用" />
        </div>
      </div>
      <template #footer><button class="btn" @click="humanizeOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'humanize'" @click="doHumanize"><Loader2 v-if="busy === 'humanize'" :size="14" class="spin" /><Sparkles v-else :size="14" />{{ busy === 'humanize' ? '处理中…' : '生成新版' }}</button></template>
    </BaseModal>
  </div>
</template>

<style scoped>
.ops-layout { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: var(--s4); min-height: 620px; }
.ops-list, .ops-detail { min-height: 0; overflow: auto; }
@container viewport (width < 960px) { .ops-list { max-height: 280px; border-bottom: 1px solid var(--rule); } }
.review-row { display: flex; flex-direction: column; gap: var(--s1-5); width: 100%; padding: var(--s3) var(--s3); border: 0; border-top: 1px solid var(--line); text-align: left; background: transparent; cursor: pointer; }
.review-row:hover, .review-row.is-on { background: var(--surface-2); }
.ops-detail { padding: var(--s5); }
.review-grid { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: var(--s4); margin-top: var(--s5); }
.review-body { min-width: 0; }
.review-pre { white-space: pre-wrap; font-family: var(--font-sans); font-size: var(--text-body-sm); line-height: 1.8; color: var(--ink-2); padding: var(--s3-5); border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface-2); max-height: 420px; overflow: auto; }
.review-side { border-left: 1px solid var(--line); padding-left: var(--s4); }
.version-row { display: flex; align-items: center; gap: var(--s2-5); padding: var(--s2) 0; border-bottom: 1px solid var(--line); font-size: var(--text-caption); }
@container viewport (width < 960px) { .ops-layout { grid-template-columns: 1fr; } .review-grid { grid-template-columns: 1fr; } }
</style>
