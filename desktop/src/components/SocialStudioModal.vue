<script setup lang="ts">
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Copy,
  Download,
  Image as ImageIcon,
  Loader2,
  Plus,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
} from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'

import { createVariant } from '@/api'
import { errorMessage } from '@/api/client'
import type { Asset } from '@/api/types'
import BaseModal from '@/components/BaseModal.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import SocialCardCanvas from '@/components/SocialCardCanvas.vue'
import { renderCardBlob, type CardRenderData } from '@/lib/cardRenderer'
import {
  CARD_TEMPLATES,
  PLATFORM_META,
  buildSocialPack,
  loadSocialPack,
  saveSocialPack,
  socialPackToMarkdown,
  type CardTemplateId,
  type ContentSource,
  type SocialCardData,
  type SocialPack,
  type SocialPlatform,
} from '@/lib/contentStudio'
import { copyPngToClipboard, saveBlob } from '@/lib/download'
import { buildZip, safeFilename } from '@/lib/zip'

const props = withDefaults(
  defineProps<{
    workspaceId: string
    assetId: string
    open: boolean
    platform?: SocialPlatform
    title: string
    summary?: string | null
    body: string
    tags?: string[]
    versionNumber?: number
    collectionId?: string | null
    canSave?: boolean
  }>(),
  {
    platform: 'wechat',
    summary: '',
    tags: () => [],
    versionNumber: 1,
    collectionId: null,
    canSave: true,
  },
)

const emit = defineEmits<{ close: []; saved: [asset: Asset] }>()

const platform = ref<SocialPlatform>(props.platform)
const pack = ref<SocialPack>(buildEmptyPack())
const activeIndex = ref(0)
const busy = ref<'' | 'copy-text' | 'copy-image' | 'download-one' | 'download-all' | 'save'>('')
const notice = ref<{ text: string; kind: 'ok' | 'bad' } | null>(null)
let noticeTimer: number | null = null
let initializedKey = ''

function buildEmptyPack(): SocialPack {
  return {
    platform: 'wechat',
    title: '',
    body: '',
    hashtags: [],
    cards: [],
    template: 'paper',
    sourceFingerprint: '',
    sourceVersion: 1,
    updatedAt: '',
  }
}

const source = computed<ContentSource>(() => ({
  title: props.title,
  summary: props.summary,
  body: props.body,
  tags: props.tags,
  versionNumber: props.versionNumber,
}))
const currentCard = computed<SocialCardData | null>(() => pack.value.cards[activeIndex.value] ?? null)
const templateMeta = computed(() => CARD_TEMPLATES.find((item) => item.id === pack.value.template) ?? CARD_TEMPLATES[0])
const platformMeta = computed(() => PLATFORM_META[platform.value])
const titleUsed = computed(() => [...pack.value.title].length)
const bodyUsed = computed(() => pack.value.body.length)
const titleOver = computed(() => titleUsed.value > platformMeta.value.titleLimit)
const bodyOver = computed(() => bodyUsed.value > platformMeta.value.bodyLimit)

function preferredTemplate(next: SocialPlatform): CardTemplateId {
  try {
    const value = localStorage.getItem(`xing.social.template.${next}`) as CardTemplateId | null
    if (value && CARD_TEMPLATES.some((item) => item.id === value)) return value
  } catch {
    // 忽略本地存储错误
  }
  return next === 'xiaohongshu' ? 'coral' : 'paper'
}

function loadCurrent() {
  if (!props.assetId || !props.body.trim()) {
    pack.value = buildSocialPack(platform.value, source.value, preferredTemplate(platform.value))
  } else {
    pack.value = loadSocialPack(
      props.assetId,
      platform.value,
      source.value,
      preferredTemplate(platform.value),
    )
  }
  activeIndex.value = Math.min(activeIndex.value, Math.max(0, pack.value.cards.length - 1))
}

