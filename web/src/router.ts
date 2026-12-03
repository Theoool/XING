import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

import { leavePage, sameView } from '@/lib/page-motion'
import { useAuthStore } from '@/stores/auth'
import { useWorkspaceStore } from '@/stores/workspace'

/** 工作区是租户边界，也是 URL 的一部分。
 *
 * 放在 localStorage 里的时候，同一个浏览器开两个标签页会互相改租户，
 * `/contents/:id` 也只能在「当前租户」里解释 —— 链接不可分享，刷新即丢上下文。
 * 现在它是路径的第一段：/:wsId/...，切换工作区 = 一次导航 = 组件自然重挂。
 *
 * 旧路径（/studio、/contents/:id、/tasks）保留为同名路由，守卫会把它们补成带
 * 工作区的地址，所以历史书签仍然可用。
 */
const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/studio' },
  {
    path: '/w/:wsId',
    redirect: (to) => ({ path: `/w/${String(to.params.wsId)}/studio` }),
  },
  {
    path: '/w/:wsId/ask',
    name: 'ask',
    component: () => import('@/views/ChatView.vue'),
    meta: { title: '对话' },
  },
  {
    path: '/w/:wsId/library',
    name: 'library',
    component: () => import('@/views/LibraryView.vue'),
    meta: { title: '内容库' },
  },
  {
    path: '/w/:wsId/studio',
    name: 'studio',
    component: () => import('@/views/TopicStudio.vue'),
    meta: { title: '选题台' },
  },
  {
    // 写作台同时装「正在写」和「已成稿」：左栏是会话 + 内容，右栏是对话面板
    // 或成稿详情。它不是内容库的上游页面，而是内容库的家 —— 写完就在同一屏
    // 里看结果，改稿不用先回列表再点进来。
    path: '/w/:wsId/write',
    name: 'write',
    component: () => import('@/views/WritingView.vue'),
    // view 相同的两条路由等于同一页：写作台里点开成稿只是换选中项，
    // 不该触发"换了一页"的进退场。写在这里而不是比较组件对象 ——
    // 两条路由各自是独立的箭头函数，比对象永远不相等。
    meta: { title: '写作台', view: 'writing' },
  },
  {
    // 内容库已并进写作台。旧地址保留为跳转，历史书签不会 404。
    path: '/w/:wsId/contents',
    redirect: (to) => ({ path: `/w/${String(to.params.wsId)}/write` }),
  },
  {
    // 成稿仍占一个地址（可分享、可刷新），但渲染的是同一个工作台：
    // 左栏高亮这篇，右栏显示详情。
    path: '/w/:wsId/contents/:id',
    name: 'content',
    component: () => import('@/views/WritingView.vue'),
    meta: { title: '内容详情', view: 'writing' },
  },
  {
    path: '/w/:wsId/tasks',
    name: 'tasks',
    component: () => import('@/views/TaskMonitor.vue'),
    meta: { title: '任务流' },
  },
  {
    // 档案是战略的上游：先有「我是谁」，才有「往哪写」。
    // 它也是版本化对象，所以和战略一样占一个导航位，而不是塞进设置弹窗。
    path: '/w/:wsId/profile',
    name: 'profile',
    component: () => import('@/views/ProfileView.vue'),
    meta: { title: 'IP 档案' },
  },
  {
    // 成员是租户里「人」的那一面。只有能邀请的人才会在侧栏看到它。
    path: '/w/:wsId/members',
    name: 'members',
    component: () => import('@/views/MembersView.vue'),
    meta: { title: '成员' },
  },
  {
    // 知识库是「只有你有的东西」：写作时被引用的材料都从这里来。
    // 与选题台并列，因为它是输入端，不是配置。
    path: '/w/:wsId/knowledge',
    name: 'knowledge',
    component: () => import('@/views/KnowledgeView.vue'),
    meta: { title: '知识库' },
  },
  {
    // 战略是整条流水线的输入：展开/评分的提示词、事件相关度的关键词都读它。
    // 放在导航里而不是藏进设置，因为「改配置 = 新增一版」这件事本身需要被看见。
    path: '/w/:wsId/strategy',
    name: 'strategy',
    component: () => import('@/views/StrategyView.vue'),
    meta: { title: '内容战略' },
  },
  {
    // 取证：一个任务具体怎么搜、怎么想、怎么判定。按任务 id 而不是选题 id，
    // 因为它对「展开 / 深入 / 写作」都成立 —— 任何一步都能查它自己的过程。
    path: '/w/:wsId/trails/:taskId',
    name: 'trail',
    component: () => import('@/views/TraceView.vue'),
    props: true,
    meta: { title: '取证过程' },
  },

  // 认证页不套侧栏：还没登录时侧栏没有意义，它显示的工作区列表也是空的。
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/LoginView.vue'),
    meta: { title: '登录', public: true },
  },
  {
    // 接受邀请：需要登录，但不需要（也还）不属于任何工作区。
    // 未登录时守卫会带 next 跳到登录页，登录后自动回到这里继续接受。
    path: '/invite',
    name: 'invite',
    component: () => import('@/views/InviteView.vue'),
    meta: { title: '加入工作区', noWorkspace: true },
  },
  {
    // 账号设置是跨租户的：它讲的是「你是谁」，不属于任何一个工作区。
    // 所以地址里没有 wsId，守卫见到 account 就不再补工作区段。
    path: '/settings',
    name: 'settings',
    component: () => import('@/views/SettingsView.vue'),
    meta: { title: '设置', account: true },
  },
  {
    // 邮件里的链接落在这里。token 在 query 上，进入即消费，不需要先登录。
    path: '/verify-email',
    name: 'verify-email',
    component: () => import('@/views/VerifyEmailView.vue'),
    meta: { title: '验证邮箱', public: true },
  },
  {
    path: '/reset-password',
    name: 'reset-password',
    component: () => import('@/views/ResetPasswordView.vue'),
    meta: { title: '重置密码', public: true },
  },

  // 旧地址：守卫会在渲染前补上 /w/:wsId，这里只需要一条能匹配的规则。
  { path: '/studio', name: 'legacy-studio', component: () => import('@/views/TopicStudio.vue') },
  { path: '/contents', redirect: '/write' },
  {
    path: '/contents/:id',
    component: () => import('@/views/WritingView.vue'),
  },
  { path: '/tasks', name: 'legacy-tasks', component: () => import('@/views/TaskMonitor.vue') },

  { path: '/:pathMatch(.*)*', redirect: '/studio' },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

