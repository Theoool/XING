<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { KeyRound, Plus, RefreshCw, ShieldCheck, Trash2, Zap } from 'lucide-vue-next'
import { computed, ref } from 'vue'

import {
  createModelConnection,
  createWorkspaceModelConnection,
  deleteModelConnection,
  deleteWorkspaceModelConnection,
  getWorkspaceModelSettings,
  listModelConnections,
  listProviderPresets,
  listWorkspaceModelConnections,
  setDefaultModelConnection,
  setDefaultWorkspaceModelConnection,
  testModelConnection,
  testWorkspaceModelConnection,
  updateModelConnection,
  updateWorkspaceModelConnection,
  updateWorkspaceModelSettings,
  type ModelConnection,
  type ModelConnectionTestResult,
  type ProviderPreset,
  type WorkspaceModelSettings,
} from '@/api/models'
import { queryKeys } from '@/api/queryKeys'
import BaseModal from '@/components/BaseModal.vue'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import StatusChip from '@/components/StatusChip.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ workspaceId: string }>()
const app = useAppStore()
const queryClient = useQueryClient()

const busy = ref('')
const modalOpen = ref(false)
const scope = ref<'USER' | 'WORKSPACE'>('USER')
const editing = ref<ModelConnection | null>(null)
const testResult = ref<ModelConnectionTestResult | null>(null)

const form = ref({
  name: '',
  provider: 'deepseek',
  base_url: 'https://api.deepseek.com/v1',
  api_key: '',
  capabilities: ['CHAT'] as string[],
  chat_model: '',
  embedding_model: '',
  fast_model: '',
  smart_model: '',
  embedding_dim: 1024,
  is_default: false,
})

const canManageWorkspace = computed(() =>
  ['OWNER', 'ADMIN'].includes(String(app.currentWorkspace?.role ?? '')),
)

const presetsQuery = useQuery({
  queryKey: queryKeys.models.presets(),
  queryFn: () => listProviderPresets().catch(() => []),
})
const userConnectionsQuery = useQuery({
  queryKey: queryKeys.models.userConnections(),
  queryFn: () => listModelConnections().catch(() => []),
})
const workspaceConnectionsQuery = useQuery({
  queryKey: computed(() => queryKeys.models.workspaceConnections(props.workspaceId)),
  queryFn: () => listWorkspaceModelConnections(props.workspaceId).catch(() => []),
  enabled: computed(() => !!props.workspaceId && canManageWorkspace.value),
})
const settingsQuery = useQuery({
  queryKey: computed(() => queryKeys.models.settings(props.workspaceId)),
  queryFn: () => getWorkspaceModelSettings(props.workspaceId).catch(() => null),
  enabled: computed(() => !!props.workspaceId),
})

const presets = computed<ProviderPreset[]>(() => presetsQuery.data.value ?? [])
const userConnections = computed<ModelConnection[]>(() => userConnectionsQuery.data.value ?? [])
const workspaceConnections = computed<ModelConnection[]>(
  () => workspaceConnectionsQuery.data.value ?? [],
)
const settings = computed<WorkspaceModelSettings | null>(() => settingsQuery.data.value ?? null)
const loading = computed(
  () =>
    presetsQuery.isLoading.value ||
    userConnectionsQuery.isLoading.value ||
    workspaceConnectionsQuery.isLoading.value ||
    settingsQuery.isLoading.value,
)

const providerOptions = computed(() =>
  presets.value.map((item) => ({ value: item.key, label: item.label })),
)
const embeddingOptions = computed(() => [
  { value: '', label: '使用平台默认向量模型' },
  ...workspaceConnections.value
    .filter((item) => item.capabilities.includes('EMBEDDING') && item.status === 'ACTIVE')
    .map((item) => ({ value: item.id, label: `${item.name} · ${item.embedding_model ?? ''}` })),
])
const embeddingConnection = computed(() =>
  workspaceConnections.value.find((item) => item.id === settings.value?.embedding_connection_id) ?? null,
)

function providerName(key: string): string {
  return presets.value.find((item) => item.key === key)?.label ?? key
}

function resetForm() {
  const first = presets.value[0]
  form.value = {
    name: '',
    provider: first?.key ?? 'deepseek',
    base_url: first?.base_url ?? '',
    api_key: '',
    capabilities: ['CHAT'],
    chat_model: '',
    embedding_model: '',
    fast_model: '',
    smart_model: '',
    embedding_dim: 1024,
    is_default: false,
  }
  testResult.value = null
}