function initialize(force = false) {
  if (!props.open) return
  const key = `${props.workspaceId}:${props.assetId}:${props.versionNumber}:${props.title}`
  if (!force && initializedKey === key) return
  initializedKey = key
  platform.value = props.platform
  activeIndex.value = 0
  loadCurrent()
}

function persist() {
  if (!props.assetId || !pack.value.cards.length) return
  pack.value.updatedAt = new Date().toISOString()
  saveSocialPack(props.assetId, pack.value)
}

function switchPlatform(next: SocialPlatform) {
  if (platform.value === next) return
  persist()
  platform.value = next
  activeIndex.value = 0
  loadCurrent()
  flash(`${PLATFORM_META[next].name}方案已就绪`)
}

/* 发布平台标签：卡片内还有「名称 + 比例 + 当前勾」，内容交给 BaseTabs 的 item 插槽。 */
const PLATFORM_TABS = [
  { value: 'wechat', label: PLATFORM_META.wechat.name },
  { value: 'xiaohongshu', label: PLATFORM_META.xiaohongshu.name },
]
function onPlatformTab(value: string) {
  if (value === 'wechat' || value === 'xiaohongshu') switchPlatform(value)
}

function pickTemplate(id: CardTemplateId) {
  pack.value.template = id
  try {
    localStorage.setItem(`xing.social.template.${platform.value}`, id)
  } catch {
    // 忽略本地存储错误
  }
  persist()
}

function resetPack() {
  const template = pack.value.template
  pack.value = buildSocialPack(platform.value, source.value, template)
  activeIndex.value = 0
  persist()
  flash('已按当前正文重新拆解')
}

function updateCurrent(patch: Partial<SocialCardData>) {
  const index = activeIndex.value
  const row = pack.value.cards[index]
  if (!row) return
  const updated = { ...row, ...patch }
  pack.value.cards.splice(index, 1, updated)
  persist()
}

function addPoint() {
  const closingIndex = pack.value.cards.findIndex((item) => item.role === 'closing')
  let count = pack.value.cards.filter((item) => item.role === 'point').length + 1
  while (pack.value.cards.some((item) => item.id === `${platform.value}-custom-${count}`)) count += 1
  const card: SocialCardData = {
    id: `${platform.value}-custom-${count}`,
    role: 'point',
    eyebrow: `判断 ${String(count).padStart(2, '0')}`,
    title: '补一个你真正想说的判断',
    body: '在这里补充一句解释，预览会实时更新。',
    footnote: `${String(count).padStart(2, '0')} / ${String(count).padStart(2, '0')}`,
  }
  const at = closingIndex >= 0 ? closingIndex : pack.value.cards.length
  pack.value.cards.splice(at, 0, card)
  activeIndex.value = at
  persist()
}

function removeCurrent() {
  const card = currentCard.value
  if (!card || card.role !== 'point' || pack.value.cards.length <= 3) return
  pack.value.cards.splice(activeIndex.value, 1)
  activeIndex.value = Math.max(0, activeIndex.value - 1)
  persist()
}

function step(delta: number) {
  const total = pack.value.cards.length
  if (!total) return
  activeIndex.value = (activeIndex.value + delta + total) % total
}

function renderData(card: SocialCardData): CardRenderData {
  return {
    id: card.id,
    role: card.role,
    eyebrow: card.eyebrow,
    title: card.title,
    body: card.body,
    footnote: card.footnote,
  }
}

function roleLabel(card: SocialCardData): string {
  if (card.role === 'cover') return '封面'
  if (card.role === 'point') return '判断页'
  if (card.role === 'quote') return '金句页'
  return '收尾页'
}

function updateHashtags(event: Event) {
  const value = (event.target as HTMLInputElement).value
  pack.value.hashtags = value
    .split(/\s+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => (item.startsWith('#') ? item : `#${item}`))
    .slice(0, 6)
  persist()
}

