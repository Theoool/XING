# 记忆与 Agent 架构（P0–P7）

## 1. 结论

- 主存储：PostgreSQL 18 + pgvector，不引入第二套记忆数据库或 Agent Runtime。
- 新增 3 张表：`activity_events`、`daily_digests`、`memory_items`。
- 复用：`conversations`（新增 `kind=AGENT`）、`conversation_messages`、`tool_calls`、`agent_runs`、`tasks`、`approvals`。
- 写工具 = 投任务，不同步写业务表。
- Graphiti 只作为 P7 可选投影，不进入核心依赖。

## 2. 分层

```text
L0 activity_events        追加型事实账本
L1 conversations          工作记忆
L2 daily_digests          情景摘要
L3 memory_items           带时态的语义记忆
L4 recipes / tools / tasks 程序记忆
```

读取侧：

```text
用户问题
  → agents.router.classify        7 类意图
  → services.context_service      预算化上下文
  → agents.orchestrator           多步循环
  → agents.tools.*                读直连 / 写投任务
  → 回答 + 引用
```

## 3. 数据表

### activity_events

| 字段 | 说明 |
|---|---|
| `source` | TASK / CONTENT / CREATIVE / APPROVAL / DECISION / ASK / AGENT |
| `event_type` | `task.succeeded`、`content.created` 等 |
| `importance` | 1–5，必填 |
| `dedupe_key` | `(workspace_id, dedupe_key)` 唯一 |
| `task_id` / `agent_run_id` | 软引用，不建 FK，保留历史 |

写入点：

- worker 任务终态（成功/失败）
- 内容创建、审批通过/驳回
- 创意采纳
- 决策审核
- ASK / Agent 提问

### daily_digests

`(workspace_id, user_id, digest_date)` 唯一。`highlights` 永远由事件派生，模型只写叙述摘要，避免伪造 `event_id`。

### agent_run_notes

`run_id` / `workspace_id` / `kind` / `content` / `ref_id` / `pinned` / `created_at`。

五类：`FACT` / `DECISION` / `REJECTED` / `GAP` / `INSTRUCTION`。它不是对话历史，
也不是长期记忆，而是「这次 run 做到哪」的底稿；`GAP` 自动去重，`INSTRUCTION`
由 `POST /agent/runs/{id}/interrupt` 写入并 pinned。

### memory_items

关键字段：

```text
scope USER / WORKSPACE
kind FACT / PREFERENCE / DECISION / GOAL / ENTITY / RELATION
valid_from / valid_to / superseded_by
confidence / importance
source_event_ids
embedding vector(1024)
status CANDIDATE / ACTIVE / ARCHIVED / DELETED
```

规则：

- 不物理覆盖旧事实，改口写新行并关闭旧行。
- 外部内容默认只能进 `CANDIDATE`。
- 用户删除 = 软删除 + 清空 embedding。

