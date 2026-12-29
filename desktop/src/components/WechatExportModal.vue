<script setup lang="ts">
import { Check, Copy, Download, FileText, ImagePlus, Loader2 } from 'lucide-vue-next'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

import { errorMessage } from '@/api/client'
import BaseModal from '@/components/BaseModal.vue'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import { renderCardDataUrl, type CardRenderData } from '@/lib/cardRenderer'
import {
  loadArticleVisualConfig,
  type ArticleVisualCard,
  type ContentSegment,
  type ContentSource,
} from '@/lib/contentStudio'
import { copyHtmlToClipboard, saveBlob } from '@/lib/download'
import { safeFilename } from '@/lib/zip'
import { buildArticleHtml, buildExportDocument, buildPreviewDocument, inlineWechatHtml } from '@/wechat/render'
import { WECHAT_THEMES, getWechatTheme } from '@/wechat/themes'

const props = withDefaults(
  defineProps<{
    workspaceId?: string
    assetId?: string
    contentId?: string
    versionNumber?: number
    open: boolean
    title?: string
    summary?: string | null
    body?: string
    segments?: ContentSegment[]
  }>(),
  {
    workspaceId: '',
    assetId: '',
    contentId: '',
    versionNumber: 1,
    title: '公众号排版',
    summary: '',
    body: '',
    segments: () => [],
  },
)

const emit = defineEmits<{ close: [] }>()

const themeId = ref(
  (() => {
    try {
      const saved = localStorage.getItem('xing:wechat-theme')
      if (saved && WECHAT_THEMES.some((item) => item.id === saved)) return saved
    } catch {
      // 忽略本地存储错误
    }
    return WECHAT_THEMES.some((item) => item.id === 'paper') ? 'paper' : WECHAT_THEMES[0].id
  })(),
)
const withTitle = ref(true)
const withSummary = ref(true)
const includeVisuals = ref(true)
const previewDoc = ref('')
const inlinedFull = ref('')
const inlinedTextOnly = ref('')
const visualCount = ref(0)
const loading = ref(false)
const ready = ref(false)
const error = ref('')
const busy = ref<'' | 'copy-full' | 'copy-text' | 'download'>('')
const notice = ref<{ text: string; kind: 'ok' | 'bad' } | null>(null)
const frame = ref<HTMLIFrameElement | null>(null)
const frameHeight = ref(620)
let rebuildToken = 0
let noticeTimer: number | null = null

const theme = computed(() => {
  const item = WECHAT_THEMES.find((row) => row.id === themeId.value)
  if (item) return item
  return getWechatTheme(themeId.value)
})
const hasBody = computed(() => Boolean((props.body ?? '').trim()))
const storageContentId = computed(() => props.contentId || props.assetId || 'article')
const source = computed<ContentSource>(() => ({
  title: props.title || '未命名文章',
  summary: props.summary,
  body: props.body ?? '',
  versionNumber: props.versionNumber,
}))

function pickTheme(id: string) {
  themeId.value = id
  try {
    localStorage.setItem('xing:wechat-theme', id)
  } catch {
    // 忽略本地存储错误
  }
}

function visualRenderData(card: ArticleVisualCard): CardRenderData {
  return {
    id: card.id,
    role: card.kind === 'summary' ? 'summary' : card.kind === 'cover' ? 'cover' : 'quote',
    eyebrow: card.eyebrow,
    title: card.title,
    body: card.body,
    bullets: card.bullets,
    footnote: 'XING 星 · 从正文自动提炼',
  }
}

