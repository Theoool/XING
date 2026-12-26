# XING 桌面端

内容资产与创作工作台的桌面客户端。Electron + Vue 3 + Vite。

> 视觉与交互规范：根目录 [`../design.md`](../design.md)（v5 Signal Print）与原型 [`docs/design-preview.html`](docs/design-preview.html)，本轮落地记录见 [`docs/V3_1_SIGNAL_PRINT.md`](docs/V3_1_SIGNAL_PRINT.md)。
> 第一版架构与取舍见 [`docs/archive/FRONTEND_PLAN.md`](docs/archive/FRONTEND_PLAN.md)；v2 设计规范（已废止）见 [`docs/archive/DESIGN_SYSTEM.md`](docs/archive/DESIGN_SYSTEM.md)；初版整体设计（已过时）见 [`docs/archive/DESIGN.md`](docs/archive/DESIGN.md)；其余过期计划见 [`docs/archive/`](docs/archive/README.md)。

## 运行

```bash
npm install

# 浏览器里开发（Vite 代理 /api → localhost:8000）
npm run dev

# 桌面壳 + 热更新
npm run dev:desktop

# 构建 + 启动（先 build 再起 Electron）
npm run build
npm start

# 打包安装包
npm run dist
```

后端默认 `http://localhost:8000`。可用 `XING_API_TARGET`（开发代理）或
`XING_API_BASE`（主进程代理）覆盖。

## 登录

- 未登录会进入全屏登录页；后端可用时走 `POST /auth/login`（HttpOnly Cookie 会话）。
- 后端不可达、或只想看界面时，点「用演示数据看看」进入演示模式。
  标题栏会常驻「演示数据」标记，写操作不会落库。

本地起一个可用账号：

```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"designer@xing-demo.com","password":"XingDemo2026","display_name":"林深","workspace_name":"晚风与算法"}'
```

## 结构

```text
electron/
  main.cjs        窗口、内置静态服务器、/api 反向代理、菜单、IPC
  preload.cjs     contextBridge 白名单
src/
  api/            HTTP 客户端、端点封装、演示数据与降级
  components/     设计系统组件（按钮/标签/模态/命令面板…）
  views/          21 个 .vue 视图（15 个页面 + library/ 弹层 + operations/ 5 个面板，见下）
  stores/         应用级状态（app.ts：主题、工作区、登录态、抽屉、toast）
  styles/         设计令牌 + 组件样式
docs/
  现行设计 / 调研（RESPONSIVE_UI.md 等）
  archive/        过期计划与旧设计（DESIGN*.md、FRONTEND_PLAN.md）
```

### 视图清单（21 个 `.vue`，`desktop/src/views/`）

| 视图 | 路由 / 用途 |
|---|---|
| `HomeView.vue` | `/` 今天（`/ask`、`/agent` 深链也渲染它，底下是全局抽屉） |
| `DiscoverView.vue` | `/discover` 发现：推荐 / 热榜 / 追爆款 / 作者 |
| `AuthorDetailView.vue` | `/authors/:id` 作者详情 |
| `ReaderView.vue` | `/discover/all` 阅览全部 |
| `TopicBoardView.vue` | `/topics`、`/topics/:id` 选题 |
| `TopicLedgerView.vue` | `/topics/ledger` 选题账本 |
| `WorkbenchView.vue` | `/work` 创作台 |
| `WorkflowView.vue` | `/workflows/:workflowRef` 工作流执行 |
| `LibraryView.vue` | `/library`、`/library/:id` 资产库（含知识条目标签） |
| `ReviseView.vue` | `/revise/:assetId` 对话修订 |
| `PublishingView.vue` | `/publishing` 发布 |
| `InsightView.vue` | `/insight` 洞察 |
| `OperationsView.vue` | `/operations` 运营（下挂 5 个面板） |
| `SettingsView.vue` | `/settings` 设置 |
| `LoginView.vue` | 登录 / 注册 / 验证邮箱 / 忘记密码 / 重置密码 |
| `library/LibraryModals.vue` | 资产库弹层（导入 / 回收站 / 集合等） |
| `operations/StrategyPanel.vue` | 运营 · 战略 |
| `operations/ReviewPanel.vue` | 运营 · 审核 |
| `operations/RssPanel.vue` | 运营 · RSS 源与采集 |
| `operations/DecisionPanel.vue` | 运营 · 决策记录 |
| `operations/DashboardPanel.vue` | 运营 · 质量与成本看板 |

