import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'

/** 桌面端用 hash 路由。
 *
 * 打包后页面由内置服务器的根路径加载，用 history 模式需要服务器为每个
 * 深链回退 index.html；hash 省掉这层配置，也让「刷新后停在同一页」天然成立。
 * 代价是地址里有 #，而桌面应用里地址栏本来就不存在。
 */
const routes: RouteRecordRaw[] = [
  { path: '/', name: 'home', component: () => import('@/views/HomeView.vue'), meta: { title: '今天' } },
  {
    path: '/library',
    name: 'library',
    component: () => import('@/views/LibraryView.vue'),
    meta: { title: '资产库' },
  },
  {
    path: '/library/knowledge',
    name: 'knowledge',
    component: () => import('@/views/KnowledgeView.vue'),
    meta: { title: '知识条目' },
  },
  {
    path: '/library/:id',
    name: 'asset',
    component: () => import('@/views/LibraryView.vue'),
    meta: { title: '资产详情' },
  },
  {
    path: '/discover',
    name: 'discover',
    component: () => import('@/views/DiscoverView.vue'),
    meta: { title: '发现' },
  },
  {
    path: '/hotlist',
    name: 'hotlist',
    component: () => import('@/views/HotlistView.vue'),
    meta: { title: '热榜' },
  },
  {
    path: '/discover/all',
    name: 'reader',
    component: () => import('@/views/ReaderView.vue'),
    meta: { title: '阅览全部' },
  },
  {
    path: '/topics',
    name: 'topics',
    component: () => import('@/views/TopicBoardView.vue'),
    meta: { title: '选题' },
  },
  {
    path: '/topics/:id',
    name: 'topic',
    component: () => import('@/views/TopicBoardView.vue'),
    meta: { title: '选题详情' },
  },
  {
    path: '/work',
    name: 'works',
    component: () => import('@/views/WorkbenchView.vue'),
    meta: { title: '创作' },
  },
  {
    path: '/work/:runId',
    name: 'work',
    component: () => import('@/views/WorkbenchView.vue'),
    meta: { title: '作品' },
  },
  {
    path: '/studio',
    redirect: '/discover?tab=asset',
  },
  {
    path: '/studio/:id',
    redirect: '/discover?tab=asset',
  },
  {
    path: '/ask',
    name: 'ask',
    component: () => import('@/views/AskView.vue'),
    meta: { title: '问答' },
  },
  {
    path: '/ask/:id',
    name: 'ask-conversation',
    component: () => import('@/views/AskView.vue'),
    meta: { title: '问答' },
  },
  {
    path: '/agent',
    name: 'agent',
    component: () => import('@/views/AgentView.vue'),
    meta: { title: '助手' },
  },
  {
    path: '/agent/:id',
    name: 'agent-conversation',
    component: () => import('@/views/AgentView.vue'),
    meta: { title: '助手' },
  },
  {
    path: '/memory',
    name: 'memory',
    component: () => import('@/views/MemoryView.vue'),
    meta: { title: '记忆' },
  },
  {
    path: '/insight',
    name: 'insight',
    component: () => import('@/views/InsightView.vue'),
    meta: { title: '洞察' },
  },
  {
    path: '/editorial',
    redirect: '/work',
  },
  {
    path: '/operations',
    name: 'operations',
    component: () => import('@/views/OperationsView.vue'),
    meta: { title: '运营' },
  },
  {
    path: '/revise/:assetId',
    name: 'revise',
    component: () => import('@/views/ReviseView.vue'),
    meta: { title: '对话修订' },
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('@/views/SettingsView.vue'),
    meta: { title: '设置' },
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})