function injectVisuals(baseHtml: string, items: Array<{ card: ArticleVisualCard; dataUrl: string }>): string {
  if (!items.length) return baseHtml
  const doc = new DOMParser().parseFromString(baseHtml, 'text/html')
  const root = doc.body.querySelector('section') ?? doc.body
  const headings = Array.from(root.querySelectorAll('h2')).filter((el) => !el.closest('figure'))
  const paragraphs = Array.from(root.querySelectorAll('p')).filter((el) => !el.closest('figure'))

  const targets = new Map<HTMLElement, Array<{ card: ArticleVisualCard; dataUrl: string }>>()
  items.forEach((item) => {
    let anchor: HTMLElement | undefined
    if (item.card.kind === 'summary') {
      anchor = headings[0] ?? paragraphs[Math.min(1, paragraphs.length - 1)]
    } else if (item.card.kind === 'quote') {
      const at = Math.floor(paragraphs.length * 0.62)
      anchor = paragraphs[Math.min(Math.max(0, at), paragraphs.length - 1)]
    } else {
      anchor = paragraphs[0]
    }
    if (!anchor && paragraphs.length) anchor = paragraphs[0]
    if (anchor) {
      const list = targets.get(anchor) ?? []
      list.push(item)
      targets.set(anchor, list)
    }
  })

  for (const [anchor, rows] of targets) {
    rows.forEach((item, index) => {
      const figure = doc.createElement('figure')
      figure.setAttribute('data-xing-visual', item.card.id || `visual-${index}`)
      figure.setAttribute(
        'style',
        'margin:26px 0 30px;padding:0;text-align:center;break-inside:avoid;',
      )
      const img = doc.createElement('img')
      img.src = item.dataUrl
      img.alt = item.card.title
      img.setAttribute(
        'style',
        'display:block;width:100%;max-width:100%;height:auto;margin:0 auto;border-radius:0;border:1px solid #e5dfd3;',
      )
      figure.appendChild(img)
      const caption = doc.createElement('figcaption')
      caption.textContent = `XING 文中信息图 · ${item.card.eyebrow.replace(/^文中信息图\s*[·・]\s*/, '')}`
      caption.setAttribute(
        'style',
        'margin-top:9px;color:#8a8073;font-size:12px;line-height:1.5;letter-spacing:0.04em;',
      )
      figure.appendChild(caption)
      if (index > 0) anchor.after(doc.createElement('br'))
      anchor.after(figure)
    })
  }
  return doc.body.innerHTML
}

async function rebuild() {
  if (!props.open) return
  const token = ++rebuildToken
  error.value = ''
  ready.value = false
  if (!hasBody.value) {
    previewDoc.value = ''
    inlinedFull.value = ''
    inlinedTextOnly.value = ''
    visualCount.value = 0
    ready.value = true
    return
  }
  loading.value = true
  try {
    const baseHtml = buildArticleHtml({
      title: props.title,
      summary: props.summary,
      body: props.body ?? '',
      themeId: theme.value.id,
      withTitle: withTitle.value,
      withSummary: withSummary.value,
    })
    const config = loadArticleVisualConfig(
      props.workspaceId || 'local',
      storageContentId.value,
      props.versionNumber,
      source.value,
      props.segments,
    )
    const cards = includeVisuals.value ? config.cards.filter((card) => card.enabled) : []
    const rendered: Array<{ card: ArticleVisualCard; dataUrl: string }> = []
    for (const card of cards) {
      const dataUrl = await renderCardDataUrl(visualRenderData(card), {
        format: 'wide',
        template: config.template,
      })
      rendered.push({ card, dataUrl })
    }
    if (token !== rebuildToken) return
    visualCount.value = rendered.length
    const htmlWithVisuals = injectVisuals(baseHtml, rendered)
    previewDoc.value = buildPreviewDocument(htmlWithVisuals, theme.value.css)
    inlinedFull.value = inlineWechatHtml(htmlWithVisuals, theme.value.css)
    inlinedTextOnly.value = inlineWechatHtml(baseHtml, theme.value.css)
    await nextTick()
    resizeFrame()
  } catch (cause) {
    if (token === rebuildToken) error.value = errorMessage(cause)
  } finally {
    if (token === rebuildToken) {
      loading.value = false
      ready.value = true
    }
  }
}

function resizeFrame() {
  const doc = frame.value?.contentDocument
  if (!doc) return
  const height = doc.documentElement.scrollHeight
  if (height > 0) frameHeight.value = Math.min(680, Math.max(420, height))
}