function openCreate(nextScope: 'USER' | 'WORKSPACE') {
  scope.value = nextScope
  editing.value = null
  resetForm()
  modalOpen.value = true
}

function openEdit(item: ModelConnection, nextScope: 'USER' | 'WORKSPACE') {
  scope.value = nextScope
  editing.value = item
  form.value = {
    name: item.name,
    provider: item.provider,
    base_url: item.base_url,
    api_key: '',
    capabilities: [...item.capabilities],
    chat_model: item.chat_model ?? '',
    embedding_model: item.embedding_model ?? '',
    fast_model: item.fast_model ?? '',
    smart_model: item.smart_model ?? '',
    embedding_dim: item.embedding_dim ?? 1024,
    is_default: item.is_default,
  }
  testResult.value = null
  modalOpen.value = true
}

function onProviderChange(key: string) {
  form.value.provider = key
  const preset = presets.value.find((item) => item.key === key)
  if (preset?.base_url) form.value.base_url = preset.base_url
}

function toggleCapability(capability: string, checked: boolean) {
  const set = new Set(form.value.capabilities)
  if (checked) set.add(capability)
  else set.delete(capability)
  form.value.capabilities = [...set]
}

function payload() {
  const hasChat = form.value.capabilities.includes('CHAT')
  const hasEmbedding = form.value.capabilities.includes('EMBEDDING')
  return {
    name: form.value.name.trim(),
    provider: form.value.provider,
    base_url: form.value.base_url.trim() || null,
    ...(form.value.api_key ? { api_key: form.value.api_key } : {}),
    capabilities: form.value.capabilities,
    chat_model: hasChat ? form.value.chat_model.trim() || null : null,
    embedding_model: hasEmbedding ? form.value.embedding_model.trim() || null : null,
    fast_model: hasChat ? form.value.fast_model.trim() || null : null,
    smart_model: hasChat ? form.value.smart_model.trim() || null : null,
    embedding_dim: hasEmbedding ? 1024 : null,
    is_default: form.value.is_default,
  }
}

async function invalidateModels() {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: queryKeys.models.userConnections() }),
    queryClient.invalidateQueries({ queryKey: queryKeys.models.all(props.workspaceId) }),
  ])
}

const modelsMutation = useMutation({
  mutationFn: async (
    input:
      | { kind: 'save'; payload: ReturnType<typeof payload> }
      | { kind: 'test'; item: ModelConnection; itemScope: 'USER' | 'WORKSPACE' }
      | { kind: 'remove'; item: ModelConnection; itemScope: 'USER' | 'WORKSPACE' }
      | { kind: 'default'; item: ModelConnection; itemScope: 'USER' | 'WORKSPACE' }
      | { kind: 'embedding'; connectionId: string; embeddingModel: string | null },
  ) => {
    if (input.kind === 'save') {
      if (editing.value) {
        if (scope.value === 'USER') {
          await updateModelConnection(editing.value.id, input.payload)
        } else {
          await updateWorkspaceModelConnection(props.workspaceId, editing.value.id, input.payload)
        }
      } else if (scope.value === 'USER') {
        await createModelConnection(input.payload)
      } else {
        await createWorkspaceModelConnection(props.workspaceId, input.payload)
      }
      return null
    }
    if (input.kind === 'test') {
      const result =
        input.itemScope === 'USER'
          ? await testModelConnection(input.item.id)
          : await testWorkspaceModelConnection(props.workspaceId, input.item.id)
      return { testResult: result }
    }
    if (input.kind === 'remove') {
      if (input.itemScope === 'USER') await deleteModelConnection(input.item.id)
      else await deleteWorkspaceModelConnection(props.workspaceId, input.item.id)
      return null
    }
    if (input.kind === 'default') {
      if (input.itemScope === 'USER') await setDefaultModelConnection(input.item.id)
      else await setDefaultWorkspaceModelConnection(props.workspaceId, input.item.id)
      return null
    }
    return {
      settings: await updateWorkspaceModelSettings(props.workspaceId, {
        embedding_connection_id: input.connectionId || null,
        embedding_model: input.embeddingModel,
      }),
    }
  },
})

