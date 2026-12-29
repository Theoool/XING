<script setup lang="ts">
import { computed, inject } from 'vue'
import { Archive, Copy, Download, History, Images, LayoutTemplate, MessageSquare, PenLine, RefreshCw, RotateCcw, ShieldCheck, X } from 'lucide-vue-next'

import BaseSelect from '@/components/BaseSelect.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import ArticleReader from '@/components/article/ArticleReader.vue'
import { LIBRARY_CONTEXT } from './context'

const controller = inject(LIBRARY_CONTEXT)
if (!controller) throw new Error('LibraryDetailPanel must be used inside LibraryView')
const {
  KIND_LABEL, TITLE_STYLE_LABEL, TYPE_LABEL, app, archiveCurrent, canWrite, checks, collectionMoveOptions,
  conflictCount, contentSegments, copyTitle, detail, detailTab, detachVariantRow, doReady, doTrash,
  exportOne, exporting, extraBusy, fullDate, illustrationOpen, illustrationRefreshKey, isSocialVariant, moveToCollection,
  openAssetPermissions, openStudio, openTags, openVariants, openVersions, regenerateTitles, reindexCurrent, restoreCurrent,
  reviseCurrent, router, selectTitle, startWorkFromContent, titleBusy, titleCandidates, variantLoading, variantPlatformLabel,
  variantRows, wechatOpen,
} = controller

/* 详情分区：BaseTabs 吃字符串，detailTab 仍是窄联合类型；「变体」点开时还要拉取变体。 */
const DETAIL_TABS = [
  { value: 'body', label: '正文' },
  { value: 'titles', label: '标题' },
  { value: 'check', label: '检查' },
  { value: 'variants', label: '变体' },
  { value: 'meta', label: '元数据' },
]
const detailTabValue = computed({
  get: () => detailTab.value,
  set: (value: string) => {
    if (value === 'variants') {
      void openVariants()
      return
    }
    const hit = DETAIL_TABS.find((item) => item.value === value)
    if (hit) detailTab.value = hit.value as typeof detailTab.value
  },
})
</script>