function flash(text: string, kind: 'ok' | 'bad' = 'ok') {
  notice.value = { text, kind }
  if (noticeTimer !== null) window.clearTimeout(noticeTimer)
  noticeTimer = window.setTimeout(() => {
    notice.value = null
    noticeTimer = null
  }, 3800)
}

async function copyFull() {
  if (!ready.value) return
  busy.value = 'copy-full'
  try {
    const ok = await copyHtmlToClipboard(inlinedFull.value)
    if (!ok) throw new Error('系统拒绝了剪贴板写入，请改用「下载 HTML」，或在桌面端重试')
    flash(
      visualCount.value
        ? `已复制「${theme.value.name}」图文排版，含 ${visualCount.value} 张信息图`
        : `已复制「${theme.value.name}」排版，粘贴到公众号编辑器即可`,
    )
  } catch (cause) {
    flash(errorMessage(cause), 'bad')
  } finally {
    busy.value = ''
  }
}

async function copyTextOnly() {
  if (!ready.value) return
  busy.value = 'copy-text'
  try {
    const ok = await copyHtmlToClipboard(inlinedTextOnly.value)
    if (!ok) throw new Error('系统拒绝了剪贴板写入，请改用「下载 HTML」')
    flash(`已复制「${theme.value.name}」纯文字排版（不含信息图）`)
  } catch (cause) {
    flash(errorMessage(cause), 'bad')
  } finally {
    busy.value = ''
  }
}

async function downloadHtml() {
  if (!ready.value) return
  busy.value = 'download'
  try {
    const doc = buildExportDocument(inlinedFull.value, props.title)
    const blob = new Blob([doc], { type: 'text/html;charset=utf-8' })
    const saved = await saveBlob(
      blob,
      `${safeFilename(props.title, '公众号排版')}-${safeFilename(theme.value.name, 'theme')}.html`,
    )
    flash(saved ? `已保存：${saved}` : '已取消下载')
  } catch (cause) {
    flash(errorMessage(cause), 'bad')
  } finally {
    busy.value = ''
  }
}

watch(
  () => props.open,
  (open) => {
    if (!open) return
    notice.value = null
    void rebuild()
  },
  { immediate: true },
)

watch([themeId, withTitle, withSummary, includeVisuals], () => {
  if (props.open) void rebuild()
})

watch(
  () => [props.assetId, props.contentId, props.versionNumber, props.title, props.body, props.summary],
  () => {
    if (props.open) void rebuild()
  },
)

onBeforeUnmount(() => {
  if (noticeTimer !== null) window.clearTimeout(noticeTimer)
})
</script>

