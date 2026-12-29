<script setup lang="ts">
import {
  Check,
  Copy,
  Download,
  Eye,
  EyeOff,
  Loader2,
  Plus,
  RotateCcw,
  Trash2,
} from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'

import { errorMessage } from '@/api/client'
import BaseSelect from '@/components/BaseSelect.vue'
import SocialCardCanvas from '@/components/SocialCardCanvas.vue'
import { renderCardBlob, type CardRenderData } from '@/lib/cardRenderer'
import {
  CARD_TEMPLATES,
  articleVisualSummary,
  buildDefaultArticleVisualConfig,
  loadArticleVisualConfig,
  saveArticleVisualConfig,
  visualAnchorLabel,
  type ArticleVisualCard,
  type ArticleVisualConfig,
  type ArticleVisualKind,
  type CardTemplateId,
  type ContentSegment,
} from '@/lib/contentStudio'
import { copyPngToClipboard, saveBlob } from '@/lib/download'
import { buildZip, safeFilename } from '@/lib/zip'

const props = withDefaults(
  defineProps<{
    workspaceId: string
    contentId: string
    versionNumber: number
    title: string
    body: string
    segments?: ContentSegment[]
    visible: boolean
  }>(),
  { segments: () => [] },
)

const emit = defineEmits<{ changed: [] }>()

const config = ref<ArticleVisualConfig>({ template: 'paper', cards: [], sourceFingerprint: '' })
const selectedId = ref('')
const busy = ref<'' | 'copy' | 'download' | 'download-one'>('')
const notice = ref<{ text: string; kind: 'ok' | 'bad' } | null>(null)
let noticeTimer: number | null = null

const source = computed(() => ({
  title: props.title,
  body: props.body,
  versionNumber: props.versionNumber,
}))

const effectiveSegments = computed<ContentSegment[]>(() => {
  if (props.segments.length) return props.segments
  const text = props.body.trim()
  if (!text) return []
  return text.split(/\n\s*\n/).map((paragraph, index) => ({
    index,
    kind: 'paragraph',
    text: paragraph.trim(),
    hash: '',
  }))
})

const selected = computed(() => config.value.cards.find((card) => card.id === selectedId.value) ?? config.value.cards[0] ?? null)
const selectedIndex = computed(() => config.value.cards.findIndex((card) => card.id === selected.value?.id))
const enabledCount = computed(() => config.value.cards.filter((card) => card.enabled).length)
const anchorOptions = computed(() => {
  if (!effectiveSegments.value.length) return [{ value: 0, label: '正文中' }]
  return effectiveSegments.value
    .filter((segment) => segment.kind !== 'heading' || segment.index > 0)
    .slice(0, 30)
    .map((segment) => ({
      value: segment.index,
      label: visualAnchorLabel(segment.index, effectiveSegments.value),
    }))
})

/* BaseSelect 只吃字符串值：这里把段落序号折成字符串，回写时再 Number 回去。 */
const anchorSelectOptions = computed(() =>
  anchorOptions.value.map((option) => ({ value: String(option.value), label: option.label })),
)

function load() {
  if (!props.workspaceId || !props.contentId) return
  config.value = loadArticleVisualConfig(
    props.workspaceId,
    props.contentId,
    props.versionNumber,
    source.value,
    effectiveSegments.value,
  )
  if (!config.value.cards.some((card) => card.id === selectedId.value)) {
    selectedId.value = config.value.cards[0]?.id ?? ''
  }
}

function persist() {
  if (!props.workspaceId || !props.contentId) return
  saveArticleVisualConfig(props.workspaceId, props.contentId, props.versionNumber, config.value)
  emit('changed')
}

function flash(text: string, kind: 'ok' | 'bad' = 'ok') {
  notice.value = { text, kind }
  if (noticeTimer !== null) window.clearTimeout(noticeTimer)
  noticeTimer = window.setTimeout(() => {
    notice.value = null
    noticeTimer = null
  }, 3200)
}

function renderData(card: ArticleVisualCard): CardRenderData {
  return {
    id: card.id,
    role: card.kind === 'summary' ? 'summary' : card.kind === 'cover' ? 'cover' : 'quote',
    eyebrow: card.eyebrow,
    title: card.title,
    body: card.body,
    bullets: card.bullets,
    footnote: 'XING 星 · 文中信息图',
  }
}

function pickTemplate(id: CardTemplateId) {
  config.value.template = id
  persist()
}

