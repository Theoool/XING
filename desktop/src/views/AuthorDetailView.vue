<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, RefreshCw, Sparkles } from 'lucide-vue-next'

import {
  chaseAuthorWork,
  getAuthor,
  listAuthorWorks,
  listAuthorWorkSnapshots,
  syncAuthor,
  updateAuthor,
  type Author,
  type AuthorWork,
  type AuthorWorkSnapshot,
} from '@/api/authors'
import { describeError } from '@/api/client'
import AuthorCommentsPanel from '@/components/AuthorCommentsPanel.vue'
import AuthorWorkBodyPanel from '@/components/AuthorWorkBodyPanel.vue'
import PageHead from '@/components/PageHead.vue'
import { relativeTime, shortDate } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const wsId = computed(() => app.currentWorkspaceId)
const authorId = computed(() => String(route.params.id ?? ''))

const author = ref<Author | null>(null)
const works = ref<AuthorWork[]>([])
const nextCursor = ref<string | null>(null)
const loading = ref(false)
const loadingMore = ref(false)
const syncing = ref(false)
const toggling = ref(false)
const togglingOwn = ref(false)
const togglingTranscripts = ref(false)
const chasingId = ref('')
const errorText = ref('')

const snapshotWorkId = ref('')
const bodyWorkId = ref('')
const snapshots = ref<AuthorWorkSnapshot[]>([])
const snapshotLoading = ref(false)

const STATUS_TEXT: Record<string, string> = {
  ACTIVE: '追踪中',
  AUTH_REQUIRED: '需要重新登录',
  ERROR: '同步异常',
  PAUSED: '已暂停',
}
const PLATFORM_TEXT: Record<string, string> = { douyin: '抖音', wechat_mp: '公众号' }
const KIND_TEXT: Record<string, string> = { video: '视频', images: '图文', article: '文章' }

