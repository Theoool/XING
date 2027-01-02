<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { computed, provide, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { createAuthor, listAuthors } from '@/api/authors'
import { fetchHotlistItems, fetchHotlistPlatforms, researchHotlistItem } from '@/api/hotlist'
import BaseModal from '@/components/BaseModal.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import CreativeBriefDrawer from '@/components/CreativeBriefDrawer.vue'
import PageHead from '@/components/PageHead.vue'
import { useActivateRefresh } from '@/composables/useActivateRefresh'
import { useAppStore } from '@/stores/app'
import DiscoverRecPanel from './discover/DiscoverRecPanel.vue'
import { DISCOVER_CONTEXT } from './discover/context'
import { useDiscoverController } from './discover/useDiscoverController'

type OuterTab = 'rec' | 'rank' | 'authors'

const route = useRoute()
const app = useAppStore()

const controller = useDiscoverController()
provide(DISCOVER_CONTEXT, controller)
const { assetCandidates, briefIdea, briefOpen, currentLeads, refresh: refreshLeads, relativeTime, router, tab, wsId } = controller

// 页面被缓存：再次进入「发现」时刷新当前视图的数据，筛选与选中状态保留。
useActivateRefresh(() => refreshAll())

/* ── 外层三个标签：推荐 / 热榜 / 作者 ─────────────────────────── */
function readOuter(value: unknown): OuterTab {
  if (value === 'hot' || value === 'match' || value === 'asset') return 'rec'
  if (value === 'rank' || value === 'hotlist') return 'rank'
  if (value === 'authors') return 'authors'
  return 'rec'
}
const outer = ref<OuterTab>(readOuter(route.query.tab))
watch(
  () => route.query.tab,
  (v) => {
    outer.value = readOuter(v)
  },
)
function setOuter(next: OuterTab) {
  outer.value = next
  const q = { ...route.query }
  if (next === 'rec') q.tab = tab.value
  else q.tab = next
  delete q.lead
  void router.replace({ path: '/discover', query: q })
}
const OUTER_TABS: { value: OuterTab; label: string }[] = [
  { value: 'rec', label: '推荐' },
  { value: 'rank', label: '热榜' },
  { value: 'authors', label: '作者' },
]
function setOuterSelect(value: string) {
  const hit = OUTER_TABS.find((item) => item.value === value)
  if (hit) setOuter(hit.value)
}

const deck = computed(() => {
  if (outer.value === 'rec') {
    const n = tab.value === 'asset' ? assetCandidates.value.length : currentLeads.value.length
    return tab.value === 'asset'
      ? `${n} 条由你的资产派生的候选；先挑值得写的，再提升为选题。`
      : `${n} 条线索在「${tab.value === 'match' ? '外部匹配' : '热点'}」里；只有能和你资产求交集的才值得写。`
  }
  if (outer.value === 'rank') return '各平台实时热榜：只保留能与你资产求交集的条目。'
  return '你追踪的作者与最近更新。'
})

/* ── 热榜 ─────────────────────────────────────────────────────── */
const platform = ref('')
const platformsQuery = useQuery({
  queryKey: ['hotlist-platforms'],
  queryFn: () => fetchHotlistPlatforms().catch(() => []),
})
const platforms = computed(() => platformsQuery.data.value ?? [])
/* 平台分段：名称和条数原来直接写在按钮文字里，这里保持同一文本，避免引入 .cnt 的样式差异。 */
const platformItems = computed(() =>
  platforms.value.map((row) => ({ value: row.platform, label: `${row.name} ${row.item_count}` })),
)
const boardQuery = useQuery({
  queryKey: computed(() => ['hotlist-board', platform.value]),
  queryFn: () => fetchHotlistItems(platform.value, 30),
  enabled: computed(() => !!platform.value && outer.value === 'rank'),
})
watch(
  platforms,
  (list) => {
    if (!platform.value && list.length) platform.value = list[0].platform
  },
  { immediate: true },
)
const board = computed(() => boardQuery.data.value ?? null)
const rankingKey = ref('')
async function researchHot(itemId: string) {
  if (rankingKey.value) return
  rankingKey.value = itemId
  try {
    await researchHotlistItem(wsId.value, itemId)
    app.toast('已排入排字房：调研完成后会出现在选题池', 'ok', {
      label: '看排字房',
      run: () => { app.taskSlipOpen = true },
    })
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '调研失败', 'bad')
  } finally {
    rankingKey.value = ''
  }
}

