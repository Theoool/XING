<script setup lang="ts">
import { NButton, NEmpty, NSpin, NTag } from '@/components/ui/naive-shim'
import { computed, onBeforeUnmount, ref, watch } from 'vue'

import {
  exportIllustrations,
  fetchIllustrations,
  rejectCandidate,
  rerunSlot,
  runIllustrations,
  selectCandidate,
  type IllustrationCandidate,
  type IllustrationList,
  type IllustrationSlot,
} from '@/api/illustrations'
import { errorMessage } from '@/api/client'
import { saveBlob } from '@/lib/download'

const props = defineProps<{
  workspaceId: string
  contentId: string
  versionNumber?: number
  visible: boolean
}>()

const emit = defineEmits<{ changed: [] }>()

const data = ref<IllustrationList | null>(null)
const loading = ref(false)
const busy = ref(false)
const planning = ref(false)
const error = ref('')
const styleKey = ref('editorial_film')
const STYLE_OPTIONS = [
  { value: 'editorial_film', label: '纪实胶片' },
  { value: 'documentary', label: '纪实摄影' },
  { value: 'illustration', label: '编辑插画' },
  { value: 'minimal_graphic', label: '极简图形' },
  { value: 'warm_life', label: '温暖生活' },
] as const
let pollTimer: number | null = null
let pollUntil = 0

const activeSlots = computed(
  () => data.value?.slots.filter((slot) => slot.status === 'PLANNED' || slot.status === 'RUNNING') ?? [],
)
const doneCount = computed(
  () => data.value?.slots.filter((slot) => slot.status !== 'PLANNED' && slot.status !== 'RUNNING').length ?? 0,
)
const pendingCount = computed(
  () => data.value?.slots.filter((slot) => slot.status === 'CANDIDATES_READY' && slot.candidates.length > 0).length ?? 0,
)

function stopPoll() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

function schedulePoll() {
  stopPoll()
  if (!props.visible) return
  const running = data.value?.slots.some((slot) => slot.status === 'PLANNED' || slot.status === 'RUNNING')
  if (!running && Date.now() > pollUntil) return
  pollTimer = window.setTimeout(() => void load(), 2500)
}

async function load() {
  if (!props.workspaceId || !props.contentId) return
  loading.value = !data.value
  error.value = ''
  try {
    data.value = await fetchIllustrations(props.workspaceId, props.contentId, props.versionNumber)
    const existingStyle = data.value.slots[0]?.style_key
    if (existingStyle && STYLE_OPTIONS.some((item) => item.value === existingStyle)) styleKey.value = existingStyle
    if (data.value.slots.length) planning.value = false
    else if (Date.now() > pollUntil) planning.value = false
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    loading.value = false
    schedulePoll()
  }
}

