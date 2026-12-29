<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref, watch } from 'vue'

import { waitForTask } from '@/api'
import { queryKeys } from '@/api/queryKeys'
import {
  addVoiceFeedback,
  evaluateVoice,
  getVoice,
  getVoicePreview,
  listVoiceFeedback,
  patchVoiceRules,
  rebuildVoice,
  resolveVoiceFeedback,
  type VoiceEvaluateResult,
  type VoiceFeedbackEvent,
  type VoiceProfile,
} from '@/api/voice'
import BaseModal from '@/components/BaseModal.vue'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ open: boolean; workspaceId: string }>()
const emit = defineEmits<{ close: []; updated: [] }>()

const app = useAppStore()
const queryClient = useQueryClient()
const busy = ref('')
const evalText = ref('')
const evalResult = ref<VoiceEvaluateResult | null>(null)
const fbBefore = ref('')
const fbAfter = ref('')
const form = ref({
  tone: '',
  habits: '',
  banned: '',
  avoidPatterns: '',
  locks: { tone: false, habits: false, banned: false, avoid_patterns: false },
})

const detailQuery = useQuery({
  queryKey: computed(() => queryKeys.voice.detail(props.workspaceId)),
  queryFn: () => getVoice(props.workspaceId, { kind: 'BODY', content_type: 'GENERAL' }),
  enabled: computed(() => props.open && !!props.workspaceId),
})
const previewQuery = useQuery({
  queryKey: computed(() => queryKeys.voice.preview(props.workspaceId)),
  queryFn: () => getVoicePreview(props.workspaceId, { kind: 'BODY', content_type: 'GENERAL' }),
  enabled: computed(() => props.open && !!props.workspaceId),
})
const feedbackQuery = useQuery({
  queryKey: computed(() => queryKeys.voice.feedback(props.workspaceId)),
  queryFn: () => listVoiceFeedback(props.workspaceId, 'PENDING', 20),
  enabled: computed(() => props.open && !!props.workspaceId),
})
const voice = computed<VoiceProfile | null>(() => detailQuery.data.value ?? null)
const preview = computed(() => previewQuery.data.value?.text ?? '')
const feedback = computed<VoiceFeedbackEvent[]>(() => feedbackQuery.data.value ?? [])
const loading = computed(
  () => detailQuery.isLoading.value || previewQuery.isLoading.value || feedbackQuery.isLoading.value,
)

const evalVerdictText = computed(() => {
  const verdict = evalResult.value?.verdict
  if (verdict === 'IN_ENVELOPE') return '在包络内（像你）'
  if (verdict === 'DRIFTED') return '漂移（不像你）'
  if (verdict === 'UNKNOWN') return '样本不足，判不了'
  return verdict ?? ''
})

const evalVerdictClass = computed(() => ({
  'chip--ok': evalResult.value?.verdict === 'IN_ENVELOPE',
  'chip--warn': evalResult.value?.verdict === 'DRIFTED',
  'chip--plain': evalResult.value?.verdict === 'UNKNOWN',
}))