function updateSelected(patch: Partial<ArticleVisualCard>) {
  const index = selectedIndex.value
  const row = config.value.cards[index]
  if (!row) return
  config.value.cards.splice(index, 1, { ...row, ...patch })
  persist()
}

function updateBullets(event: Event) {
  const value = (event.target as HTMLTextAreaElement).value
  updateSelected({ bullets: value.split('\n').map((item) => item.trim()).filter(Boolean).slice(0, 4) })
}

function toggleSelected() {
  if (!selected.value) return
  updateSelected({ enabled: !selected.value.enabled })
}

function selectCard(id: string) {
  selectedId.value = id
}

function reset() {
  config.value = buildDefaultArticleVisualConfig(source.value, effectiveSegments.value)
  selectedId.value = config.value.cards[0]?.id ?? ''
  persist()
  flash('已按正文重新提炼文中信息图')
}

function addCard() {
  if (config.value.cards.length >= 4) {
    flash('最多保留 4 张文中信息图，避免打断阅读', 'bad')
    return
  }
  const hasQuote = config.value.cards.some((card) => card.kind === 'quote')
  const kind: ArticleVisualKind = hasQuote ? 'summary' : 'quote'
  const fallback = buildDefaultArticleVisualConfig(source.value, effectiveSegments.value)
  const template = fallback.cards.find((card) => card.kind === kind)
  const id = `article-custom-${Date.now()}`
  const card: ArticleVisualCard = {
    id,
    kind,
    eyebrow:"",
    title: template?.title ?? selected.value?.title ?? '补充一个判断',
    body: template?.body ?? selected.value?.body ?? '写一句你想强调的解释。',
    bullets: template?.bullets ?? [],
    anchor: Math.max(0, effectiveSegments.value.length - 1),
    enabled: true,
  }
  config.value.cards.push(card)
  selectedId.value = id
  persist()
}

function removeSelected() {
  if (config.value.cards.length <= 1) {
    flash('至少保留一张文中信息图', 'bad')
    return
  }
  const index = selectedIndex.value
  config.value.cards.splice(index, 1)
  selectedId.value = config.value.cards[Math.max(0, index - 1)]?.id ?? ''
  persist()
}

async function copyCurrent() {
  if (!selected.value) return
  busy.value = 'copy'
  try {
    const blob = await renderCardBlob(renderData(selected.value), {
      format: 'wide',
      template: config.value.template,
    })
    const ok = await copyPngToClipboard(blob)
    if (ok) flash('当前信息图已复制为图片')
    else await downloadCurrent(true)
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    if (busy.value === 'copy') busy.value = ''
  }
}

async function downloadCurrent(fromCopyFallback = false) {
  if (!selected.value) return
  if (!fromCopyFallback) busy.value = 'download-one'
  try {
    const blob = await renderCardBlob(renderData(selected.value), {
      format: 'wide',
      template: config.value.template,
    })
    await saveBlob(
      blob,
      `${safeFilename(props.title, '文中信息图')}-${safeFilename(selected.value.eyebrow, 'visual')}.png`,
    )
    flash(fromCopyFallback ? '剪贴板不可用，已改为下载当前信息图' : '当前信息图已下载')
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    if (!fromCopyFallback) busy.value = ''
  }
}

async function downloadAll() {
  const rows = config.value.cards.filter((card) => card.enabled)
  if (!rows.length) {
    flash('先在右侧启用至少一张文中信息图', 'bad')
    return
  }
  busy.value = 'download'
  try {
    const files: Array<{ name: string; data: Uint8Array | string }> = []
    for (let index = 0; index < rows.length; index += 1) {
      const card = rows[index]
      const blob = await renderCardBlob(renderData(card), {
        format: 'wide',
        template: config.value.template,
      })
      files.push({
        name: `images/${String(index + 1).padStart(2, '0')}-${safeFilename(card.eyebrow, 'visual')}.png`,
        data: new Uint8Array(await blob.arrayBuffer()),
      })
    }
    const notes = rows
      .map((card, index) => `${index + 1}. ${card.eyebrow}\n${card.title}\n${card.body}${card.bullets.length ? `\n${card.bullets.join('\n')}` : ''}`)
      .join('\n\n')
    files.push({ name: '文中信息图.txt', data: notes })
    files.push({
      name: 'manifest.json',
      data: JSON.stringify(
        {
          title: props.title,
          size: [1600, 900],
          template: config.value.template,
          visuals: rows.map((card, index) => ({
            order: index + 1,
            role: card.kind,
            title: card.title,
            anchor: card.anchor,
            file: `images/${String(index + 1).padStart(2, '0')}-${safeFilename(card.eyebrow, 'visual')}.png`,
          })),
        },
        null,
        2,
      ),
    })
    await saveBlob(buildZip(files), `${safeFilename(props.title, 'article')}-文中信息图.zip`)
    flash(`已打包 ${rows.length} 张文中信息图`)
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    busy.value = ''
  }
}

