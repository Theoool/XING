> **已归档**：阶段性计划/盘点文档（2026-12），内容已过期，仅作历史记录，不再维护。现行设计规范见根目录 `design.md`，现状见 `docs/architecture/as-built.md`。
>
# XING 后端缺口接口清单

> 日期：2026-12-10  
> 对应前端方案：`FRONTEND_V3_PLAN.md`  
> 判定原则：前端**不绕过领域接口直接拼任务表**；能用现有接口临时兼容的，标注“临时方案”；不能兼容的列为阻塞项。

---

## 实施进度（2026-12-11）

已经落地：

- `GET /workspaces/{workspace_id}/works` 作品列表聚合
- `GET /workspaces/{workspace_id}/works/{work_id}` 作品详情聚合
- `GET /workspaces/{workspace_id}/works/{work_id}/events` 阶段级 SSE
- `POST /workspaces/{workspace_id}/works/{work_id}/cancel` 中断作品
- `POST /workspaces/{workspace_id}/works/{work_id}/restart` 重新开始作品
- `POST /topics/{topic_id}/select` 的 `enqueue_chain=false` 开关
- `GET /creative/asset-candidates` 资产派生候选
- `POST /creative/ideas/{id}/promote-to-topic` 创意提升为选题
- `GET /recommendations` 发现页三线混合推荐
- `GET /workspaces/{workspace_id}/lead-clusters` 热点/匹配线索
- `GET /workspaces/{workspace_id}/lead-clusters/{id}` 线索详情
- `POST /workspaces/{workspace_id}/lead-clusters/{id}/research` 从线索发起调研
- `GET /workspaces/{workspace_id}/rss/hot-sources` 热榜源健康检查
- `POST /workspaces/{workspace_id}/rss/hot-sources/provision` 一键创建热榜源

仍未落地：统一候选池、创意提升为选题、原子启动作品、终审决策聚合、token 级流式。

---

## 0. 优先级定义

| 优先级 | 含义 | 处理方式 |
|---|---|---|
| P0 | 新前端主流程缺它就无法成立，或会导致重复生产 | 前端 v3 开工前必须补齐，或确认替代方案 |
| P1 | 明显影响体验与性能，但不阻塞主流程 | 可与前端并行开发 |
| P2 | 管理、协作、发布、分析类能力 | 后续版本 |

---

## 1. P0：主流程阻塞

### 1.1 工作区概览

```http
GET /api/v1/workspaces/{workspace_id}/overview
```

用途：首页“今天”一次拿齐四类事实，替代当前 7 个并行请求。

建议响应：

```json
{
  "counts": {
    "new_leads": 12,
    "pending_topics": 5,
    "active_works": 3,
    "completed_this_week": 2
  },
  "next_actions": [
    {
      "kind": "WORK",
      "id": "run_...",
      "title": "AI 功能采用率低，真正缺的是可撤销性",
      "status": "待终审",
      "action_label": "去终审",
      "href": "/work/run_..."
    }
  ],
  "pending_topics": [],
  "recent_completions": [],
  "latest_leads": []
}
```

现状替代：`assets(100) + tasks + hot-topics + creative sessions + opinion-map(200) + quality + cost`。

验收：首页首屏请求数 ≤2；p95 <200ms（PRD 首屏接口要求）。

---

### 1.2 作品列表（聚合，已落地初版）

```http
GET /api/v1/workspaces/{workspace_id}/works?status=&cursor=&limit=
```

用途：替代 `editorial/runs` + 前端逐条 `getTopic` 的 N+1。

建议响应项：

```json
{
  "id": "run_...",
  "topic_id": "...",
  "content_id": "...",
  "topic_title": "...",
  "content_title": "...",
  "stage": "review",
  "stage_label": "评审",
  "status": "RUNNING",
  "progress": 0.62,
  "next_action": "wait",
  "next_action_label": "等待评审完成",
  "blocked_reason": null,
  "worker_online": true,
  "updated_at": "..."
}
```

验收：20 条作品列表只发 1 个请求；不允许前端再按 topic_id 逐条查询。

---

### 1.3 作品详情（聚合，已落地初版）

```http
GET /api/v1/workspaces/{workspace_id}/works/{work_id}
```

用途：作品页一次拿齐 run、topic、content、gate、tasks、完成回执。

建议响应：

```json
{
  "work": {},
  "topic": {
    "id": "...",
    "title": "...",
    "thesis": "...",
    "audience": "...",
    "verdict": "GROUNDED",
    "stance_count": 6,
    "evidence_count": 9
  },
  "content": {
    "id": "...",
    "title": "...",
    "status": "DRAFT",
    "current_version_number": 2,
    "body": "..."
  },
  "gate": {},
  "tasks": [],
  "receipt": null
}
```

现状替代：`editorial/runs/{id}` + `topics/{id}` + `contents/{id}` + `tasks?...`。

---

### 1.4 作品事件流（SSE，阶段级已落地）

```http
GET /api/v1/workspaces/{workspace_id}/works/{work_id}/events
```

用途：阶段、任务、门禁、完成状态实时推送。

事件类型见主文档 §6。要求：

