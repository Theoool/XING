/**
 * 路由级缓存策略（App.vue 的 <KeepAlive> 使用）。
 *
 * 只缓存带筛选态 / 列表滚动位置的主视图：返回时保留输入、筛选、勾选与滚动位置。
 * 详情、修改器、发布队列、设置等页面不缓存——它们要看到最新数据，
 * 也避免后台轮询在隐藏时继续跑。
 */
export const KEEP_ALIVE_VIEWS: string[] = [
  'HomeView',
  'DiscoverView',
  'TopicBoardView',
  'LibraryView',
  'InsightView',
  'WorkbenchView',
]

type NamedComponent = {
  name?: string
  __name?: string
  __asyncResolved?: NamedComponent
  type?: NamedComponent
} | null | undefined

/** 组件名：显式 name 优先；`<script setup>` 编译产物只有 `__name`（取文件名）。
 *  vue-router 的 `<RouterView v-slot>` 给的是 VNode（名字在 `type` 上），
 *  懒加载路由则是 defineAsyncComponent 包装器（名字在 `__asyncResolved` 上）。 */
export function viewName(component: unknown): string {
  let c = component as NamedComponent
  if (c?.type) c = c.type
  if (c?.__asyncResolved) c = c.__asyncResolved
  return c?.name || c?.__name || 'UnknownView'
}

/**
 * 缓存键 = 视图名 + 工作区。
 * 同一视图的不同路由（/library 与 /library/:id、/ 与 /ask 抽屉深链）共用一份实例；
 * 切换工作区得到新键，等价于重挂载，不会把上一个工作区的界面状态带过来。
 */
export function viewCacheKey(component: unknown, workspaceId: string | null | undefined): string {
  return `${viewName(component)}:${workspaceId || 'no-workspace'}`
}
