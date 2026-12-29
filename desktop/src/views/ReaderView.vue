<script setup lang="ts">
import {
  ArrowLeft,
  ExternalLink,
  FileSearch,
  RefreshCw,
  Sparkles,
} from 'lucide-vue-next'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import { fetchEventFeed, fetchEventText, generateEventClues, updateLeadVerdictStatus } from '@/api'
import type { EventClue, EventFeedItem } from '@/api/types'
import { createWorkflow } from '@/api/workflows'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import BaseSelect from '@/components/BaseSelect.vue'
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

/* BaseSelect 的 value 只吃字符串：选项用字符串，quotaPerDay 保持数字 |
 * 'ALL'（quotaGroups 里要跟 slice 用），中间由 quotaPerDaySelect 换算。 */
const quotaOptions = [
  { label: '每源每天 10 条', value: '10' },
  { label: '每源每天 15 条', value: '15' },
  { label: '每源每天 20 条', value: '20' },
  { label: '不限额', value: 'ALL' },
]

const quotaPerDaySelect = computed<string>({
  get: () => String(quotaPerDay.value),
  set: (value) => {
    quotaPerDay.value = value === 'ALL' ? 'ALL' : Number(value)
  },
})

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

/** 标签语义 → chip 色号（与 signal.css 的 chip--ok/warn/bad/info 一一对应）。 */
function chipClass(type: string): string {
  if (type === 'success') return 'chip--ok'
  if (type === 'warning') return 'chip--warn'
  if (type === 'error') return 'chip--bad'
  if (type === 'info') return 'chip--info'
  return ''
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
          <button type="button" class="btn btn--secondary" @click="router.push('/discover')">
            <span class="btn__ico"><ArrowLeft :size="14" /></span>
            回到发现
          </button>
          <button
            type="button"
            class="btn"
            :class="{ 'is-loading': loading }"
            :disabled="loading"
            @click="load(true)"
          >
            <span class="btn__ico"><RefreshCw :size="14" /></span>
            刷新
          </button>
        </template>
      </PageHead>

      <div class="reader-filter">
        <BaseSelect
          v-model="sourceType"
          :options="sourceOptions"
          size="sm"
          width="130px"
          @update:model-value="load(true)"
        />
        <input
          v-model="query"
          class="input"
          style="width: 260px"
          placeholder="搜索标题或摘要…"
          @keyup.enter="load(true)"
        />
        <label class="check-label">
          <BaseCheckbox v-model="fullTextOnly" aria-label="只看有全文" />
          只看有全文
        </label>
        <BaseSelect v-model="quotaPerDaySelect" :options="quotaOptions" size="sm" width="150px" />
        <span class="spacer" />
        <span class="mono muted">{{ visible.length }} 条 · {{ groups.length }} 个来源</span>
      </div>

      <div v-if="loading" class="col gap-3">
        <div v-for="i in 5" :key="i" class="skeleton" :style="{ height: '96px', width: '100%' }" />
      </div>

      <div v-else-if="!groups.length" class="empty">
        <div class="empty__title">没有匹配的事件</div>
        <div style="margin-top: var(--s2-5)">
          <span class="muted" style="font-size: var(--text-caption)">试试关闭“只看有全文”，或换一个来源。</span>
        </div>
      </div>

      <div v-else class="source-groups">
        <section v-for="(group, index) in quotaGroups" :key="group.domain" class="source-group">
          <button class="source-group__head" @click="toggle(group.domain)">
            <span class="source-group__domain">{{ group.domain }}</span>
            <span class="mono muted">{{ group.allRows.length }} 条</span>
            <span v-if="group.hidden" class="chip chip--warn">
              另 {{ group.hidden }} 条按源日配额折叠
            </span>
            <span class="spacer" />
            <span
              v-if="group.hidden"
              class="link"
              style="margin-right: var(--s2-5)"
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
                <span class="chip" :class="chipClass(statusType(item.fetch_status))">{{ statusLabel[item.fetch_status] ?? item.fetch_status }}</span>
                <span class="mono muted">{{ relativeTime(item.source_published_at || item.discovered_at) }}</span>
                <span v-if="item.source_published_at" class="mono muted">· {{ shortDate(item.source_published_at) }}</span>
              </div>
              <h3>{{ item.title }}</h3>
              <p v-if="item.summary">{{ item.summary }}</p>

              <div class="event-row__actions">
                <button
                  type="button"
                  class="btn btn--sm btn--secondary"
                  :disabled="!item.url"
                  @click="openOriginal(item)"
                >
                  <span class="btn__ico"><ExternalLink :size="12" /></span>
                  打开原文
                </button>
                <button
                  type="button"
                  class="btn btn--sm"
                  :class="{ 'is-loading': fetchingId === item.id }"
                  :disabled="!item.url || item.fetch_status === 'FULL' || fetchingId === item.id"
                  @click="lazyFetch(item)"
                >
                  <span class="btn__ico"><FileSearch :size="12" /></span>
                  {{ item.fetch_status === 'FULL' ? '已有正文' : '抓正文' }}
                </button>
                <button
                  type="button"
                  class="btn btn--sm"
                  :class="{ 'is-loading': clueLoadingId === item.id }"
                  :disabled="clueLoadingId === item.id"
                  @click="makeClues(item)"
                >
                  <span class="btn__ico"><Sparkles :size="12" /></span>
                  生成线索
                </button>
              </div>

              <div v-if="clues[item.id]?.length" class="clue-list">
                <div v-for="clue in clues[item.id]" :key="clue.id" class="clue">
                  <div class="row gap-2" style="flex-wrap: wrap">
                    <span class="chip chip--ok">{{ clue.tier }}</span>
                    <span v-if="clues[item.id].length > 1" class="chip">
                      线索 {{ clue.clue_index + 1 }}
                    </span>
                    <span class="chip">{{ clue.pillar_name || '未定栏目' }}</span>
                    <span v-if="clue.kind" class="chip">{{ clue.kind }}</span>
                    <span class="chip" :class="chipClass(clue.status === 'IGNORED' ? 'default' : 'info')">{{ clue.status }}</span>
                    <span class="spacer" />
                    <button
                      type="button"
                      class="btn btn--sm btn--secondary"
                      :class="{ 'is-loading': statusBusyId === clue.id }"
                      :disabled="clue.status === 'SAVED' || statusBusyId === clue.id"
                      @click="setClueStatus(item, clue, 'SAVED')"
                    >
                      保存
                    </button>
                    <button
                      type="button"
                      class="btn btn--sm btn--secondary"
                      :class="{ 'is-loading': statusBusyId === clue.id }"
                      :disabled="clue.status === 'IGNORED' || statusBusyId === clue.id"
                      @click="setClueStatus(item, clue, 'IGNORED')"
                    >
                      忽略
                    </button>
                    <button
                      type="button"
                      class="btn btn--sm"
                      :class="{ 'is-loading': researchingClueId === clue.id }"
                      :disabled="researchingClueId === clue.id"
                      @click="researchClue(item, clue)"
                    >
                      调研成选题
                    </button>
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
        <button
          type="button"
          class="btn"
          :class="{ 'is-loading': loadingMore }"
          :disabled="loadingMore"
          @click="load(false)"
        >
          加载更多
        </button>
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
  gap: var(--s1-5);
  font-size: var(--text-caption);
  color: var(--ink-3);
}