<template>
  <BaseModal
    :open="open"
    title="公众号排版导出"
    subtitle="图片会随正文一起复制，粘贴到公众号编辑器即可。"
    :width="1080"
    @close="emit('close')"
  >
    <div class="wx-layout">
      <aside class="wx-side">
        <div class="wx-label">选择版式</div>
        <div class="theme-grid">
          <button
            v-for="item in WECHAT_THEMES"
            :key="item.id"
            class="theme-card"
            :class="{ 'is-active': themeId === item.id }"
            :title="item.description"
            @click="pickTheme(item.id)"
          >
            <span class="theme-swatch" :style="{ background: item.paper, borderColor: item.accent }">
              <i :style="{ background: item.accent }" />Aa
            </span>
            <span class="theme-meta">
              <b>{{ item.name }}</b>
              <em>{{ item.tagline }}</em>
            </span>
            <Check v-if="themeId === item.id" :size="13" class="theme-check" />
          </button>
        </div>

        <div class="wx-label" style="margin-top: var(--s4)">包含内容</div>
        <div class="toggle-list">
          <label class="toggle-row">
            <BaseCheckbox v-model="withTitle" aria-label="文章标题" />
            <span><b>文章标题</b><em>放在图文最上方</em></span>
          </label>
          <label class="toggle-row">
            <BaseCheckbox v-model="withSummary" aria-label="文章摘要" />
            <span><b>文章摘要</b><em>保留导语与上下文</em></span>
          </label>
          <label class="toggle-row">
            <BaseCheckbox v-model="includeVisuals" aria-label="内嵌文中信息图" />
            <span>
              <b>内嵌文中信息图</b>
              <em>{{ includeVisuals ? `${visualCount} 张 PNG 自动插入正文` : '只复制文字排版，稍后可手动上传' }}</em>
            </span>
          </label>
        </div>

        <div class="wx-tip">
          <ImagePlus :size="14" />
          <span>信息图与文字一起放进剪贴板；如果公众号编辑器拦截大图，可改用「仅复制文字」，再到「文中信息图」下载全部 PNG 单独上传。</span>
        </div>
      </aside>

      <section class="wx-preview">
        <div class="wx-preview__bar">
          <div class="row gap-2">
            <span class="preview-dot" :style="{ background: theme.accent }" />
            <b>{{ theme.name }}</b>
            <span class="muted">{{ theme.tagline }}</span>
          </div>
          <span class="mono muted">手机预览 · 677px 版心</span>
        </div>
        <div class="wx-preview__stage">
          <div class="wx-phone">
            <div v-if="loading && !previewDoc" class="wx-state">
              <Loader2 :size="16" class="spin" />正在生成排版与信息图…
            </div>
            <p v-else-if="error" class="wx-state wx-state--bad">{{ error }}</p>
            <p v-else-if="!hasBody" class="wx-state">这篇内容还没有正文，先在资产库补齐正文再来导出。</p>
            <iframe
              v-else-if="previewDoc"
              ref="frame"
              :key="previewDoc"
              :srcdoc="previewDoc"
              :style="{ height: `${frameHeight}px` }"
              sandbox="allow-same-origin"
              title="公众号排版预览"
              @load="resizeFrame"
            />
          </div>
        </div>
      </section>
    </div>

    <template #footer>
      <div class="wx-footer">
        <span v-if="notice" class="wx-notice" :class="notice.kind === 'bad' ? 'is-bad' : 'is-ok'">{{ notice.text }}</span>
        <span v-else class="muted wx-foot-note">
          复制失败时不会退化成 HTML 源码，请改用下载或用桌面端重试。
        </span>
        <div class="wx-footer__actions">
          <button class="btn btn--sm btn--ghost" :disabled="!!busy || !ready || !hasBody" @click="copyTextOnly">
            <FileText :size="13" />仅复制文字
          </button>
          <button class="btn btn--sm" :disabled="!!busy || !ready || !hasBody" @click="downloadHtml">
            <Loader2 v-if="busy === 'download'" :size="13" class="spin" /><Download v-else :size="13" />下载 HTML
          </button>
          <button class="btn btn--sm btn--primary" :disabled="!!busy || !ready || !hasBody" @click="copyFull">
            <Loader2 v-if="busy === 'copy-full'" :size="13" class="spin" /><Copy v-else :size="13" />复制图文到公众号
          </button>
        </div>
      </div>
    </template>
  </BaseModal>
</template>

<style scoped>
.wx-layout {
  display: grid;
  grid-template-columns: 306px minmax(0, 1fr);
  gap: var(--s4-5);
  align-items: start;
}

.wx-label {
  margin-bottom: var(--s2);
  color: var(--ink-3);
  font-size: var(--text-label);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.08em;
}

.theme-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s1-5);
}

.theme-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: var(--s2);
  min-width: 0;
  padding: var(--s1-5) var(--s2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  text-align: left;
  transition: border-color var(--t-fast), background var(--t-fast);
}

.theme-card:hover {
  border-color: var(--line-strong);
  background: var(--surface-2);
}

.theme-card.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.theme-swatch {
  position: relative;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  width: 28px;
  height: 35px;
  border: 1px solid;
  border-radius: var(--r-none);
  color: var(--ink);
  font-family: var(--font-display);
  font-size: var(--text-caption);
  font-weight: var(--fw-bold);
}