function flash(text: string, kind: 'ok' | 'bad' = 'ok') {
  notice.value = { text, kind }
  if (noticeTimer !== null) window.clearTimeout(noticeTimer)
  noticeTimer = window.setTimeout(() => {
    notice.value = null
    noticeTimer = null
  }, 3200)
}

function copyTextContent(packValue: SocialPack): string {
  return [packValue.title, '', packValue.body, '', packValue.hashtags.join(' ')].join('\n').trim()
}

async function copyText() {
  busy.value = 'copy-text'
  try {
    await navigator.clipboard.writeText(copyTextContent(pack.value))
    flash('发布文案已复制，可直接贴到平台')
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    busy.value = ''
  }
}

async function copyCurrentImage() {
  const card = currentCard.value
  if (!card) return
  busy.value = 'copy-image'
  try {
    const blob = await renderCardBlob(renderData(card), {
      format: 'portrait',
      template: pack.value.template,
      platform: platform.value,
      index: activeIndex.value,
      total: pack.value.cards.length,
    })
    const ok = await copyPngToClipboard(blob)
    if (ok) flash('当前贴图已复制为图片')
    else await downloadOne()
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    busy.value = ''
  }
}

async function downloadOne() {
  const card = currentCard.value
  if (!card) return
  busy.value = 'download-one'
  try {
    const blob = await renderCardBlob(renderData(card), {
      format: 'portrait',
      template: pack.value.template,
      platform: platform.value,
      index: activeIndex.value,
      total: pack.value.cards.length,
    })
    await saveBlob(blob, `${safeFilename(pack.value.title)}-${String(activeIndex.value + 1).padStart(2, '0')}.png`)
    flash('当前贴图已下载')
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    busy.value = ''
  }
}

async function downloadAll() {
  busy.value = 'download-all'
  try {
    const files: Array<{ name: string; data: Uint8Array | string }> = []
    for (let index = 0; index < pack.value.cards.length; index += 1) {
      const card = pack.value.cards[index]
      const blob = await renderCardBlob(renderData(card), {
        format: 'portrait',
        template: pack.value.template,
        platform: platform.value,
        index,
        total: pack.value.cards.length,
      })
      files.push({
        name: `images/${String(index + 1).padStart(2, '0')}-${roleLabel(card)}.png`,
        data: new Uint8Array(await blob.arrayBuffer()),
      })
    }
    files.push({ name: '发布文案.txt', data: copyTextContent(pack.value) })
    const markdown = socialPackToMarkdown(pack.value)
    files.push({ name: '贴图脚本.md', data: `${markdown.body}\n` })
    files.push({
      name: 'manifest.json',
      data: JSON.stringify(
        {
          platform: platform.value,
          template: pack.value.template,
          size: [1080, 1440],
          title: pack.value.title,
          cards: pack.value.cards.map((card, index) => ({
            page: index + 1,
            role: card.role,
            file: `images/${String(index + 1).padStart(2, '0')}-${roleLabel(card)}.png`,
          })),
        },
        null,
        2,
      ),
    })
    const zip = buildZip(files)
    await saveBlob(zip, `${safeFilename(pack.value.title)}-${platformMeta.value.name}.zip`)
    flash(`整套 ${pack.value.cards.length} 张贴图与文案已打包`)
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    busy.value = ''
  }
}

async function saveToLibrary() {
  if (!props.canSave || !props.assetId) return
  busy.value = 'save'
  try {
    const markdown = socialPackToMarkdown(pack.value)
    const created = await createVariant(props.workspaceId, props.assetId, {
      title: markdown.title,
      asset_type: markdown.assetType,
      body: markdown.body,
      collection_id: props.collectionId,
    })
    persist()
    emit('saved', created)
    flash('已保存到资产库，之后可以从「变体」继续打开')
  } catch (error) {
    flash(errorMessage(error), 'bad')
  } finally {
    busy.value = ''
  }
}

