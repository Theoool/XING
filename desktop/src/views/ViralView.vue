<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NInput, NSelect } from 'naive-ui'
import { Sparkles } from 'lucide-vue-next'

import { errorMessage } from '@/api/client'
import {
  createViralReport,
  fetchViralLink,
  generateViralDraft,
  uploadViralVideo,
  getViralReport,
  listViralReports,
  type ViralAngle,
  type ViralMetrics,
  type ViralReport,
  type ViralReportSummary,
} from '@/api/viral'
import PageHead from '@/components/PageHead.vue'
import ViralReportPanel from '@/components/viral/ViralReportPanel.vue'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()
const route = useRoute()
const wsId = computed(() => app.currentWorkspaceId)

const platformOptions = [
  { label: '通用', value: 'generic' },
  { label: '小红书', value: 'xiaohongshu' },
  { label: '公众号', value: 'wechat' },
  { label: '抖音', value: 'douyin' },
  { label: '知乎', value: 'zhihu' },
  { label: 'B 站', value: 'bilibili' },
]
const PLATFORM_TEXT: Record<string, string> = Object.fromEntries(
  platformOptions.map((item) => [item.value, item.label]),
)
const STAGE_TEXT: Record<string, string> = {
  transcribe: '字幕提取',
  structure: '视频结构',
  analyze: '拆解',
  angles: '角度',
  draft: '成稿',
}
const PENDING = new Set([
  'QUEUED',
  'TRANSCRIBING',
  'STRUCTURING',
  'ANALYZING',
  'ANGLING',
  'ANGLES_READY',
  'GENERATING',
])

type MetricKey = 'likes' | 'comments' | 'shares' | 'saves' | 'views' | 'followers' | 'age_hours'

const metricFields: { key: MetricKey; label: string; placeholder: string }[] = [
  { key: 'likes', label: '点赞', placeholder: '1200' },
  { key: 'comments', label: '评论', placeholder: '80' },
  { key: 'shares', label: '转发', placeholder: '30' },
  { key: 'saves', label: '收藏', placeholder: '200' },
  { key: 'views', label: '播放/阅读', placeholder: '可选' },
  { key: 'followers', label: '作者粉丝', placeholder: '50000' },
  { key: 'age_hours', label: '发布小时', placeholder: '12' },
]

const form = ref({
  platform: 'xiaohongshu',
  title: '',
  body: '',
  author: '',
  source_url: '',
  likes: '',
  comments: '',
  shares: '',
  saves: '',
  views: '',
  followers: '',
  age_hours: '',
})

const reports = ref<ViralReportSummary[]>([])
const current = ref<ViralReport | null>(null)
const loadingList = ref(false)
const submitting = ref(false)
const fetchingLink = ref(false)
const generatingAngle = ref('')
const linkHint = ref('')
const errorText = ref('')
const mode = ref<'link' | 'video'>('link')
const videoFile = ref<File | null>(null)
const videoTitle = ref('')
const videoPlatform = ref('douyin')
const uploading = ref(false)
const videoInput = ref<HTMLInputElement | null>(null)
let pollTimer: ReturnType<typeof setTimeout> | null = null
let pollBusy = false
let pollStartedAt = 0

const canSubmit = computed(() => {
  if (!wsId.value || submitting.value) return false
  const hasText = Boolean(form.value.title.trim() && form.value.body.trim())
  return hasText || Boolean(form.value.source_url.trim())
})
const isPending = computed(() => (current.value ? PENDING.has(current.value.status) : false))
const failureText = computed(() => {
  const err = current.value?.error ?? {}
  const message = typeof err.message === 'string' ? err.message : ''
  const stage = typeof err.stage === 'string' ? (STAGE_TEXT[err.stage] ?? '') : ''
  if (message) return stage ? `${stage}失败：${message}` : message
  return stage ? `${stage}失败，可以换个角度重试` : '处理失败，请重试'
})

function platformLabel(platform: string): string {
  return PLATFORM_TEXT[platform] ?? platform
}

