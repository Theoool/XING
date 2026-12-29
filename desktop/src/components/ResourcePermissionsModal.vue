<script setup lang="ts">
import { Loader2, Plus, ShieldCheck, Trash2 } from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'

import { listMembers } from '@/api'
import {
  getAssetPermissions,
  getCollectionPermissions,
  setAssetPermissions,
  setCollectionPermissions,
  type AclRole,
  type PermissionGrantIn,
  type ResourceCapability,
  type ResourcePermissions,
  type ResourceVisibility,
} from '@/api/permissions'
import type { WorkspaceMember } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import { useAppStore } from '@/stores/app'

const props = defineProps<{
  open: boolean
  resourceType: 'CONTENT' | 'COLLECTION'
  resourceId: string
  resourceTitle?: string
}>()
const emit = defineEmits<{ close: []; saved: [permissions: ResourcePermissions] }>()

const app = useAppStore()
const loading = ref(false)
const saving = ref(false)
const members = ref<WorkspaceMember[]>([])
const permissions = ref<ResourcePermissions | null>(null)
const visibility = ref<ResourceVisibility>('WORKSPACE')
const grants = ref<PermissionGrantIn[]>([])
const draft = ref<{ subject: string; capability: ResourceCapability; role: AclRole }>({
  subject: '',
  capability: 'READ',
  role: 'EDITOR',
})

const visibilityOptions = [
  { value: 'WORKSPACE', label: '工作区可见' },
  { value: 'SHARED', label: '指定成员 / 角色' },
  { value: 'PRIVATE', label: '仅自己与管理员' },
]
const capabilityOptions = [
  { value: 'READ', label: '可读' },
  { value: 'WRITE', label: '可写' },
  { value: 'MANAGE', label: '可管理' },
]
const roleOptions = [
  { value: 'OWNER', label: '所有者' },
  { value: 'ADMIN', label: '管理员' },
  { value: 'EDITOR', label: '编辑' },
  { value: 'VIEWER', label: '只读' },
]
const CAPABILITY_LABEL: Record<string, string> = { READ: '可读', WRITE: '可写', MANAGE: '可管理' }
const subjectOptions = computed(() => [
  ...members.value.map((m) => ({ value: `user:${m.user_id}`, label: `${m.display_name || m.email}（${roleOptions.find((r) => r.value === m.role)?.label ?? '成员'}）` })),
  ...roleOptions.map((r) => ({ value: `role:${r.value}`, label: `角色：${r.label}` })),
])

const effectiveLabel = computed(() => permissions.value?.effective_capabilities.map((item) => CAPABILITY_LABEL[item] ?? item).join(' / ') || '—')

function resetDraft() {
  draft.value = { subject: '', capability: 'READ', role: 'EDITOR' }
}

async function load() {
  if (!props.open || !props.resourceId) return
  loading.value = true
  try {
    const wsId = app.currentWorkspaceId
    const [p, m] = await Promise.all([
      props.resourceType === 'CONTENT'
        ? getAssetPermissions(wsId, props.resourceId)
        : getCollectionPermissions(wsId, props.resourceId),
      listMembers(wsId).catch(() => []),
    ])
    permissions.value = p
    members.value = m
    visibility.value = p.visibility
    grants.value = p.grants.map((g) => ({
      subject_type: g.subject_type,
      user_id: g.user_id ?? null,
      role: g.role ?? null,
      capability: g.capability,
    }))
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '读取权限失败', 'bad')
  } finally {
    loading.value = false
  }
}

watch(() => [props.open, props.resourceId], load)

function addGrant() {
  const value = draft.value.subject
  if (!value) return
  const grant: PermissionGrantIn = value.startsWith('user:')
    ? { subject_type: 'USER', user_id: value.slice(5), role: null, capability: draft.value.capability }
    : {
        subject_type: 'ROLE',
        user_id: null,
        role: value.slice(5) as AclRole,
        capability: draft.value.capability,
      }
  const key = `${grant.subject_type}:${grant.user_id ?? grant.role}:${grant.capability}`
  if (grants.value.some((g) => `${g.subject_type}:${g.user_id ?? g.role}:${g.capability}` === key)) {
    app.toast('这条授权已经存在', 'bad')
    return
  }
  grants.value.push(grant)
  resetDraft()
}

