<script setup lang="ts">
import { provide } from 'vue'
import { CheckCheck, Copy, Download, History, FileText, FolderClosed, FolderPlus, Import, LayoutTemplate, Images, PenLine, MessageSquare, Archive, RefreshCw, RotateCcw, Search, ShieldCheck, Tag, Trash2, X } from 'lucide-vue-next'
import BaseSelect from '@/components/BaseSelect.vue'
import EmptyState from '@/components/EmptyState.vue'
import StatusChip from '@/components/StatusChip.vue'
import ArticleReader from '@/components/article/ArticleReader.vue'
import PublicationPanel from '@/components/publication/PublicationPanel.vue'
import LibraryModals from './library/LibraryModals.vue'
import { LIBRARY_CONTEXT } from './library/context'
import { useLibraryController } from './library/useLibraryController'

const controller = useLibraryController()
provide(LIBRARY_CONTEXT, controller)
const { KIND_LABEL, TITLE_STYLE_LABEL, TYPE_LABEL, app, archiveCurrent, canWrite, checks, collectionFilter, collectionFilterOptions, collectionMoveOptions, collectionOpen, conflictCount, copyTitle, detachVariantRow, detail, detailTab, doReady, doTrash, exportAll, exportOne, exporting, extraBusy, filteredNote, fullDate, hasMore, contentSegments, illustrationOpen, illustrationRefreshKey, importOpen, isSocialVariant, loadMore, loading, loadingMore, moveToCollection, openAssetPermissions, openStudio, openTags, openTrash, openVariants, openVersions, q, regenerateTitles, reindexCurrent, relativeTime, restoreCurrent, reviseCurrent, router, rows, select, selectTitle, startWorkFromContent, status, statusOptions, titleBusy, titleCandidates, type, typeOptions, variantLoading, variantPlatformLabel, variantRows, wechatOpen } = controller
</script>

