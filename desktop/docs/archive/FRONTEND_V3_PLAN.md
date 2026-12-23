> **已归档**：阶段性计划/盘点文档（2026-12），内容已过期，仅作历史记录，不再维护。现行设计规范见根目录 `design.md`，现状见 `docs/architecture/as-built.md`。
>
# XING 桌面端 v3 重构开发文档

> 版本：1.0  
> 日期：2026-12-10  
> 范围：`desktop/` 前端重构，配套少量后端契约补齐  
> 基线：`docs/PRD.md`、`docs/architecture/as-built.md`、`src/xing/api/v1/*.py`  
> 配套文件：`API_INVENTORY.md`（242 个后端端点全量清单）、`API_GAPS.md`（后端缺口）、`UNIMPLEMENTED.md`（未完成功能）

---

## 本轮已落地（2026-12-11）

- 新页面：`HomeView`、`DiscoverView`、`TopicBoardView`、`WorkbenchView`。
- 一级导航收为：今天、发现、选题、创作、资产；问答/助手/记忆/运营降为工具。
- 引入 Naive UI、TanStack Query、fetch-event-source，并映射现有纸墨朱红 token。
- 后端新增作品聚合：`GET /works`、`GET /works/{id}`、`GET /works/{id}/events`（阶段级 SSE）。
- 选题选定新增 `enqueue_chain=false` 开关，避免与 editorial run 双管线。
- 作品页接入 SSE，保留 4 秒轮询兜底。

- 作品中断：`POST /works/{id}/cancel`，取消 active tasks，作品进入 `CANCELLED`，选题保留为 SELECTED；`POST /works/{id}/restart` 重新开一条作品。
- 选题池与发现页的边界：没有 `brief/thesis/verdict` 的旧 recommend 占位行不再进入选题池。
尚未落地：统一候选池、创意提升为选题、原子启动作品、终审决策聚合、token 级流式。

---

## 0. 决策摘要

这次重构不换视觉语言，换的是**工作模型**。

六条硬决策：

1. **线索不是选题。** 热点、RSS、外部事件只叫“线索”，不再用“推荐文章”或“选题”命名。
2. **创意不是选题，也不是阶段。** 创意是从资产里挖出的“候选角度”；只有带命题、受众、证据、并通过舆论检测的候选，才叫“选题”。
3. **选题是唯一的承诺点。** 用户点“选定”之后，才进入生产。选定前不写稿，选定后不再让用户重新选方向。
4. **作品是唯一的生产容器。** 一篇作品从选题进入，只走一条流水线：研究 → 写作 → 评审 → 终审 → 成稿。旧“选题七环”的后半段和创意链的简报/初稿段不再作为主流程。
5. **页面按问题组织，不按数据库表组织。** 一级导航只保留 5 个：今天、发现、选题、创作、资产。
6. **SSE + 查询缓存优先。** 长任务不再靠 3–5 秒轮询；前端用 SSE 接收阶段、任务、门禁和文本增量，失败时才降级轮询。

目标不是“页面看起来更整齐”，而是让用户在任何时刻都能回答三个问题：

- 我现在做到哪一步？
- 我下一步只需要点哪里？
- 这件事完成之后留下了什么？

---

## 1. 现状审计

### 1.1 规模与结构

当前桌面端：

- 14 个路由级视图，10 个一级导航项。
- 最大的单文件：`StudioView.vue` 83.2 KB / 2555 行；`LibraryView.vue` 59.9 KB；`SettingsView.vue` 52.7 KB。
- 后端 242 个端点、33 个模块；已接入 2 个 SSE 端点（Agent 对话、作品阶段流）。
- 大多数异步动作仍是 `202 + task_id + 轮询`。

### 1.2 五个结构性冲突

| # | 冲突 | 现在的表现 | 后果 |
|---|---|---|---|
| 1 | 三套写作管线并行 | 选题七环、编辑流程 editorial run、创意会话 brief→draft 都能写出一篇稿 | 同一篇稿可能被两条队列各跑一遍；用户不知道哪条是“正式流程” |
| 2 | “选题”一词有两种含义 | `TopicsView` 管全局选题；`StudioView` 又把创意列表的第一阶段叫“选题” | 用户以为创意就是选题，选完创意却找不到它在选题池里的位置 |
| 3 | 线索与选题混排 | 热点卡片叫“热点候选”，按钮叫“转为选题”，实际跳到 `/studio?new=1`，事件身份丢失 | 调研回来的文章、推荐选题、创意候选混在一起，无法追溯来源 |
| 4 | 没有“作品”这一层 | 选题页看七环，流程页看 editorial run，创作台看 session | 完成感只能靠 toast；刷新后不知道刚才做完了什么 |
| 5 | 首页不是工作台 | 首页聚合 7 个接口、100 篇资产、200 条观点，却用硬编码的流程状态展示“未完成链路” | 首屏慢，而且显示的不是事实 |

