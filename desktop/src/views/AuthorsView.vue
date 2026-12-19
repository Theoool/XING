<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NButton, NInput } from 'naive-ui'
import { RefreshCw, UserPlus } from 'lucide-vue-next'

import { createAuthor, listAuthors, syncAuthor, type Author } from '@/api/authors'
import { describeError } from '@/api/client'
import PageHead from '@/components/PageHead.vue'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const app = useAppStore()
const router = useRouter()
const wsId = computed(() => app.currentWorkspaceId)

const authors = ref<Author[]>([])
const loading = ref(false)
const adding = ref(false)
const syncingId = ref('')
const newUrl = ref('')
const errorText = ref('')

const PLATFORM_TEXT: Record<string, string> = { douyin: '抖音', wechat_mp: '公众号' }
const STATUS_TEXT: Record<string, string> = {
  ACTIVE: '追踪中',
  AUTH_REQUIRED: '需要重新登录',
  ERROR: '同步异常',
  PAUSED: '已暂停',
}

function platformLabel(platform: string): string {
  return PLATFORM_TEXT[platform] ?? platform
}
function statusText(status: string): string {
  return STATUS_TEXT[status] ?? status
}
function authorName(author: Author): string {
  return author.nickname || author.platform_author_id
}
function compact(value: number | null): string {
  if (value === null) return '—'
  if (value >= 10000) return `${(value / 10000).toFixed(1)} 万`
  return String(value)
}

async function load() {
  if (!wsId.value) return
  loading.value = true
  errorText.value = ''
  try {
    authors.value = await listAuthors(wsId.value)
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    loading.value = false
  }
}

async function add() {
  const url = newUrl.value.trim()
  if (!wsId.value || !url || adding.value) return
  adding.value = true
  errorText.value = ''
  try {
    const created = await createAuthor(wsId.value, { url })
    newUrl.value = ''
    app.toast(`已添加 ${authorName(created)}，稍后由本机浏览器同步作品`, 'ok')
    await load()
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    adding.value = false
  }
}

async function syncNow(author: Author) {
  if (!wsId.value || syncingId.value) return
  syncingId.value = author.id
  errorText.value = ''
  try {
    await syncAuthor(wsId.value, author.id)
    app.toast('已排入同步队列，等本机浏览器 worker 来取', 'ok')
    await load()
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    syncingId.value = ''
  }
}

function open(author: Author) {
  void router.push(`/authors/${author.id}`)
}

onMounted(() => void load())
watch(wsId, () => void load())
</script>

<template>
  <div class="page">
    <div class="page-inner">
      <PageHead
        title="作者追踪"
        sub="贴抖音作者主页链接，或公众号文章链接：拉回作品与数据快照，再一键追爆款。"
      >
        <template #actions>
          <NButton size="small" :loading="loading" @click="load">
            <template #icon><RefreshCw :size="14" /></template>
            刷新
          </NButton>
        </template>
      </PageHead>

      <section class="author-add">
        <NInput
          v-model:value="newUrl"
          size="small"
          placeholder="抖音作者主页链接 / 公众号文章链接"
          @keyup.enter="add"
        />
        <NButton
          type="primary"
          size="small"
          :loading="adding"
          :disabled="!newUrl.trim() || adding"
          @click="add"
        >
          <template #icon><UserPlus :size="14" /></template>
          添加作者
        </NButton>
      </section>
      <p class="author-add__hint">
        支持：抖音作者主页（douyin.com/user/…）、公众号文章链接（mp.weixin.qq.com/…?__biz=…，贴该号任意一篇即可）。
        添加后会在本机浏览器（已登录抖音 / 公众号后台的专用 Chrome）里同步作者资料与最近作品；登录失效时会标成「需要重新登录」。
      </p>

      <div v-if="errorText" class="author-error">{{ errorText }}</div>

      <div v-if="loading && !authors.length" class="author-empty">正在加载…</div>
      <div v-else-if="!authors.length" class="author-empty">
        还没有追踪的作者。把抖音作者主页链接贴在上面，回车即可。
      </div>

      <div v-else class="author-grid">
        <article v-for="author in authors" :key="author.id" class="author-card">
          <button class="author-card__main" type="button" @click="open(author)">
            <img v-if="author.avatar_url" class="author-avatar" :src="author.avatar_url" alt="" />
            <span v-else class="author-avatar author-avatar--fallback">{{ authorName(author).slice(0, 1) }}</span>
            <span class="author-info">
              <span class="author-name">{{ authorName(author) }}</span>
              <span class="author-meta">
                {{ platformLabel(author.platform) }} · 粉丝 {{ compact(author.follower_count) }} · 作品 {{ compact(author.work_count) }}
              </span>
              <span class="author-meta">
                上次同步 {{ author.last_sync_at ? relativeTime(author.last_sync_at) : '尚未同步' }}
              </span>
            </span>
            <span class="author-status" :class="`is-${author.status.toLowerCase()}`">
              {{ statusText(author.status) }}
            </span>
          </button>
          <div class="author-card__foot">
            <NButton size="tiny" :loading="syncingId === author.id" @click="syncNow(author)">
              立即同步
            </NButton>
          </div>
        </article>
      </div>
    </div>
  </div>
</template>

<style scoped>
.author-add {
  display: flex;
  gap: var(--s2);
  align-items: center;
  margin-top: var(--s4);
}
.author-add__hint {
  margin: 6px 0 0;
  color: var(--muted);
  font-size: var(--text-2xs);
  line-height: 1.5;
}
.author-error {
  margin-top: var(--s3);
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-xs);
  line-height: 1.5;
}
.author-empty {
  margin-top: var(--s5);
  padding: var(--s6) var(--s4);
  border: 1px dashed var(--line);
  border-radius: 10px;
  color: var(--muted);
  font-size: var(--text-sm);
  text-align: center;
}
.author-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: var(--s3);
  margin-top: var(--s4);
}
.author-card {
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface);
  overflow: hidden;
}
.author-card__main {
  display: flex;
  gap: var(--s3);
  align-items: center;
  width: 100%;
  padding: var(--s4);
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
}
.author-card__main:hover {
  background: var(--surface-2);
}
.author-avatar {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  object-fit: cover;
  flex: none;
}
.author-avatar--fallback {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.author-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.author-name {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.author-meta {
  font-size: var(--text-2xs);
  color: var(--muted);
}
.author-status {
  flex: none;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: var(--text-2xs);
  background: var(--surface-2);
  color: var(--ink-3);
}
.author-status.is-active {
  background: var(--ok-soft);
  color: var(--ok);
}
.author-status.is-auth_required {
  background: var(--warn-soft);
  color: var(--warn);
}
.author-status.is-error {
  background: var(--bad-soft);
  color: var(--bad);
}
.author-card__foot {
  padding: 0 var(--s4) var(--s3);
}
</style>