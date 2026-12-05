<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import DOMPurify from 'dompurify'
import { ArrowLeft, FileText, Search, X } from 'lucide-vue-next'
import { marked } from 'marked'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { getAsset, listAssets } from '@/entities/api/repository'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const route = useRoute()
const router = useRouter()
const q = ref('')
const type = ref('')
const selectedId = computed(() => (typeof route.params.assetId === 'string' ? route.params.assetId : ''))
const wsId = computed(() => ws.currentId ?? '')

const assetsQuery = useQuery({
  queryKey: computed(() => ['assets', wsId.value, q.value, type.value]),
  queryFn: () => listAssets(wsId.value, { q: q.value || undefined, asset_type: type.value || undefined }),
  enabled: computed(() => Boolean(wsId.value)),
})

const assetQuery = useQuery({
  queryKey: computed(() => ['asset', wsId.value, selectedId.value]),
  queryFn: () => getAsset(wsId.value, selectedId.value),
  enabled: computed(() => Boolean(wsId.value && selectedId.value)),
})

const details = computed(() => (assetQuery.data.value ?? null) as Record<string, unknown> | null)
const currentVersion = computed(() => (details.value?.current_version ?? null) as Record<string, unknown> | null)
const bodyHtml = computed(() => {
  const body = String(currentVersion.value?.body ?? '')
  return body ? DOMPurify.sanitize(marked.parse(body) as string) : ''
})

watch(
  () => ws.currentId,
  () => { if (q.value) q.value = '' },
)

function openAsset(id: string): void {
  void router.push(`/w/${wsId.value}/assets/${id}`)
}

function closeAsset(): void {
  void router.push(`/w/${wsId.value}/assets`)
}

const filtered = computed(() => (assetsQuery.data.value ?? []) as Array<Record<string, unknown>>)
</script>

<template>
  <div class="xing-page">
    <header class="mb-7 flex items-end justify-between gap-4">
      <div>
        <p class="xing-eyebrow">Assets · 资产</p>
        <h1 class="xing-title mt-2">你的内容，先成为可用的材料。</h1>
        <p class="xing-muted mt-2 max-w-[650px]">来源、成稿、Brief、变体都在这里。检索、版本和证据关系会跟着资产走。</p>
      </div>
      <div class="xing-chip">{{ filtered.length }} 条</div>
    </header>

    <div class="mb-5 flex flex-wrap items-center gap-2">
      <label class="relative min-w-[240px] flex-1">
        <Search :size="14" class="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--xing-muted)]" />
        <input v-model="q" class="xing-input !pl-9" placeholder="搜索标题或摘要" />
      </label>
      <select v-model="type" class="xing-input w-[160px]">
        <option value="">全部类型</option>
        <option value="ARTICLE">文章</option>
        <option value="BRIEF">Brief</option>
        <option value="POST">帖子</option>
        <option value="NOTE">笔记</option>
        <option value="SCRIPT">脚本</option>
      </select>
    </div>

    <div v-if="assetsQuery.isLoading.value" class="xing-surface p-6 text-[13px] text-[var(--xing-muted)]">正在读取资产…</div>
    <div v-else-if="assetsQuery.isError.value" class="xing-surface p-6 text-[13px] text-[var(--xing-danger)]">资产读取失败</div>
    <div v-else class="grid gap-2">
      <button
        v-for="asset in filtered"
        :key="String(asset.id)"
        class="xing-surface flex items-center gap-4 px-4 py-3 text-left transition hover:border-[#cfc9bd]"
        @click="openAsset(String(asset.id))"
      >
        <FileText :size="16" class="text-[var(--xing-muted)]" />
        <span class="min-w-0 flex-1">
          <span class="block truncate text-[13.5px] font-medium">{{ asset.title }}</span>
          <span class="mt-1 block truncate text-[11.5px] text-[var(--xing-muted)]">{{ asset.summary || '暂无摘要' }}</span>
        </span>
        <span class="xing-chip">{{ asset.asset_type }}</span>
        <span class="text-[11px] text-[var(--xing-muted)]">v{{ asset.current_version_number }}</span>
      </button>
      <div v-if="!filtered.length" class="xing-surface p-8 text-center text-[13px] text-[var(--xing-muted)]">没有匹配的资产。</div>
    </div>

    <div v-if="selectedId" class="fixed inset-0 z-30 flex justify-end bg-black/20" @click.self="closeAsset">
      <aside class="h-full w-full max-w-[720px] overflow-y-auto bg-white p-7 shadow-2xl">
        <div class="mb-6 flex items-center justify-between">
          <button class="xing-button xing-button-ghost" @click="closeAsset"><ArrowLeft :size="14" /> 返回资产</button>
          <button class="rounded p-2 text-[var(--xing-muted)] hover:bg-[var(--xing-surface-muted)]" @click="closeAsset"><X :size="16" /></button>
        </div>
        <div v-if="assetQuery.isLoading.value" class="xing-muted">正在读取…</div>
        <template v-else-if="details">
          <p class="xing-eyebrow">{{ String(details.asset_type) }} · v{{ String(details.current_version_number) }}</p>
          <h2 class="xing-title mt-2 text-[26px]">{{ details.title }}</h2>
          <p v-if="details.summary" class="xing-muted mt-3">{{ details.summary }}</p>
          <div class="mt-6 border-t border-[var(--xing-line)] pt-6">
            <div v-if="bodyHtml" class="prose-xing" v-html="bodyHtml" />
            <p v-else class="xing-muted">这个资产还没有正文版本。</p>
          </div>
        </template>
      </aside>
    </div>
  </div>
</template>