.check-label input {
  accent-color: var(--accent);
}

.source-groups {
  display: flex;
  flex-direction: column;
  gap: var(--s2);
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
  gap: var(--s2-5);
  width: 100%;
  padding: var(--s2-5) var(--s3);
  background: var(--surface-2);
  text-align: left;
  border-bottom: 1px solid var(--line);
}

.source-group__domain {
  font-family: var(--font-mono);
  font-size: var(--text-caption);
  color: var(--ink-2);
}

.event-rows {
  display: flex;
  flex-direction: column;
}

.event-row {
  padding: var(--s3) var(--s3-5);
  border-bottom: 1px solid var(--line);
}

.event-row:last-child {
  border-bottom: none;
}

.event-row__meta {
  display: flex;
  align-items: center;
  gap: var(--s2);
  flex-wrap: wrap;
}

.event-row h3 {
  font-size: var(--text-lead);
  margin: var(--s1-5) 0 var(--s1);
}

.event-row p {
  color: var(--ink-3);
  font-size: var(--text-body-sm);
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.event-row__actions {
  display: flex;
  gap: var(--s2);
  flex-wrap: wrap;
  margin-top: var(--s2-5);
}

.clue-list {
  display: flex;
  flex-direction: column;
  gap: var(--s2);
  margin-top: var(--s2-5);
}

.clue {
  display: flex;
  flex-direction: column;
  gap: var(--s1);
  padding: var(--s2-5) var(--s3);
  border-left: 2px solid var(--accent);
  background: var(--accent-soft);
}

.clue strong {
  font-size: var(--text-body-sm);
  margin-top: var(--s1);
}

.clue span {
  font-size: var(--text-caption);
  color: var(--ink-3);
}

.clue blockquote {
  margin: var(--s-half) 0 0;
  padding: var(--s1-5) var(--s2);
  background: var(--surface);
  font-size: var(--text-label);
  color: var(--muted);
}

.load-more {
  display: flex;
  justify-content: center;
  padding: var(--s5);
}
/* ---- v5 · Signal Print 覆盖 ---- */
.reader-filter { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; margin-bottom: var(--s4-5); }
.check-label { font-size: var(--text-sub); color: var(--ink-3); display: inline-flex; align-items: center; gap: var(--s1-5); }
.source-groups { display: grid; gap: var(--s7); }
.source-group { border-top: 2px solid var(--ink); }
.source-group__head { display: flex; align-items: baseline; gap: var(--s3); width: 100%; padding: var(--s3) 0 var(--s2); border-bottom: 1px solid var(--rule); }
.source-group__domain { font-family: var(--font-mono); font-size: var(--text-caption); letter-spacing: 0.1em; text-transform: uppercase; color: var(--ink); }
.event-rows { display: block; }
.event-row { padding: var(--s4) 0; border-bottom: 1px solid var(--rule); }
.event-row:hover { background: var(--sheet-2); }
.event-row h3 { font-family: var(--font-serif); font-size: var(--text-prose); line-height: 1.45; font-weight: var(--fw-medium); color: var(--ink); margin: var(--s1-5) 0 var(--s1); }
.event-row p { font-size: var(--text-body-sm); line-height: 1.65; color: var(--ink-3); max-width: 52em; }
.event-row__meta { display: flex; align-items: center; gap: var(--s2-5); flex-wrap: wrap; }
.event-row__actions { display: flex; gap: var(--s1-5); flex-wrap: wrap; margin-top: var(--s2-5); }
</style>

