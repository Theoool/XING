> **已归档**：阶段性计划/盘点文档（2026-12），内容已过期，仅作历史记录，不再维护。现行设计规范见根目录 `design.md`，现状见 `docs/architecture/as-built.md`。
>
# XING 前端改造方案 v4

> 日期：2026-12-12  
> 目标：把所有页面、配置和后端可用接口收成一套主流程，删除无效页面与重复入口

---

## 本轮已落地（2026-12-12）

- `/studio`、`/studio/:id` 已重定向到 `/discover?tab=asset`。
- 首页快捷入口、命令面板、作品页的“角度实验室”已改为“资产派生”。
- 发现页新增“资产派生”tab，直接展示创意候选与“提升为选题”。
- 后端新增：
  - `GET /creative/asset-candidates`
  - `POST /creative/ideas/{id}/promote-to-topic`
- 创意提升会写入 `topics(brief.origin=ASSET)`，保留来源资产、信号、引文和证据。
- 资产派生候选进入选题池后可走现有 `topic → editorial run` 主流程。
- 新增 `GET /recommendations?limit=10`，后端按 4/4/2 配额混合资产派生、外部匹配、热点。
- 发现页新增“为你推荐”顶部混合列表，前端不再自己拼三条线。
- 新增 `/discover/all` 阅览页：按域名折叠、来源筛选、lazy fetch、按需生成线索、保存/忽略/调研。
- 新增 `POST /events/{id}/fetch` 与 `POST /events/{id}/clues`。
- `lead_verdicts` 已增加 `kind/status`，quote 支持 title/summary/full_text 三源校验。

仍未落地：`GET /recommendations` 三线混合接口、反馈闭环、资产覆盖视图。

---

## 1. 结论先行

### 不再保留 Studio 作为独立页面

Studio 当前的价值不是“一个创作台”，而是：

```text
资产 → 原子 → 信号 → 创意
```

这条能力应该改造成发现页里的 **资产派生候选**，而不是继续作为一个与「创作」并列的旧工作台。

处理方式：

```text
/studio          → redirect /discover?tab=asset
/studio/:id      → redirect /discover?tab=asset
```

侧栏、首页快捷入口、命令面板不再出现“角度实验室”。  
发现页提供“生成资产候选 / 挖信号 / 看创意”三个动作。

### 保留五个一级入口

```text
今天 / 发现 / 选题 / 创作 / 资产
```

工具区：

```text
问答 / 助手 / 记忆 / 运营 / 设置
```

---

## 2. 页面现状与处置

| 页面 | 现状 | 处置 |
|---|---|---|
| HomeView | 已重构为四步工作台 | 保留，继续减负 |
| DiscoverView | 有热点/匹配，但资产派生未接回 | 重构成三线推荐中心 |
| TopicBoardView | 只显示已调研 topic | 保留，作为“判断池” |
| WorkbenchView | 作品流程与终审 | 保留，作为唯一生产台 |
| LibraryView | 资产、版本、变体、回收站 | 保留，合并知识页 |
| StudioView | 旧创意链、无一级入口 | **下线，能力并入发现页** |
| EditorialView | 已 redirect `/work` | 删除源码 |
| InsightView | 热点/画像/观点 | 拆分：画像/观点进发现侧栏；旧页 redirect |
| KnowledgeView | 独立知识页 | 并入资产 `tab=knowledge` |
| ReviseView | 独立对话修订页 | 收进资产详情右侧抽屉 |
| OperationsView | 战略/RSS/审核/决策 | 保留为运营工具 |
| AskView | 资产问答 | 保留工具 |
| AgentView | 助手 SSE | 保留工具 |
| MemoryView | 记忆 | 保留工具 |
| SettingsView | 配置 | 保留 |

### 路由收口

```text
/studio              → /discover?tab=asset
/studio/:id          → /discover?tab=asset
/editorial           → /work
/insight             → /discover?tab=qualification
/library/knowledge   → /library?tab=knowledge
/revise/:id          → 资产详情内打开
```

---

## 3. 发现页重构：三条供给线

发现页改成“推荐中心”，而不是“热点列表”。