.theme-swatch i {
  position: absolute;
  top: 5px;
  left: 5px;
  width: 8px;
  height: 3px;
  border-radius: var(--r-none);
}

.theme-meta {
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.theme-meta b {
  overflow: hidden;
  color: var(--ink);
  font-size: var(--text-label);
  font-weight: var(--fw-semibold);
  white-space: nowrap;
  text-overflow: ellipsis;
}

.theme-meta em {
  margin-top: var(--s-half);
  overflow: hidden;
  color: var(--muted);
  font-size: var(--text-micro);
  font-style: normal;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.theme-check {
  position: absolute;
  top: 7px;
  right: 6px;
  color: var(--accent);
}

.toggle-list {
  display: flex;
  flex-direction: column;
  gap: var(--s1-5);
}

.toggle-row {
  display: flex;
  align-items: flex-start;
  gap: var(--s2);
  padding: var(--s2) var(--s2-5);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  cursor: pointer;
}

.toggle-row:hover {
  border-color: var(--line-strong);
}

.toggle-row input {
  margin-top: var(--s-half);
  accent-color: var(--accent);
}

.toggle-row span {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.toggle-row b {
  color: var(--ink-2);
  font-size: var(--text-caption);
  font-weight: var(--fw-semibold);
}

.toggle-row em {
  margin-top: var(--s-half);
  color: var(--muted);
  font-size: var(--text-label);
  font-style: normal;
  line-height: 1.4;
}

.wx-tip {
  display: flex;
  align-items: flex-start;
  gap: var(--s2);
  margin-top: var(--s3-5);
  padding: var(--s2-5) var(--s3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  color: var(--ink-3);
  font-size: var(--text-label);
  line-height: 1.6;
}

.wx-tip svg {
  flex: none;
  margin-top: var(--s-half);
  color: var(--accent);
}

.wx-preview {
  min-width: 0;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface-2);
  overflow: hidden;
}

.wx-preview__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--s2-5);
  padding: var(--s2-5) var(--s3);
  border-bottom: 1px solid var(--line);
  color: var(--ink-2);
  font-size: var(--text-caption);
}

.wx-preview__bar b {
  font-weight: var(--fw-semibold);
}

.preview-dot {
  width: 7px;
  height: 7px;
  border-radius: var(--r-full);
}

.wx-preview__stage {
  display: flex;
  justify-content: center;
  padding: var(--s4);
  background:
    radial-gradient(circle at 20% 12%, rgb(255 255 255 / 0.45), transparent 35%),
    #e8e2d7;
}

.wx-phone {
  width: min(100%, 408px);
  min-height: 560px;
  border: 1px solid rgb(23 20 16 / 0.12);
  border-radius: var(--r-none);
  background: #fff;
  box-shadow: 0 18px 38px -26px rgb(23 20 16 / 0.5);
  overflow: hidden;
}

.wx-phone iframe {
  display: block;
  width: 100%;
  min-height: 420px;
  border: 0;
  background: #fff;
}

.wx-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--s2);
  min-height: 560px;
  margin: 0;
  padding: var(--s6);
  color: var(--muted);
  font-size: var(--text-caption);
  line-height: 1.7;
  text-align: center;
}

.wx-state--bad {
  color: var(--bad);
}

.wx-footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--s2) var(--s3);
  width: 100%;
}

.wx-footer__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--s2);
  margin-left: auto;
}

.wx-notice {
  flex: 1 1 180px;
  font-size: var(--text-caption);
  line-height: 1.45;
}

.wx-notice.is-ok {
  color: var(--ok);
}

.wx-notice.is-bad {
  color: var(--bad);
}

.wx-foot-note {
  flex: 1 1 180px;
  font-size: var(--text-caption);
}

.spin {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

@media (width <= 900px) {
  .wx-layout {
    grid-template-columns: 1fr;
  }

  .theme-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (width <= 620px) {
  .theme-grid {
    grid-template-columns: 1fr 1fr;
  }
}

@media (prefers-reduced-motion: reduce) {
  .spin { animation: none; }
}
</style>