导航 8 项（`src/components/SideRail.vue`）：今天 `/` · 发现 `/discover` · 选题 `/topics` · 创作 `/work` · 资产 `/library` · 发布 `/publishing` · 洞察 `/insight` · 运营 `/operations`（治理组仅 ADMIN/EDITOR 可见）；问资产 / 助手是全局抽屉（`⌘/`、`⌘J`），设置在工作区 / 用户菜单里。

## 已接能力

- **导航**：今天 / 发现 / 选题 / 创作 / 资产 / 发布 / 洞察 / 运营（8 项，`src/components/SideRail.vue`）；问资产 / 助手为全局抽屉，设置在工作区 / 用户菜单。
- **选题**：推荐、方向/热点调研、七环链路、重试、选定、拒绝、取证轨迹；可从选题直接开创作。
- **问答**：工作区/单篇范围、带引用回答、回答存为资产。
- **运营**：战略版本、内容审核、RSS 源与采集、决策记录、质量与成本看板。
- **知识库**：条目校订、检索、原件归档。
- **对话修订**：整篇对话与段落重写。
- **账号**：资料、改密码、登录设备、邮箱验证、忘记/重置密码。
- **工作区**：创建、改名、切换、邀请接受。
- **任务**：队列状态、任务列表、取消、原地重试、取证轨迹。
- **Recipe**：注册表、执行、运行详情。
- **创作启动**：资产可选；支持 ASSET / TOPIC / HYBRID，三种模式都能进入信号与创意。
- **导入**：文本、PDF、DOCX、Markdown、纯文本、HTML 文件、URL；文件与 URL 都会切块并建索引。
- **预签名原件**：文件导入时可勾选「同时归档原件到知识库」，走 `presign → PUT → commit`；资产正文入库不依赖对象存储成功。
- **导出**：单篇 Markdown、整库 ZIP；桌面端用系统保存对话框，浏览器预览退回普通下载。
- **回收站**：移入后保留 30 天，可恢复；删除必须带 `confirm=true`。
- **集合**：创建、重命名、归档、筛选，资产可在详情里移动集合。
- **成员与权限**：成员列表、邀请链接、改角色、移除成员；按钮按后端下发的权限点显示。
- **能力注册表**：设置 → 能力里列出 Recipe / Tool 版本与工具白名单，只读。

> 预签名直传要求宿主机能访问配置的 `S3_PUBLIC_ENDPOINT`（本地默认 `localhost:9000`）。
> 如果对象存储端口不可达，正文仍会通过 `/assets/import-file` 入库，界面会提示原件归档失败。

## 几个约定

- **路由用 hash**：打包后由内置服务器加载，hash 省掉 SPA 回退配置。
- **所有请求走相对路径 `/api/v1`**：浏览器里由 Vite 代理，桌面里由主进程代理，
  渲染层不感知运行环境，也就没有 CORS 与 Cookie 域的问题。
- **业务错误不降级**：只有网络不可达才切演示数据；422/409 原样提示。
- **设计令牌只有一套**：深色主题是同一组令牌的另一组值，不允许组件内写死颜色。

## 质量门禁

```bash
npm run lint        # ESLint（src + Vite/Vitest 配置）
npm run test:unit   # Vitest 单元与组件测试
npm run typecheck   # vue-tsc --noEmit
npm run build       # typecheck + 生产构建
npm run check       # lint + test:unit + typecheck
```

CI 与本地使用同一组命令；新增页面逻辑时优先把纯函数/状态机放到可单测模块，
再为关键交互补组件测试。`api/index.ts` 只做 facade，领域端点放 `api/index/`。

## 截图走查

```bash
npx vite preview --port 4174 --strictPort
node scripts/shot.cjs     # 输出到 .shots/
```