/* ── 作者 ─────────────────────────────────────────────────────── */
const authorsQuery = useQuery({
  queryKey: computed(() => ['authors', wsId.value]),
  queryFn: () => listAuthors(wsId.value).catch(() => []),
  enabled: computed(() => !!wsId.value),
})
const authors = computed(() => authorsQuery.data.value ?? [])

async function refreshAll() {
  await Promise.all([refreshLeads(), authorsQuery.refetch()])
}

const authorOpen = ref(false)
const authorUrl = ref('')
const authorBusy = ref(false)
async function addAuthor() {
  const raw = authorUrl.value.trim()
  if (!raw || authorBusy.value) return
  authorBusy.value = true
  try {
    // 链接 → 按 url（抖音主页 / 公众号文章，含无 __biz 的短链）；否则按公众号名称搜索。
    await createAuthor(
      wsId.value,
      /^https?:\/\//i.test(raw)
        ? { url: raw }
        : { platform: 'wechat_mp', nickname: raw },
    )
    authorUrl.value = ''
    authorOpen.value = false
    app.toast('已加入作者追踪，首次同步在排字房运行', 'ok')
    await authorsQuery.refetch()
  } catch (e) {
    app.toast(e instanceof Error ? e.message : '添加失败', 'bad')
  } finally {
    authorBusy.value = false
  }
}

function openAuthor(id: string) {
  void router.push(`/authors/${id}`)
}

</script>

