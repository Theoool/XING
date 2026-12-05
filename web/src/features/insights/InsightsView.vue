<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { BarChart3, Flame, Loader2, Sparkles, UserRound } from 'lucide-vue-next'
import { computed, ref } from 'vue'

import { deriveProfile, getCurrentProfile, getOpinionMap, getStyleProfile, listHotTopics } from '@/entities/api/repository'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const queryClient = useQueryClient()
const tab = ref<'hot' | 'profile' | 'style'>('hot')
const working = ref(false)
const styleData = ref<Record<string, unknown> | null>(null)
const error = ref('')
const wsId = computed(() => ws.currentId ?? '')

const hotQuery = useQuery({
  queryKey: computed(() => ['hot-topics', wsId.value]),
  queryFn: () => listHotTopics(wsId.value),
  enabled: computed(() => Boolean(wsId.value)),
})
const profileQuery = useQuery({
  queryKey: computed(() => ['ip-profile', wsId.value]),
  queryFn: () => getCurrentProfile(wsId.value),
  enabled: computed(() => Boolean(wsId.value)),
  retry: false,
})
const opinionsQuery = useQuery({
  queryKey: computed(() => ['opinion-map', wsId.value]),
  queryFn: () => getOpinionMap(wsId.value),
  enabled: computed(() => Boolean(wsId.value)),
})

const hotTopics = computed(() => (hotQuery.data.value ?? []) as Array<Record<string, unknown>>)
const profile = computed(() => (profileQuery.data.value ?? null) as Record<string, unknown> | null)
const opinions = computed(() => (opinionsQuery.data.value ?? []) as Array<Record<string, unknown>>)

async function derive(): Promise<void> {
  if (!wsId.value) return
  working.value = true
  error.value = ''
  try {
    await deriveProfile(wsId.value)
    await queryClient.invalidateQueries({ queryKey: ['ip-profile', wsId.value] })
    await queryClient.invalidateQueries({ queryKey: ['opinion-map', wsId.value] })
  } catch (err) {
    error.value = err instanceof Error ? err.message : '画像反推失败'
  } finally { working.value = false }
}

async function measureStyle(): Promise<void> {
  if (!wsId.value) return
  working.value = true
  error.value = ''
  try {
    styleData.value = await getStyleProfile(wsId.value)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '风格分析失败'
  } finally { working.value = false }
}
</script>

