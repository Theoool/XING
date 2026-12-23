<script setup lang="ts">
import {
  ArrowLeft,
  ExternalLink,
  FileSearch,
  RefreshCw,
  Sparkles,
} from 'lucide-vue-next'
import { NButton, NEmpty, NInput, NSelect, NSkeleton, NTag } from '@/components/ui/naive-shim'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import { fetchEventFeed, fetchEventText, generateEventClues, updateLeadVerdictStatus } from '@/api'
import type { EventClue, EventFeedItem } from '@/api/types'
import { createWorkflow } from '@/api/workflows'
import PageHead from '@/components/PageHead.vue'
import { relativeTime, shortDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()

const items = ref<EventFeedItem[]>([])
const nextCursor = ref<string | null>(null)
const loading = ref(true)
const loadingMore = ref(false)
const fetchingId = ref('')
const clueLoadingId = ref('')
const statusBusyId = ref('')
const researchingClueId = ref('')
const clues = reactive<Record<string, EventClue[]>>({})
const expanded = reactive<Record<string, boolean>>({})
const sourceType = ref<string>('')
const query = ref('')
const fullTextOnly = ref(false)
/* 同一来源一天最多进多少条。RSS 里「虎嗅 30 条」不该占满整屏。 */
const quotaPerDay = ref<number | 'ALL'>(15)
const reveal = reactive<Record<string, boolean>>({})

const quotaOptions = [
  { label: '每源每天 10 条', value: 10 },
  { label: '每源每天 15 条', value: 15 },
  { label: '每源每天 20 条', value: 20 },
  { label: '不限额', value: 'ALL' as const },
]

const sourceOptions = [
  { label: '全部来源', value: '' },
  { label: 'RSS', value: 'RSS' },
  { label: '新闻', value: 'NEWS' },
  { label: '社媒', value: 'SOCIAL' },
  { label: 'API', value: 'API' },
  { label: '手工', value: 'MANUAL' },
]

async function load(reset = false) {
  if (reset) {
    items.value = []
    nextCursor.value = null
    loading.value = true
  } else {
    loadingMore.value = true
  }
  try {
    const page = await fetchEventFeed(app.currentWorkspaceId, {
      limit: 100,
      cursor: reset ? null : nextCursor.value,
      source_type: sourceType.value || undefined,
      q: query.value.trim() || undefined,
    })
    items.value = reset ? page.items : [...items.value, ...page.items]
    nextCursor.value = page.next_cursor
  } finally {
    loading.value = false
    loadingMore.value = false
  }
}

function domainOf(item: EventFeedItem) {
  try {
    return new URL(item.url || '').hostname || item.source_type
  } catch {
    return item.source_type
  }
}

const visible = computed(() =>
  fullTextOnly.value ? items.value.filter((item) => item.fetch_status === 'FULL') : items.value,
)

function dayOf(item: EventFeedItem) {
  const raw = item.source_published_at || item.discovered_at
  const date = new Date(raw)
  return Number.isNaN(date.getTime()) ? '未知日期' : date.toLocaleDateString('sv-SE')
}

const groups = computed(() => {
  const map = new Map<string, EventFeedItem[]>()
  for (const item of visible.value) {
    const domain = domainOf(item)
    if (!map.has(domain)) map.set(domain, [])
    map.get(domain)!.push(item)
  }
  return [...map.entries()]
    .map(([domain, rows]) => ({ domain, rows }))
    .sort((a, b) => (b.rows[0]?.discovered_at ?? '').localeCompare(a.rows[0]?.discovered_at ?? ''))
})

/**
 * 源日配额只影响默认视图，不删数据。
 * 展开某个来源时仍能看到它当天全部条目，避免「系统替我藏了东西」。
 */
const quotaGroups = computed(() =>
  groups.value.map((group) => {
    const limit = quotaPerDay.value
    if (limit === 'ALL') {
      return { domain: group.domain, rows: group.rows, allRows: group.rows, hidden: 0 }
    }
    const perDay = new Map<string, EventFeedItem[]>()
    for (const item of group.rows) {
      const day = dayOf(item)
      if (!perDay.has(day)) perDay.set(day, [])
      perDay.get(day)!.push(item)
    }
    const rows: EventFeedItem[] = []
    let hidden = 0
    for (const dayRows of perDay.values()) {
      rows.push(...dayRows.slice(0, limit))
      hidden += Math.max(0, dayRows.length - limit)
    }
    return { domain: group.domain, rows, allRows: group.rows, hidden }
  }),
)

const statusLabel: Record<string, string> = {
  FULL: '有全文',
  SUMMARY_ONLY: '仅摘要',
  NO_TEXT: '无正文',
  BLOCKED: '被拦截',
  PAYWALL: '付费墙',
  ERROR: '抓取失败',
  TOO_LARGE: '正文过大',
}

function statusType(status: string): 'success' | 'warning' | 'error' | 'default' {
  if (status === 'FULL') return 'success'
  if (status === 'SUMMARY_ONLY') return 'default'
  if (status === 'NO_TEXT') return 'warning'
  return 'error'
}

async function lazyFetch(item: EventFeedItem) {
  if (!item.url || fetchingId.value) return
  fetchingId.value = item.id
  try {
    const result = await fetchEventText(app.currentWorkspaceId, item.id)
    item.fetch_status = result.fetch_status
    app.toast(
      result.skipped ? result.reason ?? '已跳过抓取' : `抓取完成：${result.chars} 字`,
      result.skipped ? 'plain' : 'ok',
    )
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '抓取失败', 'bad')
  } finally {
    fetchingId.value = ''
  }
}

