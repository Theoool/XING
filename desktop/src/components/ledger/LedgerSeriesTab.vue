<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, ref } from 'vue'

import { describeError } from '@/api/client'
import { queryKeys } from '@/api/queryKeys'
import {
  createSeries,
  listSeries,
  updateSeries,
  type SeriesStatus,
  type TopicSeries,
} from '@/api/topic-ledger'
import BaseModal from '@/components/BaseModal.vue'

const props = defineProps<{ workspaceId: string }>()

const STATUS_TEXT: Record<string, string> = {
  ACTIVE: '进行中',
  PAUSED: '已暂停',
  ARCHIVED: '已归档',
}

const queryClient = useQueryClient()
function invalidate() {
  void queryClient.invalidateQueries({ queryKey: queryKeys.ledger.all(props.workspaceId) })
}

const seriesQuery = useQuery({
  queryKey: computed(() => queryKeys.ledger.series(props.workspaceId)),
  queryFn: () => listSeries(props.workspaceId),
  enabled: computed(() => !!props.workspaceId),
})
const seriesList = computed<TopicSeries[]>(() => seriesQuery.data.value ?? [])

const busyId = ref('')
const actionError = ref('')

async function setStatus(row: TopicSeries, status: SeriesStatus) {
  if (busyId.value) return
  busyId.value = row.id
  actionError.value = ''
  try {
    await updateSeries(props.workspaceId, row.id, { status })
    invalidate()
  } catch (error) {
    actionError.value = describeError(error)
  } finally {
    busyId.value = ''
  }
}

/* ── 新建系列 ──────────────────────────────────────────────── */
const open = ref(false)
const busy = ref(false)
const formError = ref('')
const form = ref({ name: '', description: '', cadence: 1 })

function openModal() {
  form.value = { name: '', description: '', cadence: 1 }
  formError.value = ''
  open.value = true
}

async function submit() {
  const name = form.value.name.trim()
  if (name.length < 2) {
    formError.value = '系列名至少 2 个字（例如「AI 工具拆解」）'
    return
  }
  busy.value = true
  formError.value = ''
  try {
    await createSeries(props.workspaceId, {
      name,
      description: form.value.description.trim() ? form.value.description.trim() : null,
      cadence_per_week: Number(form.value.cadence) || 0,
    })
    open.value = false
    invalidate()
  } catch (error) {
    formError.value = describeError(error)
  } finally {
    busy.value = false
  }
}

function cadenceText(n: number): string {
  return n > 0 ? `每周 ${n} 篇` : '不定量'
}
</script>

<template>
  <div>
    <div class="query">
      <span class="lede">系列 = 一个能长期运营的栏目：一句话定位 + 每周节奏 + 挂在里面的卡。</span>
      <div class="query-right">
        <button type="button" class="btn btn--primary btn--sm" @click="openModal">新建系列</button>
      </div>
    </div>

    <p v-if="actionError" class="inline-error">{{ actionError }}</p>
    <p v-if="seriesQuery.isLoading.value" class="lede">正在加载系列…</p>
    <div v-else-if="!seriesList.length" class="empty-manuscript">
      <h3>还没有系列</h3>
      <p>给长期要做的栏目起个名字：它会有自己的卡、节奏和反馈。</p>
      <button type="button" class="btn btn--primary" @click="openModal">新建系列</button>
    </div>
    <div v-else class="series-list">
      <div v-for="row in seriesList" :key="row.id" class="series-row">
        <div class="row-main">
          <div class="series-name">
            {{ row.name }}
            <span class="chip">{{ STATUS_TEXT[row.status] ?? row.status }}</span>
          </div>
          <div v-if="row.description" class="entry-sub clamp-2">{{ row.description }}</div>
          <div class="entry-meta">
            {{ cadenceText(row.cadence_per_week) }} · 卡 {{ row.cards_total }} · 待处理
            {{ row.cards_open }} · 已排期 {{ row.cards_scheduled }} · 已选定 {{ row.cards_selected }}
          </div>
        </div>
        <div class="row-action">
          <template v-if="row.status === 'ACTIVE'">
            <button
              type="button"
              class="btn btn--text btn--sm"
              :disabled="busyId === row.id"
              @click="setStatus(row, 'PAUSED')"
            >
              暂停
            </button>
          </template>
          <template v-else-if="row.status === 'PAUSED'">
            <button
              type="button"
              class="btn btn--text btn--sm"
              :disabled="busyId === row.id"
              @click="setStatus(row, 'ACTIVE')"
            >
              恢复
            </button>
          </template>
          <button
            v-if="row.status !== 'ARCHIVED'"
            type="button"
            class="btn btn--text btn--sm"
            :disabled="busyId === row.id"
            @click="setStatus(row, 'ARCHIVED')"
          >
            归档
          </button>
        </div>
      </div>
    </div>

    <BaseModal
      :open="open"
      title="新建系列"
      subtitle="一个长期栏目：给谁看、多久一篇。"
      :width="560"
      @close="open = false"
    >
      <div class="field">
        <label class="field-label">系列名 <span>必填</span></label>
        <input v-model="form.name" class="input-line" maxlength="120" placeholder="例如：AI 工具拆解" />
      </div>
      <div class="field">
        <label class="field-label">一句话定位</label>
        <textarea
          v-model="form.description"
          class="textarea"
          rows="2"
          maxlength="600"
          placeholder="这一栏长期回答什么 / 给谁看"
        />
      </div>
      <div class="field">
        <label class="field-label">每周节奏 <span>0 = 不定量</span></label>
        <input v-model.number="form.cadence" class="input-line" type="number" min="0" max="21" />
      </div>
      <p v-if="formError" class="field-err">{{ formError }}</p>
      <template #footer>
        <button type="button" class="btn btn--text" @click="open = false">取消</button>
        <button type="button" class="btn btn--primary" :disabled="busy" @click="submit">
          {{ busy ? '正在创建…' : '建系列' }}
        </button>
      </template>
    </BaseModal>
  </div>
</template>

<style scoped>
.query { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); margin-bottom: var(--s2); }
.lede { font-size: var(--text-body-sm); color: var(--ink-3); }
.inline-error { margin: 0 0 var(--s2-5); font-size: var(--text-body-sm); color: var(--claret); }
.series-list { border-top: 1px solid var(--rule); }
.series-row { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); padding: var(--s3) 0; border-bottom: 1px solid var(--rule); }
.series-name { display: flex; align-items: center; gap: var(--s2); font-size: var(--text-lead); color: var(--ink); }
.row-main { min-width: 0; }
.row-action { display: flex; gap: var(--s1); flex-shrink: 0; }
</style>
