<script setup lang="ts">
import { Check, Loader2, Plus, Rocket, Save } from 'lucide-vue-next'
import { computed, onMounted, ref } from 'vue'

import {
  activateStrategy,
  addStrategyVersion,
  createStrategy,
  getActiveStrategy,
  listStrategies,
  listStrategyVersions,
  renameStrategy,
  type Strategy,
  type StrategyVersion,
} from '@/api/operations'
import BaseModal from '@/components/BaseModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import { fullDate } from '@/lib/format'
import { mergeStrategyForm, summarizeStrategy, type StrategyConfig } from '@/lib/strategyConfig'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const strategies = ref<Strategy[]>([])
const active = ref<Strategy | null>(null)
const selected = ref<Strategy | null>(null)
const versions = ref<StrategyVersion[]>([])
const loading = ref(true)
const busy = ref('')
const createOpen = ref(false)
const versionOpen = ref(false)
const renameOpen = ref(false)
const form = ref({ name: '', positioning: '', directions: '', audience: '', raw: '', summary: '' })
const editingBase = ref<StrategyConfig | null>(null)
const renameValue = ref('')

const canWrite = computed(() => app.currentWorkspace?.permissions?.includes('strategy:write') || app.currentWorkspace?.role === 'OWNER')
const selectedSummary = computed(() => {
  const config = selected.value?.current_version?.strategy_config
  return config ? summarizeStrategy(config as StrategyConfig) : { positioning: '', directions: [], audience: [] }
})

function configFromForm(base: StrategyConfig | null) {
  if (form.value.raw.trim()) {
    const parsed = JSON.parse(form.value.raw)
    if (typeof parsed !== 'object' || Array.isArray(parsed) || parsed === null) throw new Error('战略配置必须是 JSON 对象')
    return parsed as StrategyConfig
  }
  return mergeStrategyForm(base, form.value)
}

function fillForm(config: StrategyConfig) {
  const summary = summarizeStrategy(config)
  form.value = {
    name: '',
    positioning: summary.positioning,
    directions: summary.directions.join('，'),
    audience: summary.audience.join('，'),
    raw: '',
    summary: '',
  }
}

async function load() {
  const wsId = app.currentWorkspaceId
  if (!wsId) { loading.value = false; return }
  loading.value = true
  try {
    const [list, current] = await Promise.all([listStrategies(wsId).catch(() => []), getActiveStrategy(wsId).catch(() => null)])
    strategies.value = list
    active.value = current
    selected.value = current ?? list[0] ?? null
    if (selected.value) versions.value = await listStrategyVersions(wsId, selected.value.id).catch(() => [])
  } finally { loading.value = false }
}

async function pick(s: Strategy) {
  selected.value = s
  versions.value = await listStrategyVersions(app.currentWorkspaceId, s.id).catch(() => [])
}

function openCreate() { editingBase.value = null; fillForm({}); form.value.name = ''; createOpen.value = true }

async function create() {
  if (!form.value.name.trim()) return
  busy.value = 'create'
  try {
    const s = await createStrategy(app.currentWorkspaceId, { name: form.value.name.trim(), strategy_config: configFromForm(null), change_summary: '创建战略' })
    createOpen.value = false
    await load(); selected.value = s
    app.toast('战略已创建', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '创建失败', 'bad') }
  finally { busy.value = '' }
}

function openVersion() {
  if (!selected.value) return
  editingBase.value = (selected.value.current_version?.strategy_config ?? {}) as StrategyConfig
  fillForm(editingBase.value)
  versionOpen.value = true
}

async function addVersion() {
  if (!selected.value) return
  busy.value = 'version'
  try {
    selected.value = await addStrategyVersion(app.currentWorkspaceId, selected.value.id, { strategy_config: configFromForm(editingBase.value), change_summary: form.value.summary || undefined })
    versionOpen.value = false
    await load()
    app.toast('新版本已创建', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '创建版本失败', 'bad') }
  finally { busy.value = '' }
}

