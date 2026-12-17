# ASK → 主 Agent：改造技术方案

> 状态：待评审　｜　基线：`0050_rss_item_import_link`　｜　对照实现：`src/xing`（53 表 / 22 类任务 / 8 个 tool handler）
> 本文只描述「怎么改」。为什么改、现有工作流的断点在哪，见 `docs/architecture/as-built.md` 与 `gap-audit.md`。

---

## 0. 一页结论

| 决策 | 内容 |
|---|---|
| **不引入 Agent 框架** | 复用 `agents/runtime.py`（step 循环 + 预算预留）+ `recipes/tool_gateway.py`（schema / allowlist / 超时 / 审计），只做扩展 |
| **不引入工作流引擎** | `tasks` 已具备 `SKIP LOCKED`、租约围栏、`depends_on` DAG、`dedup_key` 唯一、`retry_count/max_retries`、`task_retries` 审计 |
| **数据模型只动 2 表 1 视图 2 约束** | 新建 `daily_digests`、`agent_actions`；活动账本用视图 `app.activity_feed`；放宽 `conversations.kind`、`tool_calls.recipe_run_id`；`agent_runs` 加 `conversation_id` |
| **写工具 = 投任务** | 工具 handler 内部调 `task_service.create_task`，返回 `TaskRef`；不在 Agent 进程内直接写库 |
| **读工具 = 调 service** | handler 签名已是 `(workspace_id, payload) -> dict` 且自开 `WorkerSession`，与现有工具完全同构 |
| **开源只引入一个** | `promptfoo`（dev 依赖，用于意图路由与引用的金标评测）。其余 9 个候选的否决理由见 §9 |

改造后的两条路径在 `tool_gateway` 处分叉，这是整个方案的核心结构：

```
用户消息 ──► POST /agent/sessions/{id}/messages  ──► 202 TaskRef
                                                      │
                                              tasks(agent_turn)
                                                      │
                                                      ▼
                                            agent_service.run_turn
                                          ┌───────────┴───────────┐
                                    读工具                    写工具
                              service(只读)              create_task(写)
                                     │                        │
                                tool_calls                tool_calls + 新任务
                                     │                        │
                                     └────► 回答/建议 ◄────────┘
```

---

## 1. 决定方案形状的六条既有事实

方案不是自由设计，而是被下面六条代码事实约束出来的。每条都对应一个「不做就会踩坑」的判断。

**① 工具层已经是 Agent 形状，缺的只是调用方**

```python
# src/xing/recipes/tool_handlers.py
ToolHandler = Callable[[UUID, dict[str, Any]], Awaitable[dict[str, Any]]]
```

handler 自己开 `WorkerSession`、自己按 `workspace_id` 过滤，`tool_gateway.call_tool` 负责 schema 校验、allowlist、超时、`tool_calls` 落库。**新增 Agent 工具 = 写一个 handler + 插一行 `tools`/`tool_versions`**，不需要新框架。

**② `tool_calls.recipe_run_id` 是 NOT NULL —— 唯一硬阻塞**

`tool_calls` 同时挂了 `run_id`（→ `agent_runs`）和 `recipe_run_id`（→ `recipe_runs`）。Agent 轮次没有 recipe run，所以这一列必须放宽为 NULL。改完之后，「这次回答调了哪些工具、各花多久」的审计**免费继承**。

**③ 应用侧与 worker 侧的身份不同，决定了写路径**

| 角色 | RLS | 租户隔离来源 |
|---|---|---|
| `xing_app`（API） | NOBYPASSRLS | `deps.workspace_db` 里 `SET LOCAL app.workspace_id` |
| `xing_worker`（队列/无 actor 系统任务） | BYPASSRLS | 每个查询显式带 `workspace_id` |
| `xing_worker_scoped`（带 actor 的业务 handler） | NOBYPASSRLS | 每事务 `SET LOCAL ROLE` + 注入租户 GUC |

所以 Agent **不能**在 API 进程里直接写业务表（要么拿不到 RLS 上下文报错，要么被迫 BYPASSRLS 变成漏洞）。写操作一律走 `tasks`，由 worker 执行。

**④ 队列能力已经超过大多数开源方案**

`begin_step` 用条件 UPDATE 原子递增 step；`_reserve_cost` 先占后花；租约带 `lease_generation` 围栏；`dedup_key` 部分唯一索引防重复生产；`task_retries` 保留每次重试的 `previous_status`。这套东西换 Temporal 是净损失。

**⑤ 预算上限天然存在**

`agent_runs` 有 `max_steps`（默认 20）、`max_cost`、`reserved_cost`，超限抛 `BudgetExceeded(NonRetryableError)`。Agent 循环不需要自己实现「花太多就停」。

**⑥ 三个约束挡住了「复用会话表」的天真做法**

```sql
-- 现状
conversations_kind_check:        kind IN ('DRAFT','REVISE','ASK')
conversation_messages_role_check: role IN ('user','assistant','system')
```

工具消息没有 `tool` 角色可用——**这是对的**。工具调用属于审计（`tool_calls`），不属于对话内容。`agent_actions`（待确认动作）可以用 `conversation_messages.kind='NOTICE'` 展示，不必改 role 约束。

---

## 2. 数据模型

### 2.1 `0051_agent_foundation.py`

```python
revision = "0051_agent_foundation"
down_revision = "0050_rss_item_import_link"
```

**a) 会话类型加 AGENT**

```sql
ALTER TABLE conversations DROP CONSTRAINT conversations_kind_check;
ALTER TABLE conversations
  ADD CONSTRAINT conversations_kind_check
  CHECK (kind IN ('DRAFT', 'REVISE', 'ASK', 'AGENT'));
```

**b) 工具审计解绑 recipe run**

```sql
ALTER TABLE tool_calls ALTER COLUMN recipe_run_id DROP NOT NULL;
-- FK 保留（ondelete CASCADE 对 NULL 无副作用），索引 idx_tool_calls_recipe_run 仍有效
```

**c) run 与会话挂钩（可追溯「这条回答是哪次 run 产生的」）**

