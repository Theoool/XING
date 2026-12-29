<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref } from 'vue'

import { createIpNarrative, getIpNarrative, type IpNarrativeCard } from '@/api/ip-narrative'
import BaseModal from '@/components/BaseModal.vue'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ workspaceId: string }>()
const app = useAppStore()
const queryClient = useQueryClient()

const queryKey = computed(() => ['workspace', props.workspaceId, 'ip-narrative'] as const)
const query = useQuery({
  queryKey,
  queryFn: () => getIpNarrative(props.workspaceId),
  enabled: computed(() => !!props.workspaceId),
})

const current = computed(() => query.data.value?.current ?? null)
const card = computed<IpNarrativeCard | null>(() => current.value?.card ?? null)

const editOpen = ref(false)
const form = ref({
  motifs: '',
  positions: '',
  evaluation_posture: '',
  conflict_types: '',
  evidence_pref: '',
  opening_pref: '',
  structure_pref: '',
  rhythm_pref: '',
  forbidden: '',
  change_summary: '',
})

function splitLines(value: string): string[] {
  return value
    .split(/\n+/)
    .map((item) => item.trim())
    .filter(Boolean)
}

function openEdit() {
  const c = card.value
  form.value = {
    motifs: (c?.motifs ?? []).join('\n'),
    positions: (c?.positions ?? []).join('\n'),
    evaluation_posture: c?.evaluation_posture ?? '',
    conflict_types: (c?.conflict_types ?? []).join('\n'),
    evidence_pref: (c?.evidence_pref ?? []).join('\n'),
    opening_pref: (c?.opening_pref ?? []).join('\n'),
    structure_pref: (c?.structure_pref ?? []).join('\n'),
    rhythm_pref: c?.rhythm_pref ?? '',
    forbidden: (c?.forbidden ?? []).join('\n'),
    change_summary: '',
  }
  editOpen.value = true
}

const saveMutation = useMutation({
  mutationFn: () =>
    createIpNarrative(props.workspaceId, {
      card: {
        motifs: splitLines(form.value.motifs),
        positions: splitLines(form.value.positions),
        evaluation_posture: form.value.evaluation_posture.trim() || null,
        conflict_types: splitLines(form.value.conflict_types),
        evidence_pref: splitLines(form.value.evidence_pref),
        opening_pref: splitLines(form.value.opening_pref),
        structure_pref: splitLines(form.value.structure_pref),
        rhythm_pref: form.value.rhythm_pref.trim() || null,
        forbidden: splitLines(form.value.forbidden),
      },
      change_summary: form.value.change_summary.trim() || null,
    }),
  onSuccess: (data) => {
    queryClient.setQueryData(queryKey.value, { current: data })
    editOpen.value = false
    app.toast('IP 叙事卡已保存为新版本', 'ok')
  },
  onError: (error) => app.toast(error instanceof Error ? error.message : '保存失败', 'bad'),
})

const fields: { key: keyof IpNarrativeCard; label: string }[] = [
  { key: 'motifs', label: '长期母题' },
  { key: 'positions', label: '立场（反常识 / 价值观）' },
  { key: 'conflict_types', label: '常打的冲突类型' },
  { key: 'evidence_pref', label: '证据偏好' },
  { key: 'opening_pref', label: '开场偏好' },
  { key: 'structure_pref', label: '结构偏好' },
  { key: 'forbidden', label: '禁用边界' },
]

function valueOf(key: keyof IpNarrativeCard): string[] {
  const value = card.value?.[key]
  return Array.isArray(value) ? (value as string[]) : []
}
</script>