async function activate() {
  if (!selected.value) return
  busy.value = 'activate'
  try {
    selected.value = await activateStrategy(app.currentWorkspaceId, selected.value.id)
    await load()
    app.toast('战略已激活', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '激活失败', 'bad') }
  finally { busy.value = '' }
}

function openRename() { if (!selected.value) return; renameValue.value = selected.value.name; renameOpen.value = true }
async function doRename() {
  if (!selected.value || !renameValue.value.trim()) return
  try {
    selected.value = await renameStrategy(app.currentWorkspaceId, selected.value.id, renameValue.value.trim())
    renameOpen.value = false; await load(); app.toast('已改名', 'ok')
  } catch (e) { app.toast(e instanceof Error ? e.message : '改名失败', 'bad') }
}

onMounted(load)
</script>

<template>
  <div class="ops-layout">
    <aside class="card ops-list">
      <div class="row" style="padding: var(--s3)"><span class="section__title">战略列表</span><span class="spacer" /><button class="btn btn--sm btn--secondary" :disabled="!canWrite" @click="openCreate"><Plus :size="13" />新建</button></div>
      <div v-if="loading" class="col gap-2" style="padding: var(--s2-5)"><div v-for="i in 4" :key="i" class="skeleton" style="height: 54px" /></div>
      <EmptyState v-else-if="!strategies.length" title="还没有战略" body="先建一份，选题推荐和决策都会引用当前生效版本。"><template #icon><Rocket :size="18" /></template></EmptyState>
      <button v-for="s in strategies" v-else :key="s.id" class="strategy-row" :class="{ 'is-on': selected?.id === s.id }" @click="pick(s)">
        <div class="row gap-2"><strong>{{ s.name }}</strong><span class="spacer" /><span class="chip" :class="s.status === 'ACTIVE' ? 'chip--ok' : 'chip--plain'">{{ s.status === 'ACTIVE' ? '生效中' : '已停用' }}</span></div>
        <span class="mono muted">v{{ s.current_version_number }} · {{ fullDate(s.updated_at) }}</span>
      </button>
    </aside>

    <section class="card ops-detail">
      <template v-if="selected">
        <div class="row gap-2"><span class="eyebrow">当前战略</span><span class="spacer" /><span class="chip chip--plain">v{{ selected.current_version_number }}</span><span class="chip" :class="selected.status === 'ACTIVE' ? 'chip--ok' : 'chip--warn'">{{ selected.status === 'ACTIVE' ? '生效中' : '已停用' }}</span></div>
        <h2 class="display" style="font-size: var(--text-title); margin-top: var(--s2)">{{ selected.name }}</h2>
        <div class="row gap-2" style="margin-top: var(--s3)">
          <button class="btn btn--sm" :disabled="!canWrite" @click="openRename">改名</button>
          <button class="btn btn--sm" :disabled="!canWrite" @click="openVersion"><Plus :size="13" />新增版本</button>
          <button class="btn btn--sm btn--primary" :disabled="!canWrite || selected.status === 'ACTIVE' || busy === 'activate'" @click="activate"><Loader2 v-if="busy === 'activate'" :size="13" class="spin" /><Check v-else :size="13" />激活</button>
        </div>
        <div class="config-grid">
          <div><span class="config-k">定位</span><span class="config-v">{{ selectedSummary.positioning || '—' }}</span></div>
          <div><span class="config-k">内容方向</span><span class="config-v">{{ selectedSummary.directions.length ? selectedSummary.directions.join(' · ') : '—' }}</span></div>
          <div><span class="config-k">目标受众</span><span class="config-v">{{ selectedSummary.audience.length ? selectedSummary.audience.join(' · ') : '—' }}</span></div>
        </div>
        <div class="section" style="margin-top: var(--s5)">
          <div class="section__head"><span class="section__title">版本历史</span><span class="mono muted">{{ versions.length }}</span></div>
          <div v-for="v in versions" :key="v.id" class="version-row"><span class="mono">v{{ v.version_number }}</span><span class="grow">{{ v.change_summary || '无变更说明' }}</span><span v-if="v.is_current" class="chip chip--ok">当前</span><span class="mono muted">{{ fullDate(v.created_at) }}</span></div>
        </div>
      </template>
      <EmptyState v-else title="选一份战略" body="左侧选择或新建战略。"><template #icon><Rocket :size="18" /></template></EmptyState>
    </section>

    <BaseModal :open="createOpen" title="新建战略" subtitle="创建后手动激活。" :width="620" @close="createOpen = false">
      <div class="col gap-4">
        <div class="field"><label class="field__label">名称</label><input v-model="form.name" class="input" placeholder="例如：v0.2 AI 采用率方向" /></div>
        <div class="grid-2"><div class="field"><label class="field__label">定位</label><input v-model="form.positioning" class="input" placeholder="面向谁、提供什么判断" /></div><div class="field"><label class="field__label">目标受众</label><input v-model="form.audience" class="input" placeholder="产品负责人，独立开发者" /></div></div>
        <div class="field"><label class="field__label">内容方向</label><input v-model="form.directions" class="input" placeholder="AI 采用率，可撤销性，内容系统" /></div>
        <div class="field"><label class="field__label">高级 JSON<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（填了会覆盖上面的字段）</em></label><textarea v-model="form.raw" class="textarea mono" rows="6" placeholder='{"positioning":"...","content_directions":["..."],"target_audience":["..."]}' /></div>
      </div>
      <template #footer><button class="btn" @click="createOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'create' || !form.name.trim()" @click="create">创建</button></template>
    </BaseModal>

    <BaseModal :open="versionOpen" title="新增战略版本" subtitle="旧版本会保留，新版本需要手动激活。" :width="620" @close="versionOpen = false">
      <div class="col gap-4">
        <div class="grid-2"><div class="field"><label class="field__label">定位</label><input v-model="form.positioning" class="input" /></div><div class="field"><label class="field__label">目标受众</label><input v-model="form.audience" class="input" /></div></div>
        <div class="field"><label class="field__label">内容方向</label><input v-model="form.directions" class="input" /></div>
        <div class="field"><label class="field__label">变更说明</label><input v-model="form.summary" class="input" placeholder="为什么改？" /></div>
        <div class="field"><label class="field__label">高级 JSON<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（填了会覆盖上面的字段）</em></label><textarea v-model="form.raw" class="textarea mono" rows="6" /></div>
      </div>
      <template #footer><button class="btn" @click="versionOpen = false">取消</button><button class="btn btn--primary" :disabled="busy === 'version'" @click="addVersion"><Save :size="14" />保存版本</button></template>
    </BaseModal>

    <BaseModal :open="renameOpen" title="战略改名" :width="440" @close="renameOpen = false"><input v-model="renameValue" class="input" /><template #footer><button class="btn" @click="renameOpen = false">取消</button><button class="btn btn--primary" @click="doRename">保存</button></template></BaseModal>
  </div>