function buildMetrics(): ViralMetrics | undefined {
  const out: ViralMetrics = {}
  const raw: Record<MetricKey, string> = {
    likes: form.value.likes,
    comments: form.value.comments,
    shares: form.value.shares,
    saves: form.value.saves,
    views: form.value.views,
    followers: form.value.followers,
    age_hours: form.value.age_hours,
  }
  for (const key of Object.keys(raw) as MetricKey[]) {
    const text = raw[key].trim()
    if (!text) continue
    const num = Number(text)
    if (!Number.isFinite(num) || num < 0) continue
    if (key === 'age_hours') {
      if (num > 0) out.age_hours = num
    } else {
      out[key] = Math.floor(num)
    }
  }
  return Object.keys(out).length ? out : undefined
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

function schedulePoll() {
  stopPolling()
  if (!wsId.value || !current.value || !PENDING.has(current.value.status)) return
  pollTimer = setTimeout(() => void pollOnce(), 1800)
}

async function pollOnce() {
  if (pollBusy || !wsId.value || !current.value) return
  pollBusy = true
  const reportId = current.value.id
  try {
    const report = await getViralReport(wsId.value, reportId)
    if (current.value?.id !== reportId) return
    current.value = report
    if (report.status === 'DRAFT_READY') app.toast('成稿已生成，可以打开编辑了', 'ok')
    if (report.status === 'FAILED') app.toast(failureText.value, 'bad')
    if (PENDING.has(report.status) && Date.now() - pollStartedAt < 6 * 60_000) {
      schedulePoll()
    } else {
      stopPolling()
      void refreshList()
    }
  } catch (error) {
    errorText.value = errorMessage(error)
    schedulePoll()
  } finally {
    pollBusy = false
  }
}

async function refreshList() {
  if (!wsId.value) return
  loadingList.value = true
  try {
    reports.value = await listViralReports(wsId.value)
  } catch (error) {
    errorText.value = errorMessage(error)
  } finally {
    loadingList.value = false
  }
}

function fillMetric(key: MetricKey, value: number | undefined) {
  if (typeof value === 'number' && Number.isFinite(value)) {
    form.value[key] = String(Math.round(value * 100) / 100)
  }
}

async function readLink() {
  const url = form.value.source_url.trim()
  if (!wsId.value || !url || fetchingLink.value) return
  fetchingLink.value = true
  errorText.value = ''
  linkHint.value = ''
  try {
    const preview = await fetchViralLink(wsId.value, url)
    if (preview.title) form.value.title = preview.title
    if (preview.body) form.value.body = preview.body
    if (preview.author) form.value.author = preview.author
    if (preview.platform && preview.platform !== 'generic') form.value.platform = preview.platform
    fillMetric('likes', preview.metrics.likes)
    fillMetric('comments', preview.metrics.comments)
    fillMetric('shares', preview.metrics.shares)
    fillMetric('saves', preview.metrics.saves)
    fillMetric('views', preview.metrics.views)
    fillMetric('followers', preview.metrics.followers)
    fillMetric('age_hours', preview.metrics.age_hours)
    const label =
      preview.confidence === 'HIGH'
        ? '含互动指标'
        : preview.confidence === 'MEDIUM'
          ? '正文已就绪'
          : '信息较少，建议补指标'
    const warn = preview.warnings.length ? `；${preview.warnings.join('；')}` : ''
    linkHint.value = `已从${platformLabel(preview.platform)}链接读取：${label}${warn}`
    app.toast('链接已读取，确认后可以一键追爆款', 'ok')
  } catch (error) {
    linkHint.value = ''
    errorText.value = errorMessage(error)
  } finally {
    fetchingLink.value = false
  }
}

async function submit() {
  if (!wsId.value || !canSubmit.value) return
  submitting.value = true
  errorText.value = ''
  try {
    const report = await createViralReport(wsId.value, {
      platform: form.value.platform,
      title: form.value.title.trim() || undefined,
      body: form.value.body.trim() || undefined,
      author: form.value.author.trim() || undefined,
      source_url: form.value.source_url.trim() || undefined,
      metrics: buildMetrics(),
    })
    current.value = report
    pollStartedAt = Date.now()
    if (PENDING.has(report.status)) schedulePoll()
    void refreshList()
  } catch (error) {
    errorText.value = errorMessage(error)
  } finally {
    submitting.value = false
  }
}

async function selectReport(reportId: string) {
  if (!wsId.value) return
  stopPolling()
  errorText.value = ''
  try {
    const report = await getViralReport(wsId.value, reportId)
    current.value = report
    pollStartedAt = Date.now()
    if (PENDING.has(report.status)) schedulePoll()
  } catch (error) {
    errorText.value = errorMessage(error)
  }
}

async function chooseAngle(angle: ViralAngle) {
  if (!wsId.value || !current.value || generatingAngle.value) return
  generatingAngle.value = angle.id
  errorText.value = ''
  try {
    const report = await generateViralDraft(wsId.value, current.value.id, { angle_id: angle.id })
    current.value = report
    pollStartedAt = Date.now()
    if (PENDING.has(report.status)) schedulePoll()
    void refreshList()
  } catch (error) {
    errorText.value = errorMessage(error)
  } finally {
    generatingAngle.value = ''
  }
}

function onVideoPicked(event: Event) {
  const input = event.target as HTMLInputElement
  videoFile.value = input.files?.[0] ?? null
}

async function submitVideo() {
  if (!wsId.value || !videoFile.value || uploading.value) return
  uploading.value = true
  errorText.value = ''
  try {
    const report = await uploadViralVideo(wsId.value, videoFile.value, {
      title: videoTitle.value.trim() || undefined,
      platform: videoPlatform.value,
    })
    current.value = report
    pollStartedAt = Date.now()
    if (PENDING.has(report.status)) schedulePoll()
    void refreshList()
  } catch (error) {
    errorText.value = errorMessage(error)
  } finally {
    uploading.value = false
  }
}

function openDraft() {
  if (current.value?.content_id) void router.push(`/library/${current.value.content_id}`)
}

onMounted(async () => {
  await refreshList()
  const wanted = route.query.report
  if (typeof wanted === 'string' && wanted) void selectReport(wanted)
})
onBeforeUnmount(() => stopPolling())
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead
        title="追爆款"
        sub="粘贴一条爆款，一键拆解基因、出 3 个差异化角度、出原创成稿"
      />

      <div class="viral-layout">
        <section class="viral-card viral-form">
          <div class="mode-tabs" role="tablist" aria-label="爆款输入方式">
            <button class="mode-tab" :class="{ 'is-on': mode === 'link' }" role="tab"
              :aria-selected="mode === 'link'" @click="mode = 'link'">链接 / 文本</button>
            <button class="mode-tab" :class="{ 'is-on': mode === 'video' }" role="tab"
              :aria-selected="mode === 'video'" @click="mode = 'video'">上传视频</button>
          </div>

          <p v-if="mode === 'link'" class="viral-card__hint">
            粘贴链接后点「读取链接」自动填充；也可以直接贴标题与正文。互动数字可选，填得越全爆款分越可信。
          </p>
          <p v-else class="viral-card__hint">
            上传本地 mp4 / mov / webm（或 mp3 / m4a / wav）：先提取字幕、生成视频结构卡，再走同一套拆解、角度与成稿。
          </p>

          <template v-if="mode === 'video'">
            <label class="field">
              <span>视频文件</span>
              <input ref="videoInput" class="file-input" type="file" @change="onVideoPicked"
                accept=".mp4,.mov,.m4v,.webm,.mkv,.mp3,.m4a,.wav,video/mp4,video/quicktime,video/webm,audio/mpeg,audio/mp4,audio/wav" />
            </label>
            <p v-if="videoFile" class="link-hint">
              已选：{{ videoFile.name }}（{{ (videoFile.size / 1024 / 1024).toFixed(1) }} MB）
            </p>
            <div class="field-row">
              <label class="field field--platform">
                <span>平台</span>
                <NSelect v-model:value="videoPlatform" :options="platformOptions" size="small" />
              </label>
              <label class="field grow">
                <span>标题（可选）</span>
                <NInput v-model:value="videoTitle" size="small" placeholder="默认用文件名" :maxlength="300" />
              </label>
            </div>
            <div v-if="errorText" class="viral-error">{{ errorText }}</div>
            <NButton type="primary" :loading="uploading" :disabled="!videoFile || uploading || !wsId" @click="submitVideo">
              <template #icon><Sparkles :size="14" /></template>
              上传并追爆款
            </NButton>
          </template>

          <template v-else>
          <div class="field-row">
            <label class="field field--platform">
              <span>平台</span>
              <NSelect v-model:value="form.platform" :options="platformOptions" size="small" />
            </label>
            <label class="field grow">
              <span>爆款链接</span>
              <NInput
                v-model:value="form.source_url"
                size="small"
                placeholder="粘贴小红书 / 公众号 / B 站 / 网页链接"
              />
            </label>
            <NButton
              class="link-btn"
              size="small"
              :loading="fetchingLink"
              :disabled="!form.source_url.trim()"
              @click="readLink"
            >
              读取链接
            </NButton>
          </div>
          <div v-if="linkHint" class="link-hint">{{ linkHint }}</div>

          <label class="field">
            <span>标题</span>
            <NInput v-model:value="form.title" size="small" placeholder="粘贴爆款的标题" :maxlength="300" />
          </label>

          <label class="field">
            <span>正文 / 口播稿</span>
            <NInput
              v-model:value="form.body"
              type="textarea"
              :autosize="{ minRows: 6, maxRows: 14 }"
              placeholder="粘贴正文或口播文案"
              :maxlength="30000"
            />
          </label>

          <label class="field">
            <span>作者（可选）</span>
            <NInput v-model:value="form.author" size="small" placeholder="作者名或账号" :maxlength="100" />
          </label>

          <div class="metrics-grid">
            <label v-for="item in metricFields" :key="item.key" class="field">
              <span>{{ item.label }}</span>
              <NInput v-model:value="form[item.key]" size="small" :placeholder="item.placeholder" />
            </label>
          </div>

          <div v-if="errorText" class="viral-error">{{ errorText }}</div>

          <NButton type="primary" :loading="submitting" :disabled="!canSubmit" @click="submit">
            <template #icon><Sparkles :size="14" /></template>
            一键追爆款
          </NButton>
          </template>
        </section>

        <ViralReportPanel
          :current="current"
          :reports="reports"
          :is-pending="isPending"
          :loading-list="loadingList"
          :generating-angle="generatingAngle"
          :error-text="errorText"
          :failure-text="failureText"
          :platform-label="platformLabel"
          @choose-angle="chooseAngle"
          @select-report="selectReport"
          @open-draft="openDraft"
          @refresh="refreshList"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.viral-layout {
  display: grid;
  grid-template-columns: minmax(320px, 420px) minmax(0, 1fr);
  gap: var(--s5);
  align-items: start;
}

.viral-card {
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface);
  padding: var(--s4);
}