```sql
ALTER TABLE agent_runs
  ADD COLUMN conversation_id uuid
  REFERENCES conversations(id) ON DELETE SET NULL;
CREATE INDEX idx_agent_runs_conversation
  ON agent_runs (conversation_id, started_at DESC)
  WHERE conversation_id IS NOT NULL;
```

**d) 活动账本：视图，不是表**

上一版方案建议新建 `activity_events` 并双写 11 个来源。核对完源表后否定这个做法：六张表已经含有「谁、什么时候、做了什么、结果如何」，双写只会引入不一致，且 `external_events` 在 dev 库已 8771 条，全量镜像的写入放大没有收益。

```sql
CREATE VIEW app.activity_feed
WITH (security_invoker = true)          -- 关键：继承基表 RLS，不绕过租户隔离
AS
WITH src AS (
  -- ① 任务终态：agent 最需要知道的「卡在哪」
  SELECT t.workspace_id,
         'SYSTEM'::text AS actor_type,
         CASE
           WHEN t.task_type IN ('parse_knowledge','extract_atoms','embed_knowledge','reindex_content') THEN 'knowledge'
           WHEN t.task_type IN ('mine_signals','generate_ideas') THEN 'creative'
           WHEN t.task_type IN ('write_content','review_content','rewrite_content','rewrite_segment',
                                'write_article_draft','write_article_brief') THEN 'write'
           WHEN t.task_type IN ('plan_content','expand_topics','score_topics','deepen_topic',
                                'research_topic','check_opinion') THEN 'topic'
           WHEN t.task_type IN ('collect_rss') THEN 'rss'
           WHEN t.task_type IN ('derive_profile_evidence','analyze_opinion_map') THEN 'insight'
           ELSE 'system' END AS module,
         CASE t.status WHEN 'SUCCEEDED' THEN 'COMPLETED'
                       WHEN 'FAILED'    THEN 'FAILED'
                       ELSE 'CANCELLED' END AS event_type,
         'TASK'::text AS entity_type,
         t.id AS entity_id,
         t.task_type AS title,
         CASE WHEN t.status = 'FAILED' THEN 'HIGH' ELSE 'NORMAL' END AS importance,
         COALESCE(t.completed_at, t.started_at, t.created_at) AS occurred_at,
         jsonb_build_object('status', t.status, 'retry_count', t.retry_count, 'error', t.error) AS payload
    FROM tasks t
   WHERE t.status IN ('SUCCEEDED','FAILED','CANCELLED')
     AND COALESCE(t.completed_at, t.started_at, t.created_at) > now() - interval '90 days'

  UNION ALL
  -- ② 资产事件（导入/删除/可见性变更）
  SELECT e.workspace_id,
         CASE WHEN e.actor_id IS NULL THEN 'SYSTEM' ELSE 'USER' END,
         'knowledge',
         CASE e.event_type WHEN 'CREATED' THEN 'CREATED'
                           WHEN 'DELETED' THEN 'DELETED'
                           ELSE 'UPDATED' END,
         'CONTENT', e.content_id,
         COALESCE(c.title, '资产') ,
         'NORMAL',
         e.created_at,
         e.payload
    FROM asset_events e
    LEFT JOIN contents c ON c.id = e.content_id AND c.workspace_id = e.workspace_id
   WHERE e.created_at > now() - interval '90 days'

  UNION ALL
  -- ③ 审批（待审超 3 天的判定靠它）
  SELECT a.workspace_id,
         'SYSTEM', 'write',
         CASE a.status WHEN 'APPROVED' THEN 'APPROVED'
                       WHEN 'REJECTED' THEN 'REJECTED'
                       ELSE 'REQUESTED' END,
         'APPROVAL', a.id,
         a.stage,
         CASE a.status WHEN 'PENDING' THEN 'HIGH' ELSE 'NORMAL' END,
         COALESCE(a.decided_at, a.created_at),
         jsonb_build_object('content_id', a.content_id, 'status', a.status)
    FROM approvals a
   WHERE COALESCE(a.decided_at, a.created_at) > now() - interval '90 days'

  UNION ALL
  -- ④ 创意会话（节点的 status 变化就是「信号挖完/创意出了」）
  SELECT s.workspace_id, 'SYSTEM', 'creative',
         CASE s.status WHEN 'FAILED' THEN 'FAILED' ELSE 'UPDATED' END,
         'CREATIVE_SESSION', s.id,
         COALESCE(NULLIF(s.goal, ''), '创作会话'),
         'NORMAL', s.updated_at,
         jsonb_build_object('status', s.status)
    FROM creative_sessions s
   WHERE s.updated_at > now() - interval '90 days'

  UNION ALL
  -- ⑤ 检索/问答（谁问过什么，是意图分类器的评估素材）
  SELECT q.workspace_id,
         CASE WHEN q.actor_id IS NULL THEN 'SYSTEM' ELSE 'USER' END,
         'system', 'QUERIED',
         'QUERY', q.id,
         q.intent_text,
         'LOW', q.created_at,
         jsonb_build_object('intent_kind', q.intent_kind, 'hit_count', q.hit_count,
                            'outcome', q.outcome, 'cost_usd', q.cost_usd)
    FROM query_records q
   WHERE q.created_at > now() - interval '90 days'

  UNION ALL
  -- ⑥ RSS 采集失败（源异常是「今天为什么没料」的第一嫌疑）
  SELECT r.workspace_id, 'SYSTEM', 'rss',
         CASE r.status WHEN 'SUCCEEDED' THEN 'COMPLETED' ELSE 'FAILED' END,
         'RSS_RUN', r.id,
         COALESCE(r.error_message, 'RSS 采集'),
         CASE WHEN r.status = 'SUCCEEDED' THEN 'LOW' ELSE 'HIGH' END,
         COALESCE(r.finished_at, r.started_at),
         jsonb_build_object('inserted', r.inserted_count, 'error_code', r.error_code)
    FROM rss_fetch_runs r
   WHERE COALESCE(r.finished_at, r.started_at) > now() - interval '90 days'
)
SELECT * FROM src;
```

