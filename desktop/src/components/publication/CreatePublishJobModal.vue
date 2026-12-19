<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import ArticleReader from '@/components/article/ArticleReader.vue'
import { createPublishJob, type PlatformAccount, type PublishJob } from '@/api/publishing'
import { getAsset } from '@/api'
import type { Asset } from '@/api/types'
import { errorMessage } from '@/api/client'
import { buildWechatSnapshot } from '@/lib/wechatSnapshot'

const props = defineProps<{
  open: boolean
  workspaceId: string
  accounts: PlatformAccount[]
  assets: Asset[]
}>()
const emit = defineEmits<{ close: []; created: [job: PublishJob] }>()

const assetId = ref('')
const accountId = ref('')
const title = ref('')
const body = ref('')
const loadingAsset = ref(false)
const saving = ref(false)
const error = ref<string | null>(null)
const preview = ref(false)
const assetVersion = ref(1)

const readyAssets = computed(() => props.assets.filter((asset) => asset.status === 'READY' && asset.current_version_number > 0))
const selectedAccount = computed(() => props.accounts.find((account) => account.id === accountId.value) ?? null)
const platformLabel: Record<string, string> = { WECHAT: '公众号', XIAOHONGSHU: '小红书' }
const titleLimit = computed(() => (selectedAccount.value?.platform === 'XIAOHONGSHU' ? 20 : 64))
const bodyLimit = computed(() => (selectedAccount.value?.platform === 'XIAOHONGSHU' ? 1000 : 200000))
const selectedAsset = computed(() => props.assets.find((asset) => asset.id === assetId.value) ?? null)

watch(
  () => props.open,
  (open) => {
    if (!open) return
    error.value = null
    preview.value = false
    if (!accountId.value || !props.accounts.some((row) => row.id === accountId.value)) {
      accountId.value = props.accounts[0]?.id ?? ''
    }
    if (!assetId.value || !readyAssets.value.some((row) => row.id === assetId.value)) {
      assetId.value = readyAssets.value[0]?.id ?? ''
    }
  },
)
watch(accountId, () => {
  if (title.value.length > titleLimit.value) title.value = title.value.slice(0, titleLimit.value)
  if (body.value.length > bodyLimit.value) body.value = body.value.slice(0, bodyLimit.value)
})
watch(assetId, async (id) => {
  if (!id) {
    title.value = ''
    body.value = ''
    assetVersion.value = 1
    return
  }
  loadingAsset.value = true
  error.value = null
  try {
    const detail = await getAsset(props.workspaceId, id)
    assetVersion.value = detail.current_version_number || 1
    title.value = detail.title.slice(0, titleLimit.value)
    body.value = (detail.current_version?.body ?? detail.summary ?? '').slice(0, bodyLimit.value)
  } catch (cause) {
    assetVersion.value = selectedAsset.value?.current_version_number || 1
    title.value = selectedAsset.value?.title ?? ''
    body.value = selectedAsset.value?.summary ?? ''
    error.value = errorMessage(cause)
  } finally {
    loadingAsset.value = false
  }
})