function authorName(item: Author | null): string {
  if (!item) return ''
  return item.nickname || item.platform_author_id
}
function platformLabel(platform: string): string {
  return PLATFORM_TEXT[platform] ?? platform
}
function statusText(status: string): string {
  return STATUS_TEXT[status] ?? status
}
function compact(value: number | null): string {
  if (value === null) return '—'
  if (value >= 10000) return `${(value / 10000).toFixed(1)} 万`
  return String(value)
}
function intervalText(seconds: number): string {
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`
  return `${Math.max(1, Math.round(seconds / 60))} 分钟`
}
function formatDuration(ms: number | null): string {
  if (!ms || ms <= 0) return ''
  const total = Math.round(ms / 1000)
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}
/** 快照里 likes 序列的迷你折线（SVG polyline points；少于 2 个点不画）。 */
function sparkPoints(snaps: AuthorWorkSnapshot[]): string {
  const values: number[] = []
  for (const snap of snaps) {
    const value = snap.stats.likes
    if (typeof value === 'number') values.push(value)
  }
  if (values.length < 2) return ''
  const max = Math.max(...values)
  const min = Math.min(...values)
  const span = max - min || 1
  return values
    .map((value, index) => {
      const x = (index / (values.length - 1)) * 100
      const y = 27 - ((value - min) / span) * 24
      return `${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')
}

function statsLine(stats: Record<string, unknown>): string {
  const pairs: [string, string][] = [
    ['likes', '赞'],
    ['comments', '评'],
    ['shares', '转'],
    ['saves', '藏'],
    ['views', '播'],
  ]
  const parts: string[] = []
  for (const [key, label] of pairs) {
    const value = stats[key]
    if (typeof value === 'number') {
      parts.push(`${label} ${value >= 10000 ? `${(value / 10000).toFixed(1)}万` : value}`)
    }
  }
  return parts.join(' · ') || '暂无数据'
}

async function loadAuthor() {
  if (!wsId.value || !authorId.value) return
  loading.value = true
  errorText.value = ''
  try {
    const [detail, page] = await Promise.all([
      getAuthor(wsId.value, authorId.value),
      listAuthorWorks(wsId.value, authorId.value, undefined, 20),
    ])
    author.value = detail
    works.value = page.items
    nextCursor.value = page.next_cursor
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    loading.value = false
  }
}

async function loadMore() {
  if (!wsId.value || !nextCursor.value || loadingMore.value) return
  loadingMore.value = true
  try {
    const page = await listAuthorWorks(wsId.value, authorId.value, nextCursor.value, 20)
    works.value = [...works.value, ...page.items]
    nextCursor.value = page.next_cursor
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    loadingMore.value = false
  }
}

async function syncNow() {
  if (!wsId.value || syncing.value) return
  syncing.value = true
  errorText.value = ''
  try {
    await syncAuthor(wsId.value, authorId.value)
    app.toast('已排入同步队列，等本机浏览器 worker 来取', 'ok')
    await loadAuthor()
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    syncing.value = false
  }
}

async function togglePause() {
  if (!wsId.value || !author.value || toggling.value) return
  toggling.value = true
  try {
    const next = author.value.status === 'PAUSED' ? 'ACTIVE' : 'PAUSED'
    author.value = await updateAuthor(wsId.value, author.value.id, { status: next })
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    toggling.value = false
  }
}

async function toggleAutoChase() {
  if (!wsId.value || !author.value || toggling.value) return
  toggling.value = true
  try {
    author.value = await updateAuthor(wsId.value, author.value.id, {
      auto_chase: !author.value.auto_chase,
    })
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    toggling.value = false
  }
}

async function toggleOwnAccount() {
  if (!wsId.value || !author.value || togglingOwn.value) return
  togglingOwn.value = true
  try {
    author.value = await updateAuthor(wsId.value, author.value.id, {
      is_own_account: !author.value.is_own_account,
    })
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    togglingOwn.value = false
  }
}

async function toggleTranscripts() {
  if (!wsId.value || !author.value || togglingTranscripts.value) return
  togglingTranscripts.value = true
  try {
    author.value = await updateAuthor(wsId.value, author.value.id, {
      collect_transcripts: !author.value.collect_transcripts,
    })
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    togglingTranscripts.value = false
  }
}

async function chase(work: AuthorWork) {
  if (!wsId.value || chasingId.value) return
  chasingId.value = work.id
  errorText.value = ''
  try {
    const result = await chaseAuthorWork(wsId.value, authorId.value, work.id)
    app.toast('已提交追爆款，正在分析…', 'ok')
    void router.push({ path: '/viral', query: { report: result.report_id } })
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    chasingId.value = ''
  }
}

function toggleBody(work: AuthorWork) {
  bodyWorkId.value = bodyWorkId.value === work.id ? '' : work.id
}

async function toggleSnapshots(work: AuthorWork) {
  if (snapshotWorkId.value === work.id) {
    snapshotWorkId.value = ''
    snapshots.value = []
    return
  }
  if (!wsId.value) return
  snapshotWorkId.value = work.id
  snapshots.value = []
  snapshotLoading.value = true
  try {
    snapshots.value = await listAuthorWorkSnapshots(wsId.value, authorId.value, work.id)
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    snapshotLoading.value = false
  }
}

onMounted(() => void loadAuthor())
watch(authorId, () => void loadAuthor())
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <button class="back-link" type="button" @click="router.push('/discover?tab=authors')">
        <ArrowLeft :size="14" /> 作者追踪
      </button>

      <div v-if="errorText" class="author-error">{{ errorText }}</div>
      <div v-if="loading && !author" class="author-empty">正在加载…</div>

      <template v-if="author">
        <PageHead
          :title="authorName(author)"
          :sub="author.signature || `平台：${platformLabel(author.platform)}`"
          :eyebrow="`${platformLabel(author.platform)} · ${statusText(author.status)}`"
        >
          <template #actions>
            <button
              type="button"
              class="btn btn--sm"
              :class="{ 'is-loading': syncing }"
              :disabled="syncing"
              @click="syncNow"
            >
              <span class="btn__ico"><RefreshCw :size="14" /></span>
              立即同步
            </button>
            <button
              type="button"
              class="btn btn--sm"
              :class="{ 'is-loading': toggling }"
              :disabled="toggling"
              @click="togglePause"
            >
              {{ author.status === 'PAUSED' ? '恢复追踪' : '暂停追踪' }}
            </button>
            <button
              type="button"
              class="btn btn--sm"
              :class="{ 'is-loading': toggling }"
              :disabled="toggling"
              @click="toggleAutoChase"
            >
              自动追爆款：{{ author.auto_chase ? '开' : '关' }}
            </button>
            <button
              type="button"
              class="btn btn--sm"
              :class="{ 'is-loading': togglingOwn }"
              :disabled="togglingOwn"
              @click="toggleOwnAccount"
            >
              我的号：{{ author.is_own_account ? '开' : '关' }}
            </button>
            <button
              v-if="author.platform === 'douyin'"
              type="button"
              class="btn btn--sm"
              :class="{ 'is-loading': togglingTranscripts }"
              :disabled="togglingTranscripts"
              @click="toggleTranscripts"
            >
              口播稿：{{ author.collect_transcripts ? '开' : '关' }}
            </button>
          </template>
        </PageHead>

        <div v-if="author.status === 'AUTH_REQUIRED'" class="auth-banner">
          抖音登录态已失效：请在这台机器的专用 Chrome 里重新登录抖音，然后点「立即同步」。
        </div>

        <section class="author-stats">
          <div class="stat"><span class="stat__num">{{ compact(author.follower_count) }}</span><span class="stat__label">粉丝</span></div>
          <div class="stat"><span class="stat__num">{{ compact(author.following_count) }}</span><span class="stat__label">关注</span></div>
          <div class="stat"><span class="stat__num">{{ compact(author.total_likes) }}</span><span class="stat__label">获赞</span></div>
          <div class="stat"><span class="stat__num">{{ compact(author.work_count) }}</span><span class="stat__label">作品</span></div>
          <div class="stat stat--meta">
            <span class="stat__label">
              上次成功：{{ author.last_success_at ? relativeTime(author.last_success_at) : '尚未同步' }} ·
              每 {{ intervalText(author.sync_interval_seconds) }} 自动同步
            </span>
          </div>
        </section>

        <div v-if="!works.length" class="author-empty">
          还没有作品。点「立即同步」，等本机浏览器 worker 拉回作品后会出现在这里。
        </div>
        <div v-else class="work-grid">
          <article v-for="work in works" :key="work.id" class="work-card">
            <a class="work-cover" :href="work.url" target="_blank" rel="noreferrer">
              <img v-if="work.cover_url" :src="work.cover_url" alt="" />
              <span v-else class="work-cover__fallback">{{ KIND_TEXT[work.media_kind] ?? work.media_kind }}</span>
              <span v-if="work.is_pinned" class="work-pin">置顶</span>
              <span v-if="work.duration_ms" class="work-duration">{{ formatDuration(work.duration_ms) }}</span>
            </a>
            <div class="work-body">
              <p class="work-title">{{ work.title || work.description || work.platform_work_id }}</p>
              <p class="work-stats">{{ statsLine(work.latest_stats) }}</p>
              <p class="work-meta">
                {{ work.published_at ? shortDate(work.published_at) : '' }}
                · {{ KIND_TEXT[work.media_kind] ?? work.media_kind }}
              </p>
              <div class="work-actions">
                <button
                  type="button"
                  class="btn btn--sm btn--primary"
                  :class="{ 'is-loading': chasingId === work.id }"
                  :disabled="chasingId === work.id"
                  @click="chase(work)"
                >
                  <span class="btn__ico"><Sparkles :size="12" /></span>
                  追爆款
                </button>
                <button type="button" class="btn btn--sm" @click="toggleSnapshots(work)">
                  {{ snapshotWorkId === work.id ? '收起快照' : '快照' }}
                </button>
                <button type="button" class="btn btn--sm" @click="toggleBody(work)">
                  {{ bodyWorkId === work.id ? '收起正文' : work.body_chars ? `正文 ${work.body_chars} 字` : '正文' }}
                </button>
              </div>
              <AuthorWorkBodyPanel
                v-if="bodyWorkId === work.id"
                :workspace-id="wsId"
                :author-id="authorId"
                :work="work"
                @refreshed="loadAuthor"
              />
              <div v-if="snapshotWorkId === work.id" class="snap-list">
                <span v-if="snapshotLoading" class="snap-empty">正在读取快照…</span>
                <span v-else-if="!snapshots.length" class="snap-empty">还没有快照</span>
                <svg
                  v-if="snapshots.length > 1 && sparkPoints(snapshots)"
                  class="snap-spark"
                  viewBox="0 0 100 30"
                  preserveAspectRatio="none"
                  aria-hidden="true"
                >
                  <polyline :points="sparkPoints(snapshots)" fill="none" stroke="currentColor" stroke-width="1.5" />
                </svg>
                <div v-for="snap in snapshots" :key="snap.captured_at" class="snap-row">
                  <span class="snap-time">{{ relativeTime(snap.captured_at) }}</span>
                  <span>{{ statsLine(snap.stats) }}</span>
                </div>
              </div>
            </div>
          </article>
        </div>

        <div v-if="nextCursor" class="load-more">
          <button
            type="button"
            class="btn btn--sm"
            :class="{ 'is-loading': loadingMore }"
            :disabled="loadingMore"
            @click="loadMore"
          >
            加载更多
          </button>
        </div>

        <AuthorCommentsPanel :author-id="authorId" :platform="author.platform" />
      </template>
    </div>
  </div>
</template>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: var(--s1);
  margin-bottom: var(--s3);
  border: none;
  background: transparent;
  color: var(--muted);
  font-size: var(--text-caption);
  cursor: pointer;
}
.author-error {
  margin-bottom: var(--s3);
  padding: var(--s2) var(--s2-5);
  border-radius: var(--r-none);
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-caption);
  line-height: 1.5;
}
.author-empty {
  padding: var(--s6) var(--s4);
  border: 1px dashed var(--line);
  border-radius: var(--r-none);
  color: var(--muted);
  font-size: var(--text-body-sm);
  text-align: center;
}
.auth-banner {
  margin-bottom: var(--s3);
  padding: var(--s2-5) var(--s3);
  border-radius: var(--r-none);
  background: var(--warn-soft);
  color: var(--warn);
  font-size: var(--text-caption);
  line-height: 1.5;
}
.author-stats {
  display: flex;
  flex-wrap: wrap;
  gap: var(--s5);
  align-items: baseline;
  padding: var(--s4);
  border: 1px solid var(--line);
  border-radius: var(--r-none);
  background: var(--surface);
}
.stat {
  display: flex;
  flex-direction: column;
  gap: var(--s-half);
}
.stat__num {
  font-family: var(--font-display);
  font-size: var(--text-title);
  color: var(--ink);
}
.stat__label {
  font-size: var(--text-label);
  color: var(--muted);
}
.stat--meta {
  margin-left: auto;
}
.work-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: var(--s3);
  margin-top: var(--s4);
}
.work-card {
  border: 1px solid var(--line);
  border-radius: var(--r-none);
  background: var(--surface);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.work-cover {
  position: relative;
  display: block;
  aspect-ratio: 3 / 4;
  background: var(--surface-2);
}
.work-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.work-cover__fallback {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  color: var(--muted);
  font-size: var(--text-caption);
}
.work-pin,
.work-duration {
  position: absolute;
  padding: var(--s-half) var(--s1-5);
  border-radius: var(--r-none);
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  font-size: var(--text-label);
}
.work-pin {
  top: 6px;
  left: 6px;
}
.work-duration {
  right: 6px;
  bottom: 6px;
}
.work-body {
  padding: var(--s3);
  display: flex;
  flex-direction: column;
  gap: var(--s1);
}
.work-title {
  margin: 0;
  font-size: var(--text-body-sm);
  color: var(--ink);
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.work-stats {
  margin: 0;
  font-size: var(--text-label);
  color: var(--ink-3);
}
.work-meta {
  margin: 0;
  font-size: var(--text-label);
  color: var(--muted);
}
.work-actions {
  display: flex;
  gap: var(--s2);
  margin-top: var(--s1);
}
.snap-list {
  margin-top: var(--s1-5);
  padding-top: var(--s1-5);
  border-top: 1px dashed var(--line);
  display: flex;
  flex-direction: column;
  gap: var(--s1);
  font-size: var(--text-label);
  color: var(--ink-3);
}
.snap-row {
  display: flex;
  gap: var(--s1-5);
}
.snap-time {
  color: var(--muted);
  flex: none;
}
.snap-empty {
  color: var(--muted);
}
.snap-spark {
  width: 100%;
  height: 28px;
  color: var(--accent);
}
.load-more {
  margin-top: var(--s4);
  text-align: center;
}
</style>