<template>
  <section class="section ipn-panel">
    <div class="sec-head">
      <h2 class="sec-title">IP 叙事卡 · 我怎么看</h2>
      <span class="spacer" />
      <span class="sec-meta">{{ current ? `v${current.version_number}` : '未建立' }}</span>
      <button class="btn btn--text btn--sm" @click="openEdit">{{ current ? '编辑' : '新建' }}</button>
    </div>
    <p v-if="!card" class="muted ipn-empty">还没有 IP 叙事卡 —— 写清母题、立场、评价姿态与禁用边界，叙事规划会引用它。</p>
    <template v-else>
      <div class="ipn-row">
        <span class="ipn-label">评价姿态</span>
        <span v-if="card.evaluation_posture" class="chip">{{ card.evaluation_posture }}</span>
        <span v-else class="muted">—</span>
        <span class="ipn-label">节奏偏好</span>
        <span v-if="card.rhythm_pref" class="chip">{{ card.rhythm_pref }}</span>
        <span v-else class="muted">—</span>
      </div>
      <div v-for="f in fields" :key="f.key" class="ipn-row">
        <span class="ipn-label">{{ f.label }}</span>
        <span v-if="valueOf(f.key).length" class="row gap-2 wrap">
          <span v-for="item in valueOf(f.key)" :key="item" class="chip chip--plain">{{ item }}</span>
        </span>
        <span v-else class="muted">—</span>
      </div>
    </template>

    <BaseModal
      :open="editOpen"
      :title="current ? '编辑 IP 叙事卡' : '新建 IP 叙事卡'"
      subtitle="保存会生成一个新版本；每行一条。"
      :width="680"
      @close="editOpen = false"
    >
      <div class="field">
        <label class="field__label">长期母题（每行一条）</label>
        <textarea v-model="form.motifs" class="textarea" rows="2" />
      </div>
      <div class="field" style="margin-top: var(--s3)">
        <label class="field__label">立场 / 反常识价值观（每行一条）</label>
        <textarea v-model="form.positions" class="textarea" rows="2" />
      </div>
      <div class="grid-2" style="margin-top: var(--s3)">
        <div class="field">
          <label class="field__label">评价姿态</label>
          <input v-model="form.evaluation_posture" class="input" placeholder="裁判 / 同行 / 教练 / 观察者" />
        </div>
        <div class="field">
          <label class="field__label">节奏偏好</label>
          <input v-model="form.rhythm_pref" class="input" placeholder="例如：短句为主，一段只讲一件事" />
        </div>
      </div>
      <div class="field" style="margin-top: var(--s3)">
        <label class="field__label">常打的冲突类型（每行一条）</label>
        <textarea v-model="form.conflict_types" class="textarea" rows="2" />
      </div>
      <div class="field" style="margin-top: var(--s3)">
        <label class="field__label">证据偏好（每行一条）</label>
        <textarea v-model="form.evidence_pref" class="textarea" rows="2" />
      </div>
      <div class="grid-2" style="margin-top: var(--s3)">
        <div class="field">
          <label class="field__label">开场偏好（每行一条）</label>
          <textarea v-model="form.opening_pref" class="textarea" rows="2" />
        </div>
        <div class="field">
          <label class="field__label">结构偏好（每行一条）</label>
          <textarea v-model="form.structure_pref" class="textarea" rows="2" />
        </div>
      </div>
      <div class="field" style="margin-top: var(--s3)">
        <label class="field__label">禁用边界（每行一条）</label>
        <textarea v-model="form.forbidden" class="textarea" rows="2" />
      </div>
      <div class="field" style="margin-top: var(--s3)">
        <label class="field__label">变更说明</label>
        <input v-model="form.change_summary" class="input" placeholder="为什么改？" />
      </div>
      <template #footer>
        <button class="btn" @click="editOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="saveMutation.isPending.value" @click="saveMutation.mutate()">
          {{ saveMutation.isPending.value ? '保存中…' : '保存' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>

<style scoped>
.ipn-row { display: flex; align-items: baseline; gap: var(--s2-5); flex-wrap: wrap; margin: var(--s2) 0; font-size: var(--text-body-sm); }
.ipn-label { min-width: 150px; color: var(--ink-3); font-size: var(--text-caption); }
.ipn-empty { font-size: var(--text-body-sm); }
</style>