设计取舍（写进迁移 docstring，不要只写代码）：

- **90 天硬窗口**：视图不是归档。要更长历史就落表，别在这里加分区。
- **`importance` 在 SQL 里算**，不由写入方填。理由：填的人会忘；而「失败=HIGH、待审=HIGH」是稳定规则。
- **`security_invoker = true` 必须有**：默认视图以 owner 权限执行，那等于给 `xing_app` 开了一个绕过 RLS 的后门。
- **不给 `xing_worker` 授予视图权限也不需要**：worker 走基表；视图只服务 API 侧。

### 2.2 `0052_daily_digests.py`

```sql
CREATE TABLE daily_digests (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    digest_date   date NOT NULL,
    summary       text NOT NULL,
    completed     jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{type,id,title}]
    unfinished    jsonb NOT NULL DEFAULT '[]'::jsonb,
    blocked       jsonb NOT NULL DEFAULT '[]'::jsonb,
    suggestions   jsonb NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs jsonb NOT NULL DEFAULT '[]'::jsonb,   -- 必须能点回实体
    model         text,
    cost          numeric(18,8) NOT NULL DEFAULT 0,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_daily_digests_ws_user_date UNIQUE (workspace_id, user_id, digest_date)
);
```

- 唯一约束是幂等锚点：`ensure_today()` 用 `ON CONFLICT DO NOTHING` 在 `tasks.dedup_key` 之外再加一道锁。
- `evidence_refs` 里的每个 `{type,id}` 都要在生成时**回查存在性**，否则摘要会引用被删的实体（这是「可点回」的充要条件）。
- RLS + 授权按 `0014_knowledge.py` 的模板：`app.current_workspace_id()` + `app.is_workspace_member(workspace_id)`；`xing_app` 给 S/I/U，不给 D；`xing_worker` 在 `scripts/worker_role.sql` 补 `SELECT, INSERT, UPDATE`。

### 2.3 `0053_agent_actions.py`

`approvals` 装不下这个需求：`content_id` 是 NOT NULL 且 `stage` 限定在 `CONTENT/PRODUCTION/PUBLICATION`。「重试失败任务」「删除资产」「发布」都不是内容审批。

```sql
CREATE TABLE agent_actions (
    id               uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id     uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    conversation_id  uuid REFERENCES conversations(id) ON DELETE SET NULL,
    run_id           uuid REFERENCES agent_runs(id) ON DELETE SET NULL,
    action_type      text NOT NULL,          -- task.retry / task.create / brief.create / content.publish ...
    payload          jsonb NOT NULL,
    risk_level       text NOT NULL,          -- LOW / MEDIUM / HIGH
    status           text NOT NULL DEFAULT 'PROPOSED',
    idempotency_key  text,
    approved_by      uuid REFERENCES users(id) ON DELETE SET NULL,
    approved_at      timestamptz,
    executed_task_id uuid REFERENCES tasks(id) ON DELETE SET NULL,
    error            jsonb,
    created_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT agent_actions_status_check
      CHECK (status IN ('PROPOSED','APPROVED','REJECTED','EXECUTED','FAILED')),
    CONSTRAINT agent_actions_risk_check
      CHECK (risk_level IN ('LOW','MEDIUM','HIGH'))
);

CREATE UNIQUE INDEX uq_agent_actions_idem
  ON agent_actions (workspace_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;

CREATE INDEX idx_agent_actions_pending
  ON agent_actions (workspace_id, created_at DESC)
  WHERE status = 'PROPOSED';
```

`idempotency_key` 的存在理由：模型可能在同一轮里两次提出「重试 task X」，用户连点两次批准也不该产生两个任务。key 由 `(run_id, action_type, 目标实体 id)` 哈希得到。

### 2.4 被砍掉的四张表

| 上一版建议 | 结论 | 理由 |
|---|---|---|
| `activity_events` | **砍**，改视图 | 六张源表已含全部要素；双写必然漂移 |
| `system_state_snapshots` | **砍** | 快照是查询结果，不是事实。做成 `state_service.snapshot()` + Redis 60s。需要「昨天的状态」时再说，那时应该由 digest 承担 |
| `agent_sessions` / `agent_messages` | **砍**，复用 `conversations(kind='AGENT')` + `conversation_messages` | 已有消息、指针、时间线；分两套等于以后要 union 查 |
| `agent_tool_calls` | **砍**，复用 `tool_calls` | 只差 `recipe_run_id` 一个 nullable |

每少一张表，就少一份 RLS 策略、两份角色授权、一个模型文件和一组测试。

---

## 3. 服务层

文件与公开接口（签名即契约，实现按此写）：

### 3.1 `src/xing/services/activity_service.py`

```python
@dataclass(frozen=True)
class ActivityItem:
    occurred_at: datetime
    module: str
    event_type: str
    entity_type: str
    entity_id: UUID
    title: str
    importance: str          # LOW / NORMAL / HIGH
    payload: dict[str, Any]

async def feed(
    session: AsyncSession, *, workspace_id: UUID,
    since: datetime | None = None, until: datetime | None = None,
    modules: Sequence[str] | None = None,
    min_importance: str = "LOW",
    limit: int = 50,
) -> list[ActivityItem]: ...

async def today_counts(session, *, workspace_id: UUID) -> dict[str, int]: ...
```

`feed` 只读视图，不加缓存（视图走基表索引，50 行量级不值得缓存；缓存会制造「刚做完看不到」的困惑）。

### 3.2 `src/xing/services/system_state_service.py`

```python
@dataclass(frozen=True)
class AttentionItem:
    type: str      # TASK / CONTENT / APPROVAL / RSS / CREATIVE_SESSION
    id: UUID
    reason: str
    severity: str

@dataclass(frozen=True)
class SystemState:
    active_tasks: int
    failed_tasks: int
    pending_approvals: int
    draft_contents: int
    open_creative_sessions: int
    rss_errors: int
    monthly_cost: Decimal
    active_strategy: str | None
    attention_items: list[AttentionItem]

async def snapshot(session, *, workspace_id: UUID, refresh: bool = False) -> SystemState: ...
```