async function makeClues(item: EventFeedItem) {
  if (clueLoadingId.value) return
  clueLoadingId.value = item.id
  try {
    const result = await generateEventClues(app.currentWorkspaceId, item.id)
    clues[item.id] = [...result.clues].sort((a, b) => a.clue_index - b.clue_index)
    app.toast(result.clues.length ? `生成 ${result.clues.length} 条线索` : '这条没有可用线索', result.clues.length ? 'ok' : 'plain')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '线索生成失败', 'bad')
  } finally {
    clueLoadingId.value = ''
  }
}

async function setClueStatus(item: EventFeedItem, clue: EventClue, status: EventClue['status']) {
  if (!clue.id || statusBusyId.value) return
  statusBusyId.value = clue.id
  try {
    const next = await updateLeadVerdictStatus(app.currentWorkspaceId, clue.id, status as 'SAVED' | 'IGNORED')
    const row = clues[item.id]?.find((entry) => entry.id === clue.id)
    if (row) row.status = next.status
    app.toast(status === 'SAVED' ? '已保存线索' : '已忽略线索', 'ok')
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '状态更新失败', 'bad')
  } finally {
    statusBusyId.value = ''
  }
}

async function researchClue(item: EventFeedItem, clue: EventClue) {
  if (!item.url || !clue.id || researchingClueId.value) return
  researchingClueId.value = clue.id
  try {
    await updateLeadVerdictStatus(app.currentWorkspaceId, clue.id, 'RESEARCHING')
    const result = await createWorkflow(app.currentWorkspaceId, {
      seed_type: 'event',
      event_id: item.id,
    })
    const row = clues[item.id]?.find((entry) => entry.id === clue.id)
    if (row) row.status = 'RESEARCHING'
    app.toast('调研工作流已开始', 'ok')
    void router.push(`/workflows/${result.workflow_id}`)
  } catch (error) {
    app.toast(error instanceof Error ? error.message : '发起调研失败', 'bad')
  } finally {
    researchingClueId.value = ''
  }
}

function openOriginal(item: EventFeedItem) {
  if (!item.url) return
  if (window.xing) void window.xing.openExternal(item.url)
  else window.open(item.url, '_blank', 'noopener,noreferrer')
}

function toggle(domain: string) {
  expanded[domain] = !expanded[domain]
}