### 1.3 速度问题不是“动画不够快”

当前首屏慢的主要原因是：

- 首页一次并行请求资产、任务、热点、会话、观点、质量、成本 7 组数据。
- 选题页选择一条选题后要再拉 readiness、chain、trail、strategy。
- 作品列表没有聚合接口，前端要拿 run 列表再逐条查 topic 标题。
- 所有页面切换都重新取数，没有共享缓存。
- 长任务靠轮询，用户看到的是“转圈”，不是“正在发生什么”。

所以性能优化必须同时做三件事：**减少请求数、共享缓存、事件推送**。只压组件体积不会带来 100% 的提升。

---

## 2. 目标概念模型

### 2.1 五个对象

```text
线索 (Lead)          外部发生的事：热点、RSS、事件、用户输入的方向
  ↓ 调研
候选选题 (Candidate) 带来源、立场、初步命题的候选；可以来自事件，也可以来自资产创意
  ↓ 人判断
选题 (Topic)         一句话可被反驳的命题 + 明确受众 + 证据 + 通过舆论检测
  ↓ 启动
作品 (Work)          一篇正在生产的稿子：研究 → 写作 → 评审 → 终审
  ↓ 完成
成稿 (Asset)         进入资产库、可被引用、可派生变体的内容
```

### 2.2 创意与选题的关系

| 概念 | 来源 | 是否承诺 | 后端落点 | 用户动作 |
|---|---|---|---|---|
| 创意 / 角度 | 从自己的资产里挖出的写法、切面、组合 | 否 | `creative_ideas` | 采纳为候选、拒绝、编辑 |
| 候选选题 | 事件调研或创意提升 | 否 | `topics(status=CANDIDATE/RECOMMENDED)` | 判断、补调研、拒绝 |
| 选题 | 人确认的命题 | 是 | `topics(status=SELECTED)` | 进入作品 |
| 作品 | 选题的生产实例 | 是 | `editorial_runs` | 推进阶段、终审 |
| 成稿 | 作品完成后的内容 | 是 | `contents` / `assets` | 引用、派生、导出 |

一句话：**创意是“可以怎么写”，选题是“决定写什么”，作品是“正在怎么写”，成稿是“写完了什么”。**

### 2.2.1 线索与选题的硬边界

这是本方案里最容易混淆、也最容易做错的一处：

| 对象 | 后端表 | 何时存在 | 能否直接写 |
|---|---|---|---|
| 线索 | `external_events` | 外部事件/RSS/用户方向被发现时 | 不能 |
| 规则占位 | `topics`（`seed_task_id=null`、`brief=null`） | 旧 `topics/recommend` 为未调研事件插入的行 | 不能，且不应出现在选题池 |
| 候选选题 | `topics`（有 `seed_event_id` / `brief` / thesis） | 调研展开后 | 不能，等判断 |
| 选题 | `topics(status=SELECTED)` | 人选定后 | 能，进入作品 |

硬规则：

- `external_events` 只出现在“发现”，不进入“选题”。
- `topics/recommend` 建立的、只有 `primary_event_id` 没有 `brief` 的行，是**线索占位**，不是选题；新前端必须过滤掉。
- 一条线索可以展开多条候选选题：`seed_event_id` 表示来源，允许多条；`primary_event_id` 表示深入后确定的主证据，唯一。
- 选题池只接受 `seed_task_id`、`brief.stage`、`brief.thesis` 或舆论结论至少有一项的 topic。

这条边界不靠文案维持，靠前端过滤与后端后续接口共同维持。

---

### 2.3 唯一生产管线

```text
选题 SELECTED
  → POST /topics/{id}/select (enqueue_chain=false)
  → POST /editorial/runs (topic_id)
  → research: deepen_topic
  → draft: write_content
  → review: review_content
  → revise: rewrite_content（最多 2 轮）
  → human: 人工通过 / 驳回
  → done: contents.status 进入可引用状态
```

旧链路 `topics/{id}/chain` 的 `deepen → write → review` 保留给兼容和历史数据，但**新前端不再把它作为主流程**。否则同一篇稿会被两条队列同时推进。