<template>
  <!-- 阅读纸页（A 型）：左旁批 / 正文 / 右信息 -->
  <aside v-if="detail" class="lib-detail" :data-asset-id="detail.id" aria-label="资产详情">
    <div class="lib-detail__head">
      <div class="row gap-2" style="flex-wrap: wrap">
        <span class="mono">{{ TYPE_LABEL[detail.asset_type] ?? detail.asset_type }} · {{ KIND_LABEL[detail.asset_kind] ?? detail.asset_kind }}</span>
        <span class="sm" :class="`sm--${detail.status === 'READY' ? 'ok' : detail.status === 'ARCHIVED' ? 'neutral' : 'wait'}`">
          <i />{{ detail.status === 'READY' ? '可发布' : detail.status === 'ARCHIVED' ? '已归档' : '草稿' }}
        </span>
        <span v-if="conflictCount" class="sm sm--bad"><i />{{ conflictCount }} 处冲突</span>
      </div>
      <div class="row" style="align-items: flex-start; gap: var(--s3)">
        <h2 class="lib-detail__title">{{ detail.title }}</h2>
        <button class="icon-btn" aria-label="关闭详情" @click="router.push('/library')">
          <X :size="16" :stroke-width="1.5" />
        </button>
      </div>
      <p v-if="detail.summary" class="lib-detail__summary">{{ detail.summary }}</p>
    </div>

    <BaseTabs
      v-model="detailTabValue"
      :items="DETAIL_TABS"
      :list-style="{ marginBottom: '0', padding: '0 var(--s6)' }"
      aria-label="资产详情分区"
    />

    <div class="lib-detail__scroll">
      <template v-if="detailTab === 'body'">
        <ArticleReader
          v-if="detail.current_version?.body"
          :workspace-id="app.currentWorkspaceId"
          :content-id="detail.id"
          :version-number="detail.current_version_number"
          :title="detail.title"
          :summary="detail.summary"
          :body="detail.current_version.body"
          :segments="contentSegments"
          :refresh-key="illustrationRefreshKey"
          density="compact"
          show-meta
          drop-leading-title
        />
        <p v-else class="mono" style="padding: var(--s5) 0">这篇还没有正文。</p>
      </template>

      <template v-else-if="detailTab === 'titles'">
        <div class="row gap-2" style="align-items: center; margin-bottom: var(--s3)">
          <span class="mono grow">标题候选</span>
          <button class="btn btn--secondary btn--sm" :disabled="!canWrite || titleBusy || titleCandidates?.status === 'pending'" @click="regenerateTitles">
            <RefreshCw :size="12" :class="{ spin: titleBusy || titleCandidates?.status === 'pending' }" />
            {{ titleCandidates?.status === 'pending' ? '生成中…' : titleCandidates?.status === 'ready' ? '重新生成' : '生成标题' }}
          </button>
        </div>
        <div v-if="titleCandidates?.status === 'pending'" class="typeset" aria-busy="true" aria-live="polite">
          <div class="typeset-head">
            <span class="sm sm--todo"><i />排字中</span>
            <span class="mono">标题候选 · 5 个 · 通常十几秒</span>
          </div>
          <div class="typeset-rows">
            <div v-for="i in 3" :key="i" class="typeset-row">
              <span class="skeleton" :style="{ width: `${70 - i * 10}%` }" />
              <span class="skeleton" style="width: 38%; height: 8px" />
            </div>
          </div>
        </div>
        <template v-else>
          <div v-if="titleCandidates?.status === 'failed'" class="state-fail" role="alert">
            <p>{{ titleCandidates.error || '标题生成任务失败，可以直接重试。' }}</p>
          </div>
          <div v-else-if="titleCandidates?.status === 'missing' || !titleCandidates?.titles.length" class="mono">
            这篇成稿还没有生成标题候选。点「生成标题」，会基于当前正文产出 5 个备选标题、摘要和封面文案。
          </div>
          <template v-else>
            <p v-if="titleCandidates.stale" class="sm sm--wait" style="margin-bottom: var(--s2-5)"><i />正文已更新，这组标题基于旧版生成</p>
            <div class="titles-rec">
              <div class="row gap-2" style="align-items: center">
                <span class="mono grow">推荐标题</span>
                <button class="btn btn--text btn--sm" @click="copyTitle(titleCandidates.recommended_title)"><Copy :size="12" />复制</button>
              </div>
              <strong>{{ titleCandidates.recommended_title }}</strong>
              <div class="mono" style="margin-top: var(--s2-5)">摘要</div>
              <p>{{ titleCandidates.summary || '尚未生成' }}</p>
              <div class="mono" style="margin-top: var(--s2)">封面文案</div>
              <p>{{ titleCandidates.cover_copy || '尚未生成' }}</p>
            </div>
            <div v-for="(item, index) in titleCandidates.titles" :key="`${index}-${item.title}`" class="title-item">
              <div class="row gap-2" style="align-items: flex-start">
                <span class="chip">{{ TITLE_STYLE_LABEL[item.style] ?? item.style }}</span>
                <strong class="grow">{{ item.title }}</strong>
                <span v-if="detail.title === item.title" class="sm sm--ok"><i />当前</span>
                <span v-else-if="index === titleCandidates.recommended_index" class="sm sm--todo"><i />推荐</span>
              </div>
              <p class="entry-meta">承诺：{{ item.promise || '—' }}</p>
              <div class="row gap-2" style="margin-top: var(--s2)">
                <button class="btn btn--text btn--sm" :disabled="!canWrite || detail.title === item.title" @click="selectTitle(item.title)">
                  {{ detail.title === item.title ? '当前标题' : '设为标题' }}
                </button>
                <button class="btn btn--text btn--sm" @click="copyTitle(item.title)"><Copy :size="12" />复制</button>
              </div>
            </div>
          </template>
        </template>
      </template>

      <template v-else-if="detailTab === 'check'">
        <p v-if="!checks.length" class="mono">还没有做过事实检查：在创作台生成初稿后会自动跑一次。</p>
        <div v-for="(c, i) in checks" :key="i" class="check" :class="`check--${c.verdict.toLowerCase()}`">
          <div class="row gap-2">
            <span class="sm" :class="c.verdict === 'SUPPORTED' ? 'sm--ok' : c.verdict === 'CONFLICT' ? 'sm--bad' : 'sm--wait'">
              <i />{{ c.verdict === 'SUPPORTED' ? '有据' : c.verdict === 'CONFLICT' ? '冲突' : '无据' }}
            </span>
            <span v-if="c.evidence_ref" class="mono">证据 [{{ c.evidence_ref }}]</span>
          </div>
          <p class="selectable" style="margin-top: var(--s1-5); font-size: var(--text-body-lg); line-height: 1.7; color: var(--ink)">{{ c.claim }}</p>
          <p class="entry-sub">{{ c.note }}</p>
        </div>
      </template>

      <template v-else-if="detailTab === 'variants'">
        <p class="mono" style="margin-bottom: var(--s3)">选择发布平台，生成贴图卡组和发布文案。</p>
        <div class="row gap-2" style="margin-bottom: var(--s4-5); flex-wrap: wrap">
          <button class="btn btn--secondary btn--sm" :disabled="!canWrite" @click="openStudio('wechat')"><Images :size="13" />微信贴图</button>
          <button class="btn btn--secondary btn--sm" :disabled="!canWrite" @click="openStudio('xiaohongshu')"><Images :size="13" />小红书贴图</button>
          <button class="btn btn--text btn--sm" @click="openVariants">刷新</button>
        </div>
        <div class="mono" style="margin-bottom: var(--s2)">已保存的分发包</div>
        <div v-if="variantLoading" class="mono">读取中…</div>
        <p v-else-if="!variantRows.length" class="mono">还没有保存分发包：做完第一套后点「保存到资产库」，它就会出现在这里。</p>
        <div v-else>
          <article v-for="item in variantRows" :key="item.id" class="title-item">
            <div class="row gap-2" style="flex-wrap: wrap">
              <span class="chip">{{ variantPlatformLabel(item) }}</span>
              <span class="sm sm--ok"><i />{{ isSocialVariant(item) ? '分发包' : item.status }}</span>
            </div>
            <strong style="display: block; margin-top: var(--s1-5)">{{ item.title }}</strong>
            <p v-if="item.summary" class="entry-sub">{{ item.summary }}</p>
            <div class="row gap-2" style="margin-top: var(--s2)">
              <button class="btn btn--inline" @click="router.push(`/library/${item.id}`)">打开</button>
              <button class="btn btn--text btn--sm" :disabled="!canWrite" @click="detachVariantRow(item)">脱钩</button>
            </div>
          </article>
        </div>
      </template>

      <template v-else>
        <div class="kv"><span class="k">ID</span><span class="v mono">{{ detail.id }}</span></div>
        <div class="kv"><span class="k">来源</span><span class="v">{{ detail.source_type }}{{ detail.source_ref ? ` · ${detail.source_ref}` : '' }}</span></div>
        <div class="kv"><span class="k">版本</span><span class="v">第 {{ detail.current_version_number }} 版</span></div>
        <div class="kv"><span class="k">创建</span><span class="v">{{ fullDate(detail.created_at) }}</span></div>
        <div class="kv"><span class="k">更新</span><span class="v">{{ fullDate(detail.updated_at) }}</span></div>
        <div class="kv"><span class="k">定稿</span><span class="v">{{ detail.ready_at ? fullDate(detail.ready_at) : '未定稿' }}</span></div>

        <div class="section" style="margin-top: var(--s5-5)">
          <div class="sec-head"><span class="sec-title" style="font-size: var(--text-body-lg)">集合</span></div>
          <BaseSelect :model-value="detail.collection_id ?? ''" :options="collectionMoveOptions" @update:model-value="moveToCollection" />
        </div>
        <div class="section" style="margin-top: var(--s5-5)">
          <div class="sec-head">
            <span class="sec-title" style="font-size: var(--text-body-lg)">标签</span>
            <button class="btn btn--text btn--sm" style="margin-left: auto" :disabled="!canWrite" @click="openTags">管理标签</button>
          </div>
          <div class="row gap-2" style="flex-wrap: wrap">
            <span v-for="t in detail.tags ?? []" :key="t" class="chip">{{ t }}</span>
            <span v-if="!(detail.tags ?? []).length" class="mono">还没有标签</span>
          </div>
        </div>
      </template>
    </div>

    <div class="lib-detail__foot">
      <button v-if="detail.status === 'READY'" class="btn btn--inline" @click="router.push(`/publishing?asset=${detail.id}`)">去发布</button>
      <span class="spacer" />
      <button v-if="detail.status !== 'READY'" class="btn btn--primary btn--sm" :disabled="!canWrite" @click="doReady">署名定稿</button>
      <button class="btn btn--text btn--sm" @click="reviseCurrent"><MessageSquare :size="13" />对话修订</button>
      <button class="btn btn--text btn--sm" @click="openVersions"><History :size="13" />版本</button>
      <button class="btn btn--text btn--sm" @click="illustrationOpen = true"><LayoutTemplate :size="13" />信息图</button>
      <button class="btn btn--text btn--sm" @click="wechatOpen = true"><LayoutTemplate :size="13" />排版导出</button>
      <button class="btn btn--text btn--sm" :disabled="exporting === 'one'" @click="exportOne"><Download :size="13" />{{ exporting === 'one' ? '导出中…' : '导出' }}</button>
      <button v-if="detail.status !== 'ARCHIVED'" class="btn btn--text btn--sm" :disabled="!canWrite || extraBusy === 'archive'" @click="archiveCurrent"><Archive :size="13" />归档</button>
      <button v-else class="btn btn--text btn--sm" :disabled="!canWrite || extraBusy === 'restore'" @click="restoreCurrent"><RotateCcw :size="13" />恢复</button>
      <button class="btn btn--text btn--sm" :disabled="!canWrite || extraBusy === 'reindex'" @click="reindexCurrent"><RefreshCw :size="13" :class="{ spin: extraBusy === 'reindex' }" />{{ extraBusy === 'reindex' ? '整理中…' : '重新整理' }}</button>
      <button class="btn btn--text btn--sm" :disabled="!canWrite" @click="doTrash">移入回收站</button>
      <button class="btn btn--text btn--sm" :disabled="!canWrite" @click="openAssetPermissions"><ShieldCheck :size="13" />权限</button>
      <button v-if="detail.status === 'READY'" class="btn btn--text btn--sm" @click="startWorkFromContent"><PenLine :size="13" />用这篇开作品</button>
    </div>
  </aside>
