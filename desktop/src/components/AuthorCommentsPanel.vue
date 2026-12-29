<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import { describeError } from '@/api/client'
import {
  extractCommentQuestions,
  listAuthorComments,
  syncAuthorComments,
  type CommentQuestionExtraction,
  type WorkComment,
} from '@/api/comments'
import { relativeTime } from '@/lib/format'
import { useAppStore } from '@/stores/app'

const props = defineProps<{ authorId: string; platform: string }>()

const app = useAppStore()
const wsId = computed(() => app.currentWorkspaceId)
/** 目前只有抖音支持评论采集（见 backend `sources/registry.supports_comments`）。 */
const supported = computed(() => props.platform === 'douyin')

const comments = ref<WorkComment[]>([])
const loading = ref(false)
const syncing = ref(false)
const extracting = ref(false)
const errorText = ref('')
const syncNote = ref('')
const extraction = ref<CommentQuestionExtraction | null>(null)

async function loadComments() {
  if (!wsId.value || !props.authorId) return
  loading.value = true
  try {
    comments.value = await listAuthorComments(wsId.value, props.authorId, { limit: 50 })
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    loading.value = false
  }
}

async function syncComments() {
  if (!wsId.value || syncing.value) return
  syncing.value = true
  errorText.value = ''
  try {
    const result = await syncAuthorComments(wsId.value, props.authorId, 5)
    syncNote.value = `已为 ${result.queued} 条作品排了评论采集（考虑最近 ${result.considered} 条）——等本机浏览器 worker 来取`
    app.toast('已打开评论采集，排入队列', 'ok')
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    syncing.value = false
  }
}

async function extractQuestions() {
  if (!wsId.value || extracting.value) return
  extracting.value = true
  errorText.value = ''
  try {
    const result = await extractCommentQuestions(wsId.value, props.authorId)
    extraction.value = result
    app.toast('已把抽到的受众问题记入选题账本', 'ok')
    await loadComments()
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    extracting.value = false
  }
}

onMounted(() => void loadComments())
watch(
  () => props.authorId,
  () => {
    extraction.value = null
    syncNote.value = ''
    void loadComments()
  },
)
</script>

<template>
  <section class="comments">
    <div class="comments-head">
      <div>
        <h3 class="comments-title">评论采集</h3>
        <p class="comments-sub">把评论区的「读者在问什么」抽成受众问题，记进选题账本（source=COMMENT）。</p>
      </div>
      <div class="comments-actions">
        <button
          type="button"
          class="btn btn--sm"
          :class="{ 'is-loading': syncing }"
          :disabled="!supported || syncing"
          @click="syncComments"
        >
          采集评论
        </button>
        <button
          type="button"
          class="btn btn--sm"
          :class="{ 'is-loading': extracting }"
          :disabled="!comments.length || extracting"
          @click="extractQuestions"
        >
          从评论抽受众问题
        </button>
      </div>
    </div>

    <p v-if="!supported" class="comments-hint">该平台暂不支持评论采集（目前只支持抖音）。</p>
    <p v-if="errorText" class="comments-error">{{ errorText }}</p>
    <p v-if="syncNote" class="comments-note">{{ syncNote }}</p>
    <p v-if="extraction" class="comments-note">
      扫了 {{ extraction.scanned }} 条评论 · 候选 {{ extraction.candidates }} 条 · 抽出 {{ extraction.extracted }} 个问题 ·
      新记 {{ extraction.created }} 个，并入已有 {{ extraction.merged }} 个
    </p>
    <p v-if="extraction && extraction.questions.length" class="comments-questions">
      <span v-for="q in extraction.questions" :key="q.question" class="q-chip">{{ q.question }}</span>
    </p>

    <p v-if="loading" class="comments-empty">正在读取评论…</p>
    <p v-else-if="!comments.length && supported" class="comments-empty">
      还没有评论。点「采集评论」，等本机浏览器 worker 把评论拉回来。
    </p>
    <ul v-else class="comment-list">
      <li v-for="item in comments" :key="item.id" class="comment-row">
        <p class="comment-text">{{ item.text }}</p>
        <p class="comment-meta">
          <span>赞 {{ item.like_count ?? 0 }}</span>
          <span v-if="item.reply_count">· 回复 {{ item.reply_count }}</span>
          <span>· {{ item.published_at ? relativeTime(item.published_at) : relativeTime(item.collected_at) }}</span>
        </p>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.comments { margin-top: var(--s10); padding-top: var(--s5-5); border-top: 1px solid var(--rule); }
.comments-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s4); }
.comments-title { font-family: var(--font-serif); font-size: var(--text-title-md); font-weight: var(--fw-medium); color: var(--ink); }
.comments-sub { margin-top: var(--s1); font-size: var(--text-body-sm); line-height: 1.6; color: var(--ink-3); }
.comments-actions { display: flex; gap: var(--s2); flex: none; }
.comments-hint, .comments-note, .comments-empty { margin-top: var(--s2-5); font-size: var(--text-body-sm); line-height: 1.6; color: var(--ink-3); }
.comments-note { color: var(--ink-2); }
.comments-error { margin-top: var(--s2-5); font-size: var(--text-body-sm); color: var(--claret); }
.comments-questions { margin-top: var(--s2); display: flex; flex-wrap: wrap; gap: var(--s1-5); }
.q-chip { font-size: var(--text-caption); padding: var(--s-half) var(--s2); color: var(--ink-2); background: var(--sheet-2); border: 1px solid var(--rule); }
.comment-list { list-style: none; margin: var(--s3) 0 0; padding: 0; border-top: 1px solid var(--rule); }
.comment-row { padding: var(--s2-5) 0; border-bottom: 1px solid var(--rule); }
.comment-text { font-size: var(--text-body-lg); line-height: 1.6; color: var(--ink); }
.comment-meta { margin-top: var(--s1); display: flex; flex-wrap: wrap; gap: var(--s1-5); font-family: var(--font-mono); font-size: var(--text-caption); color: var(--ink-3); }
</style>