```text
发现
├─ 为你推荐（混合 10 条）
├─ 资产派生（原 Studio 能力）
├─ 外部匹配（RSS/新闻/社媒 + IP/战略/brief）
├─ 热点（覆盖度 × 时效 × 社媒）
└─ 写作资格（右侧上下文：画像、战略、brief）
```

### 3.1 资产派生

按钮：

```text
[生成资产候选]  [挖信号]  [查看证据]
```

流程：

```text
资产范围
→ 原子
→ 信号
→ 创意
→ 资产候选
→ 提升为选题
```

使用接口：

```text
POST /creative/scope/preview
POST /creative/sessions
POST /creative/sessions/{id}/mine
GET  /creative/sessions/{id}/signals
POST /creative/sessions/{id}/ideas/generate
GET  /creative/sessions/{id}/ideas
POST /creative/ideas/{id}/select
POST /creative/ideas/{id}/reject
```

需要新增：

```text
GET  /workspaces/{ws}/asset-candidates
POST /creative/ideas/{id}/promote-to-topic
```

### 3.2 外部匹配

使用：

```text
GET  /leads?kind=match
GET  /leads/brief
POST /leads/judge
POST /tasks (expand_topics)
```

只展示：

```text
topic     可立项
material  可当素材
none      默认隐藏
```

### 3.3 热点

使用：

```text
GET /leads?kind=hot
```

规则：

- 默认隐藏 `none`
- 社媒最多 50%
- 同一 RSS 源最多 2 条
- 与 IP/战略无交集的只能进“纯热点”

### 3.4 混合排序

```text
资产派生 4
外部匹配 4
热点 2
```

不足时按：

```text
资产派生 → 外部匹配 → 热点
```

顺延。

---

## 4. 选题池：只做判断

选题池不再承担“找线索”。

```text
待判断 / 进行中 / 已完成 / 已放弃
```

只显示：

```text
brief.stage 存在
或 thesis 存在
或舆论检测完成
```

没有调研的 RSS 线索、资产创意都留在发现页，不进入选题池。

接口：

```text
GET  /topics
GET  /topics/{id}
GET  /topics/{id}/readiness
POST /topics/{id}/select
POST /topics/{id}/reject
```

选定后：

```text
POST /topics/{id}/select?enqueue_chain=false
POST /editorial/runs
→ /work/{run_id}
```

---

## 5. 创作页：唯一生产台

```text
/work
/work/:runId
```

只做四件事：

```text
研究 → 写作 → 评审 → 终审
```

接口：

```text
GET  /works
GET  /works/{id}
GET  /works/{id}/events
POST /works/{id}/cancel
POST /works/{id}/restart
POST /editorial/runs/{id}/advance
POST /contents/{id}/approve
POST /contents/{id}/reject
```

页面结构：

```text
顶部：作品切换 + 当前阶段 + 一个主按钮
中部：当前阶段内容（简报/正文/门禁/终审）
右侧：IP/战略依据 + 证据 + 流程事实
```

Studio 的“创意列表”不再出现在这里。

---

## 6. 资产页：内容与知识的统一入口

```text
资产
├─ 素材
├─ 成稿
├─ 知识
├─ 原子/信号覆盖
└─ 回收站
```

接口：

```text
GET  /assets
GET  /assets/{id}
GET  /assets/{id}/versions
GET  /assets/{id}/variants
GET  /assets/{id}/fact-check
POST /contents/{id}/atoms/extract
GET  /knowledge/assets
GET  /knowledge/items
GET  /assets/trash
```

“原子/信号覆盖”是新增视图：

```text
这篇资产是否已提取原子
提取了多少条
是否进入过信号挖掘
是否产生过创意
```

这能回答“为什么资产派生候选这么少”。

---

## 7. 配置页：所有推荐的输入源

### 设置 → 写作资格

```text
IP 画像
内容支柱
voice
战略
```

接口：

```text
GET/PATCH /ip-profiles
GET/POST /ip-profiles/{id}/pillars
GET/POST /strategies
POST /strategies/{id}/activate
```

### 运营 → 线索源

```text
RSS 源
采集健康
来源配额
```

接口：

```text
GET/POST /rss/sources
POST /rss/sources/{id}/collect
GET /rss/stats
```

### 运营 → 判据

```text
workspace_brief 版本
栏目 must_have / must_not
guards
```

