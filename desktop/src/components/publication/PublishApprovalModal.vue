<script setup lang="ts">
import { computed } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import ArticleReader from '@/components/article/ArticleReader.vue'
import type { PublishJob } from '@/api/publishing'

const props = defineProps<{ open: boolean; workspaceId: string; job: PublishJob | null; saving: boolean }>()
defineEmits<{ close: []; confirm: [] }>()

const platformLabel: Record<string, string> = {
  WECHAT: '公众号',
  XIAOHONGSHU: '小红书',
}
const platform = computed(() => platformLabel[props.job?.platform ?? ''] ?? props.job?.platform ?? '—')
const title = computed(() => String(props.job?.payload.title ?? ''))
const body = computed(() => String(props.job?.payload.body ?? ''))
</script>

<template>
  <BaseModal
    :open="open"
    title="确认发布内容"
    :subtitle="`审核后只会生成本机草稿任务，不会自动最终发表 · ${platform}`"
    :width="680"
    @close="$emit('close')"
  >
    <div v-if="job" class="approval">
      <div class="approval__meta">
        <span>任务 <code class="mono">{{ job.id.slice(0, 8) }}</code></span>
        <span>最多执行 {{ job.max_attempts }} 次</span>
        <span>最终发布：人工确认</span>
      </div>
      <label class="approval__field">
        <span>标题</span>
        <strong>{{ title }}</strong>
      </label>
      <div class="approval__field">
        <span>成稿预览</span>
        <div v-if="body.trim()" class="approval__preview">
          <ArticleReader
            :workspace-id="workspaceId"
            :content-id="job.content_id"
            :version-number="job.content_version_number"
            :title="title"
            :body="body"
            density="compact"
            show-meta
            drop-leading-title
          />
        </div>
        <div v-else class="approval__body">这篇成稿还没有正文。</div>
      </div>
      <p class="approval__notice">
        批准后内容 payload 固定，本机 Worker 会按当前排版与配图准备公众号草稿；修改内容需要重新创建任务。
      </p>
    </div>
    <template #footer>
      <button class="btn" :disabled="saving" @click="$emit('close')">返回修改</button>
      <button class="btn btn--primary" :disabled="saving || !job" @click="$emit('confirm')">
        {{ saving ? '提交中…' : '批准并加入队列' }}
      </button>
    </template>
  </BaseModal>
</template>

<style scoped>
.approval { display: grid; gap: var(--s3-5); }
.approval__meta { display: flex; flex-wrap: wrap; gap: var(--s3-5); color: var(--muted); font-size: var(--text-caption); }
.approval__field { display: grid; gap: var(--s1-5); }
.approval__field > span { color: var(--muted); font-size: var(--text-label); }
.approval__field strong { font-size: var(--text-lead); }
.approval__body { padding: var(--s4-5); border: 1px dashed var(--line-strong); border-radius: var(--r-md); color: var(--muted); font-size: var(--text-caption); text-align: center; }
.approval__preview { max-height: 380px; overflow: auto; padding: var(--s4) var(--s4-5); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); }
.approval__notice { margin: 0; padding: var(--s2-5) var(--s3); border-radius: var(--r-md); background: color-mix(in srgb, var(--accent) 8%, transparent); color: var(--muted); font-size: var(--text-caption); }
</style>