<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { FileText, RefreshCw, Save } from 'lucide-vue-next'
import { useRouter } from 'vue-router'

import AsyncStatePanel from '@/components/AsyncStatePanel.vue'
import InspectorDrawer from '@/components/InspectorDrawer.vue'
import { errorMessage } from '@/api/client'
import {
  createCreativeBrief,
  enqueueDraft,
  fetchBriefForIdea,
  fetchDraftByAsset,
  selectIdea,
  updateBrief,
  waitForTask,
  type BriefRecord,
} from '@/api'
import type { Brief, Draft } from '@/api/types'

const props = defineProps<{
  workspaceId: string
  ideaId: string
  ideaTitle: string
  open: boolean
}>()
const emit = defineEmits<{ close: []; changed: [] }>()
const router = useRouter()

const loading = ref(false)
const busy = ref('')
const error = ref<string | null>(null)
const record = ref<BriefRecord | null>(null)
const brief = ref<Brief | null>(null)
const draft = ref<Draft | null>(null)

const form = ref({
  working_title: '',
  thesis: '',
  angle: '',
  audience: '',
  hook: '',
  cta: '',
  style: '',
  keywords: '',
  risks: '',
  evidence_gaps: '',
})

function fill(briefDoc: Brief) {
  brief.value = briefDoc
  form.value = {
    working_title: briefDoc.working_title ?? '',
    thesis: briefDoc.thesis ?? '',
    angle: briefDoc.angle ?? '',
    audience: briefDoc.audience ?? '',
    hook: briefDoc.hook ?? '',
    cta: briefDoc.cta ?? '',
    style: briefDoc.style ?? '',
    keywords: (briefDoc.keywords ?? []).join('、'),
    risks: (briefDoc.risks ?? []).join('\n'),
    evidence_gaps: (briefDoc.evidence_gaps ?? []).join('\n'),
  }
}

