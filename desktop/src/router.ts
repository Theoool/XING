import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'

/** 桌面端用 hash 路由。
 *
 * 打包后页面由内置服务器的根路径加载，用 history 模式需要服务器为每个
 * 深链回退 index.html；hash 省掉这层配置，也让「刷新后停在同一页」天然成立。
 * 代价是地址里有 #，而桌面应用里地址栏本来就不存在。
 *
 * v3.1 信息架构：8 个一级入口（今天 / 发现 / 选题 / 创作 / 资产 / 发布 / 洞察 / 运营），
 * 热榜、追爆款、作者并入「发现」标签；问资产、助手、记忆改为全局抽屉，
 * 旧路由保留重定向，深链与书签不失效。
 */
const routes: RouteRecordRaw[] = [
  { path: '/', name: 'home', component: () => import('@/views/HomeView.vue'), meta: { title: '今天' } },
  {
    path: '/discover',
    name: 'discover',
    component: () => import('@/views/DiscoverView.vue'),
    meta: { title: '发现' },
  },
  // 旧入口 → 发现标签
  { path: '/hotlist', redirect: (to) => ({ path: '/discover', query: { ...to.query, tab: 'rank' } }) },
  { path: '/viral', redirect: (to) => ({ path: '/discover', query: { ...to.query, tab: 'viral' } }) },
  { path: '/authors', redirect: (to) => ({ path: '/discover', query: { ...to.query, tab: 'authors' } }) },
  {
    path: '/authors/:id',
    name: 'author',
    component: () => import('@/views/AuthorDetailView.vue'),
    meta: { title: '作者详情' },
  },
  {
    path: '/discover/all',
    name: 'reader',
    component: () => import('@/views/ReaderView.vue'),
    meta: { title: '阅览全部' },
  },
  { path: '/topics', name: 'topics', component: () => import('@/views/TopicBoardView.vue'), meta: { title: '选题' } },
  {
    // 选题账本：必须在 /topics/:id 之前声明，否则 'ledger' 会被当成 topic id。
    path: '/topics/ledger',
    name: 'topic-ledger',
    component: () => import('@/views/TopicLedgerView.vue'),
    meta: { title: '选题账本' },
  },
  {
    path: '/topics/:id',
    name: 'topic',
    component: () => import('@/views/TopicBoardView.vue'),
    meta: { title: '选题' },
  },
  { path: '/work', name: 'works', component: () => import('@/views/WorkbenchView.vue'), meta: { title: '创作' } },
  {
    path: '/work/:runId',
    redirect: (to) => `/workflows/work_${String(to.params.runId)}`,
  },
  {
    path: '/workflows/:workflowRef',
    name: 'workflow',
    component: () => import('@/views/WorkflowView.vue'),
    meta: { title: '创作' },
  },
  { path: '/studio', redirect: '/discover?tab=asset' },
  { path: '/studio/:id', redirect: '/discover?tab=asset' },
  { path: '/library', name: 'library', component: () => import('@/views/LibraryView.vue'), meta: { title: '资产' } },
  {
    path: '/library/knowledge',
    redirect: (to) => ({ path: '/library', query: { ...to.query, tab: 'knowledge' } }),
  },
  {
    path: '/library/:id',
    name: 'asset',
    component: () => import('@/views/LibraryView.vue'),
    meta: { title: '资产' },
  },
  {
    path: '/revise/:assetId',
    name: 'revise',
    component: () => import('@/views/ReviseView.vue'),
    meta: { title: '修订' },
  },
  {
    path: '/publishing',
    name: 'publishing',
    component: () => import('@/views/PublishingView.vue'),
    meta: { title: '发布' },
  },
  { path: '/insight', name: 'insight', component: () => import('@/views/InsightView.vue'), meta: { title: '洞察' } },
  {
    path: '/operations',
    name: 'operations',
    component: () => import('@/views/OperationsView.vue'),
    meta: { title: '运营' },
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('@/views/SettingsView.vue'),
    meta: { title: '设置' },
  },
  // 全局抽屉：保留深链，渲染为覆盖在当前页之上的右侧抽屉；直接打开时底层用「今天」占位。
  {
    path: '/ask/:id?',
    name: 'ask',
    component: () => import('@/views/HomeView.vue'),
    meta: { title: '问资产', drawer: 'ask' },
  },
  {
    path: '/agent/:id?',
    name: 'agent',
    component: () => import('@/views/HomeView.vue'),
    meta: { title: '助手', drawer: 'agent' },
  },
  { path: '/memory', redirect: (to) => ({ path: '/agent', query: { ...to.query, tab: 'memory' } }) },
  { path: '/editorial', redirect: '/work' },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: (_to, _from, savedPosition) => savedPosition ?? { top: 0 },
})