<template>
  <section class="view active">
    <div class="canvas">
      <div class="wrap">
        <PageHead eyebrow="栏目 / 信号" title="发现" :sub="deck">
          <template #actions>
            <button class="btn btn--text btn--sm" @click="router.push('/discover/all')">阅览全部</button>
            <button class="btn btn--primary" @click="refreshAll">刷新线索</button>
          </template>
        </PageHead>

        <BaseTabs :model-value="outer" :items="OUTER_TABS" aria-label="发现视图" @update:model-value="setOuterSelect">
          <template #right>
            <div class="tabs-right"><span class="keys-hint">J/K 选择 · Enter 打开 · 1 推进</span></div>
          </template>
        </BaseTabs>

        <!-- 推荐 -->
        <DiscoverRecPanel v-if="outer === 'rec'" />


        <!-- 热榜 -->
        <div v-else-if="outer === 'rank'">
          <div class="query">
            <BaseTabs v-model="platform" :items="platformItems" variant="seg" aria-label="平台" />
            <div class="query-right">
              <span class="keys-hint">{{ board?.updated_at ? `更新 · ${relativeTime(board.updated_at)}` : '每 10 分钟更新' }}</span>
            </div>
          </div>

          <div v-if="platformsQuery.isLoading.value || boardQuery.isLoading.value" class="sheet-block">
            <div class="state-stack">
              <div v-for="i in 6" :key="i" class="state-row"><span class="state-line" :style="{ width: `${70 - i * 5}%` }" /></div>
            </div>
          </div>
          <div v-else-if="!board?.items?.length" class="empty-manuscript">
            <h3>这个平台还没有热榜数据</h3>
            <p>热度采集有自己的节奏；可以换成其他平台，或稍后刷新。</p>
          </div>
          <div v-else class="sheet-block">
            <div class="ledger">
              <div class="ledger-head lg-hot"><span>排名</span><span>话题</span><span>平台</span><span>热度</span><span /></div>
              <div v-for="item in board.items" :key="item.id" class="ledger-row lg-hot" :data-row-id="item.id">
                <span class="rank">{{ String(item.rank).padStart(2, '0') }}</span>
                <div class="row-main">
                  <div class="entry-title">{{ item.title }}</div>
                  <div v-if="item.is_new" class="entry-meta"><span>新上榜</span></div>
                </div>
                <span class="cell-13">{{ board.name }}</span>
                <span class="cell-time">{{ item.heat_text ?? (item.heat != null ? Math.round(item.heat) : '—') }}</span>
                <div class="row-action">
                  <button class="btn btn--inline" :disabled="rankingKey === item.id" @click="researchHot(item.id)">
                    {{ rankingKey === item.id ? '排队中…' : '调研' }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 作者 -->
        <div v-else>
          <div class="query">
            <span class="keys-hint">共 {{ authors.length }} 位作者 · 首次同步与每日更新都在排字房运行</span>
            <div class="query-right">
              <button class="btn btn--primary btn--sm" @click="authorOpen = true">添加作者</button>
            </div>
          </div>
          <div v-if="authorsQuery.isLoading.value" class="sheet-block">
            <div class="state-stack"><div v-for="i in 3" :key="i" class="state-row"><span class="state-line" :style="{ width: `${55 - i * 5}%` }" /></div></div>
          </div>
          <div v-else-if="!authors.length" class="empty-manuscript">
            <h3>还没有追踪的作者</h3>
            <p>追踪几位你真正会读的作者，他们的更新会出现在这里与发现推荐里。</p>
            <div style="margin-top: var(--s3-5)"><button class="btn btn--primary" @click="authorOpen = true">添加作者</button></div>
          </div>
          <div v-else class="sheet-block">
            <div class="ledger">
              <div class="ledger-head lg-author"><span /><span>作者</span><span>平台</span><span>最近同步</span><span /></div>
              <div v-for="a in authors" :key="a.id" class="ledger-row lg-author" :data-row-id="a.id" @click="openAuthor(a.id)">
                <span class="avatar-letter">{{ (a.nickname || '作').slice(0, 1) }}</span>
                <div class="row-main">
                  <div class="entry-title">{{ a.nickname || a.platform_author_id }}</div>
                  <div class="entry-sub">{{ a.signature || '—' }}</div>
                </div>
                <span class="cell-13">{{ a.platform === 'douyin' ? '抖音' : '公众号' }}</span>
                <span class="cell-time">{{ a.last_sync_at ? relativeTime(a.last_sync_at) : '未同步' }}</span>
                <div class="row-action"><button class="btn btn--inline" @click.stop="openAuthor(a.id)">查看</button></div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <BaseModal :open="authorOpen" title="添加作者" subtitle="粘贴抖音主页 / 公众号文章链接，或直接输入公众号名称；首次同步会把最近的作品拉进来。" :width="480" @close="authorOpen = false">
      <div class="field">
        <label class="field__label">主页链接 / 公众号名称</label>
        <input v-model="authorUrl" class="input" placeholder="https://www.douyin.com/user/... 或 公众号名称" @keydown.enter="addAuthor" />
      </div>
      <template #footer>
        <button class="btn btn--text" @click="authorOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="authorBusy || !authorUrl.trim()" @click="addAuthor">{{ authorBusy ? '正在添加…' : '添加并同步' }}</button>
      </template>
    </BaseModal>

    <CreativeBriefDrawer
      :workspace-id="wsId"
      :idea-id="briefIdea?.id ?? ''"
      :idea-title="briefIdea?.title ?? ''"
      :open="briefOpen"
      @close="briefOpen = false"
    />
  </section>
</template>

<style scoped>

.avatar-letter {
  width: 28px;
  height: 28px;
  display: inline-grid;
  place-items: center;
  background: var(--sheet-2);
  border: 1px solid var(--rule);
  font-family: var(--font-serif);
  font-size: var(--text-caption);
  font-weight: var(--fw-black);
  color: var(--ink);
}
</style>