async function submit() {
  if (!assetId.value || !accountId.value || !selectedAccount.value) return
  saving.value = true
  error.value = null
  try {
    const nextTitle = title.value.trim()
    const nextBody = body.value.trim()
    let html: string | undefined
    if (selectedAccount.value.platform === 'WECHAT') {
      const snapshot = await buildWechatSnapshot({
        workspaceId: props.workspaceId,
        contentId: assetId.value,
        versionNumber: assetVersion.value,
        title: nextTitle,
        summary: selectedAsset.value?.summary ?? null,
        body: nextBody,
      })
      html = snapshot.html
    }
    const job = await createPublishJob(props.workspaceId, assetId.value, {
      platform_account_id: accountId.value,
      title: nextTitle,
      body: nextBody,
      ...(html ? { html } : {}),
    })
    emit('created', job)
    emit('close')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    :open="open"
    title="新建发布任务"
    subtitle="选择成稿与平台账号，XING 只会准备草稿；提交后还需要内容审批。"
    :width="820"
    @close="emit('close')"
  >
    <div v-if="!accounts.length" class="create__blocked">
      <strong>还没有平台账号</strong>
      <span>先在右侧“本机执行设备”中完成配对并绑定 Profile。</span>
    </div>
    <div v-else-if="!readyAssets.length" class="create__blocked">
      <strong>还没有可发布的成稿</strong>
      <span>内容需要标记为 READY 并拥有至少一个版本后，才能创建发布任务。</span>
    </div>
    <div v-else class="create">
      <div class="create__left">
        <label class="field">
          <span class="field__label">平台账号</span>
          <select v-model="accountId" class="input">
            <option v-for="account in accounts" :key="account.id" :value="account.id">
              {{ account.display_name }} · {{ platformLabel[account.platform] }} · {{ account.profile_key }}
            </option>
          </select>
        </label>
        <div class="field">
          <span class="field__label">选择成稿</span>
          <div class="create__assets">
            <button
              v-for="asset in readyAssets.slice(0, 40)"
              :key="asset.id"
              class="create__asset"
              :class="{ 'is-on': asset.id === assetId }"
              type="button"
              @click="assetId = asset.id"
            >
              <strong class="truncate">{{ asset.title }}</strong>
              <span class="muted">{{ asset.asset_type }} · v{{ asset.current_version_number }} · {{ new Date(asset.updated_at).toLocaleDateString('zh-CN') }}</span>
            </button>
          </div>
        </div>
      </div>
      <div class="create__right">
        <label class="field">
          <span class="field__label">标题 <em>{{ title.length }}/{{ titleLimit }}</em></span>
          <input v-model="title" class="input" :maxlength="titleLimit" :disabled="loadingAsset" />
        </label>
        <div class="field">
          <div class="create__field-head">
            <span class="field__label">正文 <em>{{ body.length }}/{{ bodyLimit }}</em></span>
            <div class="segmented" role="tablist" aria-label="正文编辑模式">
              <button type="button" class="segmented__item" :class="{ 'is-active': !preview }" @click="preview = false">编辑</button>
              <button type="button" class="segmented__item" :class="{ 'is-active': preview }" @click="preview = true">排版预览</button>
            </div>
          </div>
          <textarea v-if="!preview" v-model="body" class="input create__body" :maxlength="bodyLimit" :disabled="loadingAsset" />
          <div v-else class="create__preview">
            <ArticleReader
              v-if="body.trim()"
              :workspace-id="workspaceId"
              :content-id="assetId"
              :version-number="assetVersion"
              :title="title"
              :summary="selectedAsset?.summary ?? ''"
              :body="body"
              density="compact"
              drop-leading-title
            />
            <div v-else class="create__preview-empty">还没有可预览的正文。</div>
          </div>
        </div>
        <p v-if="selectedAccount?.platform === 'XIAOHONGSHU'" class="create__notice">
          小红书标题最多 20 字、正文最多 1000 字。超出的原文不会自动改写。
        </p>
        <div v-if="error" class="create__error">{{ error }}</div>
      </div>
    </div>
    <template #footer>
      <button class="btn" :disabled="saving" @click="emit('close')">取消</button>
      <button
        class="btn btn--primary"
        :disabled="saving || loadingAsset || !assetId || !accountId || !title.trim() || !body.trim()"
        @click="submit"
      >
        {{ saving ? '创建中…' : '创建并预览' }}
      </button>
    </template>
  </BaseModal>
</template>

<style scoped>
.create { display: grid; grid-template-columns: 0.9fr 1.1fr; gap: 18px; min-height: 430px; }
.create__left, .create__right { display: grid; align-content: start; gap: 12px; min-width: 0; }
.create__assets { display: grid; gap: 6px; max-height: 360px; overflow: auto; padding-right: 4px; }
.create__asset { display: grid; gap: 3px; width: 100%; padding: 10px 11px; text-align: left; border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.create__asset:hover { border-color: var(--line-strong); background: var(--surface-2); }
.create__asset.is-on { border-color: var(--accent); box-shadow: inset 3px 0 0 var(--accent); background: var(--accent-soft); }
.create__asset strong { font-size: var(--text-xs); }
.create__asset span { font-size: var(--text-2xs); }
.create__field-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.create__field-head .field__label { flex: 1; }
.create__body { min-height: 300px; resize: vertical; line-height: 1.7; user-select: text; }
.create__preview { min-height: 300px; height: 340px; overflow: auto; padding: 16px 18px; border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.create__preview-empty { padding: 40px 12px; color: var(--muted); font-size: var(--text-xs); text-align: center; }
.field { display: grid; gap: 6px; }
.field__label { display: flex; justify-content: space-between; color: var(--ink-3); font-size: var(--text-xs); font-weight: 600; }
.field__label em { font-style: normal; color: var(--muted); font-weight: 400; }
.create__notice { padding: 9px 11px; border-radius: var(--r-md); background: var(--warn-soft); color: var(--warn); font-size: var(--text-2xs); }
.create__error { padding: 9px 11px; border-radius: var(--r-md); background: var(--bad-soft); color: var(--bad); font-size: var(--text-xs); }
.create__blocked { display: grid; justify-items: center; gap: 6px; padding: 60px 20px; border: 1px dashed var(--line-strong); border-radius: var(--r-lg); color: var(--muted); text-align: center; }
.create__blocked strong { color: var(--ink); }
@media (max-width: 880px) { .create { grid-template-columns: 1fr; } }
</style>