本次已在后端增加 `TopicSelect.enqueue_chain` 开关（默认 true，兼容旧客户端）；新桌面端传 `false`，由 editorial run 接管后续。

---

## 3. 目标工作流

### 3.1 主路径

```text
① 发现
   热点 / RSS / 手动方向
   ↓ 点“调研这条线索”
② 候选
   生成 N 条候选选题，带来源、立场、初步命题
   ↓ 人判断
③ 选定
   写一条决策记录；同一动作创建作品
   ↓ 自动进入
④ 作品
   研究 → 写作 → 评审 → 终审
   ↓ 完成
⑤ 成稿
   进入资产库；可导出、派生变体、被问答引用
```

### 3.2 状态语言

用户界面不再直接显示 `CANDIDATE`、`AWAITING_SELECTION`、`WAITING_HUMAN` 这类内部状态。统一映射为：

| 内部状态 | 界面文案 | 下一步 |
|---|---|---|
| 无 brief 的 CANDIDATE | 待调研 | 先做调研 |
| brief.stage=EXPANDED | 调研完成 | 判断这条 |
| opinion=GROUNDED/WEAK | 可判断 | 选定并开始创作 |
| SELECTED，无 run | 待开始创作 | 开始创作 |
| run.stage=research | 调研中 | 等待 / 查看进度 |
| run.stage=draft | 写作中 | 等待 / 查看初稿 |
| run.stage=review/revise | 评审中 / 修订中 | 等待 / 查看问题 |
| run.stage=human | 待终审 | 看稿、通过或驳回 |
| run.status=PASSED | 已完稿 | 查看成稿 |
| REJECTED | 已放弃 | 查看原因 |

### 3.3 完成回执

每次作品完成后，必须留下一个可回看的回执，而不是只弹 toast：

```text
已完成
《标题》
选题 → 研究 → 写作 → 评审 → 终审
成稿 v3 · 3,842 字 · 2 轮修订 · ¥2.14
[打开成稿] [导出 Markdown] [回到作品列表]
```

回执数据来自 `editorial_runs` + `contents`，显示在作品详情顶部和“今天”的“最近完成”区。

---

### 3.4 中断与重新开始

中断是作品级操作，不是选题级操作：

- 选题页提供入口，但调用的是作品接口；
- 中断会取消 active tasks（PENDING/READY/RUNNING/WAITING/RETRYING）；
- editorial run 进入 `CANCELLED`，已生成正文保留；
- 选题保持 `SELECTED`，不会退回候选池；
- 用户可以从同一选题重新开一条作品（`POST /works/{id}/restart`）。

这样区分两种意图：**中断 = 暂时停下，仍要写；放弃 = 退回选题池并写拒绝原因。**

---

### 3.5 事件型选题的锚定规则

不是每段都必须引用，但事件型选题必须与原始线索发生关系：

- 写作 prompt 必须带上原线索：标题、摘要、发布时间、原文。
- 正文至少要回应线索中的主体、时间或具体事实之一。
- 不能把事件型选题写成与线索无关的泛论。
- 作品页要显示“原线索”，让终审能看到这篇为什么现在写。

当前已接通：`seed_event_id → source_lead → writer prompt → 作品页原线索卡`。  
仍缺：G6/G7 对“原线索是否被回应”的机检门禁。

---

## 4. 信息架构与页面改造

### 4.1 一级导航

| 顺序 | 页面 | 回答的问题 | 路由 |
|---:|---|---|---|
| 1 | 今天 | 我现在该动哪一件？ | `/` |
| 2 | 发现 | 外面在发生什么？ | `/discover` |
| 3 | 选题 | 这件事值不值得写？ | `/topics` |
| 4 | 创作 | 这一篇写到哪了？ | `/work` |
| 5 | 资产 | 我有什么、能引用什么？ | `/library` |

二级工具（侧栏下部，不抢一级注意力）：

- 问答 `/ask`
- 助手 `/agent`
- 记忆 `/memory`
- 运营 `/operations`
- 设置 `/settings`

### 4.2 页面处置表