async function runPlan() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    pollUntil = Date.now() + 600_000
    planning.value = true
    await runIllustrations(props.workspaceId, props.contentId, {
      max_inline: 3,
      auto_attach: true,
      style_key: styleKey.value,
      force: Boolean(data.value?.slots.length),
    })
    await load()
    emit('changed')
    schedulePoll()
  } catch (err) {
    planning.value = false
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function rerun(slot: IllustrationSlot) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    pollUntil = Date.now() + 600_000
    planning.value = true
    await rerunSlot(props.workspaceId, slot.id)
    await load()
    emit('changed')
    schedulePoll()
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function choose(candidate: IllustrationCandidate) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await selectCandidate(props.workspaceId, candidate.id)
    await load()
    emit('changed')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function downloadZip() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const { blob, filename } = await exportIllustrations(props.workspaceId, props.contentId, props.versionNumber)
    await saveBlob(blob, filename || 'illustrated.zip')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function acceptAll() {
  if (busy.value || !data.value?.slots.length) return
  busy.value = true
  error.value = ''
  try {
    for (const slot of data.value.slots) {
      if (slot.selected_candidate_id) continue
      const best = slot.candidates[0]
      if (!best) continue
      await selectCandidate(props.workspaceId, best.id)
    }
    await load()
    emit('changed')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

async function reject(candidate: IllustrationCandidate) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await rejectCandidate(props.workspaceId, candidate.id)
    await load()
    emit('changed')
  } catch (err) {
    error.value = errorMessage(err)
  } finally {
    busy.value = false
  }
}

function roleLabel(slot: IllustrationSlot) {
  return slot.role === 'COVER' ? '封面' : `内文 ${slot.anchor_segment_index ?? ''}`
}

function statusLabel(status: string) {
  const map: Record<string, string> = {
    PLANNED: '待配图',
    RUNNING: '找图中',
    CANDIDATES_READY: '待选',
    SELECTED: '已选',
    STALE: '需重定位',
    SKIPPED: '已跳过',
    FAILED: '失败',
  }
  return map[status] ?? status
}

function statusType(status: string): 'default' | 'success' | 'warning' | 'error' | 'info' {
  if (status === 'SELECTED') return 'success'
  if (status === 'STALE' || status === 'FAILED') return 'error'
  if (status === 'RUNNING' || status === 'PLANNED') return 'info'
  if (status === 'CANDIDATES_READY') return 'warning'
  return 'default'
}

function sourceLabel(source: string) {
  return source === 'LIBRARY' ? '素材库' : source === 'WEB' ? '网络' : 'AI'
}

function licenseLabel(license: string) {
  const map: Record<string, string> = {
    LICENSE_FREE: '免费授权',
    CC_BY: 'CC BY',
    CC_BY_SA: 'CC BY-SA',
    PUBLIC_DOMAIN: '公共领域',
    CC0: 'CC0',
    OWNED: '自有',
    UNKNOWN: '来源待核',
    EDITORIAL_USE: '编辑用途',
    ALL_RIGHTS_RESERVED: '保留权利',
  }
  return map[license] ?? license
}

watch(
  () => [props.visible, props.workspaceId, props.contentId, props.versionNumber] as const,
  ([visible]) => {
    if (visible) {
      pollUntil = Date.now() + 10_000
      void load()
    } else stopPoll()
  },
  { immediate: true },
)

onBeforeUnmount(stopPoll)
</script>

<template>
  <div class="illustration-panel">
    <div class="panel-head">
      <div>
        <span class="eyebrow">成稿配图</span>
        <h3>先搜素材库，再搜网络，最后才用 AI</h3>
      </div>
      <div class="row gap-2">
        <select v-model="styleKey" class="input style-select" :disabled="busy || planning" aria-label="配图风格">
          <option v-for="item in STYLE_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
        <NButton size="small" secondary :loading="loading" @click="load">刷新</NButton>
        <NButton size="small" secondary :loading="busy" @click="downloadZip">导出 ZIP</NButton>
        <NButton v-if="pendingCount" size="small" secondary :loading="busy" @click="acceptAll">采用全部候选</NButton>
        <NButton size="small" type="primary" :loading="busy" @click="runPlan">
          {{ data?.slots.length ? '重新策划' : '自动配图' }}
        </NButton>
      </div>
    </div>

    <p v-if="error" class="panel-error">{{ error }}</p>

    <div v-if="planning || activeSlots.length" class="panel-progress">
      <NSpin size="small" />
      <div>
        <b v-if="planning && !data?.slots.length">正在拆分配图槽位…</b>
        <b v-else>正在配图：{{ doneCount }} / {{ data?.slots.length ?? 0 }} 已完成</b>
        <span v-if="activeSlots.length">
          当前：{{ activeSlots[0].role === 'COVER' ? '封面' : `内文 ${activeSlots[0].anchor_segment_index ?? ''}` }} · {{ activeSlots[0].status === 'RUNNING' ? '找图 / 视觉复核中' : '排队中' }}
        </span>
        <small>封面通常最慢（Pexels 下载 + 视觉复核 + 可能 AI 兜底），整篇约 2~4 分钟。</small>
      </div>
    </div>

    <div v-if="loading && !data" class="panel-loading"><NSpin size="small" /> 正在读取配图…</div>

    <NEmpty v-else-if="!data?.slots.length" description="还没有配图方案">
      <template #extra>
        <NButton size="small" secondary :loading="busy" @click="downloadZip">导出 ZIP</NButton>
        <NButton v-if="pendingCount" size="small" secondary :loading="busy" @click="acceptAll">采用全部候选</NButton>
        <NButton size="small" type="primary" :loading="busy" @click="runPlan">
          {{ data?.slots.length ? '重新策划' : '自动配图' }}
        </NButton>
      </template>
    </NEmpty>

    <div v-else class="slot-list">
      <section v-for="slot in data.slots" :key="slot.id" class="slot-card">
        <div class="slot-head">
          <div class="row gap-2">
            <NTag size="small" :type="slot.role === 'COVER' ? 'info' : 'default'">{{ roleLabel(slot) }}</NTag>
            <NTag size="small" :type="statusType(slot.status)">{{ statusLabel(slot.status) }}</NTag>
            <span class="mono muted">{{ slot.aspect_ratio }}</span>
          </div>
          <NButton size="tiny" secondary :loading="busy" @click="rerun(slot)">重新找图</NButton>
        </div>

        <p class="slot-purpose">{{ slot.purpose }}</p>
        <p class="slot-search">搜图：{{ slot.search_brief || slot.visual_brief }}</p>
        <p class="slot-brief">{{ slot.visual_brief }}</p>
        <p v-if="slot.anchor_text" class="slot-anchor">锚点：{{ slot.anchor_text.slice(0, 90) }}…</p>

        <div v-if="slot.candidates.length" class="candidate-grid">
          <article
            v-for="candidate in slot.candidates"
            :key="candidate.id"
            class="candidate"
            :class="{ 'is-selected': slot.selected_candidate_id === candidate.id }"
          >
            <div class="candidate-image">
              <img v-if="candidate.media.thumb_url || candidate.media.url" :src="candidate.media.thumb_url || candidate.media.url || ''" alt="" />
              <span v-else class="image-fallback">无预览</span>
            </div>
            <div class="candidate-meta">
              <NTag size="tiny" :type="candidate.source_type === 'LIBRARY' ? 'success' : candidate.source_type === 'WEB' ? 'info' : 'warning'">
                {{ sourceLabel(candidate.source_type) }}
              </NTag>
              <span v-if="candidate.media.provider" class="provider">{{ candidate.media.provider }}</span>
              <span class="license">{{ licenseLabel(candidate.media.license_type) }}</span>
              <span v-if="candidate.vision_score != null" class="vision mono">视觉 {{ Math.round(candidate.vision_score * 100) }}</span>
              <span class="score mono">{{ Math.round(candidate.score * 100) }}</span>
            </div>
            <p class="candidate-reason">{{ candidate.reason }}</p>
            <p v-if="candidate.vision_reason" class="candidate-vision">{{ candidate.vision_reason }}</p>
            <div class="candidate-actions">
              <NButton
                size="tiny"
                :type="slot.selected_candidate_id === candidate.id ? 'primary' : 'default'"
                :disabled="slot.selected_candidate_id === candidate.id"
                @click="choose(candidate)"
              >{{ slot.selected_candidate_id === candidate.id ? '已选' : '用这张' }}</NButton>
              <NButton size="tiny" secondary @click="reject(candidate)">不用</NButton>
            </div>
          </article>
        </div>
        <div v-else class="slot-empty">
          <span>{{ slot.status === 'RUNNING' ? 'Agent 正在找图…' : '暂无候选，点“重新找图”再试' }}</span>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.style-select { width: 112px; height: 28px; padding: 0 8px; font-size: var(--text-xs); }
.illustration-panel { display: flex; flex-direction: column; gap: 16px; }
.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.panel-head h3 { margin: 4px 0 0; font-size: 18px; font-weight: 600; }
.panel-error { color: var(--bad); font-size: 13px; margin: 0; }
.panel-loading { display: flex; align-items: center; gap: 10px; color: var(--muted); font-size: 13px; padding: 24px 0; }
.panel-progress { display: flex; align-items: flex-start; gap: 12px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 8px; background: var(--bg); }
.panel-progress div { display: flex; flex-direction: column; gap: 3px; font-size: 13px; }
.panel-progress b { font-weight: 600; }
.panel-progress span { color: var(--muted); }
.panel-progress small { color: var(--muted); font-size: 11px; }
.slot-list { display: flex; flex-direction: column; gap: 14px; }
.slot-card { border: 1px solid var(--line); border-radius: 10px; padding: 14px; background: var(--surface); }
.slot-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.slot-purpose { margin: 10px 0 4px; font-size: 14px; font-weight: 600; }
.slot-search { margin: 0 0 3px; color: var(--accent); font-size: 12px; }
.slot-brief { margin: 0; color: var(--muted); font-size: 13px; line-height: 1.6; }
.slot-anchor { margin: 8px 0 0; color: var(--muted); font-size: 12px; border-left: 2px solid var(--line); padding-left: 8px; }
.candidate-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 12px; margin-top: 12px; }
.candidate { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; background: var(--bg); display: flex; flex-direction: column; }
.candidate.is-selected { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
.candidate-image { aspect-ratio: 16 / 9; background: var(--line); display: flex; align-items: center; justify-content: center; overflow: hidden; }
.candidate-image img { width: 100%; height: 100%; object-fit: cover; }
.image-fallback { color: var(--muted); font-size: 12px; }
.candidate-meta { display: flex; align-items: center; gap: 6px; padding: 8px 10px 0; font-size: 12px; color: var(--muted); }
.provider { color: var(--muted); font-size: 10px; text-transform: uppercase; }
.license { margin-left: auto; }
.score { color: var(--accent); font-weight: 600; }
.vision { color: var(--ok); font-size: 11px; }
.candidate-reason { margin: 6px 10px; font-size: 12px; line-height: 1.5; color: var(--muted); min-height: 36px; }
.candidate-vision { margin: 0 10px 8px; font-size: 11px; line-height: 1.45; color: var(--ok); }
.candidate-actions { display: flex; gap: 6px; padding: 0 10px 10px; margin-top: auto; }
.slot-empty { margin-top: 10px; padding: 16px; border: 1px dashed var(--line); border-radius: 8px; color: var(--muted); font-size: 13px; text-align: center; }
</style>