function grantLabel(grant: PermissionGrantIn) {
  if (grant.subject_type === 'USER') {
    const member = members.value.find((m) => m.user_id === grant.user_id)
    return member?.display_name || member?.email || grant.user_id || '成员'
  }
  return roleOptions.find((r) => r.value === grant.role)?.label ?? grant.role ?? '角色'
}

function removeGrant(index: number) {
  grants.value.splice(index, 1)
}

async function save() {
  if (!props.resourceId) return
  if (visibility.value === 'SHARED' && !grants.value.length) {
    app.toast('共享资源至少需要一条授权', 'bad')
    return
  }
  saving.value = true
  try {
    const payload = {
      visibility: visibility.value,
      grants: visibility.value === 'SHARED' ? grants.value : [],
    }
    const next =
      props.resourceType === 'CONTENT'
        ? await setAssetPermissions(app.currentWorkspaceId, props.resourceId, payload)
        : await setCollectionPermissions(app.currentWorkspaceId, props.resourceId, payload)
    permissions.value = next
    emit('saved', next)
    emit('close')
    app.toast('权限已保存', 'ok')
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '保存权限失败', 'bad')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <BaseModal
    :open="open"
    :title="resourceType === 'CONTENT' ? '资产权限' : '集合权限'"
    :subtitle="resourceTitle ? `《${resourceTitle}》的可见范围与授权。` : '设置可见范围与授权。' "
    :width="640"
    @close="emit('close')"
  >
    <div class="col gap-4">
      <div v-if="loading" class="col gap-2">
        <div v-for="i in 3" :key="i" class="skeleton" style="height: 46px" />
      </div>
      <template v-else>
        <div class="card card--pad" style="background: var(--surface-2)">
          <div class="row gap-2" style="align-items: center">
            <ShieldCheck :size="15" />
            <span class="section__title">我的有效权限</span>
            <span class="spacer" />
            <span class="mono muted">{{ effectiveLabel }}</span>
          </div>
        </div>

        <div class="field">
          <label class="field__label">可见范围</label>
          <BaseSelect v-model="visibility" :options="visibilityOptions" />
        </div>

        <template v-if="visibility === 'SHARED'">
          <div class="section">
            <div class="section__head">
              <span class="section__title">授权</span>
              <span class="mono muted">{{ grants.length }} 条</span>
            </div>
            <div class="col gap-2">
              <div v-for="(g, i) in grants" :key="`${g.subject_type}-${g.user_id ?? g.role}-${g.capability}-${i}`" class="row gap-2 card card--pad" style="padding: var(--s2-5) var(--s3)">
                <span class="grow">{{ grantLabel(g) }}</span>
                <span class="chip chip--plain">{{ CAPABILITY_LABEL[g.capability] ?? g.capability }}</span>
                <button class="icon-btn" aria-label="移除授权" @click="removeGrant(i)"><Trash2 :size="13" /></button>
              </div>
              <div class="row gap-2" style="flex-wrap: wrap">
                <BaseSelect v-model="draft.subject" :options="subjectOptions" placeholder="选择成员或角色" width="230px" />
                <BaseSelect v-model="draft.capability" :options="capabilityOptions" width="110px" />
                <button class="btn btn--sm" :disabled="!draft.subject" @click="addGrant"><Plus :size="13" />添加</button>
              </div>
            </div>
          </div>
        </template>

        <p class="muted" style="font-size: var(--text-caption); line-height: 1.6">
          可见范围决定谁可以查看和修改。
        </p>
      </template>
    </div>
    <template #footer>
      <button class="btn" @click="emit('close')">取消</button>
      <button class="btn btn--primary" :disabled="loading || saving" @click="save">
        <Loader2 v-if="saving" :size="14" class="spin" />保存权限
      </button>
    </template>
  </BaseModal>
</template>