- 连接后先发 `snapshot`。
- 支持 `Last-Event-ID` 续传。
- 15 秒心跳。
- 断开不取消任务。

现状替代：3–5 秒轮询。

---

### 1.5 通用任务事件流（SSE）

```http
GET /api/v1/workspaces/{workspace_id}/tasks/{task_id}/events
```

用途：调研、信号挖掘、创意生成、初稿生成等任务的统一进度流。

事件至少包含：

```json
{"type":"task","task_id":"...","status":"RUNNING","stage":"检索","processed":12,"total":18}
```

现状替代：`GET /tasks/{id}` 轮询。

---

### 1.6 原子启动作品

```http
POST /api/v1/workspaces/{workspace_id}/topics/{topic_id}/start-work
```

请求：

```json
{"selected_option":"...","rationale":"...","research_mode":"TOPIC"}
```

行为：一个事务内完成

1. `topics.status = SELECTED`
2. 写 `decisions` / `decision_traces`
3. 创建 `editorial_run`
4. 排研究任务
5. 不排旧选题链的 `deepen/write/review`

返回：`{ "topic": {...}, "work": {...} }`

现状替代：`POST /topics/{id}/select` + `POST /editorial/runs` 两次调用。中途失败会留下“已选定但没有作品”的半状态。

验收：重复调用幂等；同一 topic 最多一条活跃 work。

---

### 1.7 统一候选池

```http
GET /api/v1/workspaces/{workspace_id}/candidates?source=&status=&cursor=
```

用途：把 `topics(CANDIDATE/RECOMMENDED)` 与 `creative_ideas(PROPOSED)` 合成一个列表，前端不再让用户在两套 UI 之间跳。

建议响应项：

```json
{
  "id": "topic_...",
  "kind": "TOPIC",
  "source": "EVENT",
  "title": "...",
  "thesis": "...",
  "verdict": "GROUNDED",
  "evidence_count": 9,
  "stance_count": 6,
  "next_action": "JUDGE",
  "next_action_label": "判断这条",
  "origin_label": "来自热点：监管新规"
}
```

`kind` 允许 `TOPIC | IDEA`；`source` 允许 `EVENT | DIRECTION | ASSET | HYBRID`。

现状替代：前端拼 `topics` + `creative/sessions/{id}/ideas`，但无法跨会话聚合，也无法统一排序。

---

### 1.8 创意提升为选题

```http
POST /api/v1/workspaces/{workspace_id}/creative/ideas/{idea_id}/promote
```

请求：

```json
{"title":"...","thesis":"...","audience":"...","angle":"...","rationale":"..."}
```

行为：把一条创意转成 `topics(CANDIDATE)`，保留：

- 原始创意 id
- 来源资产与引文
- 采纳/拒绝历史
- 来源会话

返回：`{ "topic": {...}, "idea": {...} }`

现状替代：没有。当前创意只能直接生成 brief，无法进入统一选题池。

验收：提升后的选题能在选题页出现，并能追溯到原创意。

---

### 1.9 选题派生字段

`TopicOut` 当前把 `brief` 作为原始 JSON 返回，前端要自己解析 `stage/thesis/opinion/stances/evidence_refs`。建议增加派生字段：

```json
{
  "thesis": "...",
  "verdict": "GROUNDED",
  "stance_count": 6,
  "evidence_count": 9,
  "research_task_id": "...",
  "next_action": "JUDGE",
  "next_action_label": "判断这条"
}
```

用途：列表无需解析 JSON，避免多处口径漂移。

---

### 1.10 热点线索的“是否已出题”

`HotTopicOut` 建议增加：

```json
{
  "topic_ids": ["..."],
  "research_task_id": "...",
  "already_researched": true,
  "last_researched_at": "..."
}
```

用途：发现页直接显示“已出题 / 调研中 / 可调研”，而不是让用户重复调研同一事件。

现状替代：前端加载全部 topics，再按 `primary_event_id` 匹配；事件多时不可靠。

---

### 1.11 终审决策接口

```http
POST /api/v1/workspaces/{workspace_id}/works/{work_id}/decision
```

请求：

```json
{"decision":"APPROVE","comment":"可以发"}
```

或：

```json
{"decision":"REJECT","comment":"第三段证据不足，按原文修正后重审"}
```

行为：一次完成

1. 写 `approvals`
2. 更新 content 状态
3. 推进/驳回 editorial run
4. 返回最新 work 与 receipt

现状替代：`POST /contents/{id}/approve` + `POST /editorial/runs/{run}/advance` 两次调用，前端需要自己保证顺序。

---

## 2. P1：体验与性能

