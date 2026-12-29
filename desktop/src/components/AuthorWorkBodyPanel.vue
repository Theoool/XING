<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

import {
  fetchAuthorWorkBody,
  getAuthorWorkBody,
  saveWorkBodyToKnowledge,
  type AuthorWork,
  type AuthorWorkBody,
} from '@/api/authors'
import { describeError } from '@/api/client'

const props = defineProps<{ workspaceId: string; authorId: string; work: AuthorWork }>()
const emit = defineEmits<{ refreshed: [] }>()

const KIND_LABEL: Record<string, string> = {
  ARTICLE: '公众号正文',
  TRANSCRIPT: '口播稿',
  CAPTION: '图文文案',
}
const SOURCE_LABEL: Record<string, string> = {
  WECHAT_HTML: '公众号 HTML',
  WHISPER: '本地转写',
  DESC: 'desc',
}

const body = ref<AuthorWorkBody | null>(null)
const loading = ref(false)
const fetching = ref(false)
const saving = ref(false)
const errorText = ref('')
const note = ref('')
const saveNote = ref('')

async function load() {
  if (!props.workspaceId || !props.authorId || !props.work.id) return
  loading.value = true
  errorText.value = ''
  try {
    body.value = await getAuthorWorkBody(props.workspaceId, props.authorId, props.work.id)
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    loading.value = false
  }
}

async function fetchBody() {
  if (fetching.value) return
  fetching.value = true
  errorText.value = ''
  note.value = ''
  try {
    const result = await fetchAuthorWorkBody(props.workspaceId, props.authorId, props.work.id)
    if (result.queued) {
      note.value =
        props.work.media_kind === 'video'
          ? '已排入口播稿转写任务（本机 faster-whisper，可能要几十秒到几分钟）；完成后再点开看正文。'
          : '已排入正文抓取任务；等本机 worker 跑完后刷新即可看到正文。'
    } else {
      note.value = '这条作品暂时不需要抓正文（已有正文，或平台/类型不适用）。'
    }
    emit('refreshed')
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    fetching.value = false
  }
}

async function saveToKnowledge() {
  if (saving.value) return
  saving.value = true
  errorText.value = ''
  saveNote.value = ''
  try {
    const asset = await saveWorkBodyToKnowledge(props.workspaceId, props.authorId, props.work.id)
    saveNote.value = `已存入知识库（${asset.filename}，等待解析）`
  } catch (error) {
    errorText.value = describeError(error)
  } finally {
    saving.value = false
  }
}

onMounted(() => void load())
watch(
  () => props.work.id,
  () => void load(),
)
</script>

<template>
  <div class="work-body">
    <p v-if="loading" class="wb-line">正在读取正文…</p>
    <template v-else>
      <p v-if="errorText" class="wb-error">{{ errorText }}</p>
      <template v-if="body?.body_text">
        <p class="wb-meta">
          {{ KIND_LABEL[body.body_kind ?? ''] ?? body.body_kind ?? '正文' }}
          · {{ body.body_chars ?? body.body_text.length }} 字
          <template v-if="body.body_source">
            · {{ SOURCE_LABEL[body.body_source] ?? body.body_source }}
          </template>
        </p>
        <div class="wb-text">{{ body.body_text }}</div>
        <div class="wb-actions">
          <button
            type="button"
            class="btn btn--sm"
            :class="{ 'is-loading': saving }"
            :disabled="saving"
            @click="saveToKnowledge"
          >
            存进知识库
          </button>
        </div>
        <p v-if="saveNote" class="wb-line">{{ saveNote }}</p>
      </template>
      <template v-else>
        <p class="wb-line">
          还没有正文<template v-if="body?.body_error">（上次失败：{{ body.body_error }}）</template>。
        </p>
        <button
          v-if="body?.media_kind === 'article' || body?.media_kind === 'video'"
          type="button"
          class="btn btn--sm"
          :class="{ 'is-loading': fetching }"
          :disabled="fetching"
          @click="fetchBody"
        >
          {{ body?.media_kind === 'video' ? '转写口播稿' : '抓正文' }}
        </button>
      </template>
      <p v-if="note" class="wb-line">{{ note }}</p>
    </template>
  </div>
</template>

<style scoped>
.work-body {
  margin-top: var(--s1-5);
  padding-top: var(--s1-5);
  border-top: 1px dashed var(--line);
  display: flex;
  flex-direction: column;
  gap: var(--s1-5);
}
.wb-line,
.wb-meta {
  font-size: var(--text-label);
  color: var(--muted);
}
.wb-error {
  font-size: var(--text-label);
  color: var(--claret);
}
.wb-actions {
  display: flex;
  gap: var(--s2);
}
.wb-text {
  max-height: 220px;
  overflow: auto;
  font-size: var(--text-label);
  line-height: 1.7;
  color: var(--ink-2);
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