/** 目标地址里的工作区是否可用；不可用时补成当前工作区，保留原视图。 */
function withWorkspace(to: { path: string; fullPath: string }, wsId: string) {
  // /w/<错的 id>/contents/x → /contents/x；旧路径原样保留（含 query）。
  const suffix = to.path.startsWith('/w/')
    ? to.path.replace(/^\/w\/[^/]+/, '') || '/studio'
    : to.fullPath
  return `/w/${wsId}${suffix}`
}

router.beforeEach(async (to, from) => {
  const auth = useAuthStore()
  await auth.ensure()

  // 公开页（登录、邮件落地页）：已登录的人访问 /login 应该回首页，
  // 而不是看着登录表单发呆。
  if (to.meta.public) {
    if (auth.authed && to.name === 'login') return '/'
    return true
  }

  // 未登录：记下原地址，登录后回到这里。不用 redirect query 之外的状态，
  // 刷新页面也不会丢。
  if (!auth.authed) {
    return { name: 'login', query: { next: to.fullPath } }
  }

  // 接受邀请：已登录，但还不属于这个（或任何）工作区。不能走下面的
  // 「把地址补成 /w/<id>/...」逻辑，否则 /invite 会被改写成
  // /w/<id>/invite 然后掉进 404 兜底。
  if (to.meta.noWorkspace) return true

  // 账号设置：地址里没有租户段，但侧栏要显示工作区列表，所以先把它读出来。
  // 不读的话 App 会一直停在「正在读取工作区」的等待态上。
  if (to.meta.account) {
    await useWorkspaceStore().ensureLoaded()
    return true
  }

  const ws = useWorkspaceStore()
  await ws.ensureLoaded()

  // 一条工作区都没有：让 App 渲染引导页，先把「在哪写」解决掉。
  if (!ws.list.length) return true

  const param = to.params.wsId
  const wsId = typeof param === 'string' ? param : null
  if (wsId && ws.has(wsId)) {
    ws.select(wsId)
    // 退场必须发生在路由提交之前：一旦新视图挂载，旧节点就被移除了。
    // 90ms 的等待换一个真实的离场，比"硬切 + 新页淡入"干净得多。
    if (!sameView(to, from)) await leavePage()
    return true
  }

  // 没有工作区段（旧链接），或者 id 不属于当前用户：换成合法地址，别让用户停在错租户上。
  const fallback = ws.currentId && ws.has(ws.currentId) ? ws.currentId : ws.list[0].id
  return withWorkspace(to, fallback)
})

export function workspacePath(wsId: string | null, suffix: string): string {
  return wsId ? `/w/${wsId}${suffix}` : suffix
}