function close() {
  persist()
  emit('close')
}

watch(
  () => [props.open, props.assetId, props.versionNumber, props.title, props.body],
  () => initialize(props.platform !== platform.value),
  { immediate: true },
)

watch(
  () => props.platform,
  (next) => {
    if (props.open && next !== platform.value) switchPlatform(next)
  },
)
</script>

<template>
  <BaseModal
    :open="open"
    title="贴图工坊"
    subtitle="编辑贴图卡组和发布文案。"
    :width="1180"
    @close="close"
  >
    <div class="studio">
      <aside class="studio-side">
        <div class="block-label">发布平台</div>
        <BaseTabs
          :model-value="platform"
          :items="PLATFORM_TABS"
          list-class="platform-switch"
          item-class="platform-option"
          active-class="is-active"
          aria-label="发布平台"
          @update:model-value="onPlatformTab"
        >
          <template #item="{ item }">
            <span>
              <b>{{ PLATFORM_META[item.value as SocialPlatform].name }}</b>
              <em>{{ PLATFORM_META[item.value as SocialPlatform].ratio }}</em>
            </span>
            <Check v-if="platform === item.value" :size="14" />
          </template>
        </BaseTabs>
        <p class="platform-note">{{ platformMeta.summary }}</p>

        <div class="block-label" style="margin-top: var(--s4-5)">视觉主题</div>
        <div class="template-grid">
          <button
            v-for="item in CARD_TEMPLATES"
            :key="item.id"
            class="template-option"
            :class="{ 'is-active': pack.template === item.id }"
            :title="item.note"
            @click="pickTemplate(item.id)"
          >
            <span class="template-swatch" :style="{ background: item.bg, color: item.ink }">
              <i :style="{ background: item.accent }" />Aa
            </span>
            <span>{{ item.name }}</span>
          </button>
        </div>

        <div class="side-heading">
          <span class="block-label" style="margin: 0">发布文案</span>
          <button class="link-btn" @click="resetPack">
            <RotateCcw :size="12" />重新拆解
          </button>
        </div>
        <label class="copy-field">
          <span>标题 <em :class="{ 'is-over': titleOver }">{{ titleUsed }}/{{ platformMeta.titleLimit }}</em></span>
          <input
            v-model="pack.title"
            class="input"
            :maxlength="platformMeta.titleLimit"
            @input="persist"
          />
        </label>
        <label class="copy-field">
          <span>正文 <em :class="{ 'is-over': bodyOver }">{{ bodyUsed }}/{{ platformMeta.bodyLimit }}</em></span>
          <textarea
            v-model="pack.body"
            class="textarea copy-body"
            :maxlength="platformMeta.bodyLimit"
            @input="persist"
          />
        </label>
        <label class="copy-field">
          <span>话题标签 <em>{{ pack.hashtags.length }} 个</em></span>
          <input
            :value="pack.hashtags.join(' ')"
            class="input"
            placeholder="#关键词 #关键词"
            @change="updateHashtags"
          />
        </label>
      </aside>

      <section class="stage">
        <div class="stage__bar">
          <div class="stage__meta">
            <span class="step-dot" :style="{ background: templateMeta.accent }" />
            <b>{{ roleLabel(currentCard ?? pack.cards[0]) }}</b>
            <span>{{ activeIndex + 1 }} / {{ pack.cards.length }}</span>
          </div>
          <div class="row gap-2">
            <button class="icon-btn" aria-label="上一张" @click="step(-1)">
              <ArrowLeft :size="14" />
            </button>
            <button class="icon-btn" aria-label="下一张" @click="step(1)">
              <ArrowRight :size="14" />
            </button>
          </div>
        </div>
        <div class="stage__canvas">
          <SocialCardCanvas
            v-if="currentCard"
            :card="renderData(currentCard)"
            format="portrait"
            :template="pack.template"
            :platform="platform"
            :index="activeIndex"
            :total="pack.cards.length"
          />
        </div>
        <div class="thumbs" aria-label="全部贴图">
          <button
            v-for="(card, index) in pack.cards"
            :key="card.id"
            class="thumb"
            :class="{ 'is-active': index === activeIndex }"
            :title="`${index + 1}. ${card.title}`"
            @click="activeIndex = index"
          >
            <SocialCardCanvas
              :card="renderData(card)"
              format="portrait"
              :template="pack.template"
              :platform="platform"
              :index="index"
              :total="pack.cards.length"
            />
            <span>{{ String(index + 1).padStart(2, '0') }}</span>
          </button>
        </div>
      </section>

      <aside class="editor">
        <div class="editor__head">
          <div>
            <span class="block-label" style="margin: 0">当前页内容</span>
            <h3>{{ roleLabel(currentCard ?? pack.cards[0]) }}</h3>
          </div>
          <button
            v-if="currentCard?.role === 'point' && pack.cards.length > 3"
            class="icon-btn icon-btn--danger"
            aria-label="删除这一页"
            @click="removeCurrent"
          >
            <Trash2 :size="14" />
          </button>
        </div>

        <template v-if="currentCard">
          <label class="copy-field">
            <span>眉题</span>
            <input
              :value="currentCard.eyebrow"
              class="input"
              maxlength="24"
              @input="updateCurrent({ eyebrow: ($event.target as HTMLInputElement).value })"
            />
          </label>
          <label class="copy-field">
            <span>标题 <em>{{ [...currentCard.title].length }}/34</em></span>
            <textarea
              :value="currentCard.title"
              class="textarea"
              rows="2"
              maxlength="34"
              @input="updateCurrent({ title: ($event.target as HTMLTextAreaElement).value })"
            />
          </label>
          <label class="copy-field">
            <span>正文 <em>{{ currentCard.body.length }}/160</em></span>
            <textarea
              :value="currentCard.body"
              class="textarea"
              rows="4"
              maxlength="160"
              @input="updateCurrent({ body: ($event.target as HTMLTextAreaElement).value })"
            />
          </label>
          <label class="copy-field">
            <span>页脚</span>
            <input
              :value="currentCard.footnote"
              class="input"
              maxlength="40"
              @input="updateCurrent({ footnote: ($event.target as HTMLInputElement).value })"
            />
          </label>
          <button class="btn btn--sm btn--block add-btn" @click="addPoint">
            <Plus :size="13" />增加一张判断页
          </button>
        </template>

        <div class="checklist">
          <div class="checklist__title"><Sparkles :size="13" />发布前检查</div>
          <p :class="{ 'is-bad': titleOver }"><Check :size="12" />标题 {{ titleUsed }} 字，建议克制、能独立成立</p>
          <p><Check :size="12" />{{ pack.cards.length }} 张图，统一 3:4 / 1080×1440</p>
          <p><Check :size="12" />正文与话题标签可整段复制</p>
        </div>
      </aside>
    </div>

    <template #footer>
      <div class="studio-footer">
        <span v-if="notice" class="notice" :class="notice.kind === 'bad' ? 'is-bad' : 'is-ok'">
          {{ notice.text }}
        </span>
        <span v-else class="muted studio-footer__note">
          所有改动自动保留在本机；可随时保存到资产库。
        </span>
        <div class="studio-footer__actions">
          <button v-if="canSave" class="btn btn--sm" :disabled="!!busy" @click="saveToLibrary">
            <Loader2 v-if="busy === 'save'" :size="13" class="spin" /><Save v-else :size="13" />保存到资产库
          </button>
          <button class="btn btn--sm" :disabled="!!busy" @click="copyText">
            <Loader2 v-if="busy === 'copy-text'" :size="13" class="spin" /><Copy v-else :size="13" />复制发布文案
          </button>
          <button class="btn btn--sm" :disabled="!!busy || !currentCard" @click="copyCurrentImage">
            <Loader2 v-if="busy === 'copy-image'" :size="13" class="spin" /><ImageIcon v-else :size="13" />复制当前图
          </button>
          <button class="btn btn--sm btn--ghost" :disabled="!!busy || !currentCard" @click="downloadOne">
            <Download :size="13" />下载当前图
          </button>
          <button class="btn btn--sm btn--primary" :disabled="!!busy" @click="downloadAll">
            <Loader2 v-if="busy === 'download-all'" :size="13" class="spin" /><Download v-else :size="13" />下载整套 ZIP
          </button>
        </div>
      </div>
    </template>
  </BaseModal>