- 一次往返：单条 SQL 用 CTE 出所有计数，避免 8 次 round-trip。
- 缓存 key `ws:{workspace_id}:state`，TTL 60s，`refresh=True` 时绕过（审批后立刻刷新，否则用户会看到「刚批的还在待审」）。
- **不落表**。状态是派生量，落表就要处理 TTL 与真相冲突。

`attention_items` 的规则固定为四条，不在 prompt 里让模型判断：

| 条件 | type | reason |
|---|---|---|
| `tasks.status='FAILED'` 且 `retry_count >= 2` | TASK | 连续失败 N 次 |
| `approvals.status='PENDING'` 且 `created_at < now()-3d` | APPROVAL | 待审超过 3 天 |
| `rss_sources.status='ERROR'` 或最近一次 run 失败 | RSS | 源异常 |
| `creative_sessions.status` 停在 `SIGNALS_READY/IDEAS_READY` 超 24h | CREATIVE_SESSION | 会话停在中间态 |

### 3.3 `src/xing/services/digest_service.py`

```python
async def ensure_today(session, *, workspace_id: UUID, user_id: UUID) -> UUID | None:
    """有则返回现有 digest_id；没有则用 dedup_key 幂等投 build_daily_digest。"""

async def build(session, *, workspace_id: UUID, user_id: UUID, digest_date: date) -> DigestOut:
    """worker 侧执行：读 feed + state → 模型出结构化摘要 → 校验引用 → 落表。"""

async def get(session, *, workspace_id: UUID, user_id: UUID, digest_date: date | None) -> DigestOut: ...
```

`build` 的模型输出走 `call_structured`（复用预算/回放/`llm_calls`），schema 只用四个数组 + 一句 summary，每项必须是 `{type,id}`，**id 在落库前逐条回查**——查不到就丢弃并记 `log.warning`，不让摘要变成幻觉入口。

### 3.4 `src/xing/agents/intent.py`

```python
class Intent(StrEnum):
    PROJECT_STATE = "PROJECT_STATE"      # 我今天做了什么 / 现在什么状态
    ASSET_QA = "ASSET_QA"                # 某篇讲了什么 / 对比几篇
    OPINION_COMPARE = "OPINION_COMPARE"  # 我和谁的观点差异
    NEXT_ACTION = "NEXT_ACTION"          # 下一步该做什么
    TASK_OPERATION = "TASK_OPERATION"    # 重跑/取消任务
    CONTENT_CREATION = "CONTENT_CREATION"# 写一篇/出选题
    CLARIFY = "CLARIFY"                  # 信息不足

@dataclass(frozen=True)
class Route:
    intent: Intent
    confidence: float
    tools: tuple[str, ...]     # 该意图允许的工具白名单
    allow_write: bool

async def classify(run_id: UUID, *, question: str, history: str, state: SystemState) -> Route: ...
```

**两段式路由**：便宜模型分类（`call_structured`，`max_cost` 计入同一 run）→ 每类固定工具集 + 固定 prompt 片段。这直接否掉了「一个 system prompt 承担所有路由」——那句话是对的，但必须给出替代方案，否则等于没提。

`confidence < 0.6` 直接落 `CLARIFY`，不做猜测。`CLARIFY` 的工具集为空，模型只能反问。

白名单（`Route.tools`）：

| 意图 | 工具 | 允许写 |
|---|---|---|
| PROJECT_STATE | `system.read_state` `activity.read` `task.list` `approval.list` | 否 |
| ASSET_QA | `content.search` `content.get` `knowledge.search` `content.evidence_multi` | 否 |
| OPINION_COMPARE | `content.search` `knowledge.search` `content.evidence_multi` `profile.get` | 否 |
| NEXT_ACTION | `system.read_state` `activity.read` `task.list` `approval.list` `creative.list` `analytics.cost` | 否 |
| TASK_OPERATION | `task.list` `task.retry` `task.cancel` | 是（L2 需确认） |
| CONTENT_CREATION | `content.search` `creative.list` `creative.create_session` `brief.create` `draft.create` | 是（L2 需确认） |
| CLARIFY | （空） | 否 |

### 3.5 `src/xing/services/agent_service.py`

```python
async def create_session(session, *, workspace_id, user_id, title: str | None) -> ConversationOut:
    """kind='AGENT'，复用 conversations。"""

async def send_message(session, *, workspace_id, user_id, conversation_id, content: str) -> TaskRef:
    """写 user 消息 → 投 agent_turn（dedup_key=agent_turn:{message_id}）→ 202。"""

async def run_turn(task: Task) -> None:
    """worker handler。真正的循环，见 §4。"""

async def approve_action(session, *, workspace_id, user_id, action_id) -> AgentActionOut: ...
async def reject_action(session, *, workspace_id, user_id, action_id, reason: str | None) -> AgentActionOut: ...
```

`send_message` **不在 HTTP 里跑模型**。现有 `/ask` 是同步的（`_ASK_MAX_COST = 1.0` 的单次调用，8 个 chunk 上限），所以能扛；Agent 一轮可能 3–4 次模型调用 + 5 次工具，同步会撞上游超时和网关超时。返回 `TaskRef`，前端复用现有 `waitForTask`。

---

## 4. Agent 循环

