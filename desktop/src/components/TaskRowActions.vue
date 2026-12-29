<script setup lang="ts">
import { ref } from 'vue'
import { Pencil, RotateCcw, ScrollText, Trash2, X } from 'lucide-vue-next'
import BaseModal from '@/components/BaseModal.vue'
import { cancelTask, deleteTask, updateTask } from '@/api'
import { retryTask } from '@/api/recipes-tasks'
import type { Task } from '@/api/types'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ task: Task; workspaceId: string }>()
const emit = defineEmits<{ detail: [taskId: string]; changed: [] }>()
const app = useAppStore()

const busy = ref('')
const editOpen = ref(false)
const editForm = ref({
  priority: 0,
  maxRetries: 3,
  availableAt: '',
  input: '{}',
})

function localDateTime(value: string): string {
  const date = new Date(value)
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return shifted.toISOString().slice(0, 16)
}

function openEdit() {
  editForm.value = {
    priority: props.task.priority,
    maxRetries: props.task.max_retries ?? 3,
    availableAt: localDateTime(props.task.available_at ?? props.task.created_at),
    input: JSON.stringify(props.task.input ?? {}, null, 2),
  }
  editOpen.value = true
}

async function saveEdit() {
  const priority = Number(editForm.value.priority)
  if (!Number.isFinite(priority) || priority < -100 || priority > 100) {
    app.toast('优先级需在 -100 到 100 之间', 'bad')
    return
  }
  const maxRetries = Number(editForm.value.maxRetries)
  if (!Number.isInteger(maxRetries) || maxRetries < 0 || maxRetries > 10) {
    app.toast('最大重试需为 0 到 10 的整数', 'bad')
    return
  }
  const availableAt = new Date(editForm.value.availableAt)
  if (!editForm.value.availableAt || Number.isNaN(availableAt.getTime())) {
    app.toast('请选择有效的可执行时间', 'bad')
    return
  }
  let input: Record<string, unknown>
  try {
    const parsed = JSON.parse(editForm.value.input)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('input 必须是 JSON 对象')
    input = parsed as Record<string, unknown>
  } catch (error) {
    app.toast(error instanceof Error ? error.message : 'JSON 格式不正确', 'bad')
    return
  }
  busy.value = 'edit'
  try {
    await updateTask(props.workspaceId, props.task.id, {
      priority,
      max_retries: maxRetries,
      available_at: availableAt.toISOString(),
      input,
    })
    editOpen.value = false
    app.toast('任务已更新', 'ok')
    emit('changed')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '更新失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function retry() {
  busy.value = 'retry'
  try {
    await retryTask(props.workspaceId, props.task.id, '手动重试')
    app.toast('任务已重新入队', 'ok')
    emit('changed')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '重试失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function cancel() {
  busy.value = 'cancel'
  try {
    await cancelTask(props.workspaceId, props.task.id)
    app.toast('已请求取消', 'ok')
    emit('changed')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '取消失败', 'bad')
  } finally {
    busy.value = ''
  }
}

async function remove() {
  const ok = await app.confirm({ title: '删除历史任务记录', body: '删除这条历史任务记录？删除后不能恢复。', confirmText: '删除', danger: true })
  if (!ok) return
  busy.value = 'delete'
  try {
    await deleteTask(props.workspaceId, props.task.id)
    app.toast('历史任务已删除', 'ok')
    emit('changed')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '删除失败', 'bad')
  } finally {
    busy.value = ''
  }
}

const editable = () => ['PENDING', 'READY', 'RETRYING'].includes(props.task.status)
const cancellable = () => ['PENDING', 'READY', 'RUNNING', 'RETRYING', 'WAITING'].includes(props.task.status)
const deletable = () => ['SUCCEEDED', 'FAILED', 'CANCELLED'].includes(props.task.status)
</script>

<template>
  <button class="btn btn--sm btn--ghost" @click="emit('detail', task.id)"><ScrollText :size="12" />详情</button>
  <button v-if="task.status === 'FAILED'" class="btn btn--sm" :disabled="!!busy" @click="retry">
    <RotateCcw :size="12" />{{ busy === 'retry' ? '重试中…' : '重试' }}
  </button>
  <button v-if="cancellable()" class="btn btn--sm" :disabled="!!busy" @click="cancel">
    <X :size="12" />{{ busy === 'cancel' ? '取消中…' : '取消' }}
  </button>
  <button v-if="editable()" class="btn btn--sm btn--ghost" :disabled="!!busy" @click="openEdit">
    <Pencil :size="12" />编辑
  </button>
  <button v-if="deletable()" class="btn btn--sm btn--ghost" :disabled="!!busy" @click="remove">
    <Trash2 :size="12" />{{ busy === 'delete' ? '删除中…' : '删除' }}
  </button>

  <BaseModal :open="editOpen" title="编辑排队任务" subtitle="仅尚未执行的 PENDING / READY / RETRYING 任务可修改。" :width="620" @close="editOpen = false">
    <div class="task-edit">
      <div class="task-edit__grid">
        <label class="field"><span class="field__label">优先级 -100 到 100</span><input v-model.number="editForm.priority" class="input" type="number" min="-100" max="100" /></label>
        <label class="field"><span class="field__label">最大重试 0 到 10</span><input v-model.number="editForm.maxRetries" class="input" type="number" min="0" max="10" /></label>
      </div>
      <label class="field"><span class="field__label">可执行时间</span><input v-model="editForm.availableAt" class="input" type="datetime-local" /></label>
      <label class="field"><span class="field__label">输入 JSON</span><textarea v-model="editForm.input" class="input task-edit__json mono" spellcheck="false" /></label>
    </div>
    <template #footer>
      <button class="btn" :disabled="!!busy" @click="editOpen = false">取消</button>
      <button class="btn btn--primary" :disabled="busy === 'edit'" @click="saveEdit">{{ busy === 'edit' ? '保存中…' : '保存修改' }}</button>
    </template>
  </BaseModal>
</template>

<style scoped>
.task-edit { display: grid; gap: var(--s3); }
.task-edit__grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s2-5); }
.task-edit__json { min-height: 220px; resize: vertical; user-select: text; }
.field { display: grid; gap: var(--s1-5); }
.field__label { color: var(--ink-3); font-size: var(--text-caption); font-weight: var(--fw-semibold); }
@media (width <= 640px) { .task-edit__grid { grid-template-columns: 1fr; } }
</style>