onMounted(() => load(true))
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead eyebrow="发现 / 阅览全部" title="全部线索" sub="按来源分组：只保留能与你资产求交集的条目；抓正文与提炼线索都在行内。">
        <template #actions>
          <NButton secondary @click="router.push('/discover')">
            <template #icon><ArrowLeft :size="14" /></template>
            回到发现
          </NButton>
          <NButton :loading="loading" @click="load(true)">
            <template #icon><RefreshCw :size="14" /></template>
            刷新
          </NButton>
        </template>
      </PageHead>

      <div class="reader-filter">
        <NSelect v-model:value="sourceType" :options="sourceOptions" size="small" style="width: 130px" @update:value="load(true)" />
        <NInput v-model:value="query" size="small" placeholder="搜索标题或摘要…" style="width: 260px" @keyup.enter="load(true)" />
        <label class="check-label">
          <input v-model="fullTextOnly" type="checkbox" />
          只看有全文
        </label>
        <NSelect
          v-model:value="quotaPerDay"
          :options="quotaOptions"
          size="small"
          style="width: 150px"
        />
        <span class="spacer" />
        <span class="mono muted">{{ visible.length }} 条 · {{ groups.length }} 个来源</span>
      </div>

      <div v-if="loading" class="col gap-3">
        <NSkeleton v-for="i in 5" :key="i" height="96px" />
      </div>

      <NEmpty v-else-if="!groups.length" description="没有匹配的事件">
        <template #extra>
          <span class="muted" style="font-size: var(--text-xs)">试试关闭“只看有全文”，或换一个来源。</span>
        </template>
      </NEmpty>

      <div v-else class="source-groups">
        <section v-for="(group, index) in quotaGroups" :key="group.domain" class="source-group">
          <button class="source-group__head" @click="toggle(group.domain)">
            <span class="source-group__domain">{{ group.domain }}</span>
            <span class="mono muted">{{ group.allRows.length }} 条</span>
            <NTag v-if="group.hidden" size="small" type="warning">
              另 {{ group.hidden }} 条按源日配额折叠
            </NTag>
            <span class="spacer" />
            <span
              v-if="group.hidden"
              class="link"
              style="margin-right: 10px"
              @click.stop="reveal[group.domain] = !reveal[group.domain]"
            >
              {{ reveal[group.domain] ? '恢复配额' : '显示全部' }}
            </span>
            <span class="link">{{ expanded[group.domain] ?? index < 2 ? '收起' : '展开' }}</span>
          </button>

          <div v-if="expanded[group.domain] ?? index < 2" class="event-rows">
            <article
              v-for="item in reveal[group.domain] ? group.allRows : group.rows"
              :key="item.id"
              class="event-row"
            >
              <div class="event-row__meta">
                <NTag :type="statusType(item.fetch_status)" size="small">{{ statusLabel[item.fetch_status] ?? item.fetch_status }}</NTag>
                <span class="mono muted">{{ relativeTime(item.source_published_at || item.discovered_at) }}</span>
                <span v-if="item.source_published_at" class="mono muted">· {{ shortDate(item.source_published_at) }}</span>
              </div>
              <h3>{{ item.title }}</h3>
              <p v-if="item.summary">{{ item.summary }}</p>

              <div class="event-row__actions">
                <NButton size="tiny" secondary :disabled="!item.url" @click="openOriginal(item)">
                  <template #icon><ExternalLink :size="12" /></template>
                  打开原文
                </NButton>
                <NButton
                  size="tiny"
                  :loading="fetchingId === item.id"
                  :disabled="!item.url || item.fetch_status === 'FULL'"
                  @click="lazyFetch(item)"
                >
                  <template #icon><FileSearch :size="12" /></template>
                  {{ item.fetch_status === 'FULL' ? '已有正文' : '抓正文' }}
                </NButton>
                <NButton size="tiny" :loading="clueLoadingId === item.id" @click="makeClues(item)">
                  <template #icon><Sparkles :size="12" /></template>
                  生成线索
                </NButton>
              </div>

              <div v-if="clues[item.id]?.length" class="clue-list">
                <div v-for="clue in clues[item.id]" :key="clue.id" class="clue">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <NTag size="small" type="success">{{ clue.tier }}</NTag>
                    <NTag v-if="clues[item.id].length > 1" size="small">
                      线索 {{ clue.clue_index + 1 }}
                    </NTag>
                    <NTag size="small">{{ clue.pillar_name || '未定栏目' }}</NTag>
                    <NTag v-if="clue.kind" size="small">{{ clue.kind }}</NTag>
                    <NTag size="small" :type="clue.status === 'IGNORED' ? 'default' : 'info'">{{ clue.status }}</NTag>
                    <span class="spacer" />
                    <NButton size="tiny" secondary :loading="statusBusyId === clue.id" :disabled="clue.status === 'SAVED'" @click="setClueStatus(item, clue, 'SAVED')">保存</NButton>
                    <NButton size="tiny" secondary :loading="statusBusyId === clue.id" :disabled="clue.status === 'IGNORED'" @click="setClueStatus(item, clue, 'IGNORED')">忽略</NButton>
                    <NButton size="tiny" :loading="researchingClueId === clue.id" @click="researchClue(item, clue)">调研成选题</NButton>
                  </div>
                  <strong>{{ clue.headline || '未给出合规标题' }}</strong>
                  <span>{{ clue.angle }}</span>
                  <blockquote v-if="clue.evidence">{{ clue.evidence }}</blockquote>
                </div>
              </div>
            </article>
          </div>
        </section>
      </div>

      <div v-if="nextCursor" class="load-more">
        <NButton :loading="loadingMore" @click="load(false)">加载更多</NButton>
      </div>
    </div>
  </div>