| 现有页面 | 处置 | 新归属 | 理由 |
|---|---|---|---|
| `HomeView` | 重写 | 今天 | 从“数据摘要”改成“下一步行动” |
| `InsightView` 热点 tab | 拆出并重写 | 发现 | 热点是线索，不是选题 |
| `InsightView` 画像/观点 tab | 保留为二级能力 | 发现 → 写作资格 | 画像影响判断，不是主流程 |
| `TopicsView` | 重写 | 选题 | 候选、进行中、已完成分开；选定即创建作品 |
| `EditorialView` | 下线 | 创作 | 不再让用户手动“开始流程” |
| `StudioView` 主流程 | 下线/收进“角度实验室” | 创作 | 创意不再冒充选题和阶段 |
| `LibraryView` | 保留并减负 | 资产 | 素材、成稿、知识、回收站分 tab |
| `KnowledgeView` | 并入资产 | 资产 → 知识 | 避免两个“库” |
| `AskView` | 保留为工具 | 问答 | 不占一级导航 |
| `AgentView` | 保留为工具 | 助手 | 保留 SSE 能力，作为全局助手入口 |
| `MemoryView` | 保留为工具 | 记忆 | 低频 |
| `OperationsView` | 保留为管理工具 | 运营 | 战略、RSS、审核、决策 |
| `ReviseView` | 收进内容详情 | 资产 → 对话修订 | 不再独立成页 |

### 4.3 页面骨架

```text
今天
  四个计数：新线索 / 待判断 / 进行中 / 最近完成
  主区：正在推进的作品（最多 3 条，带下一步）
  次区：等你判断的选题（最多 3 条）
  边栏：新线索、最近完成

发现
  顶部：热点线索 / 匹配线索 / 写作资格（写作资格是上下文，不是 tab）
  热点线索：来源、时效、资产匹配、是否已出题
  匹配线索：原选题池里的“待调研”，按战略/资产/风格评分
  调研中：SSE/轮询进度 + 已检索材料数 + 已抽立场数
  已有选题：显示“查看已有选题”

选题
  Tabs：待判断 / 进行中 / 已完成 / 已放弃
  列表：标题、来源、一句话命题、证据数、状态、下一步
  详情：命题、为什么是现在、写给谁、凭什么、缺口
  主按钮：选定并开始创作（原子动作）

创作
  列表：进行中 / 待终审 / 已完成
  详情：4 段 stepper + 单一主按钮 + 正文/门禁 + 右侧依据栏
  终审：通过 / 驳回并写原因
  完成：完成回执 + 成稿链接

资产
  Tabs：素材 / 成稿 / 知识 / 回收站
  详情：正文、版本、来源、引用关系、变体、对话修订
```

---

## 5. UI 框架与设计系统

### 5.1 选型

保持现有“编辑部工作台”视觉：暖纸面、墨色骨架、朱红强调、1px 边界、桌面密度。

推荐技术栈：

| 层 | 选型 | 用途 |
|---|---|---|
| 组件框架 | **Naive UI** | 表格、表单、弹窗、抽屉、下拉、Tabs、Tree、Timeline、虚拟列表 |
| 基础交互 | **VueUse** | 防抖、快捷键、媒体查询、剪贴板、窗口尺寸 |
| 服务端状态 | **TanStack Query for Vue** | 缓存、去重、预取、失效、乐观更新 |
| 本地状态 | **Pinia** | 会话、主题、侧栏、命令面板 |
| SSE | **@microsoft/fetch-event-source** | 支持 POST SSE、重连、Last-Event-ID |
| 正文编辑 | **CodeMirror 6** | Markdown 正文编辑、差异视图 |
| Markdown 渲染 | **markdown-it + DOMPurify** | 安全渲染正文与引用 |
| 图标 | 继续使用 **lucide-vue-next** | 保持现有图标语言 |

不引入 Element Plus / Ant Design Vue，避免两套表单与弹窗样式互相污染。Naive UI 只用于无样式争议的复杂组件；页面骨架、侧栏、编辑器排版继续使用现有 CSS token。

### 5.2 主题映射

`desktop/src/styles/tokens.css` 继续作为唯一设计令牌来源。Naive UI 通过 `themeOverrides` 映射：

```ts
const themeOverrides = {
  common: {
    primaryColor: 'var(--accent)',
    primaryColorHover: 'var(--accent-hover)',
    bodyColor: 'var(--surface)',
    cardColor: 'var(--surface)',
    textColorBase: 'var(--ink)',
    textColor2: 'var(--ink-2)',
    borderColor: 'var(--line)',
    borderRadius: '8px',
    fontFamily: 'var(--font-ui)',
    fontSize: '13.5px',
  },
}
```

约束：

- 不使用 Naive UI 的 Layout / Menu 重建外壳。
- 所有业务组件优先使用 token，不写新的十六进制颜色。
- 弹窗、抽屉、表格的圆角、边界、阴影必须与现有 token 对齐。
- 表单错误必须落到字段旁，不用 toast 代替。

### 5.3 组件拆分