watch(
  () => [props.visible, props.workspaceId, props.contentId, props.versionNumber, props.body],
  () => {
    if (props.visible) load()
  },
  { immediate: true },
)
</script>

<template>
  <div class="visual-panel">
    <div class="visual-head">
      <div>
        <h3>文中信息图</h3>
        <p>从正文提炼标题、判断和要点，做成 16:9 信息图；改动会立即同步到文章，并随公众号导出一起复制。</p>
      </div>
      <div class="row gap-2">
        <button class="btn btn--sm" :disabled="!!busy" @click="reset">
          <RotateCcw :size="13" />重新提炼
        </button>
        <button class="btn btn--sm btn--primary" :disabled="!!busy" @click="downloadAll">
          <Loader2 v-if="busy === 'download'" :size="13" class="spin" /><Download v-else :size="13" />下载全部 ZIP
        </button>
      </div>
    </div>

    <div class="visual-theme-row">
      <span class="visual-theme-label">统一视觉</span>
      <button
        v-for="item in CARD_TEMPLATES"
        :key="item.id"
        class="theme-pill"
        :class="{ 'is-active': config.template === item.id }"
        @click="pickTemplate(item.id)"
      >
        <i :style="{ background: item.bg, borderColor: item.accent }" />
        {{ item.name }}
      </button>
      <span class="visual-count"><Check :size="12" />已启用 {{ enabledCount }} / {{ config.cards.length }} 张</span>
    </div>

    <div class="visual-workspace">
      <aside class="visual-list">
        <button
          v-for="(card, index) in config.cards"
          :key="card.id"
          class="visual-row"
          :class="{ 'is-active': selected?.id === card.id, 'is-off': !card.enabled }"
          @click="selectCard(card.id)"
        >
          <span class="visual-row__thumb">
            <SocialCardCanvas
              :card="renderData(card)"
              format="wide"
              :template="config.template"
              :label="card.title"
            />
          </span>
          <span class="visual-row__copy">
            <small>{{ String(index + 1).padStart(2, '0') }} · {{ card.kind === 'summary' ? '速览' : card.kind === 'quote' ? '金句' : '题图' }}</small>
            <b>{{ card.title }}</b>
            <em>{{ visualAnchorLabel(card.anchor, effectiveSegments) }}</em>
          </span>
          <Eye v-if="card.enabled" :size="13" class="visual-row__eye" />
          <EyeOff v-else :size="13" class="visual-row__eye" />
        </button>
        <button class="btn btn--sm add-visual" :disabled="config.cards.length >= 4" @click="addCard">
          <Plus :size="13" />再加一张
        </button>
      </aside>

      <section class="visual-stage">
        <div class="visual-stage__bar">
          <div>
            <b>{{ selected ? articleVisualSummary(selected) : '文中信息图' }}</b>
            <span>{{ selected ? visualAnchorLabel(selected.anchor, effectiveSegments) : '正文中' }}</span>
          </div>
          <div class="row gap-2">
            <button class="btn btn--sm btn--ghost" :disabled="!!busy || !selected" @click="copyCurrent">
              <Loader2 v-if="busy === 'copy'" :size="13" class="spin" /><Copy v-else :size="13" />复制图片
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="!!busy || !selected" @click="downloadCurrent(false)">
              <Download :size="13" />下载 PNG
            </button>
          </div>
        </div>
        <div v-if="selected" class="visual-stage__canvas">
          <SocialCardCanvas
            :card="renderData(selected)"
            format="wide"
            :template="config.template"
            :label="`${selected.eyebrow}：${selected.title}`"
          />
        </div>
        <div class="visual-stage__foot">
          <span>1600 × 900 · 16:9</span>
          <span>Markdown 与公众号导出共用同一套位置</span>
        </div>
      </section>

      <aside class="visual-editor">
        <template v-if="selected">
          <div class="visual-editor__head">
            <div>
              <span>当前配图</span>
              <h4>{{ selected.kind === 'summary' ? '速览卡' : selected.kind === 'quote' ? '金句卡' : '题图' }}</h4>
            </div>
            <button
              class="icon-btn"
              :title="selected.enabled ? '从正文中隐藏' : '显示到正文'"
              :aria-label="selected.enabled ? '隐藏这张配图' : '显示这张配图'"
              @click="toggleSelected"
            >
              <Eye v-if="selected.enabled" :size="14" />
              <EyeOff v-else :size="14" />
            </button>
          </div>

          <label class="visual-field">
            <span>眉题</span>
            <input
              :value="selected.eyebrow"
              class="input"
              maxlength="28"
              @input="updateSelected({ eyebrow: ($event.target as HTMLInputElement).value })"
            />
          </label>
          <label class="visual-field">
            <span>标题 <em>{{ [...selected.title].length }}/28</em></span>
            <textarea
              :value="selected.title"
              class="textarea"
              rows="2"
              maxlength="28"
              @input="updateSelected({ title: ($event.target as HTMLTextAreaElement).value })"
            />
          </label>
          <label class="visual-field">
            <span>说明 <em>{{ selected.body.length }}/112</em></span>
            <textarea
              :value="selected.body"
              class="textarea"
              rows="4"
              maxlength="112"
              @input="updateSelected({ body: ($event.target as HTMLTextAreaElement).value })"
            />
          </label>
          <label v-if="selected.kind === 'summary'" class="visual-field">
            <span>右侧要点 <em>每行一条，最多 3 条</em></span>
            <textarea
              class="textarea"
              rows="4"
              :value="selected.bullets.join('\n')"
              placeholder="一行一个可独立成立的判断"
              @input="updateBullets"
            />
          </label>
          <label class="visual-field">
            <span>插入位置</span>
            <BaseSelect
              :model-value="String(selected.anchor)"
              :options="anchorSelectOptions"
              aria-label="插入位置"
              @update:model-value="updateSelected({ anchor: Number($event || 0) })"
            />
          </label>
          <button class="btn btn--sm btn--danger remove-visual" :disabled="config.cards.length <= 1" @click="removeSelected">
            <Trash2 :size="13" />删除这张
          </button>
        </template>
      </aside>
    </div>

    <div class="visual-foot">
      <span v-if="notice" :class="notice.kind === 'bad' ? 'is-bad' : 'is-ok'">{{ notice.text }}</span>
      <span v-else>所有改动自动保留；关闭后直接点「排版导出」，信息图会一起进入公众号富文本。</span>
    </div>
  </div>
