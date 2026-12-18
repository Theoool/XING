<script setup lang="ts">
import ArticleReader from '@/components/article/ArticleReader.vue'
import type { ContentSegment } from '@/lib/contentStudio'

withDefaults(
  defineProps<{
    workspaceId: string
    contentId: string
    versionNumber: number
    body: string
    title?: string
    summary?: string | null
    segments?: ContentSegment[]
    refreshKey?: number
  }>(),
  { title: '', summary: '', segments: () => [], refreshKey: 0 },
)
</script>

<template>
  <ArticleReader
    :workspace-id="workspaceId"
    :content-id="contentId"
    :version-number="versionNumber"
    :title="title"
    :summary="summary"
    :body="body"
    :segments="segments"
    :refresh-key="refreshKey"
    drop-leading-title
    density="reader"
  />
</template>