`StudioView.vue` 不再继续加功能，按职责拆成：

```text
views/
  DiscoverView.vue
  TopicBoardView.vue
  WorkbenchView.vue
  WorkListView.vue
  LibraryView.vue
components/
  workflow/WorkflowStrip.vue
  workflow/WorkStageRail.vue
  workflow/WorkReceipt.vue
  topic/TopicRow.vue
  topic/TopicFacts.vue
  topic/ReadinessPanel.vue
  work/WorkHeader.vue
  work/WorkStageContent.vue
  work/WorkEvidenceAside.vue
  work/HumanReviewPanel.vue
  lead/LeadCard.vue
  lead/ResearchProgress.vue
```

目标：单文件不超过 600 行；页面只做数据编排，复杂区块变成可测试组件。

---

## 6. SSE 流式输出设计

### 6.1 现状

- 只有 Agent 对话有 SSE：`POST /agent/conversations/{id}/messages/stream`。
- 该 SSE 输出的是 `intent → tool → tool_result → answer → done`，不是 token 级增量。
- 研究、写作、评审、ASK 仍然是轮询。

### 6.2 目标事件协议

所有长任务统一使用 SSE，事件格式：

```text
id: 42
event: run.stage
data: {"run_id":"...","stage":"draft","status":"RUNNING","label":"写作","at":"..."}
```

事件类型：

| event | 含义 | 前端动作 |
|---|---|---|
| `snapshot` | 连接后的完整状态 | 替换本地 run/work 快照 |
| `stage` | 阶段变化 | 更新 stepper 和主按钮 |
| `task` | 任务状态变化 | 更新进度、失败原因、重试入口 |
| `token` | 文本增量 | 追加到正文/问答气泡 |
| `gate` | 门禁结果 | 更新发现项和阻塞原因 |
| `message` | 一条完整消息 | 落库后替换流式草稿 |
| `done` | 结束 | 关闭连接，刷新 work 与 content |
| `error` | 错误 | 显示可恢复错误与重试 |
| `heartbeat` | 心跳 | 保活，不更新 UI |

### 6.3 需要的端点

P0：

- `GET /api/v1/workspaces/{ws}/works/{work_id}/events`
- `GET /api/v1/workspaces/{ws}/tasks/{task_id}/events`

P1：

- `POST /api/v1/workspaces/{ws}/ask/conversations/{id}/messages/stream`
- `GET /api/v1/workspaces/{ws}/creative/sessions/{id}/events`

### 6.4 后端实现建议

现有 Redis 已具备条件，建议用 **Redis Streams**：

```text
key: xing:events:ws:{workspace_id}:run:{run_id}
XADD stage/task/token/gate/done
TTL: 24h
```

SSE 端点流程：

1. 鉴权并校验工作区。
2. 从数据库构造 `snapshot` 并发送。
3. 用 `XREAD BLOCK` 从 `last_event_id` 之后读取增量。
4. 客户端断开后停止读取；不把连接生命周期绑定到任务。
5. 每 15 秒发送 `heartbeat`。

降级：SSE 连续 3 次失败后，前端改为 3 秒轮询 `GET /works/{id}`，并在界面标注“实时连接中断，正在轮询”。

### 6.5 文本流式的前置条件

当前 LLM 客户端没有 token 流式接口。要支持真正的“边写边出”，需要：

- provider 层增加 `stream()` 或 `stream_chat()`。
- writer/rewriter 在生成时发布 `token` 事件。
- 事件中带 `content_id`、`version`、`seq`，前端按 seq 去重。
- 失败时保留已生成的部分，并标记 `PARTIAL`，不能静默丢弃。

如果短期不做 token 级流式，至少先做**阶段级 SSE**：用户能看到“检索完成、抽了 12 条立场、开始写作”，这已经能消除大部分等待焦虑。

---

## 7. 数据层与请求策略

### 7.1 Query Key 约定

```ts
['overview', ws]
['leads', ws, filters]
['topics', ws, filters]
['topic', ws, id]
['works', ws, filters]
['work', ws, id]
['work-events', ws, id]
['content', ws, id]
['activity', ws, day]
['profile', ws]
['opinion', ws]
```

### 7.2 缓存策略

| 数据 | staleTime | 说明 |
|---|---:|---|
| 工作区概览 | 15s | 首页主数据 |
| 线索列表 | 30s | 热点变化不快 |
| 选题列表 | 15s | 判断后立即失效 |
| 作品详情 | 5s | 活跃 run 由 SSE 更新 |
| 资产列表 | 30s | 搜索/筛选时 `keepPreviousData` |
| 画像/观点 | 5min | 低频 |

