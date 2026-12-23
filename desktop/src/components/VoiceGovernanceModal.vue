<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref, watch } from 'vue'

import { waitForTask } from '@/api'
import { queryKeys } from '@/api/queryKeys'
import {
  getVoice,
  getVoicePreview,
  listVoiceFeedback,
  patchVoiceRules,
  rebuildVoice,
  resolveVoiceFeedback,
  type VoiceFeedbackEvent,
  type VoiceProfile,
} from '@/api/voice'
import BaseModal from '@/components/BaseModal.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ open: boolean; workspaceId: string }>()
const emit = defineEmits<{ close: []; updated: [] }>()

const app = useAppStore()
const queryClient = useQueryClient()
const busy = ref('')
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
          <div class="voice-field__head"><label class="field__label">语气</label><label class="voice-lock"><input v-model="form.locks.tone" type="checkbox" />锁定</label></div>
          <input v-model="form.tone" class="input" placeholder="例如：克制、具体、自嘲、短句" />
        </div>
        <div class="field">
          <div class="voice-field__head"><label class="field__label">表达习惯</label><label class="voice-lock"><input v-model="form.locks.habits" type="checkbox" />锁定</label></div>
          <textarea v-model="form.habits" class="textarea" rows="3" placeholder="每行一条，只写能指导下一句的具体习惯" />
        </div>
        <div class="field">
          <div class="voice-field__head"><label class="field__label">禁用词</label><label class="voice-lock"><input v-model="form.locks.banned" type="checkbox" />锁定</label></div>
          <textarea v-model="form.banned" class="textarea" rows="2" placeholder="每行一个词或短语" />
        </div>
        <div class="field">
          <div class="voice-field__head"><label class="field__label">少用句式</label><label class="voice-lock"><input v-model="form.locks.avoid_patterns" type="checkbox" />锁定</label></div>
          <textarea v-model="form.avoidPatterns" class="textarea" rows="2" placeholder="每行一种句式" />
        </div>
      </div>

      <details class="voice-preview" open>
        <summary>模型实际看到的风格提示词</summary>
        <pre>{{ preview || '当前规则为空，写作时会主要依赖范文与统计习惯。' }}</pre>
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
.voice-empty { padding: 28px 8px; text-align: center; }
.voice-fields { display: grid; gap: 14px; }
.voice-field__head { display: flex; align-items: center; justify-content: space-between; }
.voice-lock { display: inline-flex; align-items: center; gap: 5px; color: var(--muted); font-size: var(--text-xs); cursor: pointer; }
.voice-preview { border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; background: var(--surface-2); }
.voice-preview summary { cursor: pointer; font-weight: 600; }
.voice-preview pre { margin: 10px 0 0; white-space: pre-wrap; word-break: break-word; font: inherit; font-size: var(--text-sm); line-height: 1.7; color: var(--text-2); }
.voice-feedback { display: grid; gap: 10px; }
.voice-feedback__item { display: grid; gap: 8px; padding: 12px; border: 1px solid var(--line); border-radius: 10px; }
.voice-feedback__diff { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); gap: 10px; align-items: start; font-size: var(--text-sm); line-height: 1.6; color: var(--text-2); }
.voice-feedback__diff b { color: var(--muted); }
.voice-exemplar { margin-top: 10px; }
.voice-exemplar p { margin: 4px 0 0; font-size: var(--text-sm); line-height: 1.7; color: var(--text-2); }
</style>