<template>

  <div class="lib">
    <header class="lib__head">
      <div class="lib__title-row">
        <div class="col" style="gap: 2px; min-width: 0">
          <h1 class="page-head__title">资产库</h1>
          <span class="mono muted">{{ rows.length }} 篇 · {{ filteredNote }}</span>
        </div>

        <div class="lib__actions">
          <button class="btn btn--sm btn--ghost" @click="collectionOpen = true" title="集合管理">
            <FolderPlus :size="14" :stroke-width="1.8" />集合
          </button>
          <button class="btn btn--sm btn--ghost" @click="router.push('/library/knowledge')" title="知识条目">
            <FileText :size="14" :stroke-width="1.8" />知识
          </button>
          <button class="btn btn--sm btn--ghost" @click="openTrash" title="回收站">
            <Trash2 :size="14" :stroke-width="1.8" />回收站
          </button>
          <button class="btn btn--sm" :disabled="!!exporting" @click="exportAll" title="导出整库 ZIP">
            <Download :size="14" :stroke-width="1.8" />{{ exporting === 'all' ? '导出中…' : '导出' }}
          </button>
          <button class="btn btn--primary" @click="importOpen = true">
            <Import :size="14" :stroke-width="1.9" />导入
          </button>
        </div>
      </div>

      <div class="lib__filters">
        <div class="lib__search">
          <Search :size="14" :stroke-width="1.7" style="color: var(--muted)" />
          <input v-model="q" placeholder="搜索标题、摘要、标签" spellcheck="false" />
          <button v-if="q" class="icon-btn" style="width: 22px; height: 22px" @click="q = ''">
            <X :size="12" />
          </button>
        </div>

        <div class="segmented">
          <button
            v-for="s in statusOptions"
            :key="s.value"
            class="segmented__item"
            :class="{ 'is-active': status === s.value }"
            @click="status = s.value"
          >
            {{ s.label }}
          </button>
        </div>

        <BaseSelect v-model="type" :options="typeOptions" width="124px" size="sm" />
        <BaseSelect v-model="collectionFilter" :options="collectionFilterOptions" width="136px" size="sm" />
      </div>
    </header>

    <div class="lib__body">
      <div class="lib__list">
        <div class="list-head">
          <span style="width: 22px" />
          <span class="grow">标题</span>
          <span style="width: 62px">形态</span>
          <span style="width: 150px">标签</span>
          <span style="width: 76px">状态</span>
          <span style="width: 78px; text-align: right">更新</span>
        </div>

        <div v-if="loading" class="col gap-2" style="padding: var(--s4)">
          <div v-for="i in 8" :key="i" class="skeleton" style="height: 44px" />
        </div>

        <EmptyState
          v-else-if="!rows.length"
          title="这个范围里没有资产"
          body="换个筛选条件，或者先导入一篇。"
        >
          <template #icon><FolderClosed :size="18" :stroke-width="1.6" /></template>
          <template #action>
            <button class="btn btn--primary btn--sm" @click="importOpen = true">导入第一篇</button>
          </template>
        </EmptyState>

        <button
          v-for="a in rows"
          v-else
          :key="a.id"
          class="list-row"
          :class="{ 'is-active': detail?.id === a.id }"
          @click="select(a.id)"
        >
          <span class="list-row__bar" />
          <FileText :size="15" :stroke-width="1.6" style="color: var(--ink-3); flex: none" />
          <span class="grow" style="min-width: 0; text-align: left">
            <span class="list-row__title truncate">{{ a.title }}</span>
            <span class="list-row__sub truncate">{{ a.summary || '暂无摘要' }}</span>
          </span>
          <span class="mono" style="width: 62px; color: var(--ink-3)">{{ TYPE_LABEL[a.asset_type] ?? a.asset_type }}</span>
          <span style="width: 150px; display: flex; gap: 4px; overflow: hidden">
            <span v-for="t in (a.tags ?? []).slice(0, 2)" :key="t" class="tag">{{ t }}</span>
          </span>
          <span style="width: 76px"><StatusChip :status="a.status" /></span>
          <span class="mono" style="width: 78px; text-align: right; color: var(--muted)">{{ relativeTime(a.updated_at) }}</span>
        </button>
        <button
          v-if="!loading && hasMore"
          class="btn btn--sm btn--ghost"
          style="margin: 12px auto"
          :disabled="loadingMore"
          @click="loadMore"
        >
          {{ loadingMore ? '加载中…' : '加载更多' }}
        </button>
      </div>

      <Transition name="scrim">
        <div v-if="detail" class="inspector-scrim" @click="router.push('/library')" />
      </Transition>
      <aside class="inspector" :class="{ 'is-open': !!detail }">
        <template v-if="detail">
          <div class="inspector__head">
            <button class="icon-btn inspector__close" aria-label="关闭详情" @click="router.push('/library')">
              <X :size="15" :stroke-width="1.7" />
            </button>
            <div class="row gap-2" style="flex-wrap: wrap">
              <span class="chip chip--plain">{{ TYPE_LABEL[detail.asset_type] ?? detail.asset_type }}</span>
              <span class="chip chip--plain">{{ KIND_LABEL[detail.asset_kind] ?? detail.asset_kind }}</span>
              <StatusChip :status="detail.status" />
              <span v-if="conflictCount" class="chip chip--bad"><i class="dot" />{{ conflictCount }} 处冲突</span>
            </div>
            <h2 class="inspector__title display">{{ detail.title }}</h2>
            <p v-if="detail.summary" class="inspector__summary">{{ detail.summary }}</p>
          </div>

          <div class="inspector__tabs">
            <button :class="{ 'is-on': detailTab === 'body' }" @click="detailTab = 'body'">正文</button>
            <button :class="{ 'is-on': detailTab === 'titles' }" @click="detailTab = 'titles'">标题</button>
            <button :class="{ 'is-on': detailTab === 'check' }" @click="detailTab = 'check'">
              事实检查
              <span v-if="checks.length" class="mono">{{ checks.length }}</span>
            </button>
            <button :class="{ 'is-on': detailTab === 'variants' }" @click="openVariants">变体</button>
            <button :class="{ 'is-on': detailTab === 'publish' }" @click="detailTab = 'publish'">发布</button>
            <button :class="{ 'is-on': detailTab === 'meta' }" @click="detailTab = 'meta'">元数据</button>
          </div>

          <div class="inspector__scroll">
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
              <div v-else class="muted" style="font-size: var(--text-sm)">这篇还没有正文。</div>
            </template>

            <template v-else-if="detailTab === 'titles'">
              <div class="col gap-2">
                <div class="row gap-2" style="align-items: center; margin-bottom: 4px">
                  <span class="mono muted grow">标题候选</span>
                  <button
                    class="btn btn--sm"
                    :disabled="!canWrite || titleBusy || titleCandidates?.status === 'pending'"
                    @click="regenerateTitles"
                  >
                    <RefreshCw
                      :size="12"
                      :class="{ spin: titleBusy || titleCandidates?.status === 'pending' }"
                    />
                    {{
                      titleCandidates?.status === 'pending'
                        ? '生成中…'
                        : titleCandidates?.status === 'ready'
                          ? '重新生成'
                          : '生成标题'
                    }}
                  </button>
                </div>

                <div v-if="titleCandidates?.status === 'pending'" class="card card--pad">
                  <div class="mono muted">正在生成标题候选</div>
                  <p style="margin: 6px 0 0; line-height: 1.7">
                    正在基于当前正文生成 5 个不同风格的标题、摘要和封面文案，通常需要十几秒。
                  </p>
                </div>

                <template v-else>
                  <div v-if="titleCandidates?.status === 'failed'" class="card card--pad">
                    <div class="mono muted">上次生成失败</div>
                    <p style="margin: 6px 0 0; line-height: 1.7">
                      {{ titleCandidates.error || '标题生成任务失败，可以直接重试。' }}
                    </p>
                  </div>
                  <div
                    v-else-if="titleCandidates?.status === 'missing' || !titleCandidates?.titles.length"
                    class="card card--pad"
                  >
                    <div class="mono muted">还没有完整的爆款标题</div>
                    <p style="margin: 6px 0 0; line-height: 1.7">
                      这篇成稿还没有生成标题候选。点右上角「生成标题」，会基于当前正文产出 5 个备选标题、摘要和封面文案。
                    </p>
                  </div>

                  <template v-else>
                    <span
                      v-if="titleCandidates.stale"
                      class="chip chip--warn"
                      style="align-self: flex-start"
                    >
                      正文已更新，这组标题基于旧版生成，建议重新生成
                    </span>

                    <div class="card card--pad">
                      <div class="row" style="gap: 8px; align-items: center">
                        <span class="mono muted grow">推荐标题</span>
                        <span v-if="titleCandidates.degraded" class="chip chip--warn">降级</span>
                        <button
                          class="btn btn--sm btn--ghost"
                          @click="copyTitle(titleCandidates.recommended_title)"
                        >
                          <Copy :size="12" />复制
                        </button>
                      </div>
                      <strong
                        class="selectable"
                        style="display: block; margin-top: 6px; font-size: var(--text-lg); line-height: 1.5"
                      >
                        {{ titleCandidates.recommended_title }}
                      </strong>
                      <div class="mono muted" style="margin-top: 12px">摘要</div>
                      <p style="margin: 6px 0 0; line-height: 1.7">
                        {{ titleCandidates.summary || '尚未生成' }}
                      </p>
                      <div class="mono muted" style="margin-top: 10px">封面文案</div>
                      <p style="margin: 6px 0 0; line-height: 1.7">
                        {{ titleCandidates.cover_copy || '尚未生成' }}
                      </p>
                    </div>

                    <div
                      v-for="(item, index) in titleCandidates.titles"
                      :key="`${index}-${item.title}`"
                      class="card card--pad"
                    >
                      <div class="row" style="gap: 8px; align-items: flex-start">
                        <span class="chip chip--plain">
                          {{ TITLE_STYLE_LABEL[item.style] ?? item.style }}
                        </span>
                        <strong class="grow" style="line-height: 1.5">{{ item.title }}</strong>
                        <span
                          v-if="detail.title === item.title"
                          class="chip chip--ok"
                        >当前</span>
                        <span
                          v-else-if="index === titleCandidates.recommended_index"
                          class="chip chip--accent"
                        >推荐</span>
                      </div>
                      <p class="muted" style="margin: 7px 0 0; font-size: var(--text-sm)">
                        承诺：{{ item.promise || '—' }}
                      </p>
                      <p v-if="item.risk" class="mono muted" style="margin: 4px 0 0">
                        风险：{{ item.risk }}
                      </p>
                      <div class="row gap-2" style="margin-top: 8px">
                        <button
                          class="btn btn--sm"
                          :disabled="!canWrite || detail.title === item.title"
                          @click="selectTitle(item.title)"
                        >
                          {{ detail.title === item.title ? '当前标题' : '设为标题' }}
                        </button>
                        <button class="btn btn--sm btn--ghost" @click="copyTitle(item.title)">
                          <Copy :size="12" />复制
                        </button>
                      </div>
                    </div>
                  </template>
                </template>
              </div>
            </template>

            <template v-else-if="detailTab === 'check'">
              <div v-if="!checks.length" class="empty" style="padding: var(--s8) var(--s4)">
                <ShieldCheck :size="18" :stroke-width="1.6" />
                <span style="font-size: var(--text-sm)">还没有做过事实检查</span>
                <span class="empty__body">在创作台生成初稿后会自动跑一次，检查「有无母文没有的事实」。</span>
              </div>
              <div v-else class="col gap-3">
                <div v-for="(c, i) in checks" :key="i" class="check" :class="`check--${c.verdict.toLowerCase()}`">
                  <div class="row gap-2">
                    <span class="chip" :class="{
                      'chip--ok': c.verdict === 'SUPPORTED',
                      'chip--bad': c.verdict === 'CONFLICT',
                      'chip--warn': c.verdict === 'UNVERIFIED',
                    }">
                      {{ c.verdict === 'SUPPORTED' ? '有据' : c.verdict === 'CONFLICT' ? '冲突' : '无据' }}
                    </span>
                    <span v-if="c.evidence_ref" class="mono muted">证据 [{{ c.evidence_ref }}]</span>
                  </div>
                  <p class="check__claim selectable">{{ c.claim }}</p>
                  <p class="check__note">{{ c.note }}</p>
                </div>
              </div>
            </template>

            <template v-else-if="detailTab === 'variants'">
              <div class="variant-home">
                <p class="variant-home__lead">选择发布平台，生成贴图卡组和发布文案。</p>
                <button class="variant-format" :disabled="!canWrite" @click="openStudio('wechat')">
                  <span class="variant-format__mark is-wechat"><Images :size="17" /></span>
                  <span class="variant-format__copy">
                    <b>微信贴图</b>
                    <em>观点卡组 · 3:4 竖图 · 标题与正文</em>
                  </span>
                  <span class="variant-format__cta">开始制作</span>
                </button>
                <button class="variant-format" :disabled="!canWrite" @click="openStudio('xiaohongshu')">
                  <span class="variant-format__mark is-xhs"><Images :size="17" /></span>
                  <span class="variant-format__copy">
                    <b>小红书贴图</b>
                    <em>封面 + 判断页 + 收尾 · 6 张卡组</em>
                  </span>
                  <span class="variant-format__cta">开始制作</span>
                </button>

                <div class="variant-saved__head">
                  <span>已保存的分发包</span>
                  <button class="link" @click="openVariants">刷新</button>
                </div>
                <div v-if="variantLoading" class="muted" style="font-size: var(--text-xs); padding: 12px 0">读取中…</div>
                <div v-else-if="!variantRows.length" class="variant-empty">
                  <span>还没有保存分发包</span>
                  <em>做完第一套后点「保存到资产库」，它就会出现在这里，后续可以直接打开继续改。</em>
                </div>
                <div v-else class="col gap-2">
                  <article v-for="item in variantRows" :key="item.id" class="variant-row">
                    <div class="row gap-2" style="flex-wrap: wrap">
                      <span class="chip" :class="isSocialVariant(item) ? 'chip--accent' : 'chip--plain'">{{ variantPlatformLabel(item) }}</span>
                      <StatusChip :status="item.status" />
                    </div>
                    <strong>{{ item.title }}</strong>
                    <p v-if="item.summary" class="muted">{{ item.summary }}</p>
                    <div class="row gap-2" style="margin-top: 4px">
                      <button class="btn btn--sm" @click="router.push(`/library/${item.id}`)">打开</button>
                      <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="detachVariantRow(item)">脱钩</button>
                    </div>
                  </article>
                </div>
              </div>
            </template>

            <template v-else-if="detailTab === 'publish'">
              <PublicationPanel :workspace-id="app.currentWorkspaceId" :content-id="detail.id" />
            </template>

            <template v-else>
              <dl class="meta-list">
                <div><dt>ID</dt><dd class="mono">{{ detail.id }}</dd></div>
                <div><dt>来源</dt><dd>{{ detail.source_type }}{{ detail.source_ref ? ` · ${detail.source_ref}` : '' }}</dd></div>
                <div><dt>版本</dt><dd>第 {{ detail.current_version_number }} 版</dd></div>
                <div><dt>创建</dt><dd>{{ fullDate(detail.created_at) }}</dd></div>
                <div><dt>更新</dt><dd>{{ fullDate(detail.updated_at) }}</dd></div>
                <div><dt>定稿</dt><dd>{{ detail.ready_at ? fullDate(detail.ready_at) : '未定稿' }}</dd></div>
                <div><dt>父级</dt><dd class="mono">{{ detail.parent_asset_id ?? '—' }}</dd></div>
                <div><dt>变体组</dt><dd class="mono">{{ detail.variant_group_id ?? '—' }}</dd></div>
              </dl>
              <div class="section" style="margin-top: var(--s5)">
                <div class="section__head"><span class="section__title">集合</span></div>
                <BaseSelect
                  :model-value="detail.collection_id ?? ''"
                  :options="collectionMoveOptions"
                  @update:model-value="moveToCollection"
                />
              </div>

              <div class="section" style="margin-top: var(--s5)">
                <div class="section__head"><span class="section__title">标签</span><span class="spacer" /><button class="link" :disabled="!canWrite" @click="openTags">管理标签</button></div>
                <div class="row gap-2" style="flex-wrap: wrap">
                  <span v-for="t in detail.tags ?? []" :key="t" class="tag"><Tag :size="10" />{{ t }}</span>
                  <span v-if="!(detail.tags ?? []).length" class="muted" style="font-size: var(--text-xs)">还没有标签</span>
                </div>
              </div>
            </template>
          </div>

          <div class="inspector__foot">
            <button v-if="detail.status !== 'READY'" class="btn btn--primary btn--sm" :disabled="!canWrite" @click="doReady">
              <CheckCheck :size="13" />署名定稿
            </button>
            <button class="btn btn--sm" @click="reviseCurrent">
              <MessageSquare :size="13" />对话修订
            </button>
            <button v-if="detail.status === 'READY'" class="btn btn--sm" @click="startWorkFromContent">
              <PenLine :size="13" />用这篇开作品
            </button>
            <button class="btn btn--sm btn--ghost" @click="openVersions">
              <History :size="13" />版本
            </button>
            <button class="btn btn--sm btn--ghost" @click="illustrationOpen = true">
              <LayoutTemplate :size="13" />文中信息图
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="openStudio('wechat')">
              <Images :size="13" />贴图工坊
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="exporting === 'one'" @click="exportOne">
              <Download :size="13" />{{ exporting === 'one' ? '导出中…' : '导出' }}
            </button>
            <button class="btn btn--sm btn--ghost" @click="wechatOpen = true">
              <LayoutTemplate :size="13" />排版导出
            </button>
            <button v-if="detail.status !== 'ARCHIVED'" class="btn btn--sm btn--ghost" :disabled="!canWrite || extraBusy === 'archive'" @click="archiveCurrent">
              <Archive :size="13" />归档
            </button>
            <button v-else class="btn btn--sm btn--ghost" :disabled="!canWrite || extraBusy === 'restore'" @click="restoreCurrent">
              <RotateCcw :size="13" />恢复
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="!canWrite || extraBusy === 'reindex'" @click="reindexCurrent">
              <RefreshCw :size="13" :class="{ spin: extraBusy === 'reindex' }" />{{ extraBusy === 'reindex' ? '整理中…' : '重新整理' }}
            </button>
            <button class="btn btn--sm btn--ghost" :disabled="!canWrite" @click="openAssetPermissions">
              <ShieldCheck :size="13" />权限
            </button>
            <span class="spacer" />
            <button class="icon-btn" aria-label="移入回收站" @click="doTrash"><Trash2 :size="14" /></button>
          </div>
        </template>

        <div v-else class="inspector__empty">
          <EmptyState title="选择一篇资产" body="这里会显示正文、事实检查和元数据。">
            <template #icon><FileText :size="18" :stroke-width="1.6" /></template>
          </EmptyState>
        </div>
      </aside>
    </div>

    <LibraryModals />
  </div>
</template>

<style scoped src="@/styles/views/library-view.css"></style>