async function load() {
  if (!props.workspaceId || !props.ideaId) return
  loading.value = true
  error.value = null
  draft.value = null
  try {
    record.value = await fetchBriefForIdea(props.workspaceId, props.ideaId)
    if (record.value?.brief) fill(record.value.brief)
    else brief.value = null
    if (record.value?.content_id) {
      draft.value = await fetchDraftByAsset(props.workspaceId, record.value.content_id)
    }
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function generateBrief() {
  busy.value = 'brief'
  error.value = null
  try {
    await selectIdea(props.workspaceId, props.ideaId)
    const created = await createCreativeBrief(props.workspaceId, props.ideaId, 'ARTICLE')
    record.value = created
    fill(created.brief)
    emit('changed')
    if (created.conversation_id && created.brief_message_id) {
      await waitDraft(created)
    }
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = ''
  }
}

async function saveBrief() {
  if (!record.value) return
  busy.value = 'save'
  error.value = null
  try {
    const patch: Partial<Brief> & { change_summary?: string } = {
      working_title: form.value.working_title,
      thesis: form.value.thesis,
      angle: form.value.angle,
      audience: form.value.audience,
      hook: form.value.hook,
      cta: form.value.cta,
      style: form.value.style,
      keywords: form.value.keywords.split(/[、,，]/).map((x) => x.trim()).filter(Boolean),
      risks: form.value.risks.split('\n').map((x) => x.trim()).filter(Boolean),
      evidence_gaps: form.value.evidence_gaps.split('\n').map((x) => x.trim()).filter(Boolean),
      change_summary: '人工修订简报',
    }
    const updated = await updateBrief(props.workspaceId, props.ideaId, patch)
    record.value = updated
    fill(updated.brief)
    emit('changed')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = ''
  }
}

async function waitDraft(source: BriefRecord) {
  if (!source.conversation_id || !source.brief_message_id) return
  const ref = await enqueueDraft(props.workspaceId, source.conversation_id, {
    brief_message_id: source.brief_message_id,
    content_type: 'ARTICLE',
    title: source.brief.working_title,
  })
  await waitForTask(props.workspaceId, ref.task_id, () => undefined, 1500, 240_000)
  record.value = await fetchBriefForIdea(props.workspaceId, props.ideaId)
  if (record.value?.content_id) {
    draft.value = await fetchDraftByAsset(props.workspaceId, record.value.content_id)
  }
  emit('changed')
}

async function regenerateDraft() {
  if (!record.value) return
  busy.value = 'draft'
  error.value = null
  try {
    await waitDraft(record.value)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = ''
  }
}

const stale = computed(() => !!record.value?.draft_is_stale)
const hasBrief = computed(() => !!record.value)

watch(
  () => [props.open, props.ideaId],
  ([open]) => {
    if (open) void load()
  },
  { immediate: true },
)
</script>

<template>
  <InspectorDrawer
    :open="open"
    :title="ideaTitle || '创意简报'"
    subtitle="简报 → 初稿"
    :width="520"
    @close="emit('close')"
  >
    <AsyncStatePanel :loading="loading" :error="error" :empty="false" @retry="load">
      <div v-if="!hasBrief" class="brief-empty">
        <FileText :size="26" />
        <h3>这条创意还没有简报</h3>
        <p>生成简报会整理证据和缺口，并开始写初稿。</p>
        <button class="btn btn--primary" :disabled="busy === 'brief'" @click="generateBrief">
          {{ busy === 'brief' ? '生成中…' : '生成简报并写初稿' }}
        </button>
      </div>

      <div v-else class="col gap-4">
        <div class="row gap-2" style="flex-wrap: wrap">
          <span class="chip chip--info">v{{ record?.version ?? 1 }}</span>
          <span v-if="stale" class="chip chip--warn">初稿基于旧版简报</span>
        </div>

        <label class="field">
          <span class="field__label">工作标题</span>
          <input v-model="form.working_title" class="input" />
        </label>
        <label class="field">
          <span class="field__label">一句话命题</span>
          <textarea v-model="form.thesis" class="textarea" rows="2" />
        </label>
        <div class="grid-2">
          <label class="field"><span class="field__label">角度</span><textarea v-model="form.angle" class="textarea" rows="2" /></label>
          <label class="field"><span class="field__label">受众</span><textarea v-model="form.audience" class="textarea" rows="2" /></label>
        </div>
        <div class="grid-2">
          <label class="field"><span class="field__label">开头钩子</span><textarea v-model="form.hook" class="textarea" rows="2" /></label>
          <label class="field"><span class="field__label">结尾行动</span><textarea v-model="form.cta" class="textarea" rows="2" /></label>
        </div>
        <label class="field"><span class="field__label">关键词（顿号分隔）</span><input v-model="form.keywords" class="input" /></label>
        <label class="field"><span class="field__label">风格</span><input v-model="form.style" class="input" /></label>
        <label class="field"><span class="field__label">风险（每行一条）</span><textarea v-model="form.risks" class="textarea" rows="2" /></label>
        <label class="field"><span class="field__label">证据缺口（每行一条）</span><textarea v-model="form.evidence_gaps" class="textarea" rows="2" /></label>

        <div class="row gap-2">
          <button class="btn btn--primary" :disabled="busy === 'save'" @click="saveBrief">
            <Save :size="13" />{{ busy === 'save' ? '保存中…' : '保存简报' }}
          </button>
          <button class="btn" :disabled="busy === 'draft'" @click="regenerateDraft">
            <RefreshCw :size="13" />{{ busy === 'draft' ? '写作中…' : '按当前简报重写初稿' }}
          </button>
        </div>

        <div class="draft-box">
          <div class="row" style="justify-content: space-between">
            <div>
              <span class="eyebrow">初稿</span>
              <h3>{{ draft?.title ?? '还没有初稿' }}</h3>
            </div>
            <span v-if="draft" class="mono muted">{{ draft.chars }} 字</span>
          </div>
          <p v-if="!draft" class="muted">初稿完成后会保存到资产库，可以继续编辑。</p>
          <template v-else>
            <p class="draft-preview">{{ draft.body.slice(0, 900) }}{{ draft.body.length > 900 ? '…' : '' }}</p>
            <button class="btn btn--sm" @click="router.push(`/library/${draft.asset_id}`)">打开资产继续编辑</button>
          </template>
        </div>
      </div>
    </AsyncStatePanel>
  </InspectorDrawer>
</template>

<style scoped>
.brief-empty { display: grid; gap: var(--s2-5); place-items: start; padding: var(--s2) 0; }
.brief-empty h3 { margin: 0; font-family: var(--font-display); }
.brief-empty p { margin: 0; color: var(--muted); font-size: var(--text-caption); line-height: 1.7; }
.grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s2-5); }
.draft-box { display: grid; gap: var(--s2-5); padding-top: var(--s3-5); border-top: 1px solid var(--line); }
.draft-box h3 { margin: var(--s1) 0 0; font-family: var(--font-display); font-size: var(--text-lead); }
.draft-preview { margin: 0; white-space: pre-wrap; line-height: 1.8; color: var(--ink-2); font-size: var(--text-body-sm); max-height: 260px; overflow: auto; }
</style>