### 7.3 请求预算

| 页面 | 当前 | 目标 |
|---|---:|---:|
| 今天 | 7 个并行请求，含 100 资产 / 200 观点 | 1 个 overview；最多 2 个补充 |
| 发现 | 热点 + 画像 + 观点 + 风格 = 4 | 1 个 leads + 1 个 profile（按 tab 懒加载） |
| 选题 | topics + recommend + chain + readiness + strategy | 1 个 candidates；详情 1 个 |
| 创作列表 | runs + topics + N 次 getTopic | 1 个 works |
| 作品详情 | run + topic + content + tasks | 1 个 work aggregate + 1 个 SSE |
| 资产详情 | asset + versions + tags + variants | 1 个 asset detail aggregate |

### 7.4 乐观更新

- 选定选题：立即把行状态改为“正在创建作品”，失败回滚。
- 拒绝选题：立即移出待判断列表，失败回滚。
- 通过/驳回终审：立即显示“已提交”，等 SSE 确认最终状态。
- 删除/归档：先移出列表，失败恢复。

---

## 8. 性能目标与验收

“提升 100%”按工程口径定义为：**关键路径时延降低 50%（新旧对比）**，不是主观感觉。

### 8.1 指标

| 指标 | 目标 | 测量方式 |
|---|---:|---|
| 首屏可操作时间 P75 | ≤1.2s | Playwright + Performance API |
| 首屏可操作时间 P95 | ≤2.0s | 同上 |
| 路由切换（缓存命中） | ≤150ms | 自定义 mark |
| 路由切换（冷加载） | ≤400ms | 同上 |
| 点击反馈 | ≤100ms | 乐观更新 + RAF |
| SSE 首个事件 | ≤500ms | 服务端时间戳 |
| SSE 阶段更新 | ≤1s | 事件时间差 |
| 首页网络请求数 | ≤2 | DevTools / 代理日志 |
| 作品详情首包 | ≤2 请求 | 同上 |
| 初始 JS（gzip） | ≤220KB | Vite build report |
| 单路由 chunk（gzip） | ≤120KB | 同上 |

### 8.2 基线采集

重构前必须先跑一次基线，否则“提升 100%”无法验收：

- Lighthouse：桌面模式，冷启动，3 次取中位数。
- Playwright：记录 `navigationStart → first actionable`、`route click → content visible`。
- 后端：统计 `/overview` 替代前的 7 个接口 p50/p95。
- 网络：记录首屏请求数与总字节。

基线结果写入 `desktop/docs/PERF_BASELINE.md`，重构后写 `PERF_RESULT.md`。

### 8.3 验收公式

```text
时延改善率 = (旧 p95 - 新 p95) / 旧 p95
目标：≥ 50%（即“提升 100%”）
```

任何一项不达标，不允许用“感觉更快了”结项。

---

## 9. 后端 API 统筹

### 9.1 全量清单

见 `API_INVENTORY.md`：

- 242 个端点
- 33 个业务模块
- 现有 SSE：Agent 对话、作品阶段流

### 9.2 新前端真正需要的核心域

| 域 | 使用方式 | 备注 |
|---|---|---|
| `auth` / `workspaces` | 登录、工作区 | 保持不变 |
| `activity` | 今天、完成回执 | 已有 `today` 聚合 |
| `hot_topics` / `events` | 发现 | 需要补“是否已出题” |
| `topics` | 候选、选定、拒绝 | 需要补派生字段与原子启动作品 |
| `editorial` | 作品主流程 | 唯一生产管线 |
| `contents` / `assets` | 成稿、正文、版本、导出 | 同一张 `contents` 表的不同视角 |
| `creative` | 角度实验室 | 不再作为主流程 |
| `ask` / `agent` | 工具 | Ask 需要 SSE |
| `analytics` | 质量/成本 | 二级页面 |
| `strategies` / `ip_profiles` | 判断依据 | 选题上下文 |
| `tasks` / `queue` | 后台状态 | 由 SSE 替代大部分轮询 |

### 9.3 需要降级为“兼容层”的接口

- `GET /topics/{id}/chain`
- `POST /topics/{id}/chain/retry`
- `POST /article-briefs`
- `POST /article-drafts`
- `POST /creative/ideas/{id}/brief` 之后的初稿路径

保留路由，但新前端不再把它们作为主入口。历史数据仍可查看。

### 9.4 前端 API 层重构