</template>

<style scoped>
.visual-panel {
  display: flex;
  flex-direction: column;
  gap: var(--s3-5);
}

.visual-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s4-5);
}


.visual-head h3 {
  margin: 0 0 var(--s1);
  font-family: var(--font-display);
  font-size: var(--text-title-sm);
  font-weight: var(--fw-semibold);
}

.visual-head p {
  max-width: 620px;
  margin: 0;
  color: var(--ink-3);
  font-size: var(--text-caption);
  line-height: 1.65;
}

.visual-theme-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--s2);
  padding: var(--s2-5) var(--s3);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
}

.visual-theme-label {
  margin-right: var(--s-half);
  color: var(--ink-3);
  font-size: var(--text-label);
  font-weight: var(--fw-semibold);
}

.theme-pill {
  display: inline-flex;
  align-items: center;
  gap: var(--s1-5);
  height: 26px;
  padding: 0 var(--s2-5) 0 var(--s1-5);
  border: 1px solid var(--line);
  border-radius: var(--r-full);
  background: var(--surface);
  color: var(--ink-2);
  font-size: var(--text-label);
}

.theme-pill:hover {
  border-color: var(--line-strong);
}

.theme-pill.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--ink);
}

.theme-pill i {
  width: 13px;
  height: 13px;
  border: 2px solid;
  border-radius: var(--r-full);
}

.visual-count {
  display: inline-flex;
  align-items: center;
  gap: var(--s1);
  margin-left: auto;
  color: var(--muted);
  font-size: var(--text-label);
}

.visual-count svg {
  color: var(--ok);
}

.visual-workspace {
  display: grid;
  grid-template-columns: 224px minmax(0, 1fr) 276px;
  gap: var(--s3);
  align-items: start;
}