```python
# src/xing/agents/orchestrator.py —— handler("agent_turn") 的实现主体

async def run_turn(task: Task) -> None:
    goal = task.input["question"]
    run_id = await runtime.start_run(RunSpec(
        workspace_id=task.workspace_id,
        agent_name="orchestrator",
        goal=goal,
        autonomy_mode=AutonomyMode.SUGGEST,
        max_steps=4,             # 不是 20：一问一答的上限，超过多半是在打转
        max_cost=Decimal("0.50"),
    ))

    state = await system_state_service.snapshot(...)
    route = await intent.classify(run_id, question=goal, history=..., state=state)
    if route.intent is Intent.CLARIFY:
        return await _finish_with_clarify(run_id, task)

    context = await build_context(run_id, task, state, route)   # §5
    observations: list[dict] = []

    for _ in range(4):
        await runtime.begin_step(run_id)          # 条件 UPDATE，超步数即抛
        decision = await runtime.call_structured(
            run_id, AgentDecision,
            prompt=render_turn_prompt(route, context, observations),
            purpose=LlmPurpose.PLAN,
        )
        if decision.answer:
            break
        if not decision.tool_calls:
            break                                  # 空决策 = 打转，别奖励它再想一次
        for call in decision.tool_calls[:3]:        # 单步最多 3 个工具
            result = await call_tool(
                workspace_id=task.workspace_id, run_id=run_id,
                recipe_run_id=None, tool_key=call.tool_key,
                payload=call.arguments, allowlist=route.tools,
            )
            observations.append(compact(result))   # 截断到 800 字符/条

    answer = decision.answer if decision.answer else await _final_answer(run_id, route, context, observations)
    citations = await verify_citations(run_id, answer, observations)   # §6
    await runtime.finish_run(run_id, output={"answer": answer, "citations": citations,
                                            "actions": _actions_of(observations)})
    await _persist_assistant_message(task, answer, citations, run_id)
```

四条止损规则（缺一条就会变成「模型自我循环、账单上升、会话卡住」）：

1. **步数上限 4**，`begin_step` 硬约束，不是 `for` 循环里的 `if`。
2. **单步工具上限 3**，避免一次规划里塞 8 个检索。
3. **空决策即停**：没有 `answer` 也没有 `tool_calls` 时不再给一次机会。
4. **观察结果截断**：单条 800 字符、总量 6000 字符；工具返回的正文不能直接进下一轮 prompt。

`runtime` 需要扩的地方只有一处：`start_run` 现在要求 `task_id`，Agent 轮次有 task 所以可用；但 `AgentRun` 没有 `conversation_id` 参数——`0051` 加列后，在 `RunSpec` 里加 `conversation_id: UUID | None = None` 并透传即可，其余预算/replay/`llm_calls` 逻辑不动。

---

## 5. 上下文构建与预算

```python
# src/xing/agents/context.py
@dataclass(frozen=True)
class TurnContext:
    system: str        # 战略 + IP 画像摘要（固定）
    state_block: str   # state.snapshot() 压缩成 15 行
    digest_block: str  # 最近 7 天 digest.summary（只要 summary，不要数组）
    history_block: str # 最近 10 条消息（与 ASK 的 MAX_HISTORY 对齐）
    tool_block: str    # route.tools 的 name + description + 参数 schema
```

| 区块 | 字符预算 | 超限策略 |
|---|---|---|
| 固定上下文（战略 / 画像） | 1200 | 截断画像 `bio`，保留 `positioning/differentiation` |
| 状态快照 | 1000 | 只保留计数 + 前 5 条 `attention_items` |
| 近期摘要（7 天） | 1500 | 每天只留 `summary` 一句 |
| 对话历史 | 2000 | 从最早开始丢，保留最近 10 条 |
| 工具定义 | 2000 | 超了说明白名单设计错了，应当减工具而不是压缩 schema |
| 工具返回 | 6000 | 单条 800，超出按重要性丢（失败 > 成功） |

总预算 ≈ 13.7k 字符。**不把全库塞进 prompt** 这条要靠预算表落地，否则「不塞全库」只是一句口号。

---

## 6. 校验与安全

### 6.1 引用校验

回答带 `[n]` 或实体卡时，逐条校验：

| 断言类型 | 校验方式 | 失败处理 |
|---|---|---|
| 引用了某资产原句 | `content.evidence`（现有工具）做子串比对 | 删掉该引用，不删整段回答 |
| 引用了任务/审批状态 | 回查 `tasks`/`approvals` 当前状态 | 标注「状态已变化」 |
| 声称「已完成 X」 | 必须有 `executed_task_id` 或 `SUCCEEDED` 任务 | 降级为「已提交，待执行」 |

第三行是本方案里最容易被忽略的一条：Agent 说「已重试」时，任务可能还在 `PENDING`。**动词必须跟状态对齐**，否则用户会以为事情做完了。

### 6.2 权限

- 所有工具显式传 `workspace_id`，handler 内每条查询都带 `workspace_id` 条件（现有工具已是这个写法，新工具照抄）。
- 带 actor 的工具 handler 用 `WorkerSession` 时会切到 `xing_worker_scoped`（NOBYPASSRLS）；无 actor 的旧路径仍为 BYPASSRLS，因此**不允许接受任意 id 参数后直接查**——必须先按 `workspace_id` 过滤，再按 id 查。这条要保留在 `tool_handlers.py` 的模块 docstring。
- 新工具进 `tools` 表时必须带 `side_effect` / `risk_level`，见 §7。

### 6.3 动作分级

| 级别 | 动作 | 策略 | 落点 |
|---|---|---|---|
| L0 | 读、摘要、分析 | 自动 | 直接执行 |
| L1 | 重试失败任务、刷新摘要、生成 `PROPOSED` 建议 | 自动 | 直接执行 |
| L2 | 生成初稿、展开选题、批量变体、创建创意会话 | 用户确认 | `agent_actions(PROPOSED)` → approve |
| L3 | 删除、发布、改权限、改战略 | 强制审批 | `approvals` + `agent_actions` 双写 |

注意 L1 的「重试失败任务」不需要新权限体系：`POST /tasks/{id}/retry` 已在跑，`retry_task` 自己处理 `retry_count` 和 `retry_aware_key`。

### 6.4 幂等与开关

- `agent_turn` 的 `dedup_key = "agent_turn:{message_id}"`：worker 重投不会产生两条回答。
- 写工具的 `idempotency_key` 见 §2.3。
- 总开关 `settings.agent_enabled`（默认 `false`，灰度按 workspace 打开）+ 每 workspace 的 `agent_daily_turn_limit`（默认 50），超限直接返回 `429` 而不是让预算兜底。

