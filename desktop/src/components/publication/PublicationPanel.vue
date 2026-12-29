<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ExternalLink, Plus, RefreshCw } from 'lucide-vue-next'

import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import AsyncStatePanel from '@/components/AsyncStatePanel.vue'
import BrowserPublishPanel from '@/components/publication/BrowserPublishPanel.vue'
import {
  listPublicationMetrics,
  listPublications,
  recordPublicationMetrics,
  registerPublication,
  type AgeBucket,
  type MetricsInput,
  type PerformanceSnapshot,
  type Publication,
} from '@/api/publications'
import { errorMessage } from '@/api/client'

const props = defineProps<{ workspaceId: string; contentId: string }>()
const emit = defineEmits<{ changed: [] }>()

const rows = ref<Publication[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const publishOpen = ref(false)
const metricsOpen = ref(false)
const activePublication = ref<Publication | null>(null)
const metrics = ref<PerformanceSnapshot[]>([])
const metricsLoading = ref(false)
const saving = ref(false)

const publishForm = ref({
  platform: 'WECHAT',
  publish_url: '',
  external_post_id: '',
  published_at: new Date().toISOString().slice(0, 16),
})

const emptyMetrics = (): MetricsInput => ({
  age_bucket: '24H',
  views: 0,
  likes: 0,
  comments: 0,
  shares: 0,
  saves: 0,
  followers_gained: 0,
  watch_time_ms: 0,
  completion_rate: null,
})
const metricsForm = ref<MetricsInput>(emptyMetrics())

const platformLabel: Record<string, string> = {
  WECHAT: '公众号',
  XIAOHONGSHU: '小红书',
  ZHIHU: '知乎',
  BILIBILI: 'B 站',
  DOUYIN: '抖音',
  WEBSITE: '网站',
  OTHER: '其他',
}
const bucketLabel: AgeBucket[] = ['1H', '6H', '24H', '72H', '7D', '30D']
/* 原来由 <option> 内联给出的下拉选项。 */
const PLATFORM_OPTIONS = [
  { value: 'WECHAT', label: '公众号' },
  { value: 'XIAOHONGSHU', label: '小红书' },
  { value: 'ZHIHU', label: '知乎' },
  { value: 'BILIBILI', label: 'B 站' },
  { value: 'DOUYIN', label: '抖音' },
  { value: 'WEBSITE', label: '网站' },
  { value: 'OTHER', label: '其他' },
]
const bucketOptions = bucketLabel.map((bucket) => ({ value: bucket, label: bucket }))

const fmt = (value: string | null) => (value ? new Date(value).toLocaleString('zh-CN') : '—')
const pct = (value: number | null) => (value == null ? '—' : `${(value * 100).toFixed(1)}%`)
const numberFmt = (value: number) => new Intl.NumberFormat('zh-CN').format(value)

async function load() {
  if (!props.workspaceId || !props.contentId) return
  loading.value = true
  error.value = null
  try {
    rows.value = await listPublications(props.workspaceId, props.contentId)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function openMetrics(row: Publication) {
  activePublication.value = row
  metricsOpen.value = true
  metricsLoading.value = true
  metrics.value = []
  metricsForm.value = emptyMetrics()
  try {
    metrics.value = await listPublicationMetrics(props.workspaceId, row.id)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    metricsLoading.value = false
  }
}

async function submitPublish() {
  if (!publishForm.value.platform.trim()) return
  saving.value = true
  try {
    const row = await registerPublication(props.workspaceId, props.contentId, {
      platform: publishForm.value.platform.trim().toUpperCase(),
      publish_url: publishForm.value.publish_url.trim() || null,
      external_post_id: publishForm.value.external_post_id.trim() || null,
      published_at: publishForm.value.published_at
        ? new Date(publishForm.value.published_at).toISOString()
        : null,
    })
    publishOpen.value = false
    await load()
    emit('changed')
    await openMetrics(row)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    saving.value = false
  }
}

async function submitMetrics() {
  if (!activePublication.value) return
  saving.value = true
  try {
    await recordPublicationMetrics(props.workspaceId, activePublication.value.id, {
      ...metricsForm.value,
      completion_rate:
        metricsForm.value.completion_rate == null
          ? null
          : Number(metricsForm.value.completion_rate),
    })
    metrics.value = await listPublicationMetrics(props.workspaceId, activePublication.value.id)
    emit('changed')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    saving.value = false
  }
}

const latest = computed(() => {
  if (!metrics.value.length) return null
  const sorted = [...metrics.value].sort(
    (a, b) => bucketLabel.indexOf(a.age_bucket) - bucketLabel.indexOf(b.age_bucket),
  )
  return sorted[sorted.length - 1] ?? null
})

watch(() => [props.workspaceId, props.contentId], load, { immediate: true })
</script>

<template>
  <section class="pub-panel">
    <BrowserPublishPanel :workspace-id="workspaceId" :content-id="contentId" @changed="load" />
    <header class="pub-head">
      <div>
        <span class="eyebrow">发布记录</span>
        <h3>发布记录与表现</h3>
      </div>
      <div class="row gap-2">
        <button class="btn btn--sm" :disabled="loading" @click="load">
          <RefreshCw :size="13" />刷新
        </button>
        <button class="btn btn--sm btn--primary" @click="publishOpen = true">
          <Plus :size="13" />登记发布
        </button>
      </div>
    </header>

    <AsyncStatePanel
      :loading="loading"
      :error="error"
      :empty="!rows.length"
      empty-title="还没有发布记录"
      empty-body="内容定稿后可在这里登记公众号、小红书、知乎等平台，并回填表现数据。"
      @retry="load"
    >
      <template #empty-action>
        <button class="btn btn--sm btn--primary" @click="publishOpen = true">登记第一次发布</button>
      </template>

      <div class="pub-list">
        <article v-for="row in rows" :key="row.id" class="pub-row">
          <div class="pub-row__main">
            <div class="row gap-2" style="flex-wrap: wrap">
              <span class="chip chip--ok">{{ platformLabel[row.platform] ?? row.platform }}</span>
              <span class="chip chip--plain">{{ row.status }}</span>
              <span class="mono muted">{{ fmt(row.published_at ?? row.created_at) }}</span>
            </div>
            <a v-if="row.publish_url" :href="row.publish_url" target="_blank" rel="noreferrer" class="pub-link">
              {{ row.publish_url }} <ExternalLink :size="11" />
            </a>
            <span v-else class="muted">没有填写发布链接</span>
          </div>
          <button class="btn btn--sm" @click="openMetrics(row)">录入 / 查看指标</button>
        </article>
      </div>
    </AsyncStatePanel>

    <BaseModal
      :open="publishOpen"
      title="登记发布"
      subtitle="手动登记发布记录。"
      :width="540"
      @close="publishOpen = false"
    >
      <div class="col gap-4">
        <div class="grid-2">
          <label class="field">
            <span class="field__label">平台</span>
            <BaseSelect v-model="publishForm.platform" :options="PLATFORM_OPTIONS" aria-label="平台" />
          </label>
          <label class="field">
            <span class="field__label">发布时间</span>
            <input v-model="publishForm.published_at" class="input" type="datetime-local" />
          </label>
        </div>
        <label class="field">
          <span class="field__label">发布链接</span>
          <input v-model="publishForm.publish_url" class="input" placeholder="https://..." />
        </label>
        <label class="field">
          <span class="field__label">平台内容 ID（可选）</span>
          <input v-model="publishForm.external_post_id" class="input mono" placeholder="平台侧的文章 ID" />
        </label>
      </div>
      <template #footer>
        <button class="btn" @click="publishOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="saving" @click="submitPublish">
          {{ saving ? '登记中…' : '登记发布' }}
        </button>
      </template>
    </BaseModal>

    <BaseModal
      :open="metricsOpen"
      :title="activePublication ? `表现数据 · ${platformLabel[activePublication.platform] ?? activePublication.platform}` : '表现数据'"
      subtitle="同一时间段的重复记录会覆盖原数据。"
      :width="680"
      @close="metricsOpen = false"
    >
      <AsyncStatePanel :loading="metricsLoading" :error="error" :empty="false">
        <div class="metrics-summary" v-if="metrics.length">
          <div><span>最新浏览</span><strong>{{ numberFmt(latest?.views ?? 0) }}</strong></div>
          <div><span>互动率</span><strong>{{ pct(latest?.engagement_rate ?? null) }}</strong></div>
          <div><span>完播率</span><strong>{{ pct(latest?.completion_rate ?? null) }}</strong></div>
          <div><span>涨粉</span><strong>{{ numberFmt(latest?.followers_gained ?? 0) }}</strong></div>
        </div>

        <div v-if="metrics.length" class="metrics-table">
          <div class="metrics-table__head">
            <span>时间桶</span><span>浏览</span><span>赞</span><span>评</span><span>转</span><span>藏</span><span>互动率</span>
          </div>
          <div v-for="row in metrics" :key="row.id" class="metrics-table__row">
            <span class="mono">{{ row.age_bucket }}</span>
            <span>{{ numberFmt(row.views) }}</span>
            <span>{{ numberFmt(row.likes) }}</span>
            <span>{{ numberFmt(row.comments) }}</span>
            <span>{{ numberFmt(row.shares) }}</span>
            <span>{{ numberFmt(row.saves) }}</span>
            <span>{{ pct(row.engagement_rate) }}</span>
          </div>
        </div>

        <div class="metrics-form">
          <div class="grid-2">
            <label class="field">
              <span class="field__label">时间桶</span>
              <BaseSelect v-model="metricsForm.age_bucket" :options="bucketOptions" aria-label="时间桶" />
            </label>
            <label class="field">
              <span class="field__label">浏览</span>
              <input v-model.number="metricsForm.views" class="input" type="number" min="0" />
            </label>
          </div>
          <div class="grid-4">
            <label class="field"><span class="field__label">赞</span><input v-model.number="metricsForm.likes" class="input" type="number" min="0" /></label>
            <label class="field"><span class="field__label">评论</span><input v-model.number="metricsForm.comments" class="input" type="number" min="0" /></label>
            <label class="field"><span class="field__label">转发</span><input v-model.number="metricsForm.shares" class="input" type="number" min="0" /></label>
            <label class="field"><span class="field__label">收藏</span><input v-model.number="metricsForm.saves" class="input" type="number" min="0" /></label>
          </div>
          <div class="grid-3">
            <label class="field"><span class="field__label">涨粉</span><input v-model.number="metricsForm.followers_gained" class="input" type="number" /></label>
            <label class="field"><span class="field__label">完播率 0–1</span><input v-model.number="metricsForm.completion_rate" class="input" type="number" min="0" max="1" step="0.01" /></label>
            <label class="field"><span class="field__label">观看时长 ms</span><input v-model.number="metricsForm.watch_time_ms" class="input" type="number" min="0" /></label>
          </div>
        </div>
      </AsyncStatePanel>
      <template #footer>
        <button class="btn" @click="metricsOpen = false">关闭</button>
        <button class="btn btn--primary" :disabled="saving || !activePublication" @click="submitMetrics">
          {{ saving ? '保存中…' : '保存这个时间桶' }}
        </button>
      </template>
    </BaseModal>
  </section>
</template>

<style scoped>
.pub-panel { display: grid; gap: var(--s3-5); }
.pub-head { display: flex; justify-content: space-between; align-items: flex-start; gap: var(--s3); }
.pub-head h3 { margin: var(--s1) 0 0; font-family: var(--font-display); font-size: var(--text-lead); }
.pub-list { display: grid; gap: var(--s2); }
.pub-row { display: flex; justify-content: space-between; align-items: center; gap: var(--s4); padding: var(--s3) var(--s3-5); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.pub-row__main { display: grid; gap: var(--s1-5); min-width: 0; }
.pub-link { display: inline-flex; align-items: center; gap: var(--s1); color: var(--accent); font-size: var(--text-caption); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.metrics-summary { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--s2); margin-bottom: var(--s3-5); }
.metrics-summary div { padding: var(--s2-5) var(--s3); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface-2); display: grid; gap: var(--s1); }
.metrics-summary span { color: var(--muted); font-size: var(--text-label); }
.metrics-summary strong { font-family: var(--font-display); font-size: var(--text-title-sm); }
.metrics-table { border: 1px solid var(--line); border-radius: var(--r-md); overflow: hidden; margin-bottom: var(--s4); }
.metrics-table__head, .metrics-table__row { display: grid; grid-template-columns: 60px repeat(6, 1fr); gap: var(--s2); padding: var(--s2) var(--s2-5); font-size: var(--text-caption); }
.metrics-table__head { background: var(--surface-2); color: var(--muted); }
.metrics-table__row { border-top: 1px solid var(--line); }
.metrics-form { display: grid; gap: var(--s2-5); }
.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr)); gap: var(--s2-5); }
.grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 150px), 1fr)); gap: var(--s2-5); }
.grid-4 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 140px), 1fr)); gap: var(--s2-5); }
@container viewport (width < 960px) {
  .metrics-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container viewport (width < 720px) {
  .metrics-table { overflow-x: auto; }
  .metrics-table__head, .metrics-table__row { min-width: 560px; }
}
</style>
