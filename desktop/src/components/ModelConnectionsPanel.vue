<script setup lang="ts">
import { KeyRound, Plus, RefreshCw, ShieldCheck, Trash2, Zap } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'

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
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import StatusChip from '@/components/StatusChip.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ workspaceId: string }>()
const app = useAppStore()

const loading = ref(false)
const busy = ref('')
const userConnections = ref<ModelConnection[]>([])
const workspaceConnections = ref<ModelConnection[]>([])
const presets = ref<ProviderPreset[]>([])
const settings = ref<WorkspaceModelSettings | null>(null)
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
    if (editing.value) {
      if (scope.value === 'USER') {
        await updateModelConnection(editing.value.id, payload())
      } else {
        await updateWorkspaceModelConnection(props.workspaceId, editing.value.id, payload())
      }
    } else if (scope.value === 'USER') {
      await createModelConnection(payload())
    } else {
      await createWorkspaceModelConnection(props.workspaceId, payload())
    }
    app.toast('模型连接已保存', 'ok')
    modalOpen.value = false
    await load()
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
    const result =
      itemScope === 'USER'
        ? await testModelConnection(item.id)
        : await testWorkspaceModelConnection(props.workspaceId, item.id)
    testResult.value = result
    app.toast(result.ok ? '连接测试通过' : result.message || '连接测试失败', result.ok ? 'ok' : 'bad')
    await load()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '测试失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function remove(item: ModelConnection, itemScope: 'USER' | 'WORKSPACE') {
  if (!window.confirm(`删除模型连接「${item.name}」？`)) return
  busy.value = `delete:${item.id}`
  try {
    if (itemScope === 'USER') await deleteModelConnection(item.id)
    else await deleteWorkspaceModelConnection(props.workspaceId, item.id)
    app.toast('已删除', 'ok')
    await load()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '删除失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function makeDefault(item: ModelConnection, itemScope: 'USER' | 'WORKSPACE') {
  busy.value = `default:${item.id}`
  try {
    if (itemScope === 'USER') await setDefaultModelConnection(item.id)
    else await setDefaultWorkspaceModelConnection(props.workspaceId, item.id)
    app.toast('已设为默认', 'ok')
    await load()
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '设置失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function saveEmbedding(connectionId: string) {
  busy.value = 'embedding'
  try {
    settings.value = await updateWorkspaceModelSettings(props.workspaceId, {
      embedding_connection_id: connectionId || null,
      embedding_model: connectionId
        ? workspaceConnections.value.find((item) => item.id === connectionId)?.embedding_model ?? null
        : null,
    })
    app.toast(connectionId ? '工作区向量模型已更新，已有资产需要重建索引' : '已恢复平台默认向量模型', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '保存失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function load() {
  if (!props.workspaceId) return
  loading.value = true
  try {
    const [p, mine, shared, wsSettings] = await Promise.all([
      listProviderPresets().catch(() => []),
      listModelConnections().catch(() => []),
      canManageWorkspace.value
        ? listWorkspaceModelConnections(props.workspaceId).catch(() => [])
        : Promise.resolve([]),
      getWorkspaceModelSettings(props.workspaceId).catch(() => null),
    ])
    presets.value = p
    userConnections.value = mine
    workspaceConnections.value = shared
    settings.value = wsSettings
  } finally {
    loading.value = false
  }
}

watch(() => props.workspaceId, () => void load())
onMounted(() => void load())
</script>

<template>
  <div class="mcp">
    <div class="block">
      <div class="section__head">
        <div>
          <h2 class="block__title" style="margin: 0"><KeyRound :size="15" /> 我的模型连接</h2>
          <p class="block__sub">API Key 只会加密保存，保存后不再显示完整内容。</p>
        </div>
        <button class="btn btn--sm btn--primary" @click="openCreate('USER')">
          <Plus :size="13" />新增连接
        </button>
      </div>

      <div v-if="loading" class="muted" style="font-size: var(--text-xs)">加载中…</div>
      <div v-else-if="!userConnections.length" class="mcp-empty">
        还没有配置自己的模型。未配置时会自动使用平台默认模型。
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
            <p class="block__sub">供工作区后台任务使用；只有 OWNER / ADMIN 可以管理。</p>
          </div>
          <button class="btn btn--sm" @click="openCreate('WORKSPACE')">
            <Plus :size="13" />新增共享连接
          </button>
        </div>

        <div v-if="!workspaceConnections.length" class="mcp-empty">
          没有工作区共享连接。定时任务和 Embedding 会回退到平台默认。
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
            <h2 class="block__title" style="margin: 0">工作区向量模型</h2>
            <p class="block__sub">同一工作区的所有切片必须使用同一个 1024 维模型。切换后需要重建索引。</p>
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label class="field__label">Embedding 连接</label>
            <BaseSelect
              :model-value="settings?.embedding_connection_id ?? ''"
              :options="embeddingOptions"
              placeholder="使用平台默认"
              @update:model-value="saveEmbedding"
            />
          </div>
          <div class="field">
            <label class="field__label">当前模型</label>
            <input class="input mono" :value="embeddingConnection?.embedding_model || '平台默认文本向量模型'" readonly />
          </div>
        </div>
        <p v-if="settings?.embedding_connection_id" class="block__note">
          当前：{{ embeddingConnection?.name || '连接已删除' }} · {{ settings.embedding_dim }} 维。
          切换模型后请到资产库执行全量重索引。
        </p>
      </div>
    </template>

    <BaseModal
      :open="modalOpen"
      :title="editing ? '编辑模型连接' : scope === 'USER' ? '新增个人模型连接' : '新增工作区共享连接'"
      subtitle="密钥会以 AES-GCM 加密保存；保存后不会再返回完整 Key。"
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
        <label class="field__label">Base URL</label>
        <input v-model="form.base_url" class="input mono" placeholder="https://api.example.com/v1" />
      </div>
      <div class="field">
        <label class="field__label">API Key</label>
        <input v-model="form.api_key" class="input mono" type="password" :placeholder="editing ? '留空表示不修改' : 'sk-...'" autocomplete="off" />
      </div>
      <div class="field">
        <label class="field__label">能力</label>
        <label class="row gap-2" style="font-size: var(--text-sm)">
          <input type="checkbox" :checked="form.capabilities.includes('CHAT')" @change="toggleCapability('CHAT', ($event.target as HTMLInputElement).checked)" />
          Chat / Agent
          <template v-if="scope === 'WORKSPACE'">
            <input type="checkbox" :checked="form.capabilities.includes('EMBEDDING')" @change="toggleCapability('EMBEDDING', ($event.target as HTMLInputElement).checked)" />
            Embedding
          </template>
          <span v-else class="muted">Embedding 请在工作区共享模型中配置</span>
        </label>
      </div>
      <div v-if="form.capabilities.includes('CHAT')" class="grid-2">
        <div class="field">
          <label class="field__label">Chat 模型名</label>
          <input v-model="form.chat_model" class="input mono" placeholder="deepseek-chat" />
        </div>
        <div class="field">
          <label class="field__label">快速档模型（可选）</label>
          <input v-model="form.fast_model" class="input mono" placeholder="留空跟随 Chat 模型" />
        </div>
        <div class="field">
          <label class="field__label">高质量档模型（可选）</label>
          <input v-model="form.smart_model" class="input mono" placeholder="留空跟随 Chat 模型" />
        </div>
      </div>
      <div v-if="form.capabilities.includes('EMBEDDING')" class="grid-2">
        <div class="field">
          <label class="field__label">Embedding 模型名</label>
          <input v-model="form.embedding_model" class="input mono" placeholder="text-embedding-v3" />
        </div>
        <div class="field">
          <label class="field__label">向量维度</label>
          <input class="input mono" value="1024（固定）" readonly />
        </div>
      </div>
      <label class="row gap-2" style="font-size: var(--text-sm); margin-top: 12px">
        <input v-model="form.is_default" type="checkbox" />
        设为默认连接
      </label>
      <div v-if="testResult" class="mcp-test-result" :class="{ 'is-bad': !testResult.ok }">
        <strong>{{ testResult.ok ? '测试通过' : testResult.message || '测试失败' }}</strong>
        <div v-for="check in testResult.checks" :key="`${check.capability}:${check.model}`" class="muted mono">
          {{ check.capability }} · {{ check.model }} · {{ check.latency_ms }}ms
          <span v-if="check.error_code"> · {{ check.error_code }}</span>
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
.mcp-list { display: grid; gap: 10px; }
.mcp-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}
.mcp-card__main { min-width: 0; }
.mcp-card__title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mcp-card__meta { color: var(--muted); font-size: var(--text-xs); margin-top: 5px; overflow-wrap: anywhere; }
.mcp-card__actions { display: flex; align-items: center; gap: 4px; flex-shrink: 0; }
.mcp-empty {
  padding: 22px 16px;
  border: 1px dashed var(--line);
  border-radius: var(--r-md);
  color: var(--muted);
  font-size: var(--text-xs);
  text-align: center;
}
.mcp-error { color: var(--bad); }
.mcp-test-result {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: var(--r-sm);
  background: var(--surface-2);
  font-size: var(--text-xs);
}
.mcp-test-result.is-bad { color: var(--bad); }
.spin { animation: spin 0.8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