</template>

<style scoped>
.lib-detail {
  border: 1px solid var(--rule-strong); background: var(--paper);
  display: flex; flex-direction: column; max-height: calc(100dvh - 190px); position: sticky; top: 16px;
}
.lib-detail__head { padding: var(--s5) var(--s6) var(--s3-5); border-bottom: 1px solid var(--rule); }
.lib-detail__title { font-family: var(--font-serif); font-stretch: 112%; font-size: var(--text-statement); line-height: 1.3; font-weight: var(--fw-black); letter-spacing: -0.015em; color: var(--ink); margin-top: var(--s2); flex: 1; }
.lib-detail__summary { margin-top: var(--s2); font-size: var(--text-body); line-height: 1.7; color: var(--ink-3); }
.lib-detail__scroll { flex: 1; min-height: 0; overflow-y: auto; padding: var(--s5) var(--s6) var(--s6); }
.lib-detail__foot { flex: none; border-top: 1px solid var(--rule); padding: var(--s2-5) var(--s4); display: flex; align-items: center; gap: var(--s-half); flex-wrap: wrap; }
.titles-rec { border: 1px solid var(--rule); padding: var(--s3) var(--s3-5); margin-bottom: var(--s3); }
.titles-rec strong { display: block; margin-top: var(--s1-5); font-family: var(--font-serif); font-size: var(--text-title-sm); line-height: 1.45; font-weight: var(--fw-semibold); }
.titles-rec p { font-size: var(--text-body-sm); line-height: 1.65; color: var(--ink-2); margin-top: var(--s1); }
.title-item { border-top: 1px solid var(--rule); padding: var(--s3) 0; }
.title-item strong { font-family: var(--font-serif); font-size: var(--text-lead); line-height: 1.45; font-weight: var(--fw-medium); }
.check { border-top: 1px solid var(--rule); padding: var(--s3) 0; }
@container viewport (width < 1040px) {
  .lib-detail { position: fixed; top: 0; right: 0; bottom: 0; width: min(560px, 100vw); max-width: 100vw; max-height: none; z-index: var(--z-detail); border: 0; border-left: 2px solid var(--ink); }
}
@container viewport (width < 720px) {
  .lib-detail { width: 100vw; border-left: 0; }
}
.typeset { border-left: 2px solid var(--rule-strong); padding-left: var(--s3-5); }
.typeset-head { display: flex; align-items: center; gap: var(--s3); margin-bottom: var(--s2-5); }
.typeset-rows { display: grid; gap: 0; }
.typeset-row { display: grid; gap: var(--s2); padding: var(--s3) 0; border-top: 1px solid var(--rule); }
.typeset-row .skeleton { display: block; height: 10px; }
</style>