```text
desktop/src/api/
  client.ts          # fetch 封装、错误、取消
  sse.ts             # fetch-event-source、重连、事件分发
  queryKeys.ts       # TanStack Query keys
  auth.ts
  assets.ts
  leads.ts
  topics.ts
  works.ts
  contents.ts
  ask.ts
  agent.ts
  analytics.ts
  settings.ts
  types.generated.ts # 由 OpenAPI 生成，禁止手写漂移
```

`types.generated.ts` 建议用 `openapi-typescript` 从后端 OpenAPI 生成；现有 `types.ts` 手工维护，已经在多处出现字段漂移风险。

---

## 10. 开发阶段

### Phase 0：基线、契约与壳（3 天）

- 采集性能基线。
- 确认概念模型与页面处置。
- 确定 Naive UI + TanStack Query 版本。
- 建立 `queryKeys.ts`、`sse.ts`、错误边界。
- 增加 `/discover`、`/work` 路由别名，旧路由保留重定向。

验收：旧功能不回归；基线文档完成；新路由可访问空页面。

### Phase 1：今天 + 发现（1 周）

- 重写 Home 为四步工作台。
- 新 Discover：热点线索 tab + 匹配线索 tab；写作资格收进右侧上下文。
- 线索卡显示“调研中 / 已出题 / 可调研”。
- 调研任务接入阶段 SSE（没有 SSE 时降级轮询）。

验收：从热点发起调研，完成后能跳到对应选题；首页请求数 ≤2。

### Phase 2：选题池（1.5 周）

- 新 TopicBoard：待判断 / 进行中 / 已完成 / 已放弃。
- 选题详情：命题、证据、缺口、下一步。
- “选定并开始创作”原子动作：select(enqueue_chain=false) + create run。
- 候选池统一展示 topic 与 creative idea（依赖 `candidates` 接口）。

验收：选定一次只产生一条生产任务；选题从待判断移动到进行中；刷新后位置不变。

### Phase 3：作品工作台（2 周）

- WorkList + Workbench。
- 4 段 stepper：研究、写作、评审、终审。
- 单一主按钮；失败、等待、待终审分别有明确状态。
- 终审通过/驳回；通过后生成完成回执。
- 接入 work SSE；无 SSE 时轮询。

验收：一篇稿从选题走到成稿，全程不离开作品页也能完成；刷新后状态一致。

### Phase 4：资产与旧页面收口（1 周）

- 资产页分 tab：素材 / 成稿 / 知识 / 回收站。
- 知识页并入资产。
- 旧 `EditorialView` 下线；`StudioView` 收进“角度实验室”。
- 旧路由重定向，删除死代码与重复组件。

验收：一级导航 5 项；无两个页面编辑同一状态；构建产物中不再包含已下线页面的入口。

### Phase 5：性能与灰度（3 天）

- 路由预取、列表虚拟化、图片/正文懒加载。
- SSE 重连与错误恢复。
- Playwright E2E、视觉回归、可访问性检查。
- 灰度开关：`frontend_v3` 按工作区开启。

验收：性能表全部达标；E2E 主路径通过；回滚只需关闭开关。

---

## 11. 测试与验收

### 11.1 E2E 主路径

1. 发现 → 调研热点 → 生成候选 → 选定 → 作品研究 → 写作 → 评审 → 终审通过 → 资产库出现成稿。
2. 资产 → 角度实验室 → 创意采纳 → 提升为选题 → 进入作品。
3. 选题被拒绝 → 进入已放弃 → 不出现作品。
4. worker 离线 → 界面显示“排队中，没有 worker 在线”，不无限转圈。
5. SSE 断线 → 自动重连 → 不重复正文、不丢阶段。
6. 刷新作品页 → 阶段、正文、门禁、完成回执与刷新前一致。
7. 同一选题重复点“选定” → 只产生一条作品。
8. 终审驳回 → 进入修订 → 最多 2 轮 → 超轮次转人工。

### 11.2 视觉回归

- 首页、发现、选题、作品、资产各 3 个状态：空、加载、完整。
- 深浅主题各一套。
- 1280×800、1440×900、1920×1080 三档窗口。

### 11.3 性能回归

- 每次 PR 跑 bundle size 检查。
- 每周跑一次 Lighthouse + Playwright 性能脚本。
- 请求数超过预算直接失败。

---

## 12. 风险与待确认