---

## 7. 工具清单

### 7.1 注册方式（三步，无框架）

1. `src/xing/recipes/tool_handlers.py` 加 `@tool_handler("xing.tools.state:read")` 函数。
2. 迁移里 `INSERT INTO tools / tool_versions`（`input_schema` 必须 `additionalProperties: false`，`timeout_ms` 显式给）。
3. `tests/test_agent_tools.py` 加一条 schema 校验 + 一条 happy path。

### 7.2 读工具

| tool_key | 复用 | 说明 |
|---|---|---|
| `xing.tools.state:read` | `system_state_service.snapshot` | 返回计数 + attention_items，不返回明细 |
| `xing.tools.activity:read` | `activity_service.feed` | `since/until/module/limit`，上限 50 |
| `xing.tools.content:search` | `content_service.list_contents` + `retrieval` | 关键词 + 可选向量 |
| `xing.tools.content:get` | 现有 `xing.tools.content:read` | 已有，复用 |
| `xing.tools.knowledge:search` | `retrieval.service.search` | 现有 `retrieval:search` 已覆盖，只是入参扩展 `kinds` |
| `xing.tools.task:list` | `task_service.list_tasks` | 必须支持 `status` 过滤，否则 agent 会拉 200 条 |
| `xing.tools.approval:list` | `content_service.list_contents(pending=True)` | 或直接查 `approvals`，二选一，别两个都做 |
| `xing.tools.creative:list` | `creative_service.list_sessions` | 含 `status`，让 agent 能看出「停在哪」 |
| `xing.tools.profile:get` | `ip_profile_service.get_current` | 返回摘要，不返回全文 |
| `xing.tools.strategy:get` | `strategy_service.get_active_strategy` | 同上 |
| `xing.tools.analytics:cost` | `analytics_service.cost_stats` | 默认本月，可传 `start/end` |

### 7.3 写工具（全部 = 投任务）

| tool_key | 实现 | 风险 | 审批 |
|---|---|---|---|
| `xing.tools.task:retry` | `task_service.retry_task` | LOW | 否（L1） |
| `xing.tools.task:cancel` | `task_service.cancel_task` | MEDIUM | 是 |
| `xing.tools.task:create` | `task_service.create_task`（白名单 task_type） | MEDIUM | 视类型 |
| `xing.tools.creative:create_session` | `creative_service.create_session` + `enqueue_mining` | MEDIUM | 是 |
| `xing.tools.brief:create` | `article_brief_service` 入队 | MEDIUM | 是 |
| `xing.tools.draft:create` | `conversation_service.enqueue_draft` / `article_draft_service` | MEDIUM | 是 |
| `xing.tools.approval:request` | `content_service` 的审批路径 | LOW | 否 |

`task:create` 必须有 `task_type` 白名单（只允许 `collect_rss`/`reindex_content`/`deepen_topic` 这类幂等且低副作用的类型），否则等于给模型一个「执行任意任务」的入口。这条要写成代码常量，不是 prompt 里的请求。

---

## 8. API 契约

```
POST   /workspaces/{ws}/agent/sessions                       201 ConversationOut
GET    /workspaces/{ws}/agent/sessions                       200 list
GET    /workspaces/{ws}/agent/sessions/{id}                  200 ConversationDetail(含消息)
POST   /workspaces/{ws}/agent/sessions/{id}/messages         202 TaskRef
GET    /workspaces/{ws}/agent/state                          200 SystemState
GET    /workspaces/{ws}/activity/today                       200 list[ActivityItem]
GET    /workspaces/{ws}/daily-digest?date=YYYY-MM-DD         200 DigestOut
GET    /workspaces/{ws}/agent/actions?status=PROPOSED        200 list
POST   /workspaces/{ws}/agent/actions/{id}/approve           200 AgentActionOut
POST   /workspaces/{ws}/agent/actions/{id}/reject            200 AgentActionOut
```

要点：

- 全部新前缀，**不改 `/ask`**（现有 147/189 接口覆盖不能动）。成熟后让 `/ask` 路由到 Agent 的只读模式，是独立 PR。
- `messages` 返回 `TaskRef` 而非答案，与 `briefs`/`drafts` 一致；前端 `waitForTask` 后重新拉会话详情拿回答。
- `state` 与 `activity/today` 需要 `ContentRead` 权限即可（读），`actions/approve` 需要 `ContentWrite`。
- 错误沿用 `core/errors.py` 的 `ApiError`：`AGENT_DISABLED`（403）、`AGENT_TURN_LIMIT`（429）、`ACTION_NOT_PENDING`（409）。

---

## 9. 开源选型

结论先说：**这套代码的缺口不在「编排」，在「契约」。** 引入任何一个 Agent 框架，都会把已有的预算、审计、租约、RLS 变成它内部的黑盒，净收益为负。唯一值得引入的是评测工具。