接口：

```text
GET /leads/brief
POST /leads/judge
```

---

## 8. 后端接口分层

### 核心推荐

```text
GET  /leads
GET  /leads/brief
POST /leads/judge
GET  /creative/ideas
POST /creative/ideas/{id}/select
```

### 需要补的聚合接口

```text
GET  /recommendations?surface=discover&limit=10
GET  /asset-candidates
POST /creative/ideas/{id}/promote-to-topic
POST /recommendations/feedback
```

### 生产

```text
GET  /works
GET  /works/{id}
GET  /works/{id}/events
POST /works/{id}/cancel
POST /works/{id}/restart
```

### 资产

```text
GET  /assets
GET  /assets/{id}
POST /contents/{id}/atoms/extract
GET  /knowledge/items
```

### 工具

```text
/ask
/agent
/memory
/operations
/settings
```

---

## 9. 实施顺序

### Phase 1：清理无效入口

- `/studio` 重定向到 `/discover?tab=asset`
- 删除 SideRail / Home / CommandPalette 中的“角度实验室”
- `/editorial` 重定向 `/work`
- `/insight` 重定向 `/discover?tab=qualification`

验收：导航只剩 5 个一级入口，无孤儿页面。

### Phase 2：发现页三线

- 顶部“为你推荐”混合列表
- 资产派生 / 外部匹配 / 热点三个 tab
- 右侧写作资格与判据

验收：每条候选都有来源、分数、理由、下一步。

### Phase 3：资产派生接回

- 新增 `asset-candidates` 接口
- 新增 `promote-to-topic`
- 发现页增加“生成资产候选 / 挖信号 / 看创意”

验收：从资产能直接产生候选选题，不必进入 Studio。

### Phase 4：选题与作品收口

- 选题池只收已调研 topic
- 选定后只创建 editorial run
- 作品页承接研究/写作/评审/终审

验收：同一篇稿只存在一条生产链。

### Phase 5：反馈与学习

- 记录 impression/open/research/select/reject
- 按来源、栏目、关键词、RSS 源更新权重

---

## 10. 验收指标

| 指标 | 目标 |
|---|---:|
| 一级导航 | 5 个 |
| 孤儿页面 | 0 |
| 前 10 条人工命中率 | ≥70% |
| 资产派生占比 | ≥30% |
| 外部匹配占比 | ≥30% |
| 热点占比 | ≤20% |
| `none` 进入默认列表 | 0 |
| 同一候选 7 天重复曝光 | 0，除非状态变化 |
| Studio 独立入口 | 0 |


---

## 11. 2026-12-13 收口：多线索、源日配额、状态闭环

### 多线索

- `lead_verdicts` 增加 `clue_index`（0–2），唯一键变为
  `(workspace_id, event_id, brief_version, clue_index)`；不另建子表。
- 判定模型最多返回 3 条；每条独立校验证据。单条证据失败只丢那一条。
- 发现页卡片展示 `clue_index=0` 的主线索；阅览页展开全部 0–3 条。

### 阅览页源日配额

- 默认每域名每天 15 条，可切 10 / 15 / 20 / 不限额。
- 不删除数据：折叠区显示「另 N 条按源日配额折叠」，可单源展开。

### 发现页状态

- `NEW / SAVED / RESEARCHING / TOPIC / IGNORED` 全部接到卡片。
- `SAVED` 固定到列表最前；`IGNORED` 后端过滤。
- 状态筛选：全部 / 新线索 / 已保存 / 调研中；另有「隐藏已忽略」开关。
- 从发现页发起调研时先写 `RESEARCHING`，失败回滚 `NEW`，成功写 `TOPIC`。

### 性能

- 推荐首屏不再触发模型判定。
- 事件相关性改为目标短语子串命中，避免 3000 条事件逐条 jieba 分词。
- 实测 `GET /recommendations` 从 11.4s 降到约 2.3s；`GET /leads?kind=hot` 从 5.5s 降到约 2.2s（热缓存 1.0s）。

---

## 一句话

**Studio 不该被修好，它应该被拆掉。资产→原子→信号→创意这条高命中能力，应该成为发现页的“资产派生”供给线，而不是一个没人能进去的旧工作台。**