</template>

<style scoped>
.studio {
  display: grid;
  grid-template-columns: 252px minmax(0, 1fr) 286px;
  gap: var(--s4-5);
  align-items: start;
}

.studio-side,
.editor {
  min-width: 0;
}

.block-label {
  display: block;
  margin: 0 0 var(--s2);
  color: var(--ink-3);
  font-size: var(--text-label);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.08em;
}

:deep(.platform-switch) {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s1-5);
}

:deep(.platform-option) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--s1-5);
  min-width: 0;
  padding: var(--s2-5) var(--s2-5) var(--s2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  color: var(--ink-2);
  text-align: left;
  transition: border-color var(--t-fast), background var(--t-fast), color var(--t-fast);
}

:deep(.platform-option span) {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

:deep(.platform-option b) {
  font-size: var(--text-caption);
  white-space: nowrap;
}

:deep(.platform-option em) {
  margin-top: var(--s-half);
  color: var(--muted);
  font-size: var(--text-micro);
  font-style: normal;
  white-space: nowrap;
}

:deep(.platform-option:hover) {
  border-color: var(--line-strong);
  background: var(--surface-2);
}

:deep(.platform-option.is-active) {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--ink);
}

.platform-note {
  margin: var(--s2) 0 0;
  color: var(--muted);
  font-size: var(--text-label);
  line-height: 1.55;
}