</template>

<style scoped>
.reader-filter {
  display: flex;
  align-items: center;
  gap: var(--s3);
  margin-bottom: var(--s4);
}

.check-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  color: var(--ink-3);
}

.check-label input {
  accent-color: var(--accent);
}

.source-groups {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.source-group {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  overflow: hidden;
}

.source-group__head {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 10px 13px;
  background: var(--surface-2);
  text-align: left;
  border-bottom: 1px solid var(--line);
}

.source-group__domain {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--ink-2);
}

.event-rows {
  display: flex;
  flex-direction: column;
}

.event-row {
  padding: 13px 14px;
  border-bottom: 1px solid var(--line);
}

.event-row:last-child {
  border-bottom: none;
}

.event-row__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.event-row h3 {
  font-size: var(--text-md);
  margin: 6px 0 3px;
}

.event-row p {
  color: var(--ink-3);
  font-size: var(--text-sm);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.event-row__actions {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
  margin-top: 9px;
}

.clue-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-top: 10px;
}

.clue {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-left: 2px solid var(--accent);
  background: var(--accent-soft);
}

.clue strong {
  font-size: var(--text-sm);
  margin-top: 3px;
}

.clue span {
  font-size: var(--text-xs);
  color: var(--ink-3);
}

.clue blockquote {
  margin: 2px 0 0;
  padding: 6px 8px;
  background: var(--surface);
  font-size: var(--text-2xs);
  color: var(--muted);
}

.load-more {
  display: flex;
  justify-content: center;
  padding: var(--s5);
}
/* ---- v5 · Signal Print 覆盖 ---- */
.reader-filter { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 18px; }
.check-label { font-size: 12.5px; color: var(--ink-3); display: inline-flex; align-items: center; gap: 6px; }
.source-groups { display: grid; gap: 28px; }
.source-group { border-top: 2px solid var(--ink); }
.source-group__head { display: flex; align-items: baseline; gap: 12px; width: 100%; padding: 12px 0 8px; border-bottom: 1px solid var(--rule); }
.source-group__domain { font-family: var(--font-mono); font-size: 12px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--ink); }
.event-rows { display: block; }
.event-row { padding: 16px 0; border-bottom: 1px solid var(--rule); }
.event-row:hover { background: var(--sheet-2); }
.event-row h3 { font-family: var(--font-serif); font-size: 16px; line-height: 1.45; font-weight: 500; color: var(--ink); margin: 6px 0 4px; }
.event-row p { font-size: 13px; line-height: 1.65; color: var(--ink-3); max-width: 52em; }
.event-row__meta { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.event-row__actions { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 10px; }
</style>