| 风险 / 决策 | 影响 | 建议 |
|---|---|---|
| 是否正式废弃选题七环后半段 | 影响旧数据、旧客户端、测试 | 保留接口，UI 只走 editorial；用开关灰度 |
| 是否把创意链完全并入候选池 | 需要 idea→topic 提升接口 | 先做“角度实验室”，不阻塞主流程 |
| 是否做 token 级流式 | 依赖 LLM provider 改造 | 先做阶段 SSE，token 流式放 P1 |
| Naive UI 与现有 CSS 的冲突 | 可能出现双主题 | 只用组件，不用布局；themeOverrides 映射 token |
| 聚合接口由谁维护 | 前端 BFF 还是后端 | 建议后端新增 `/overview`、`/works`，避免前端拼装 |
| 旧页面删除时机 | 深链失效 | 先重定向，观察两周再删除 |

---

## 13. 交付清单

本次重构完成时应交付：

- 5 个一级页面：今天、发现、选题、创作、资产。
- 1 套统一状态语言与完成回执。
- 1 条唯一生产管线：选题 → editorial run → 成稿。
- 1 套 SSE 事件协议与客户端封装。
- 1 套 TanStack Query 缓存与请求预算。
- 1 份 OpenAPI 生成的类型文件。
- 旧页面重定向与死代码清理。
- 性能基线、性能结果、E2E 报告。
- `API_GAPS.md` 中 P0 接口全部落地，或明确标注替代方案。

---

## 附录 A：需求 → 页面 → API 映射

| 需求域 | 用户问题 | 新页面 | 主要 API | 本期状态 |
|---|---|---|---|---|
| F1 资产引擎 | 我有什么、能不能引用？ | 资产 | `assets`、`contents`、`collections`、`taxonomy`、`knowledge` | 保留并减负 |
| F2 洞察引擎 | 外面在讨论什么、我配不配写？ | 发现、选题 | `hot_topics`、`events`、`topics`、`creative`、`ip_profiles` | 重写入口与概念 |
| F3 生成引擎 | 这一篇怎么写出来？ | 创作 | `editorial`、`contents`、`assets` | 收成唯一管线 |
| F4 热点追踪 | 有什么新线索？ | 发现 | `hot_topics`、`rss`、`events` | 保留，补“已出题” |
| F5 想法梳理 | 我的立场和风格是什么？ | 发现 → 写作资格 | `ip_profiles`、`voice` | 二级能力 |
| F6 托付能力 | 能不能导出、回溯、签字？ | 资产、创作 | `assets` 导出、`contents` 版本/审批、`activity` | 部分完成 |
| F7 查询资产化 | 问过的答案能不能留下？ | 问答 | `ask`、`conversations`、`analytics` | 工具化 |
| 认证与工作区 | 我是谁、在哪个工作区？ | 设置、登录 | `auth`、`workspaces`、`members` | 保持 |
| 运营与治理 | 战略、RSS、审核、决策在哪？ | 运营 | `strategies`、`rss`、`decisions`、`skills` | 二级工具 |

### A.1 不建议前端继续直接使用的“底层接口”

| 接口 | 原因 | 新前端替代 |
|---|---|---|
| `POST /tasks` 直接创建 `expand_topics` | 把任务类型泄漏给前端 | 领域接口 `POST /topics/research` |
| `GET /topics/{id}/chain` | 与 editorial run 表达重复 | `GET /works/{id}` |
| `POST /topics/{id}/chain/retry` | 会与作品重试冲突 | `POST /works/{id}/retry` |
| `POST /article-briefs` / `article-drafts` | 旧生成链 | editorial run |
| `POST /creative/ideas/{id}/brief` 后的初稿路径 | 绕开选题承诺 | 角度实验室，或 promote 后进作品 |

### A.2 页面与 API 的请求预算

| 页面 | 允许的首屏请求 | 禁止 |
|---|---:|---|
| 今天 | 1 个 overview + 1 个按需补充 | 不允许拉 100 篇资产/200 条观点 |
| 发现 | 1 个 leads + 1 个 profile（tab 按需） | 不允许同时拉画像/观点/风格 |
| 选题 | 1 个 candidates；详情 1 个 | 不允许列表逐条 readiness |
| 创作列表 | 1 个 works | 不允许 runs + N 次 getTopic |
| 作品详情 | 1 个 work aggregate + 1 个 SSE | 不允许 run/topic/content/tasks 四路拼装 |
| 资产详情 | 1 个 asset aggregate | 不允许 5 个零散请求 |

---

## 14. 一句话

**把“页面”从数据库表的投影，改成用户完成一件事的路径；把“选题”从到处出现的词，改成唯一的承诺点；把“完成”从 toast，改成可回看的回执。**
