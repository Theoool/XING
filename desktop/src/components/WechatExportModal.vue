<script setup lang="ts">
import { ref, watch } from 'vue'
import { Copy, Download, Loader2 } from 'lucide-vue-next'

import BaseModal from '@/components/BaseModal.vue'
import { errorMessage } from '@/api/client'
import {
  downloadWechatHtml,
  fetchWechatHtml,
  listWechatTemplates,
  type WechatTemplate,
} from '@/api/wechat'

const props = defineProps<{
  workspaceId: string
  assetId: string
  open: boolean
  title?: string
}>()
const emit = defineEmits<{ close: [] }>()

const templates = ref<WechatTemplate[]>([])
const template = ref('paper')
const withTitle = ref(true)
const withSummary = ref(true)
const html = ref('')
const loading = ref(false)
const busy = ref('')
const error = ref<string | null>(null)

async function loadTemplates() {
  try {
    templates.value = await listWechatTemplates(props.workspaceId)
    if (!templates.value.some((item) => item.id === template.value)) {
      template.value = templates.value[0]?.id ?? 'paper'
    }
  } catch (cause) {
    error.value = errorMessage(cause)
  }
}

async function preview() {
  if (!props.workspaceId || !props.assetId) return
  loading.value = true
  error.value = null
  try {
    html.value = await fetchWechatHtml(props.workspaceId, props.assetId, {
      template: template.value,
      withTitle: withTitle.value,
      withSummary: withSummary.value,
    })
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function copy() {
  if (!html.value) return
  busy.value = 'copy'
  try {
    if (typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
      try {
        await navigator.clipboard.write([
          new ClipboardItem({
            'text/html': new Blob([html.value], { type: 'text/html' }),
            'text/plain': new Blob([html.value], { type: 'text/plain' }),
          }),
        ])
        return
      } catch {
        // 某些 WebView 不支持 text/html，退回纯文本。
      }
    }
    await (navigator.clipboard as Clipboard).writeText(html.value)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = ''
  }
}

async function download() {
  if (!props.workspaceId || !props.assetId) return
  busy.value = 'download'
  try {
    const out = await downloadWechatHtml(props.workspaceId, props.assetId, {
      template: template.value,
      withTitle: withTitle.value,
      withSummary: withSummary.value,
    })
    const url = URL.createObjectURL(out.blob)
    const a = document.createElement('a')
    a.href = url
    a.download = out.filename.endsWith('.html') ? out.filename : `${out.filename}.html`
    a.click()
    URL.revokeObjectURL(url)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busy.value = ''
  }
}

watch(
  () => props.open,
  (open) => {
    if (!open) return
    error.value = null
    void loadTemplates().then(preview)
  },
)

watch([template, withTitle, withSummary], () => {
  if (props.open) void preview()
})
</script>

<template>
  <BaseModal
    :open="open"
    :title="title || '导出公众号 HTML'"
    subtitle="样式全部内联，粘贴到公众号编辑器不会丢版。"
    :width="860"
    @close="emit('close')"
  >
    <div class="wx-layout">
      <aside class="wx-controls">
        <label class="field">
          <span class="field__label">模板</span>
          <select v-model="template" class="input">
            <option v-for="item in templates" :key="item.id" :value="item.id">{{ item.name }} · {{ item.tagline }}</option>
          </select>
        </label>
        <label class="wx-check"><input v-model="withTitle" type="checkbox" />包含标题</label>
        <label class="wx-check"><input v-model="withSummary" type="checkbox" />包含摘要</label>
        <p class="muted" style="font-size: var(--text-xs); line-height: 1.7">
          复制后直接粘贴到公众号后台；也可以下载 HTML 留档。
        </p>
        <div class="row gap-2">
          <button class="btn btn--primary" :disabled="!!busy || !html" @click="copy">
            <Loader2 v-if="busy === 'copy'" :size="13" class="spin" /><Copy v-else :size="13" />
            复制到公众号
          </button>
          <button class="btn" :disabled="!!busy || !assetId" @click="download">
            <Download :size="13" />下载 HTML
          </button>
        </div>
      </aside>
      <section class="wx-preview">
        <div v-if="loading" class="wx-loading">正在渲染预览…</div>
        <p v-else-if="error" class="wx-error">{{ error }}</p>
        <iframe v-else :srcdoc="html" title="公众号预览" sandbox="" />
      </section>
    </div>
  </BaseModal>
</template>

<style scoped>
.wx-layout { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 16px; min-height: 420px; }
.wx-controls { display: grid; align-content: start; gap: 12px; }
.wx-check { display: flex; align-items: center; gap: 8px; font-size: var(--text-xs); color: var(--ink-2); }
.wx-preview { border: 1px solid var(--line); border-radius: var(--r-md); background: #fff; overflow: hidden; min-height: 460px; }
.wx-preview iframe { width: 100%; height: 520px; border: 0; background: #fff; }
.wx-loading, .wx-error { padding: 24px; font-size: var(--text-xs); color: var(--muted); }
.wx-error { color: var(--bad); }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 980px) { .wx-layout { grid-template-columns: 1fr; } }
</style>