.template-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--s2);
}

.template-option {
  display: flex;
  align-items: center;
  gap: var(--s2);
  padding: var(--s1-5) var(--s2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface);
  color: var(--ink-2);
  font-size: var(--text-label);
  text-align: left;
  transition: border-color var(--t-fast), background var(--t-fast);
}

.template-option:hover {
  border-color: var(--line-strong);
}

.template-option.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--ink);
}

.template-swatch {
  position: relative;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  width: 29px;
  height: 35px;
  border: 1px solid rgb(23 20 16 / 0.14);
  border-radius: var(--r-none);
  font-family: var(--font-display);
  font-size: var(--text-body-sm);
  font-weight: var(--fw-bold);
  overflow: hidden;
}

.template-swatch i {
  position: absolute;
  right: 3px;
  bottom: 4px;
  width: 8px;
  height: 3px;
  border-radius: var(--r-none);
}

.side-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: var(--s4-5) 0 var(--s2);
}

.link-btn {
  display: inline-flex;
  align-items: center;
  gap: var(--s1);
  color: var(--accent);
  font-size: var(--text-label);
}

.link-btn:hover {
  color: var(--accent-hover);
}

.copy-field {
  display: flex;
  flex-direction: column;
  gap: var(--s1-5);
  margin-top: var(--s2-5);
}

.copy-field > span {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--ink-3);
  font-size: var(--text-label);
  font-weight: var(--fw-semibold);
}

.copy-field em {
  color: var(--muted);
  font-style: normal;
  font-weight: var(--fw-medium);
}

.copy-field em.is-over {
  color: var(--bad);
}

.copy-field .input,
.copy-field .textarea {
  width: 100%;
  font-size: var(--text-caption);
  line-height: 1.55;
}

.copy-body {
  min-height: 102px;
  resize: vertical;
}