</template>

<style scoped>
.ops-layout { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: var(--s4); min-height: 620px; }
.ops-list, .ops-detail { min-height: 0; overflow: auto; }
@container viewport (width < 960px) { .ops-list { max-height: 280px; border-bottom: 1px solid var(--rule); } }
.strategy-row { display: flex; flex-direction: column; gap: var(--s1-5); width: 100%; padding: var(--s3) var(--s3); border: 0; border-top: 1px solid var(--line); text-align: left; background: transparent; cursor: pointer; }
.strategy-row:hover, .strategy-row.is-on { background: var(--surface-2); }
.ops-detail { padding: var(--s5); }
.config-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 150px), 1fr)); gap: var(--s2-5); margin-top: var(--s5); }
.config-grid > div { padding: var(--s3); border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--surface-2); }
.config-k { display: block; font-size: var(--text-label); color: var(--muted); }
.config-v { display: block; margin-top: var(--s1-5); font-size: var(--text-body-sm); line-height: 1.55; color: var(--ink-2); }
.version-row { display: flex; align-items: center; gap: var(--s2-5); padding: var(--s2-5) 0; border-bottom: 1px solid var(--line); font-size: var(--text-caption); }
@container viewport (width < 960px) { .ops-layout { grid-template-columns: 1fr; } }
</style>
