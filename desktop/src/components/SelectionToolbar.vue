<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { importAsset } from '@/api'
import { useAppStore } from '@/stores/app'

/** 划词工具条：在阅读正文 / 工作流正文里选中一段文字后浮出。
 *  引用 / 问资产 → 打开问资产抽屉并预填；摘录 → 存成 NOTE 资产；复制 → 剪贴板。
 *  浮弹、抽屉、检查器打开时不出现（避免嵌套浮层）。 */
const app = useAppStore()
const router = useRouter()

const SELECTORS = '.article-reader, .wf-detail-pane, .wf-detail-body, .wf-preview, .profile-sec, .prose, .reading-body, .insp-quote, .point__body, .revise-doc, .article-body'
const BLOCKED = '.drawer, .modal-scrim, .palette, .inspector, .drawer-scrim, .help-wrap'

const visible = ref(false)
const x = ref(0)
const y = ref(0)
const text = ref('')
const sourceAssetId = ref('')
const busy = ref(false)

function hide() {
  visible.value = false
  text.value = ''
}

function ask(prompt: string) {
  const value = text.value
  hide()
  app.openDrawer('ask')
  window.setTimeout(() => {
    window.dispatchEvent(new CustomEvent('desk:ask-prefill', { detail: prompt.replace('{t}', value) }))
  }, 60)
}

function onMouseUp(e: MouseEvent) {
  const target = e.target as HTMLElement | null
  if (target?.closest?.('.sel-tool')) return
  if (document.querySelector(BLOCKED)) return hide()
  const sel = window.getSelection()
  const value = sel?.toString().trim() ?? ''
  if (!sel || sel.rangeCount === 0 || value.length < 4 || value.length > 1500) return hide()
  const node = sel.anchorNode
  const el = node && node.nodeType === 3 ? node.parentElement : (node as HTMLElement | null)
  if (!el || !el.closest(SELECTORS)) return hide()
  place(sel.getRangeAt(0).getBoundingClientRect())
  text.value = value
  sourceAssetId.value = el.closest('[data-asset-id]')?.getAttribute('data-asset-id') ?? ''
  visible.value = true
}

function place(rect: DOMRect) {
  const w = 236
  const h = 38
  x.value = Math.min(window.innerWidth - w - 8, Math.max(8, rect.left + rect.width / 2 - w / 2))
  y.value = Math.max(8, rect.top - h - 10)
}

async function excerpt() {
  const wsId = app.currentWorkspaceId
  const value = text.value
  if (!wsId || !value || busy.value) return
  busy.value = true
  try {
    const res = await importAsset(wsId, {
      title: `摘录 · ${value.slice(0, 24).replace(/\s+/g, ' ')}`,
      text: `「${value}」`,
      asset_type: 'NOTE',
      source_ref: sourceAssetId.value ? `asset:${sourceAssetId.value}` : undefined,
    })
    hide()
    app.showSlip('已摘录为资产', {
      action: { label: '查看', run: () => void router.push(`/library/${res.asset.id}`) },
    })
  } catch (err) {
    app.toast(err instanceof Error ? err.message : '摘录失败', 'bad')
  } finally {
    busy.value = false
  }
}

async function copy() {
  const value = text.value
  try {
    await navigator.clipboard.writeText(value)
    hide()
    app.showSlip('已复制选中文字')
  } catch {
    app.toast('没能复制到剪贴板', 'bad')
  }
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && visible.value) {
    e.stopPropagation()
    hide()
  }
}

let scrollFrame = 0
function onScroll() {
  if (!visible.value || scrollFrame) return
  scrollFrame = window.requestAnimationFrame(() => {
    scrollFrame = 0
    const sel = window.getSelection()
    if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return hide()
    const rect = sel.getRangeAt(0).getBoundingClientRect()
    if (!rect.height) return hide()
    place(rect)
  })
}

onMounted(() => {
  document.addEventListener('mouseup', onMouseUp)
  document.addEventListener('keydown', onKey, true)
  window.addEventListener('scroll', onScroll, true)
})
onBeforeUnmount(() => {
  document.removeEventListener('mouseup', onMouseUp)
  document.removeEventListener('keydown', onKey, true)
  window.removeEventListener('scroll', onScroll, true)
  if (scrollFrame) window.cancelAnimationFrame(scrollFrame)
})
</script>

<template>
  <div v-if="visible" class="sel-tool" :style="{ left: `${x}px`, top: `${y}px` }" role="toolbar" aria-label="划词工具条">
    <button @mousedown.prevent="ask('引用这段原文：\n「{t}」\n请找到它出自哪篇资产并补充上下文。')">引用</button>
    <button @mousedown.prevent="ask('关于这段话：「{t}」，我的资产里有哪些相关的判断或数据？')">问资产</button>
    <button :disabled="busy" @mousedown.prevent="excerpt">{{ busy ? '摘录中…' : '摘录' }}</button>
    <button @mousedown.prevent="copy">复制</button>
  </div>
</template>