.stage {
  min-width: 0;
  padding: var(--s3);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface-2);
}

.stage__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--s2-5);
}

.stage__meta {
  display: flex;
  align-items: center;
  gap: var(--s2);
  color: var(--muted);
  font-size: var(--text-caption);
}

.stage__meta b {
  color: var(--ink);
  font-weight: var(--fw-semibold);
}

.step-dot {
  width: 7px;
  height: 7px;
  border-radius: var(--r-full);
}

.stage__canvas {
  width: min(100%, 356px);
  margin: 0 auto;
  border: 1px solid rgb(23 20 16 / 0.12);
  border-radius: var(--r-md);
  overflow: hidden;
  box-shadow: var(--shadow-2);
  background: var(--surface);
}

.thumbs {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: var(--s1-5);
  margin-top: var(--s2-5);
}

.thumb {
  position: relative;
  min-width: 0;
  padding: 0;
  border: 2px solid transparent;
  border-radius: var(--r-none);
  overflow: hidden;
  background: var(--surface);
  transition: border-color var(--t-fast), transform var(--t-fast);
}

.thumb:hover {
  transform: translateY(-1px);
}

.thumb.is-active {
  border-color: var(--accent);
}

.thumb span {
  position: absolute;
  right: 3px;
  bottom: 3px;
  padding: 1px var(--s1);
  border-radius: var(--r-none);
  background: rgb(23 20 16 / 0.72);
  color: #fff8ef;
  font-family: var(--font-mono);
  font-size: var(--text-micro);
}

.editor {
  padding: 0 0 0 var(--s-half);
}

.editor__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--s2-5);
  min-height: 45px;
}

.editor__head h3 {
  margin: var(--s1) 0 0;
  font-size: var(--text-body-sm);
  font-weight: var(--fw-semibold);
}

.icon-btn--danger:hover {
  color: var(--bad);
  background: var(--bad-soft);
}

.add-btn {
  margin-top: var(--s3);
  border-style: dashed;
}

.checklist {
  margin-top: var(--s4-5);
  padding-top: var(--s3);
  border-top: 1px solid var(--line);
}

.checklist__title {
  display: flex;
  align-items: center;
  gap: var(--s1-5);
  margin-bottom: var(--s2-5);
  color: var(--ink-2);
  font-size: var(--text-caption);
  font-weight: var(--fw-semibold);
}

.checklist p {
  display: flex;
  align-items: flex-start;
  gap: var(--s1-5);
  margin: 0 0 var(--s2);
  color: var(--muted);
  font-size: var(--text-label);
  line-height: 1.5;
}

.checklist p svg {
  flex: none;
  margin-top: var(--s-half);
  color: var(--ok);
}

.checklist p.is-bad {
  color: var(--bad);
}

.checklist p.is-bad svg {
  color: var(--bad);
}

.studio-footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--s2) var(--s3);
  width: 100%;
}

.studio-footer__note {
  flex: 1 1 180px;
  font-size: var(--text-caption);
}

.studio-footer__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: var(--s2);
  margin-left: auto;
}

.notice {
  margin-right: auto;
  font-size: var(--text-caption);
  line-height: 1.4;
}

.notice.is-ok {
  color: var(--ok);
}

.notice.is-bad {
  color: var(--bad);
}

.spin {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

@media (width <= 1080px) {
  .studio {
    grid-template-columns: 224px minmax(0, 1fr);
  }

  .editor {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0 var(--s4);
    border-top: 1px solid var(--line);
    padding-top: var(--s3-5);
  }

  .editor__head,
  .editor .checklist {
    grid-column: 1 / -1;
  }
}

@media (width <= 760px) {
  .studio {
    grid-template-columns: 1fr;
  }

  .stage {
    order: -1;
  }

  .editor {
    grid-template-columns: 1fr;
  }
}

@media (prefers-reduced-motion: reduce) {
  .spin { animation: none; }
}
</style>