| # | 方法 | 路径 | 用途 | 现状替代 |
|---:|---|---|---|---|
| 2.1 | `POST` | `/ask/conversations/{id}/messages/stream` | ASK 流式回答 | 无，当前同步等待 |
| 2.2 | `GET` | `/creative/sessions/{id}/events` | 信号挖掘/创意生成进度 | 轮询 task |
| 2.3 | `PATCH` | `/topics/{id}` | 编辑标题、命题、受众、角度 | 无，只能改 brief 或重跑 |
| 2.4 | `POST` | `/topics/{id}/duplicate` | 复制成新候选 | 无 |
| 2.6 | `POST` | `/works/{id}/retry` | 重试失败阶段 | 需前端拼 task 重试 |
| 2.7 | `GET` | `/works?status=&cursor=` | 作品分页 | 当前 runs 无分页 |
| 2.8 | `GET` | `/tasks?updated_since=&cursor=` | 增量任务同步 | 全量拉 20–100 条 |
| 2.9 | `GET` | `/notifications` | 完成/失败/待终审通知 | 无 |
| 2.10 | `POST` | `/hot-topics/{event_id}/dismiss` | 忽略线索 | 无 |
| 2.11 | `POST` | `/hot-topics/refresh` | 触发采集刷新 | 无，只能等外部采集器 |
| 2.12 | `GET` | `/search?q=` | 全局搜索选题/作品/资产 | 只有 knowledge search |
| 2.13 | `GET` | `/contents/{id}/diff?from=&to=` | 版本差异 | 无 |
| 2.14 | `GET` | `/works/{id}/timeline` | 完成回执、审计轨迹 | 只能拼 activity |
| 2.15 | `GET` | `/assets/{id}/relations` | 选题/作品/变体/引用关系 | 多次查询 |
| 2.16 | `GET` | `/editorial/runs?status=&cursor=` | 旧接口分页 | 固定 20 条 |

### 2.1 ASK 流式回答

当前 `POST /ask/conversations/{id}/messages` 同步返回，用户要等完整答案。

建议响应事件：

```text
event: retrieval
data: {"hit_count":8,"latency_ms":220}

event: token
data: {"text":"..."}

event: citations
data: {"items":[...]}

event: done
data: {"message_id":"..."}
```

---

## 3. P2：管理与协作

| # | 方法 | 路径 | 用途 |
|---:|---|---|---|
| 3.1 | `POST` | `/works/{id}/assign` | 指派负责人/编辑 |
| 3.2 | `GET/POST` | `/works/{id}/comments` | 稿件评论与批注 |
| 3.3 | `POST` | `/works/{id}/variants` | 从成稿派生多形态 |
| 3.4 | `GET` | `/works/{id}/performance` | 发布后的数据回流 |
| 3.5 | `POST` | `/publications` | 发布/排期 |
| 3.6 | `GET` | `/skills/{key}/runs/{id}/events` | Skill 执行流 |
| 3.7 | `POST` | `/assets/bulk-tag` | 批量打标 |
| 3.8 | `POST` | `/assets/bulk-move` | 批量移动集合 |
| 3.9 | `POST` | `/works/{id}/archive` | 归档作品 |

这些不阻塞 v3 主流程，但需要在页面预留入口，避免以后再改信息架构。

---

## 4. 字段级缺口

| 对象 | 缺字段 | 原因 |
|---|---|---|
| `EditorialRunOut` | `topic_title`、`content_title` | 作品列表必须 N+1 查标题 |
| `EditorialRunOut` | `progress`、`stage_started_at`、`worker_online` | 无法判断进度与卡住原因 |
| `EditorialRunOut` | `can_advance`、`blocked_reason` | 前端只能从 status 猜按钮 |
| `TopicOut` | `thesis`、`verdict`、`stance_count`、`evidence_count` | 前端重复解析 brief |
| `TopicOut` | `next_action`、`research_task_id` | 列表无法直接给出下一步 |
| `HotTopicOut` | `already_researched`、`topic_ids` | 发现页无法去重 |
| `TaskOut` | `progress`、`stage_label`、`heartbeat_at` | 只能显示状态，不能显示进度 |
| `ContentOut` | `word_count`、`excerpt` | 列表与完成回执要现算正文 |
| `ActivityOut` | `href`、`display_title` | 活动流无法直接跳转 |

---

## 5. 不建议继续扩展的接口

| 接口 | 原因 | 建议 |
|---|---|---|
| `GET /topics/{id}/chain` | 与 editorial run 表达同一件事 | 保留只读，UI 不再使用 |
| `POST /topics/{id}/chain/retry` | 会产生第二套排产 | 新前端禁用 |
| `POST /topics/recommend` | 把未调研事件直接插成 `CANDIDATE`，与“线索/选题分离”冲突 | 保留兼容，新前端不再调用；后续改为只返回线索或改为 `POST /topics/research` |
| `POST /article-briefs` | 旧生成链 | 仅兼容历史 |
| `POST /article-drafts` | 旧生成链 | 仅兼容历史 |
| `POST /creative/ideas/{id}/brief` 之后的初稿路径 | 绕开选题与 editorial run | 只保留在“角度实验室” |

---

## 6. 最小可开工集合

如果后端只能先做 5 件事，按这个顺序：

1. `GET /overview`
2. `GET /works` + `GET /works/{id}`
3. `POST /topics/{id}/start-work`
4. `GET /works/{id}/events`（先做阶段级 SSE，不做 token）
5. `GET /candidates` + `POST /creative/ideas/{id}/promote`

这 5 组完成后，前端 v3 的主路径即可不再依赖任何前端拼装或轮询。