.visual-list {
  display: flex;
  flex-direction: column;
  gap: var(--s2);
  min-width: 0;
}

.visual-row {
  position: relative;
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr) 14px;
  align-items: center;
  gap: var(--s2);
  width: 100%;
  padding: var(--s1-5);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  text-align: left;
  transition: border-color var(--t-fast), background var(--t-fast);
}

.visual-row:hover {
  border-color: var(--line-strong);
  background: var(--surface-2);
}

.visual-row.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.visual-row.is-off {
  opacity: 0.64;
}

.visual-row__thumb {
  display: block;
  width: 76px;
  border-radius: var(--r-none);
  overflow: hidden;
  border: 1px solid var(--line);
}

.visual-row__copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.visual-row__copy small {
  color: var(--muted);
  font-size: var(--text-micro);
  letter-spacing: 0.04em;
}

.visual-row__copy b {
  margin-top: var(--s-half);
  overflow: hidden;
  color: var(--ink);
  font-size: var(--text-label);
  font-weight: var(--fw-semibold);
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.visual-row__copy em {
  margin-top: var(--s1);
  overflow: hidden;
  color: var(--muted);
  font-size: var(--text-micro);
  font-style: normal;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.visual-row__eye {
  color: var(--muted);
}

.add-visual {
  margin-top: var(--s-half);
  border-style: dashed;
}

.visual-stage {
  min-width: 0;
  padding: var(--s2-5);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
}

.visual-stage__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--s2-5);
  margin-bottom: var(--s2-5);
}

.visual-stage__bar > div:first-child {
  display: flex;
  flex-direction: column;
  gap: var(--s-half);
  min-width: 0;
}

.visual-stage__bar b {
  color: var(--ink);
  font-size: var(--text-caption);
  font-weight: var(--fw-semibold);
}

.visual-stage__bar span {
  color: var(--muted);
  font-size: var(--text-label);
}

.visual-stage__canvas {
  border: 1px solid rgb(23 20 16 / 0.12);
  border-radius: var(--r-sm);
  overflow: hidden;
  box-shadow: var(--shadow-1);
  background: var(--surface);
}

.visual-stage__foot {
  display: flex;
  justify-content: space-between;
  gap: var(--s2-5);
  margin-top: var(--s2);
  color: var(--muted);
  font-size: var(--text-micro);
}

.visual-editor {
  min-width: 0;
}

.visual-editor__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  min-height: 42px;
}

.visual-editor__head span {
  color: var(--muted);
  font-size: var(--text-label);
}

.visual-editor__head h4 {
  margin: var(--s-half) 0 0;
  font-size: var(--text-body-sm);
  font-weight: var(--fw-semibold);
}

.visual-field {
  display: flex;
  flex-direction: column;
  gap: var(--s1);
  margin-top: var(--s2-5);
}

.visual-field > span {
  display: flex;
  justify-content: space-between;
  gap: var(--s1-5);
  color: var(--ink-3);
  font-size: var(--text-label);
  font-weight: var(--fw-semibold);
}

.visual-field em {
  color: var(--muted);
  font-style: normal;
  font-weight: var(--fw-medium);
}

.visual-field .input,
.visual-field .textarea {
  width: 100%;
  font-size: var(--text-caption);
  line-height: 1.55;
}

.remove-visual {
  width: 100%;
  margin-top: var(--s3);
}

.visual-foot {
  min-height: 20px;
  color: var(--muted);
  font-size: var(--text-label);
  line-height: 1.5;
}

.visual-foot .is-ok {
  color: var(--ok);
}

.visual-foot .is-bad {
  color: var(--bad);
}

.spin {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

@media (width <= 980px) {
  .visual-workspace {
    grid-template-columns: 200px minmax(0, 1fr);
  }

  .visual-editor {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0 var(--s3-5);
    padding-top: var(--s3);
    border-top: 1px solid var(--line);
  }

  .visual-editor__head,
  .remove-visual {
    grid-column: 1 / -1;
  }
}

@media (width <= 760px) {
  .visual-head {
    flex-direction: column;
  }

  .visual-workspace {
    grid-template-columns: 1fr;
  }

  .visual-list {
    display: grid;
    grid-template-columns: 1fr 1fr;
  }

  .visual-editor {
    grid-template-columns: 1fr;
  }
}

@media (prefers-reduced-motion: reduce) {
  .spin { animation: none; }
}
</style>