async function runEvaluate() {
  if (!evalText.value.trim()) return
  busy.value = 'evaluate'
  try {
    evalResult.value = await evaluateVoice(props.workspaceId, {
      text: evalText.value.trim(),
      content_type: 'GENERAL',
    })
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '评测失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function submitFeedback() {
  if (!fbBefore.value.trim() || !fbAfter.value.trim()) return
  busy.value = 'feedback'
  try {
    await addVoiceFeedback(props.workspaceId, {
      before: fbBefore.value.trim(),
      after: fbAfter.value.trim(),
      origin: 'EXPLICIT',
    })
    fbBefore.value = ''
    fbAfter.value = ''
    await queryClient.invalidateQueries({ queryKey: queryKeys.voice.feedback(props.workspaceId) })
    app.toast('已记下这条反馈，等你在列表里确认', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '提交失败', 'bad')
  } finally {
    busy.value = ''
  }
}

function splitItems(value: string): string[] {
  return value
    .split(/[\n，,]+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function applyVoice(detail: VoiceProfile) {
  form.value = {
    tone: detail.rules.tone ?? '',
    habits: (detail.rules.habits ?? []).join('\n'),
    banned: (detail.rules.banned ?? []).join('\n'),
    avoidPatterns: (detail.rules.avoid_patterns ?? []).join('\n'),
    locks: {
      tone: detail.locked_fields.includes('tone'),
      habits: detail.locked_fields.includes('habits'),
      banned: detail.locked_fields.includes('banned'),
      avoid_patterns: detail.locked_fields.includes('avoid_patterns'),
    },
  }
}

watch(
  voice,
  (detail) => {
    if (detail) applyVoice(detail)
  },
  { immediate: true },
)

async function invalidateVoice() {
  if (!props.workspaceId) return
  await queryClient.invalidateQueries({ queryKey: queryKeys.voice.all(props.workspaceId) })
}

const voiceMutation = useMutation({
  mutationFn: async (
    input:
      | {
          kind: 'save'
          payload: {
            kind: 'BODY'
            content_type: 'GENERAL'
            tone: string
            habits: string[]
            banned: string[]
            avoid_patterns: string[]
            locked_fields: string[]
          }
        }
      | { kind: 'rebuild' }
      | { kind: 'resolve'; eventId: string; action: 'CONSUME' | 'REJECT' },
  ) => {
    if (input.kind === 'save') {
      await patchVoiceRules(props.workspaceId, input.payload)
      return
    }
    if (input.kind === 'rebuild') {
      const task = await rebuildVoice(props.workspaceId, {
        kind: 'BODY',
        content_type: 'GENERAL',
      })
      await waitForTask(props.workspaceId, task.task_id)
      return
    }
    await resolveVoiceFeedback(props.workspaceId, input.eventId, input.action)
  },
})

async function saveRules() {
  busy.value = 'save'
  try {
    const locks = form.value.locks
    await voiceMutation.mutateAsync({
      kind: 'save',
      payload: {
        kind: 'BODY',
        content_type: 'GENERAL',
        tone: form.value.tone.trim(),
        habits: splitItems(form.value.habits),
        banned: splitItems(form.value.banned),
        avoid_patterns: splitItems(form.value.avoidPatterns),
        locked_fields: Object.entries(locks)
          .filter(([, locked]) => locked)
          .map(([key]) => key),
      },
    })
    await invalidateVoice()
    app.toast('风格规则已保存为新版本', 'ok')
    emit('updated')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '保存规则失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function rebuild() {
  busy.value = 'rebuild'
  try {
    await voiceMutation.mutateAsync({ kind: 'rebuild' })
    await invalidateVoice()
    app.toast('已重新学习，锁定字段保持不变', 'ok')
    emit('updated')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '重新学习失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function resolve(event: VoiceFeedbackEvent, action: 'CONSUME' | 'REJECT') {
  busy.value = event.id
  try {
    await voiceMutation.mutateAsync({ kind: 'resolve', eventId: event.id, action })
    await queryClient.invalidateQueries({
      queryKey: queryKeys.voice.feedback(props.workspaceId),
    })
    app.toast(action === 'CONSUME' ? '已采纳为学习信号' : '已忽略这条反馈', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '处理反馈失败', 'bad')
  } finally {
    busy.value = ''
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) void invalidateVoice()
  },
)
watch(
  () => props.workspaceId,
  () => {
    if (props.open) void invalidateVoice()
  },
)
</script>

<template>
  <BaseModal
    :open="open"
    title="作者声音"
    subtitle="规则会直接进入正文、改写、变体和去 AI 味提示词；锁定的字段不会被自动学习覆盖。"
    :width="780"
    @close="emit('close')"
  >
    <div v-if="loading" class="col gap-3"><div class="skeleton" style="height: 56px" /><div class="skeleton" style="height: 160px" /></div>
    <div v-else-if="!voice?.exists" class="voice-empty">
      <strong>还没有声音档案</strong>
      <p class="muted">先导入至少一篇你亲手写的内容；导入后系统会自动生成第一版。</p>
    </div>
    <div v-else class="col gap-4">
      <div class="row gap-2" style="flex-wrap: wrap">
        <span class="chip chip--ok">v{{ voice.version_number }}</span>
        <span class="chip chip--plain">{{ voice.sample_count }} 篇样本</span>
        <span class="chip chip--plain">置信度 {{ Math.round(voice.confidence * 100) }}%</span>
        <span class="chip" :class="voice.locked_fields.length ? 'chip--warn' : 'chip--plain'">已锁定 {{ voice.locked_fields.length }} 项</span>
        <span v-if="voice.pending_feedback" class="chip chip--warn">{{ voice.pending_feedback }} 条待确认</span>
      </div>

      <div class="voice-fields">
        <div class="field">
          <div class="voice-field__head"><label class="field__label">语气</label><label class="voice-lock"><BaseCheckbox v-model="form.locks.tone" aria-label="锁定语气体检" />锁定</label></div>
          <input v-model="form.tone" class="input" placeholder="例如：克制、具体、自嘲、短句" />
        </div>
        <div class="field">
          <div class="voice-field__head"><label class="field__label">表达习惯</label><label class="voice-lock"><BaseCheckbox v-model="form.locks.habits" aria-label="锁定语气体检" />锁定</label></div>
          <textarea v-model="form.habits" class="textarea" rows="3" placeholder="每行一条，只写能指导下一句的具体习惯" />
        </div>
        <div class="field">
          <div class="voice-field__head"><label class="field__label">禁用词</label><label class="voice-lock"><BaseCheckbox v-model="form.locks.banned" aria-label="锁定语气体检" />锁定</label></div>
          <textarea v-model="form.banned" class="textarea" rows="2" placeholder="每行一个词或短语" />
        </div>
        <div class="field">
          <div class="voice-field__head"><label class="field__label">少用句式</label><label class="voice-lock"><BaseCheckbox v-model="form.locks.avoid_patterns" aria-label="锁定语气体检" />锁定</label></div>
          <textarea v-model="form.avoidPatterns" class="textarea" rows="2" placeholder="每行一种句式" />
        </div>
      </div>

      <details class="voice-preview" open>
        <summary>模型实际看到的风格提示词</summary>
        <pre>{{ preview || '当前规则为空，写作时会主要依赖范文与统计习惯。' }}</pre>
      </details>

      <details class="voice-preview" open>
        <summary>自包络评测 · 这段像不像我</summary>
        <div class="col gap-2" style="margin-top: var(--s2)">
          <textarea v-model="evalText" class="textarea" rows="4" placeholder="粘贴一段要判断的正文…" />
          <div class="row gap-2" style="flex-wrap: wrap">
            <button class="btn btn--sm btn--primary" :disabled="busy === 'evaluate' || !evalText.trim()" @click="runEvaluate">
              {{ busy === 'evaluate' ? '正在评测…' : '评测' }}
            </button>
            <template v-if="evalResult">
              <span class="chip" :class="evalVerdictClass">{{ evalVerdictText }}</span>
              <span v-if="evalResult.percentile != null" class="mono muted">分位 {{ Math.round(evalResult.percentile * 100) }}%</span>
              <span class="mono muted">{{ evalResult.reference_docs }} 篇参照</span>
            </template>
          </div>
          <p v-if="evalResult?.reason" class="muted">{{ evalResult.reason }}</p>
          <ul v-if="evalResult?.issues?.length" class="voice-eval-issues">
            <li v-for="(issue, i) in evalResult.issues" :key="i">{{ issue.description }}</li>
          </ul>
        </div>
      </details>

      <details class="voice-preview">
        <summary>记一条反馈：这句不像我</summary>
        <div class="col gap-2" style="margin-top: var(--s2)">
          <input v-model="fbBefore" class="input" placeholder="原句（AI 写法）" />
          <input v-model="fbAfter" class="input" placeholder="你会怎么写" />
          <div class="row gap-2">
            <button class="btn btn--sm" :disabled="busy === 'feedback' || !fbBefore.trim() || !fbAfter.trim()" @click="submitFeedback">
              {{ busy === 'feedback' ? '正在提交…' : '记下这条反馈' }}
            </button>
          </div>
        </div>
      </details>

      <div v-if="feedback.length" class="voice-feedback">
        <div class="section__head"><span class="section__title">待确认反馈</span><span class="mono muted">{{ feedback.length }}</span></div>
        <div v-for="item in feedback" :key="item.id" class="voice-feedback__item">
          <div class="row gap-2"><span class="chip chip--plain">{{ item.edit_type }} · {{ item.signal }}</span><span class="spacer" /><span class="mono muted">{{ relativeTime(item.created_at) }}</span></div>
          <div class="voice-feedback__diff"><span>{{ item.before_text }}</span><b>→</b><span>{{ item.after_text }}</span></div>
          <div class="row gap-2">
            <button class="btn btn--sm btn--primary" :disabled="busy === item.id" @click="resolve(item, 'CONSUME')">采纳</button>
            <button class="btn btn--sm" :disabled="busy === item.id" @click="resolve(item, 'REJECT')">忽略</button>
          </div>
        </div>
      </div>

      <details v-if="voice.exemplars.length" class="voice-preview">
        <summary>语感参照 · {{ voice.exemplars.length }} 段</summary>
        <div v-for="item in voice.exemplars" :key="item.role + item.text" class="voice-exemplar"><b>{{ item.role }}</b><p>{{ item.text }}</p></div>
      </details>
    </div>

    <template #footer>
      <button class="btn" :disabled="!voice?.exists || !!busy" @click="rebuild">
        {{ busy === 'rebuild' ? '正在重算…' : '重新学习' }}
      </button>
      <span class="spacer" />
      <button class="btn" @click="emit('close')">关闭</button>
      <button class="btn btn--primary" :disabled="!voice?.exists || !!busy" @click="saveRules">
        {{ busy === 'save' ? '保存中…' : '保存规则' }}
      </button>
    </template>
  </BaseModal>
</template>

<style scoped>
.voice-empty { padding: var(--s7) var(--s2); text-align: center; }
.voice-fields { display: grid; gap: var(--s3-5); }
.voice-field__head { display: flex; align-items: center; justify-content: space-between; }
.voice-lock { display: inline-flex; align-items: center; gap: var(--s1-5); color: var(--muted); font-size: var(--text-caption); cursor: pointer; }
.voice-preview { border: 1px solid var(--line); border-radius: var(--r-none); padding: var(--s3) var(--s3-5); background: var(--surface-2); }
.voice-preview summary { cursor: pointer; font-weight: var(--fw-semibold); }
.voice-eval-issues { margin: 0; padding-left: var(--s4-5); font-size: var(--text-caption); color: var(--ink-2); line-height: 1.6; }
.voice-preview pre { margin: var(--s2-5) 0 0; white-space: pre-wrap; word-break: break-word; font: inherit; font-size: var(--text-body-sm); line-height: 1.7; color: var(--ink-2); }
.voice-feedback { display: grid; gap: var(--s2-5); }
.voice-feedback__item { display: grid; gap: var(--s2); padding: var(--s3); border: 1px solid var(--line); border-radius: var(--r-none); }
.voice-feedback__diff { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); gap: var(--s2-5); align-items: start; font-size: var(--text-body-sm); line-height: 1.6; color: var(--ink-2); }
.voice-feedback__diff b { color: var(--muted); }
.voice-exemplar { margin-top: var(--s2-5); }
.voice-exemplar p { margin: var(--s1) 0 0; font-size: var(--text-body-sm); line-height: 1.7; color: var(--ink-2); }
</style>