async function save() {
  if (!form.value.name.trim()) {
    app.toast('请填写连接名称', 'bad')
    return
  }
  if (!editing.value && !form.value.api_key.trim()) {
    app.toast('新建连接必须填写 API Key', 'bad')
    return
  }
  if (form.value.capabilities.includes('CHAT') && !form.value.chat_model.trim()) {
    app.toast('请填写 Chat 模型名', 'bad')
    return
  }
  if (form.value.capabilities.includes('EMBEDDING') && !form.value.embedding_model.trim()) {
    app.toast('请填写 Embedding 模型名', 'bad')
    return
  }
  busy.value = 'save'
  try {
    await modelsMutation.mutateAsync({ kind: 'save', payload: payload() })
    app.toast('模型连接已保存', 'ok')
    modalOpen.value = false
    await invalidateModels()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '保存失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function test(item: ModelConnection, itemScope: 'USER' | 'WORKSPACE') {
  busy.value = `test:${item.id}`
  testResult.value = null
  try {
    const result = await modelsMutation.mutateAsync({ kind: 'test', item, itemScope })
    const tested = (result as { testResult?: ModelConnectionTestResult } | null)?.testResult
    if (tested) {
      testResult.value = tested
      app.toast(
        tested.ok ? '连接测试通过' : tested.message || '连接测试失败',
        tested.ok ? 'ok' : 'bad',
      )
    }
    await invalidateModels()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '测试失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function remove(item: ModelConnection, itemScope: 'USER' | 'WORKSPACE') {
  const ok = await app.confirm({
    title: '删除模型连接',
    body: `删除模型连接「${item.name}」？正在使用它的任务不受影响，但之后不能再选到它。`,
    confirmText: '删除',
    danger: true,
  })
  if (!ok) return
  busy.value = `delete:${item.id}`
  try {
    await modelsMutation.mutateAsync({ kind: 'remove', item, itemScope })
    app.toast('已删除', 'ok')
    await invalidateModels()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '删除失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function makeDefault(item: ModelConnection, itemScope: 'USER' | 'WORKSPACE') {
  busy.value = `default:${item.id}`
  try {
    await modelsMutation.mutateAsync({ kind: 'default', item, itemScope })
    app.toast('已设为默认', 'ok')
    await invalidateModels()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '设置失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function saveEmbedding(connectionId: string) {
  busy.value = 'embedding'
  try {
    await modelsMutation.mutateAsync({
      kind: 'embedding',
      connectionId,
      embeddingModel: connectionId
        ? workspaceConnections.value.find((item) => item.id === connectionId)?.embedding_model ?? null
        : null,
    })
    await invalidateModels()
    app.toast(
      connectionId ? '工作区向量模型已更新，已有资产需要重建索引' : '已恢复平台默认向量模型',
      'ok',
    )
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '保存失败', 'bad')
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <div class="mcp">
    <div class="block">
      <div class="section__head">
        <div>
          <h2 class="block__title" style="margin: 0"><KeyRound :size="15" /> 我的模型连接</h2>
          <p class="block__sub">保存后不再显示完整密钥。</p>
        </div>
        <button class="btn btn--sm btn--primary" @click="openCreate('USER')">
          <Plus :size="13" />新增连接
        </button>
      </div>

      <div v-if="loading" class="muted" style="font-size: var(--text-caption)">加载中…</div>
      <div v-else-if="!userConnections.length" class="mcp-empty">
        还没有配置自己的模型，当前使用平台默认模型。
      </div>
      <div v-else class="mcp-list">
        <div v-for="item in userConnections" :key="item.id" class="mcp-card">
          <div class="mcp-card__main">
            <div class="mcp-card__title">
              <strong>{{ item.name }}</strong>
              <span class="chip chip--plain">{{ providerName(item.provider) }}</span>
              <span v-if="item.is_default" class="chip chip--ok">默认</span>
              <StatusChip :status="item.status" :label="item.status === 'INVALID' ? '待修复' : undefined" />
            </div>
            <div class="mcp-card__meta mono">
              {{ item.base_url }} · sk-…{{ item.key_last4 }}
              <span v-if="item.chat_model"> · {{ item.chat_model }}</span>
              <span v-if="item.embedding_model"> · {{ item.embedding_model }}</span>
            </div>
            <div class="mcp-card__meta">
              <span v-if="item.last_tested_at">最近测试 {{ relativeTime(item.last_tested_at) }}</span>
              <span v-if="item.last_test_ok === false" class="mcp-error">{{ item.last_test_error }}</span>
            </div>
          </div>
          <div class="mcp-card__actions">
            <button class="btn btn--sm btn--ghost" :disabled="busy === `test:${item.id}`" @click="test(item, 'USER')">
              <Zap :size="12" />测试
            </button>
            <button class="btn btn--sm btn--ghost" @click="openEdit(item, 'USER')">编辑</button>
            <button v-if="!item.is_default" class="btn btn--sm btn--ghost" :disabled="busy === `default:${item.id}`" @click="makeDefault(item, 'USER')">
              设为默认
            </button>
            <button class="icon-btn" aria-label="删除" :disabled="busy === `delete:${item.id}`" @click="remove(item, 'USER')">
              <Trash2 :size="13" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <template v-if="canManageWorkspace">
      <div class="block">
        <div class="section__head">
          <div>
            <h2 class="block__title" style="margin: 0"><ShieldCheck :size="15" /> 工作区共享模型</h2>
            <p class="block__sub">供工作区内的自动任务使用。</p>
          </div>
          <button class="btn btn--sm" @click="openCreate('WORKSPACE')">
            <Plus :size="13" />新增共享连接
          </button>
        </div>

        <div v-if="!workspaceConnections.length" class="mcp-empty">
          没有工作区共享连接，当前使用平台默认模型。
        </div>
        <div v-else class="mcp-list">
          <div v-for="item in workspaceConnections" :key="item.id" class="mcp-card">
            <div class="mcp-card__main">
              <div class="mcp-card__title">
                <strong>{{ item.name }}</strong>
                <span class="chip chip--plain">{{ providerName(item.provider) }}</span>
                <span v-if="item.is_default" class="chip chip--ok">默认</span>
                <StatusChip :status="item.status" />
              </div>
              <div class="mcp-card__meta mono">
                {{ item.base_url }} · sk-…{{ item.key_last4 }}
                <span v-if="item.chat_model"> · {{ item.chat_model }}</span>
                <span v-if="item.embedding_model"> · {{ item.embedding_model }}</span>
              </div>
            </div>
            <div class="mcp-card__actions">
              <button class="btn btn--sm btn--ghost" :disabled="busy === `test:${item.id}`" @click="test(item, 'WORKSPACE')">
                <Zap :size="12" />测试
              </button>
              <button class="btn btn--sm btn--ghost" @click="openEdit(item, 'WORKSPACE')">编辑</button>
              <button v-if="!item.is_default" class="btn btn--sm btn--ghost" @click="makeDefault(item, 'WORKSPACE')">设为默认</button>
              <button class="icon-btn" aria-label="删除" :disabled="busy === `delete:${item.id}`" @click="remove(item, 'WORKSPACE')">
                <Trash2 :size="13" />
              </button>
            </div>
          </div>
        </div>
      </div>

      <div class="block">
        <div class="section__head">
          <div>
            <h2 class="block__title" style="margin: 0">内容索引</h2>
            <p class="block__sub">切换模型后，需要重新整理已有内容。</p>
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label class="field__label">索引模型</label>
            <BaseSelect
              :model-value="settings?.embedding_connection_id ?? ''"
              :options="embeddingOptions"
              placeholder="使用平台默认"
              @update:model-value="saveEmbedding"
            />
          </div>
          <div class="field">
            <label class="field__label">当前模型</label>
            <input class="input" :value="embeddingConnection?.embedding_model || '平台默认索引模型'" readonly />
          </div>
        </div>
        <p v-if="settings?.embedding_connection_id" class="block__note">
          当前：{{ embeddingConnection?.name || '连接已删除' }}。切换后请到资产库重新整理内容。
        </p>
      </div>
    </template>

    <BaseModal
      :open="modalOpen"
      :title="editing ? '编辑模型连接' : scope === 'USER' ? '新增个人模型连接' : '新增工作区共享连接'"
      subtitle="保存后不再显示完整密钥。"
      :width="640"
      @close="modalOpen = false"
    >
      <div class="grid-2">
        <div class="field">
          <label class="field__label">连接名称</label>
          <input v-model="form.name" class="input" placeholder="例如：我的 DeepSeek" />
        </div>
        <div class="field">
          <label class="field__label">模型厂商</label>
          <BaseSelect :model-value="form.provider" :options="providerOptions" @update:model-value="onProviderChange" />
        </div>
      </div>
      <div class="field">
        <label class="field__label">服务地址</label>
        <input v-model="form.base_url" class="input mono" placeholder="https://api.example.com/v1" />
      </div>
      <div class="field">
        <label class="field__label">密钥</label>
        <input v-model="form.api_key" class="input mono" type="password" :placeholder="editing ? '留空表示不修改' : 'sk-...'" autocomplete="off" />
      </div>
      <div class="field">
        <label class="field__label">用途</label>
        <label class="row gap-2" style="font-size: var(--text-body-sm)">
          <BaseCheckbox
            :model-value="form.capabilities.includes('CHAT')"
            aria-label="对话"
            @update:model-value="toggleCapability('CHAT', Boolean($event))"
          />
          对话
          <template v-if="scope === 'WORKSPACE'">
            <BaseCheckbox
              :model-value="form.capabilities.includes('EMBEDDING')"
              aria-label="内容索引"
              @update:model-value="toggleCapability('EMBEDDING', Boolean($event))"
            />
            内容索引
          </template>
          <span v-else class="muted">内容索引由工作区统一配置</span>
        </label>
      </div>
      <div v-if="form.capabilities.includes('CHAT')" class="grid-2">
        <div class="field">
          <label class="field__label">对话模型</label>
          <input v-model="form.chat_model" class="input mono" placeholder="deepseek-chat" />
        </div>
        <div class="field">
          <label class="field__label">快速档模型（可选）</label>
          <input v-model="form.fast_model" class="input mono" placeholder="留空沿用对话模型" />
        </div>
        <div class="field">
          <label class="field__label">高质量档模型（可选）</label>
          <input v-model="form.smart_model" class="input mono" placeholder="留空沿用对话模型" />
        </div>
      </div>
      <div v-if="form.capabilities.includes('EMBEDDING')" class="grid-2">
        <div class="field">
          <label class="field__label">索引模型名</label>
          <input v-model="form.embedding_model" class="input mono" placeholder="text-embedding-v3" />
        </div>
        <div class="field">
          <label class="field__label">索引规格</label>
          <input class="input" value="标准" readonly />
        </div>
      </div>
      <label class="row gap-2" style="font-size: var(--text-body-sm); margin-top: var(--s3)">
        <BaseCheckbox v-model="form.is_default" aria-label="设为默认连接" />
        设为默认连接
      </label>
      <div v-if="testResult" class="mcp-test-result" :class="{ 'is-bad': !testResult.ok }">
        <strong>{{ testResult.ok ? '测试通过' : testResult.message || '测试失败' }}</strong>
        <div v-for="check in testResult.checks" :key="`${check.capability}:${check.model}`" class="muted mono">
          {{ check.capability === 'CHAT' ? '对话' : '内容索引' }} · {{ check.model }} · {{ check.latency_ms }}ms
        </div>
      </div>

      <template #footer>
        <button class="btn btn--sm btn--ghost" @click="modalOpen = false">取消</button>
        <button class="btn btn--sm btn--primary" :disabled="busy === 'save'" @click="save">
          <RefreshCw v-if="busy === 'save'" :size="12" class="spin" />
          保存
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.mcp-list { display: grid; gap: var(--s2-5); }
.mcp-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s3);
  padding: var(--s3) var(--s3-5);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}
.mcp-card__main { min-width: 0; }
.mcp-card__title { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
.mcp-card__meta { color: var(--muted); font-size: var(--text-caption); margin-top: var(--s1-5); overflow-wrap: anywhere; }
.mcp-card__actions { display: flex; align-items: center; gap: var(--s1); flex-shrink: 0; }
.mcp-empty {
  padding: var(--s5-5) var(--s4);
  border: 1px dashed var(--line);
  border-radius: var(--r-md);
  color: var(--muted);
  font-size: var(--text-caption);
  text-align: center;
}
.mcp-error { color: var(--bad); }
.mcp-test-result {
  margin-top: var(--s3);
  padding: var(--s2-5) var(--s3);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  font-size: var(--text-caption);
}
.mcp-test-result.is-bad { color: var(--bad); }
.spin { animation: spin 0.8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