.viral-form {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  position: sticky;
  top: var(--s4);
}

.viral-card__title {
  font-family: var(--font-display);
  font-size: var(--text-lg);
}

.viral-card__hint {
  color: var(--muted);
  font-size: var(--text-xs);
  line-height: 1.6;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--text-xs);
  color: var(--ink-3);
}

.field-row {
  display: flex;
  gap: var(--s2);
}

.field--platform {
  width: 132px;
  flex: none;
}

.grow {
  flex: 1;
  min-width: 0;
}

.metrics-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--s2);
}

.link-btn {
  align-self: flex-end;
  margin-bottom: 1px;
}

.link-hint {
  padding: 6px 10px;
  border-radius: 6px;
  background: var(--info-soft);
  color: var(--info);
  font-size: var(--text-2xs);
  line-height: 1.5;
}

.viral-error {
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.mode-tabs {
  display: flex;
  gap: 4px;
  padding: 3px;
  border-radius: 8px;
  background: var(--surface-2);
}

.mode-tab {
  flex: 1;
  border: none;
  background: transparent;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: var(--text-xs);
  color: var(--ink-3);
  cursor: pointer;
}

.mode-tab.is-on {
  background: var(--surface);
  color: var(--ink);
  font-weight: 600;
}

.file-input {
  font-size: var(--text-xs);
  color: var(--ink-2);
}

@media (max-width: 1000px) {
  .viral-layout { grid-template-columns: 1fr; }
  .viral-form { position: static; }
}
</style>