<template>
  <div class="xing-page">
    <header class="mb-7 flex items-end justify-between gap-4">
      <div>
        <p class="xing-eyebrow">Insights · 洞察</p>
        <h1 class="xing-title mt-2">看清你的内容正在往哪里长。</h1>
        <p class="xing-muted mt-2 max-w-[660px]">热点、IP 画像、观点迁移和写作风格，最终都要回到“下一篇写什么”。</p>
      </div>
      <div class="flex gap-1 rounded-lg border border-[var(--xing-line)] bg-white p-1">
        <button class="rounded-md px-3 py-1.5 text-[12px]" :class="tab === 'hot' ? 'bg-[var(--xing-ink)] text-white' : 'text-[var(--xing-muted)]'" @click="tab = 'hot'"><Flame :size="13" class="inline" /> 热点</button>
        <button class="rounded-md px-3 py-1.5 text-[12px]" :class="tab === 'profile' ? 'bg-[var(--xing-ink)] text-white' : 'text-[var(--xing-muted)]'" @click="tab = 'profile'"><UserRound :size="13" class="inline" /> 画像</button>
        <button class="rounded-md px-3 py-1.5 text-[12px]" :class="tab === 'style' ? 'bg-[var(--xing-ink)] text-white' : 'text-[var(--xing-muted)]'" @click="tab = 'style'"><BarChart3 :size="13" class="inline" /> 风格</button>
      </div>
    </header>

    <div v-if="error" class="mb-5 rounded-lg border border-[#ebc4bf] bg-[#fdf0ee] p-3 text-[12px] text-[var(--xing-danger)]">{{ error }}</div>

    <template v-if="tab === 'hot'">
      <div class="mb-4 flex items-center justify-between"><p class="xing-muted">只展示与现有资产有交集的热点；没有交集的内容会被明确标成“不适合写”。</p><span class="xing-chip">{{ hotTopics.length }} 条</span></div>
      <div v-if="hotQuery.isLoading.value" class="xing-surface p-6 xing-muted">读取热点…</div>
      <div v-else class="grid gap-3 lg:grid-cols-2">
        <article v-for="topic in hotTopics" :key="String(topic.event_id)" class="xing-surface p-5">
          <div class="flex items-center justify-between"><span class="xing-chip" :class="topic.suitable ? 'border-[#b9decf] text-[var(--xing-success)]' : 'border-[#e4d3ce] text-[var(--xing-danger)]'">{{ topic.suitable ? '可写' : '你不适合写' }}</span><span class="text-[11px] text-[var(--xing-muted)]">热度 {{ Number(topic.freshness_score).toFixed(2) }}</span></div>
          <h3 class="mt-3 text-[17px] font-semibold">{{ topic.title }}</h3>
          <p class="mt-2 line-clamp-3 text-[12.5px] leading-relaxed text-[var(--xing-muted)]">{{ topic.summary }}</p>
          <p class="mt-4 text-[11px] text-[var(--xing-accent)]">{{ topic.fit_reason }}</p>
          <a v-if="topic.url" :href="String(topic.url)" target="_blank" rel="noreferrer" class="mt-3 inline-block text-[11px] text-[var(--xing-muted)] underline underline-offset-2">查看来源</a>
        </article>
        <div v-if="!hotTopics.length" class="xing-surface p-8 xing-muted">还没有热点。通过事件接口导入数据后，这里会按资产交集排序。</div>
      </div>
    </template>

    <template v-else-if="tab === 'profile'">
      <div v-if="profile" class="grid gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div class="xing-surface p-6">
          <p class="xing-eyebrow">当前 IP 草稿</p>
          <h2 class="mt-2 text-[25px] font-semibold">{{ profile.display_name }}</h2>
          <p class="mt-2 text-[14px] text-[var(--xing-muted)]">{{ profile.headline }}</p>
          <div class="mt-6 grid gap-3 text-[13px]"><p><span class="text-[var(--xing-muted)]">领域：</span>{{ profile.domain || '待补充' }}</p><p><span class="text-[var(--xing-muted)]">定位：</span>{{ profile.positioning || '待补充' }}</p><p><span class="text-[var(--xing-muted)]">读者：</span>{{ profile.target_audience || '待补充' }}</p></div>
          <div class="mt-7 border-t border-[var(--xing-line)] pt-5"><p class="xing-eyebrow mb-3">观点地图</p><div v-if="opinions.length" class="grid gap-3"><div v-for="point in opinions" :key="String(point.content_id) + String(point.observed_at)" class="border-l-2 border-[var(--xing-accent)] pl-3"><p class="text-[12px] font-medium">{{ point.title }}</p><p class="mt-1 text-[12px] leading-relaxed text-[var(--xing-muted)]">{{ point.statement }}</p><p class="mt-1 text-[10.5px] text-[#aaa79f]">{{ new Date(String(point.observed_at)).toLocaleDateString('zh-CN') }}</p></div></div><p v-else class="xing-muted">还没有可展示的观点原子。</p></div>
        </div>
        <div class="xing-surface h-fit p-5"><p class="xing-eyebrow">从资产反推</p><p class="mt-3 text-[12.5px] leading-relaxed text-[var(--xing-muted)]">用最近资产生成可编辑草稿；已有档案会写成新版本。</p><button class="xing-button xing-button-accent mt-5 w-full" :disabled="working" @click="derive"><Loader2 v-if="working" :size="14" class="animate-spin" /><Sparkles v-else :size="14" /> 重新反推</button></div>
      </div>
      <div v-else class="xing-surface p-8"><p class="xing-title text-[24px]">还没有 IP 画像。</p><p class="xing-muted mt-2">从最近资产反推一份草稿，再手动修改。</p><button class="xing-button xing-button-accent mt-5" :disabled="working" @click="derive"><Loader2 v-if="working" :size="14" class="animate-spin" /> 从资产反推</button></div>
    </template>

    <template v-else>
      <div class="xing-surface p-6"><div class="flex items-center justify-between"><div><p class="xing-eyebrow">写作风格档案</p><h2 class="mt-1 text-[20px] font-semibold">让生成引擎知道你怎么写。</h2></div><button class="xing-button xing-button-accent" :disabled="working" @click="measureStyle"><Loader2 v-if="working" :size="14" class="animate-spin" /><BarChart3 v-else :size="14" /> 分析最近资产</button></div><div v-if="styleData" class="mt-6 grid gap-4 md:grid-cols-3"><div class="rounded-lg bg-[var(--xing-surface-muted)] p-4"><p class="xing-eyebrow">样本</p><p class="mt-2 text-[24px] font-semibold">{{ styleData.sample_count }}</p></div><div class="rounded-lg bg-[var(--xing-surface-muted)] p-4"><p class="xing-eyebrow">平均句长</p><p class="mt-2 text-[24px] font-semibold">{{ (styleData.metrics as Record<string, unknown>)?.avg_sentence_chars }}</p></div><div class="rounded-lg bg-[var(--xing-surface-muted)] p-4"><p class="xing-eyebrow">置信度</p><p class="mt-2 text-[24px] font-semibold">{{ styleData.confidence }}</p></div></div><div v-if="styleData" class="mt-5 flex flex-wrap gap-2"><span v-for="trait in (styleData.traits as string[])" :key="trait" class="xing-chip">{{ trait }}</span></div><p v-else class="xing-muted mt-4">点击后读取最近最多 20 篇资产，生成可复用的声音指标。</p></div>
    </template>
  </div>
</template>
