<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import ArticleReader from '@/components/article/ArticleReader.vue'
import type { PlatformAccount, PublishJob } from '@/api/publishing'
import type { PublishJobUpdateInput } from '@/api/publishing'

const props = withDefaults(
  defineProps<{
    open: boolean
    job: PublishJob | null
    accounts: PlatformAccount[]
    saving: boolean
    error?: string
  }>(),
  { error: '' },
)
const emit = defineEmits<{ close: []; save: [payload: PublishJobUpdateInput] }>()

const title = ref('')
const body = ref('')
const accountId = ref('')
const maxAttempts = ref(3)
const preview = ref(false)
const platformLabel: Record<string, string> = { WECHAT: '公众号', XIAOHONGSHU: '小红书' }

const selectedAccount = computed(() => props.accounts.find((row) => row.id === accountId.value) ?? null)
/* 原来下拉里有一个「当前绑定账号」兜底选项：账号列表里没有这个 id 时也要能显示。 */
const accountOptions = computed(() => {
  const rows = props.accounts.map((account) => ({
    value: account.id,
    label: `${account.display_name} · ${platformLabel[account.platform]} · ${account.profile_key}`,
  }))
  const jobAccountId = props.job?.platform_account_id
  if (jobAccountId && !props.accounts.some((account) => account.id === jobAccountId)) {
    rows.push({ value: jobAccountId, label: `${jobAccountId} · 当前绑定账号` })
  }
  return rows
})
const BODY_VIEWS = [
  { value: 'edit', label: '编辑' },
  { value: 'preview', label: '排版预览' },
]
const bodyView = computed({
  get: () => (preview.value ? 'preview' : 'edit'),
  set: (value: string) => {
    preview.value = value === 'preview'
  },
})
const titleLimit = computed(() => (selectedAccount.value?.platform === 'XIAOHONGSHU' ? 20 : 64))
const bodyLimit = computed(() => (selectedAccount.value?.platform === 'XIAOHONGSHU' ? 1000 : 200000))

watch(
  [() => props.open, () => props.job?.id],
  ([open]) => {
    if (!open || !props.job) return
    preview.value = false
    const job = props.job
    accountId.value = props.accounts.some((row) => row.id === job.platform_account_id)
      ? job.platform_account_id
      : props.accounts[0]?.id ?? job.platform_account_id
    title.value = String(job.payload.title ?? '').slice(0, titleLimit.value)
    body.value = String(job.payload.body ?? '').slice(0, bodyLimit.value)
    maxAttempts.value = Number.isFinite(job.max_attempts) ? job.max_attempts : 3
  },
  { immediate: true },
)
watch([accountId, titleLimit, bodyLimit], () => {
  if (title.value.length > titleLimit.value) title.value = title.value.slice(0, titleLimit.value)
  if (body.value.length > bodyLimit.value) body.value = body.value.slice(0, bodyLimit.value)
})

function submit() {
  if (!props.job || !title.value.trim() || !body.value.trim() || !accountId.value) return
  const attempts = Math.min(10, Math.max(1, Math.trunc(Number(maxAttempts.value) || 3)))
  const payload: PublishJobUpdateInput = {
    title: title.value.trim(),
    body: body.value.trim(),
    max_attempts: attempts,
  }
  if (accountId.value !== props.job.platform_account_id) {
    payload.platform_account_id = accountId.value
  }
  emit('save', payload)
}
</script>

<template>
  <BaseModal :open="open" title="编辑发布任务" subtitle="只有待审核任务可以修改；保存后还需要重新审核。" :width="680" @close="emit('close')">
    <div class="edit">
      <label class="field">
        <span class="field__label">平台账号</span>
        <BaseSelect v-model="accountId" :options="accountOptions" aria-label="平台账号" />
      </label>
      <label class="field">
        <span class="field__label">标题 <em>{{ title.length }}/{{ titleLimit }}</em></span>
        <input v-model="title" class="input" :maxlength="titleLimit" />
      </label>
      <div class="field">
        <div class="edit__field-head">
          <span class="field__label">正文 <em>{{ body.length }}/{{ bodyLimit }}</em></span>
          <BaseTabs
            v-model="bodyView"
            :items="BODY_VIEWS"
            list-class="segmented"
            item-class="segmented__item"
            active-class="is-active"
            aria-label="正文编辑模式"
          />
        </div>
        <textarea v-if="!preview" v-model="body" class="input edit__body" :maxlength="bodyLimit" />
        <div v-else class="edit__preview">
          <ArticleReader
            v-if="body.trim() && job"
            :workspace-id="job.workspace_id"
            :content-id="job.content_id"
            :version-number="job.content_version_number"
            :title="title"
            :body="body"
            density="compact"
            drop-leading-title
          />
          <div v-else class="edit__preview-empty">还没有可预览的正文。</div>
        </div>
      </div>
      <label class="field edit__attempts">
        <span class="field__label">最大尝试次数 1–10</span>
        <input v-model.number="maxAttempts" class="input" type="number" min="1" max="10" />
      </label>
      <div v-if="error" class="edit__error">{{ error }}</div>
    </div>
    <template #footer>
      <button class="btn" :disabled="saving" @click="emit('close')">取消</button>
      <button class="btn btn--primary" :disabled="saving || !title.trim() || !body.trim() || !accountId" @click="submit">
        {{ saving ? '保存中…' : '保存修改' }}
      </button>
    </template>
  </BaseModal>
</template>

<style scoped>
.edit { display: grid; gap: var(--s3); }
.field { display: grid; gap: var(--s1-5); }
.field__label { display: flex; justify-content: space-between; color: var(--ink-3); font-size: var(--text-caption); font-weight: var(--fw-semibold); }
.field__label em { color: var(--muted); font-style: normal; font-weight: var(--fw-regular); }
.edit__field-head { display: flex; align-items: center; justify-content: space-between; gap: var(--s2-5); }
.edit__field-head .field__label { flex: 1; }
.edit__body { min-height: 250px; resize: vertical; line-height: 1.7; user-select: text; }
.edit__preview { min-height: 250px; height: 300px; overflow: auto; padding: var(--s4) var(--s4-5); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.edit__preview-empty { padding: var(--s10) var(--s3); color: var(--muted); font-size: var(--text-caption); text-align: center; }
.edit__attempts { max-width: 180px; }
.edit__error { padding: var(--s2-5) var(--s3); border-radius: var(--r-md); background: var(--bad-soft); color: var(--bad); font-size: var(--text-caption); }
</style>