## 4. API

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/workspaces/{ws}/activity` | `activity:read` |
| GET | `/workspaces/{ws}/activity/today` | `activity:read` |
| GET | `/workspaces/{ws}/digests` | `digest:read` |
| GET | `/workspaces/{ws}/digests/{day}` | `digest:read` |
| POST | `/workspaces/{ws}/digests/rebuild` | `digest:read` |
| GET | `/workspaces/{ws}/memories` | `memory:read` |
| POST | `/workspaces/{ws}/memories` | `memory:write` |
| PATCH | `/workspaces/{ws}/memories/{id}` | `memory:write` |
| DELETE | `/workspaces/{ws}/memories/{id}` | `memory:write` |
| POST | `/workspaces/{ws}/memories/search` | `memory:read` |
| POST | `/workspaces/{ws}/memories/{id}/feedback` | `memory:write` |
| GET | `/workspaces/{ws}/memories/graph` | `memory:read` |
| GET | `/workspaces/{ws}/agent/conversations` | `agent:use` |
| GET | `/workspaces/{ws}/agent/conversations/{id}` | `agent:use` |
| POST | `/workspaces/{ws}/agent/conversations` | `agent:use` |
| POST | `/workspaces/{ws}/agent/conversations/{id}/messages` | `agent:use` |
| POST | `/workspaces/{ws}/agent/conversations/{id}/messages/stream` | `agent:use`（SSE） |
| GET | `/workspaces/{ws}/agent/runs/{id}` | `agent:use` |

Agent 消息 `mode`：

- `read`（默认）：只读工具。
- `act`：允许 `task.create` / `task.retry` / `task.cancel`，全部投任务。

## 5. 工具清单

读：

```text
system.read_state
activity.read
task.list
task.wait        （等任务结束，不占决策步；超时返回 partial）
approval.list
memory.recall
knowledge.search
topic.context     （一次取回选题证据包：证据 / 反方 / 缺口）
content.search
profile.get
analytics.quality
analytics.cost   （需要 analytics:cost）
```

写：

```text
task.create     （task_type 白名单）
task.retry
task.cancel
knowledge.link  （挂选题，写 PENDING 关系；人确认才 CONFIRMED）
```

工具审计写入 `tool_calls`：`run_id` + `tool_key` + `input/output/error/latency`。`recipe_run_id` / `tool_id` 可为空。

## 6. 路由与循环

`agents/router.py` 目前使用确定性关键词分类，标签：

```text
LOOKUP / STATUS / PLAN / CREATE / EDIT / REVIEW / CHITCHAT
```

`agents/orchestrator.py`：

- stub 模式走确定性计划，便于离线测试。
- 真实模型走 `runtime.call_structured` 决策，最多 6 步。
- 每次工具调用上限、结果截断、重复调用防护、引用校验都在 harness 里。
- 写工具只投任务，审批仍由 `approvals` 负责。

## 7. 迁移

```text
0051_agent_foundation
0052_activity_events
0053_daily_digests
0054_memory_items
0055_agent_tool_audit
0056_memory_rls_hardening
0057_query_record_agent_origin
```

执行：

```bash
docker compose exec -T api alembic upgrade head
docker compose exec -T api alembic check
Get-Content scripts/app_role.sql -Raw | docker compose exec -T db psql -U xing -d xing
Get-Content scripts/worker_role.sql -Raw | docker compose exec -T db psql -U xing -d xing
```

## 8. 配置

```env
DIGEST_SCHEDULER_ENABLED=true
DIGEST_SCHEDULER_INTERVAL_SECONDS=600
DIGEST_TIMEZONE=Asia/Shanghai
MEMORY_SCHEDULER_ENABLED=true
MEMORY_EXTRACT_BATCH=40
MEMORY_MIN_IMPORTANCE=2
GRAPHITI_ENABLED=false
GRAPHITI_URL=
```

## 9. 运维注意

- 无 actor 的 worker 路径仍是 `BYPASSRLS`；带 `tasks.created_by` 的后台 Agent 会切到 `NOBYPASSRLS` 的 `xing_worker_scoped` 并绑定租户上下文，无 actor 系统任务则必须显式按 `workspace_id` 查询。
- `daily_digests` 的 RLS 允许本人与 OWNER/ADMIN 读取；服务层仍按 user_id 过滤。
- `memory_items` RLS：WORKSPACE 记忆全员可读，USER 记忆仅本人可读。
- 摘要调度在 worker maintenance 协程里，每 60 秒检查一次，唯一键兜底防重复。

## 10. P7 图谱

`GET /memories/graph` 输出：

```json
{"nodes": [...], "edges": [...], "graphiti_enabled": false}
```

`services/memory_graph_service.to_graphiti_episodes()` 可把记忆节点转成 episode。接 Graphiti 的前提：

- 关系/时间线类查询占比 > 20%
- 愿意运维 Neo4j 5.x 或 FalkorDB

在此之前，图只是只读投影，不是事实源。

## 11. 任务归属

所有用户发起的任务（任务接口、写作、创意、选题、Recipe、洞察、变体、对话）都把 `created_by` 写进 `tasks`；Agent 内部拆出的子任务继承父任务的 `created_by`。后台 Agent 读用户数据时用这个字段绑定 RLS。

## 12. 已知边界

- 意图路由 v1 是关键词规则；`scripts/eval/eval_intent_router.py` 可用 `query_records` 离线评估，再决定是否换模型分类。
- SSE 已实现（`/messages/stream`），事件顺序为 `intent → tool/tool_result → answer → done`。
- 写工具白名单不含发布/第三方写接口，这些继续走审批。
- 桌面端已接线：`/agent` 助手页、`/memory` 记忆与今天页。