| 项目 | 能解决什么 | 结论 | 理由 |
|---|---|---|---|
| **LangGraph** | 图状态机、checkpoint、human-in-loop | **否** | 状态会与 `tasks.depends_on` + `agent_runs.status` 形成三套真相；图在编译期固定，而意图路由需要运行期决定分支；checkpoint 落 Postgres 又是一套表 |
| **Pydantic AI** | 类型化工具、依赖注入、结构化输出 | **否**（借模式） | 自带 provider 层，会绕过 `_reserve_cost` / `llm_calls` / replay；现有 `call_structured` 已解决 JSON 修复与引文兜底，换掉是重写不是升级 |
| **OpenAI Agents SDK** | handoffs、guardrails、tracing | **否** | tracing 与 `traces`/`tool_calls` 重叠；handoffs 对应「多专家」范式，本项目是单主 Agent + 确定性工具 |
| **CrewAI / AutoGen** | 多角色协作 | **否** | 角色扮演范式的输出不可判定；与「机检闸门把模型裁量压到最小」的设计哲学相反 |
| **Temporal** | 持久化定时器、无限重试、版本化工作流 | **否** | 要替换 `worker`，而现有队列带 `lease_generation` 围栏与 DAG 提升；每日摘用一个 maintenance tick 就够 |
| **Hatchet / pgqueuer / procrastinate** | Postgres 队列 | **否** | 队列层已实现且更强（DAG、预算、retry 审计）；替换是倒退 |
| **LiteLLM** | 统一供应商网关、成本、限流 | **暂缓** | 现在只有一家供应商，`pricing.py` + `llm_calls` 已覆盖成本。等接第二家或需要团队级限流时，以**网关进程**方式接入，不改代码 |
| **Langfuse** | trace UI、prompt 版本、人工标注 | **暂缓** | `traces`/`retrieval_traces`/`tool_calls` 已有结构化数据；真要做 prompt 版本管理时再评估，届时是「导出到 Langfuse」而非「迁移到 Langfuse」 |
| **promptfoo** | 声明式评测、CI、红队 | **采用（dev-only）** | 40 条金标问句 → 断言 intent / 首个工具 / 是否拒答 / 引用数；纯 YAML，不碰运行时代码。这是唯一能把「改 prompt」变成可回归动作的东西 |
| **Ragas** | faithfulness / context precision | **暂缓** | 指标依赖 judge 模型，与自有 `factcheck` 重叠且更贵；等有 50+ 真实问答对再评估 |
| **MCP Python SDK** | 把工具暴露为 MCP server | **可选（P4）** | 工具注册表已有 JSON Schema，可 1:1 映射；独立进程，不侵入运行时。价值是桌面端/外部客户端复用同一套工具 |
| **DSPy** | prompt 自动优化 | **否** | 优化收益小于「把工具契约写清楚」的收益；编译期缓存会让行为不可复现 |

`promptfoo` 的落地形态（`evals/` 目录，不进 `src/`）：

```yaml
# evals/router.yaml
prompts: [file://prompts/router.txt]
providers: [openai:gpt-4.1-mini]
tests:
  - vars: {question: "我今天做了什么"}
    assert:
      - type: is-json
      - type: javascript
        value: JSON.parse(output).intent === 'PROJECT_STATE'
  - vars: {question: "把昨天失败的那篇重跑一下"}
    assert:
      - type: javascript
        value: JSON.parse(output).intent === 'TASK_OPERATION'
  - vars: {question: "帮我写点东西"}
    assert:
      - type: javascript
        value: JSON.parse(output).intent === 'CLARIFY'
```

首版 40 条，覆盖 7 个意图 × 5–6 条，其中至少 8 条是「必须落 CLARIFY」的模糊问句。分类器改一次 prompt 就跑一次，准确率低于 85% 不允许合入。

---

## 10. 落地切片

五个 PR，每个都能独立上线、独立回滚。**顺序不能换**：先有「感知」，才谈「判断」，最后才是「动手」。

### P1 — 感知基座（无模型调用）

| 项 | 内容 |
|---|---|
| 迁移 | `0051_agent_foundation`（kind 约束、`recipe_run_id` 可空、`agent_runs.conversation_id`、`activity_feed` 视图） |
| 代码 | `activity_service`、`system_state_service`、`api/v1/creation/agent.py`（state + activity 两个只读端点） |
| 测试 | 视图排序/过滤/`security_invoker` 生效（用 `xing_app` 连接跑，断言跨租户查不到）；`snapshot` 计数与直接 SQL 一致 |
| 验收 | `GET /agent/state` 返回的 `failed_tasks` 与 `GET /tasks?status=FAILED` 数量一致；`/activity/today` 能覆盖最近 24h 的导入、失败、审批 |
| 回滚 | 纯新增，删视图与两个端点即可 |

### P2 — 每日摘要（单次模型调用）

| 项 | 内容 |
|---|---|
| 迁移 | `0052_daily_digests` |
| 代码 | `digest_service`、`worker/main.py` 加 `last_digest_tick`（复用 RSS tick 模式）、`GET /daily-digest` |
| 测试 | `ensure_today` 并发两次只产生一个任务（`dedup_key` 生效）；`build` 对不存在的 `entity_id` 丢弃并告警 |
| 验收 | 触发一次后能看到「完成/未完成/阻塞/建议」四段，每条可点回实体；重跑同一天不产生第二行 |
| 回滚 | 停 tick，表保留 |

### P3 — 只读 Agent（本轮核心）

| 项 | 内容 |
|---|---|
| 代码 | `agents/intent.py`、`agents/context.py`、`agents/orchestrator.py`、`agent_service`（session/send_message/run_turn）、6 个读工具、`POST /agent/sessions/*` |
| 测试 | `StubProvider` 驱动完整一轮：分类 → 取数 → 回答；工具越权（不在 allowlist）返回 `TOOL_NOT_ALLOWED` 且不落 `tool_calls` 成功行；`max_steps` 超限落 `FAILED` 且 `error.code=STEP_LIMIT` |
| 验收 | 20 条真实问句里，15 条回答「有依据且实体可点」；「帮我写点东西」落 `CLARIFY` 反问，不瞎猜 |
| 回滚 | `agent_enabled=false` 一键关；会话表已存在，不影响 ASK |

### P4 — 半自动行动

| 项 | 内容 |
|---|---|
| 迁移 | `0053_agent_actions` |
| 代码 | 4 个写工具、`approve/reject` 端点、`execute_agent_action` handler（或 approve 内直接投任务） |
| 测试 | 批准后 `executed_task_id` 非空；重复批准返回 409；拒绝后不产生任务 |
| 验收 | 「把失败的写作任务重跑一下」→ Agent 列出失败任务 → 提出 `PROPOSED` → 批准 → 任务真正进队列 → 活动流出现 `COMPLETED` |
| 回滚 | 写工具从 `tools` 表置 `status='DISABLED'`，端点保留 |

### P5 — 有限自治 + 评测

| 项 | 内容 |
|---|---|
| 代码 | L1 自动执行（跳过 `PROPOSED`）、`agent_daily_turn_limit`、`evals/`（promptfoo）、`scripts/dev/smoke_flow.py` 加 4 段 |
| 验收 | 低风险动作无需确认；高风险仍拦；`smoke_flow` 20/20；promptfoo 意图准确率 ≥85% |
| 回滚 | 降回 L2（一个常量） |

---

## 11. 测试清单

| 层 | 文件 | 关键断言 |
|---|---|---|
| 视图 | `tests/test_activity_feed.py` | 跨租户不可见；`occurred_at` 降序；`importance` 规则；90 天窗口外不出现 |
| 状态 | `tests/test_system_state.py` | 计数与源表一致；`attention_items` 四条规则各一例；缓存 `refresh=True` 绕过后能看到新数据 |
| 摘要 | `tests/test_digest.py` | 幂等；引用回查丢弃；`cost` 汇总进 `llm_calls` |
| 路由 | `tests/test_intent.py` | 7 类各 2 例；低置信度落 CLARIFY；白名单与意图一致 |
| 循环 | `tests/test_orchestrator.py` | 空决策即停；单步 ≤3 工具；步数上限；预算耗尽落 `BUDGET_EXCEEDED` |
| 工具 | `tests/test_agent_tools.py` | 每个工具 schema 校验 + workspace 隔离 + 越权拒绝 |
| 动作 | `tests/test_agent_actions.py` | 幂等键；重复批准 409；拒绝不投任务 |
| 端到端 | `scripts/dev/smoke_flow.py` | 新增：state → activity → digest → agent_turn（只读）四段 |

现有测试的坑要提前避：`agent_runs_task_attempt` 唯一约束在乱序执行时会冲突（单跑 32 passed，全量跑 3 failed）。新增的 `agent_turn` 会往 `agent_runs` 写更多行，**必须**在 P3 里把这个约束的测试隔离一起修掉，否则新测试会被同一个坑污染。

---

## 12. 风险登记

| 风险 | 触发条件 | 处置 |
|---|---|---|
| 视图性能退化 | `tasks` 表涨到百万级且无 `(workspace_id, completed_at)` 索引 | 先加该索引；再退化就落 `activity_events` 表（视图是起点不是终点） |
| Prompt 膨胀 | 工具白名单给了 10 个以上 | 减工具，不压缩 schema；`tool_block` 2000 字符是硬上限 |
| 意图误判 | 分类器被新问法带偏 | promptfoo 覆盖；`confidence<0.6` 落 CLARIFY；误判成本被「只读」限制住 |
| 写动作重复 | 模型同轮两次提同一动作 / 用户连点批准 | `idempotency_key` + 409 |
| 成本失控 | 一次 turn 4 步 × 3 工具 | `max_cost=0.5` 硬顶；`agent_daily_turn_limit`；成本进 `llm_calls` 可归集 |
| 审计割裂 | 想同时看「这次回答调了什么、改了什么」 | 一个 `run_id` 串起 `llm_calls` / `tool_calls` / `agent_actions` / 新投的任务——这是复用 `tool_calls` 而非新建表的直接收益 |
| 会话停在中间态 | worker 不在线 | `state.attention_items` 里显式列；不要靠用户自己发现 |

---

## 13. 明确不做

1. 不改 `/ask` 的行为与响应结构（只新增 `/agent`）。
2. 不给 Agent 应用角色（`xing_app`）的 BYPASSRLS 权限。
3. 不让工具 handler 写 SQL——一律调 service。
4. 不把 `conversation_messages.role` 扩成含 `tool`（工具调用属于 `tool_calls`）。
5. 不做「全自动发布」——L3 永远人工。
6. 不引入 Vector 之外的检索后端（现有 pgvector + `tsv` 够用）。
7. 不在 P1 之前动 Agent 循环——没有 `state`/`activity` 的 Agent 只能靠猜。

---

## 附：迁移骨架

```python
"""Agent 感知层：会话类型、工具审计解绑、活动视图。"""

revision = "0051_agent_foundation"
down_revision = "0050_rss_item_import_link"

def upgrade() -> None:
    op.execute("ALTER TABLE conversations DROP CONSTRAINT conversations_kind_check")
    op.execute(
        "ALTER TABLE conversations ADD CONSTRAINT conversations_kind_check "
        "CHECK (kind IN ('DRAFT','REVISE','ASK','AGENT'))"
    )
    op.execute("ALTER TABLE tool_calls ALTER COLUMN recipe_run_id DROP NOT NULL")
    op.add_column("agent_runs", sa.Column("conversation_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "agent_runs_conversation_id_fkey", "agent_runs", "conversations",
        ["conversation_id"], ["id"], ondelete="SET NULL",
    )
    op.execute("CREATE INDEX idx_agent_runs_conversation ON agent_runs "
               "(conversation_id, started_at DESC) WHERE conversation_id IS NOT NULL")
    op.execute(ACTIVITY_FEED_SQL)
    op.execute("GRANT SELECT ON app.activity_feed TO xing_app")

def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS app.activity_feed")
    op.drop_index("idx_agent_runs_conversation", table_name="agent_runs")
    op.drop_constraint("agent_runs_conversation_id_fkey", "agent_runs", type_="foreignkey")
    op.drop_column("agent_runs", "conversation_id")
    op.execute("UPDATE tool_calls SET recipe_run_id = NULL WHERE recipe_run_id IS NULL")  # no-op 保护
    op.execute("ALTER TABLE tool_calls ALTER COLUMN recipe_run_id SET NOT NULL")
    op.execute("ALTER TABLE conversations DROP CONSTRAINT conversations_kind_check")
    op.execute("ALTER TABLE conversations ADD CONSTRAINT conversations_kind_check "
               "CHECK (kind IN ('DRAFT','REVISE','ASK'))")
```

`down` 里把 `kind='AGENT'` 的会话先归档再回滚，否则约束加不回去——这段要写成 `UPDATE ... SET kind='ASK'` 还是拒绝回滚，取决于你希望回滚多干净；建议直接拒绝（`raise`），让回滚变成显式决策。
