# XING 分层架构 v3

> **这份文档是结构主文档。**
> `knowledge-os-v1.md` 是审计证据（六层打分 + 问题清单），`knowledge-os-v2.md`
> 是工具面与实施计划。两者作为附录引用，不再单独作为结构依据。
>
> 本文档与前两份的最大差别：它不是"应该建成什么样"，而是**"现在已经是七层，
> 每一层叫什么、归谁、只准往哪个方向调"**。分层不需要新建，需要命名与收口。

---

## 0. 三个结论

**结论一：七层里五层已经在跑，缺的是名字和契约。**
`editorial/`（阶段与门禁）、`tasks`（持久化执行）、`agent_runs`（有界推理）、
`recipe_runs` + `tool_gateway`（版本化能力）、`services/`（领域），这五层是
已经实现并被生产使用的。它们没有文档，所以每次讨论架构都要从头猜。

**结论二：真正的缺口只有两处，都在知识子系统内部。**
K3 组织层（分区 / 标签 / 归属）与 K4 调用层（记账）— 原状态是两处都无表、
无服务、无接口，这也是"知识库不能回答『这条该不该用』"的全部原因。P1（0074）
补了分区 / 标签 / 记账，P2（0075）补了 `topic_knowledge` / `usage_events` /
`topic.context`，P5（0077）补了结构模板库与复盘回流；这两处已闭合。

**结论三：最大的结构风险不是缺层，是同一个职责有两个实现。**
已核实 5 处（§4）。它们的共同点：单个看都合理，合起来看边界消失 —
改一处不知道另一处会不会漂。这类问题不会报错，只会让"哪份是真的"变成
口头知识。

---

## 1. 全景：七层 + 两条横切

### 1.1 调用方向

```
                    REST / 桌面三工作台 / 对话
 L6 交互    ──────────────────────────────────────────
                              │
 L5 编排    editorial.control.decide  （纯函数，九动作）
            阶段: research → draft → review → revise → human → done
                              │  只投任务，不跑 handler
 L4 执行    tasks  （depends_on / dedup_key / lease / retry）
             worker: runner · queue · handlers · reaper · failures
                              │  assigned_agent
 L3 推理    agent_runs  （plan · max_steps · max_cost · reserved_cost）
             orchestrator（对话 ReAct） / agents/*（专职，被 task 调）
                              │  run_id
 L2 能力    recipe_runs  （版本化步骤 + allowlist + 输出 schema）
             tool_gateway（白名单工具 + 超时 + ToolCall 审计）
                              │
 L1 领域    services/*  （knowledge · topic · content · memory · retro …）
                              │
 L0 存储    Postgres · pgvector · 对象存储 · RLS
```

横切两条，穿透所有层：

- **A 记账**：`tool_calls` / `llm_calls` / `recipe_runs` / `agent_runs` / `tasks`
  — 每次外部调用与每次执行都有行。
- **B 权限**：RLS（workspace 隔离）+ `AutonomyMode`（SUGGEST / SEMI_AUTO / AUTO）
  + `tool_permissions` 语义。

### 1.2 七层职责表

| 层 | 名称 | 唯一职责 | 唯一入口 | 代码位置 | 状态 |
|---|---|---|---|---|---|
| L6 | 交互 | 把人的意图变成一次调用 | `api/v1/router.py` | `api/` · `desktop/` | ✅ |
| L5 | 编排 | 决定"下一步做什么"，不执行 | `editorial.control.decide` | `editorial/` | ✅ |
| L4 | 执行 | 持久化、租约、重试、并发 | `tasks` 表 + `worker/` | `worker/` | ✅ |
| L3 | 推理 | 一次有界推理，产出结构化结果 | `agents.runtime.call_model` | `agents/` | ✅ |
| L2 | 能力 | 版本化步骤 + 白名单工具 | `recipes.runtime` / `tool_gateway` | `recipes/` | ✅ |
| L1 | 领域 | 业务规则与不变量 | `services/*_service.py` | `services/` | ⚠️ 见 §4 |
| L0 | 存储 | 数据、索引、隔离 | `db/` | `models/` · `alembic/` | ✅ |
| K | 知识子系统 | 见 §5 | — | `knowledge/` `retrieval/` | ✅ K3/K4 + 模板 |

### 1.3 六条方向规则

| 编号 | 规则 | 反例（不允许） |
|---|---|---|
| **R1** | 只准向下调用。同层横向调用必须经 L1 | L2 的 tool_handler 直接 import 另一个 tool_handler |
| **R2** | L3 不得直接写业务表，只能经 L2/L1 | agent 里 `INSERT INTO topics` |
| **R3** | L5 是纯函数：无 IO、无模型、无副作用 | `editorial/control.py` 里 `await session.execute` |
| **R4** | 反向依赖只允许一种：L1 抛出，L5 捕获 | L0 知道 `AutonomyMode` 的业务含义 |
| **R5** | 横切 A 由被调用方写，不由调用方写 | orchestrator 自己 `UPDATE agent_runs SET total_cost` |
| **R6** | 同一职责只允许一个实现；并存必须在此登记 | 见 §4 |

**R6 是这份文档存在的理由。** 其余五条是现状的归纳，R6 是纪律。

---

## 2. L6 交互层

**职责**：把 HTTP / 对话 / 桌面操作翻译成一次领域调用。**不含业务判断。**

- 现有：`api/v1/` 37 个路由文件；`desktop/src/views/` 三个面向
  （Agent 工作台 / 编辑部 / 资源与知识）。
- 允许：调 L5、调 L1 的读接口、投 L4 任务。
- 禁止：拼 SQL、调 L3 的 agent 内部函数、跨层写 L0。
- 缺口：无。这是七层里最完整的一层。

---

## 3. L5 编排层（`editorial/`）

**职责**：给定状态与门禁结果，决定下一步。**不执行、不调模型。**

这一层是系统里设计最干净的一块，值得作为其余各层的模板：

| 文件 | 内容 | 关键约束 |
|---|---|---|
| `registry.py` | `STAGES`：阶段 → 任务类型 → 门禁 → 下一阶段 | 一处声明，三处引用（service / control / 测试）。注释写明"以前写在三个文件里，改一处漏两处" |
| `control.py` | `decide()` 返回九种动作 | 纯函数，全部可单测。"模型不参与这里的判断" |
| `gates.py` | G6 接地检查：编号越界、锚点密度、证据带宽 | 只做机器能判的；"写得好不好"不在这里 |
| `packs.py` | `ResearchPack` / `ReviewPack` | 每个包显式声明**不装什么** |
| `compiler.py` | 三类消费者的上下文编译 | "缺必需材料就明确降级，不静默换成通用写作" |
| `state.py` | 门禁结果 / 任务快照 / 运行投影 | 不可变值对象；不缓存，"缓存会让『卡在哪』有两个答案" |
| `tokens.py` | token 估算唯一实现 | 注释记录：以前有两份，导致成本报表不可比 |

当前阶段图（`registry.STAGES`）：

```
research ──G3──▶ draft ──G6──▶ review ──G7──▶ human ──▶ done
                    ▲                            │
                    └──────── revise ◀───────────┘
入口：TOPIC → research      CONTENT → review
```

**允许**：读 L4 的任务快照、读 L1 的产出物（经只读函数）。
**禁止**：投任务（那是 L1 `editorial_service` 的事）、调模型（`consult_editor`
只是占位符，真正的判断在 `agents/managing_editor.py`）。

**缺口**：`consult_editor` 是九动作里唯一没有实现路径的一个。它对应"规则判不了
去问一次编辑"——这条要等 L3 的编辑能力成熟，不列入本期。

---

## 4. L4 执行层（`tasks` + `worker/`）

**职责**：让一条工作持久、可重试、不重复、不并发冲突。

| 能力 | 实现 | 备注 |
|---|---|---|
| 依赖图 | `tasks.depends_on UUID[]` + `idx_tasks_depends_on`（GIN） | 这就是"任务图"，不需要 `agent_task_edges` |
| 去重 | `dedup_key` | 解决"超时后不能盲目重试"这类问题 |
| 租约 | `locked_by` / `locked_at` / `lease_expires_at` / `lease_generation` | 防两个 worker 同时处理 |
| 重试 | `retry_count` / `max_retries` + `task_retries` 表 | 每次尝试留一行 |
| 调度 | `priority` / `available_at` / `SKIP LOCKED` | |
| 归属 | `agent_run_id` / `assigned_agent` / `action_kind` | 反查是哪个 agent 干的 |

**worker 结构**：`main`（进程）/ `runner`（拉取与执行）/ `queue` / `handlers`
（`@handler("...")` 注册）/ `reaper`（回收过期租约）/ `failures`（失败分级）/
`context` / `db`。

**允许**：调 L3 的 agent、调 L2 的 recipe。
**禁止**：写业务表（handler 只调 L1）、在 handler 里做决策（决策在 L5）。

**一个必须保留的存量设计**：`READY` 只在索引写完后置位，parse 成功只回填
`char_count`。这避免了"资产显示成功但查不到"。任何重构不得简化这一步。

---

## 5. L3 推理层（`agent_runs` + `agents/`）

**职责**：一次有界的推理，输出结构化结果。**不决定"要不要做"，只决定"怎么做"。**

`agent_runs` 已有的字段（`models/runtime.py:59`）：`plan` JSONB / `max_steps`
（默认 20）/ `step_count` / `max_tokens` / `total_tokens` / `max_cost` /
`total_cost` / `reserved_cost` / `autonomy_mode` / `parent_run_id` / `attempt` /
`status` / `output` / `error`。

预算模型是这一层最值得注意的部分：`reserved_cost` 让"上界"在调用前就预留，
所以 `total_cost + reserved_cost <= max_cost` 恒成立，不会触发约束。

**两个消费者，两套约束**：

| 消费者 | 循环 | 界 |
|---|---|---|
| 对话（`orchestrator.py`） | ReAct：reason → act → observe | `MAX_READ_CALLS_PER_STEP=2`、`MAX_RETRIEVAL_ROUNDS=4`、`max_steps`、`max_cost` |
| 生产（`agents/deepener.py` 等 12 个） | 固定角色，被 task 调 | 各自 `max_steps`（5–9）、`max_cost`（0.1–0.6） |

**已有 12 个专职 agent**：briefer / deepener / expander / fetcher / illustrator /
managing_editor / opinion / researcher / reviewer / rewriter / router / planner。

**允许**：调 L2 的 recipe 与工具、读 L1 的只读查询。
**禁止**：直接写业务表；无界循环；自己改预算。

**本期唯一要加的东西**：`task.wait`。没有它，想等一个 3 分钟的研究任务，只能
反复 `task.list` 轮询 —— 6 步预算瞬间耗尽。有了它，等待不占决策步，
"一句话跑完整条链"才在算术上成立。

---

## 6. L2 能力层（`recipes/` + `tool_gateway`）

**职责**：把"怎么做"沉淀成版本化、可审计、不可越权的执行单元。

`recipes/runtime.py` 的契约写得很清楚：

> A Recipe has a fixed list of steps; the model may generate JSON, but it cannot
> invent a new tool, change its allowlist, or bypass the output schema.

| 实体 | 含义 |
|---|---|
| `recipes` / `recipe_versions` | Recipe = 这类内容**怎么做**。版本不可变，改就是新行 |
| `recipe_runs` | 哪一版、什么输入输出、多少 cost |
| `tools` / `tool_versions` | Tool = Recipe **允许调用的确定性能力** |
| `tool_calls` | 每次工具调用的审计 |

**两层工具面（这是 §4 要收口的第一处）**：

| | 注册方式 | 消费者 | 工具数 |
|---|---|---|---|
| 进程内工具 | `@agent_tool` 装饰器（`agents/tools/registry.py`） | 对话 orchestrator | 13 |
| DB 工具 | `tools` / `tool_versions` + `@tool_handler(handler_key)` | 生产 recipe | 按版本 |

13 个进程内工具的名字已经是点分命名空间：`knowledge.search` / `content.search` /
`profile.get` / `memory.recall` / `system.read_state` / `activity.read` /
`task.list` / `task.create` / `task.retry` / `task.cancel` / `approval.list` /
`analytics.quality` / `analytics.cost`。**命名已经统一了，只是注册表没有。**

两者都写同一张 `tool_calls`（`models/capability.py:236`），所以**审计是统一的**，
分裂只发生在注册环节。

---

## 7. L1 领域层（`services/`）

**职责**：业务规则与不变量。这一层是唯一可以写业务表的层。

48 个服务文件，按域归类：

| 域 | 服务 |
|---|---|
| 知识 | `knowledge_service` · `atom_service` · `ingest_service` · `reindex_service` · `asset_service` |
| 选题与研究 | `topic_service` · `topic_gate` · `lead_service` · `lead_relevance` · `event_service` · `hot_topic_service` |
| 编辑 | `editorial_service` · `brief_service` · `decision_service` · `strategy_service` |
| 写作 | `content_service` · `creative_service` · `article_brief_service` · `article_draft_service` · `variant_service` · `style` / `voice_service` |
| 记忆 | `memory_service` · `memory_graph_service` |
| 复盘 | `analytics_service` · `insight_service` · `ip_insight_service` · `digest_service` |
| 基础设施 | `auth_service` · `acl_service` · `task_service` · `context_service` · `export_service` |

**允许**：读写本域的表、调同层其他服务的**只读**方法。
**禁止**：调 L2/L3（领域不能反过来要求"用哪个工具"）、返回 ORM 对象给上层
（一律返回 schema）。

**`editorial_service` 是这一层的正确样板**，注释写明三条：

> 执行仍然投 `tasks`，这里不跑任何 handler；
> 阶段由「本 run 建过的任务 + 产出物」推导，不靠 handler 回写；
> 决策是纯函数，服务只负责执行动作。

即：**L1 做薄，L5 做纯，L4 做持久。** 这条应推广到所有编辑类服务。

---

## 8. L0 存储层

Postgres + pgvector（1024 维，HNSW m=16 / ef_construction=64 / cosine）+
对象存储 + RLS。迁移 head 是 `0077`，下一个是 `0078`。

**两条硬约束**：

1. **建表、建 policy、授权三段必须在同一个 revision 内。** 漏写 policy 时
   应用读到的是零行、不报错 —— 表现是"上线后知识库空了"。
2. **`app` 角色不得拥有表。** 所有权与运行角色分离，否则 RLS 对 owner 无效。

---

## 9. 五处职责重叠（R6 的登记表）

这不是"重构建议"，是当前必须承认的重叠。每一条给出收口动作与代价。

| # | 职责 | 实现 A | 实现 B | 收口动作 | 代价 |
|---|---|---|---|---|---|
| 1 | 工具注册 | `@agent_tool`（进程内，13） | `tools`/`tool_versions` + `@tool_handler` | **不合并注册表**，合并"定义"：把 A 的 13 个工具的 name/description/schema 生成进 `tool_versions`（同一 handler 两处引用） | 一个同步脚本；不做就会出现同一能力两个名字两套 schema |
| 2 | 上下文编译 | `context/builder.py`（写作） | `editorial/compiler.py`（research/review/chat pack）+ `services/context_service.py`（对话） | **按消费者分，不按年代分**：写作 → builder；阶段内 → packs；对话 → context_service。三者共用 `editorial/tokens.py` | 文档一次；代码不动 |
| 3 | 执行体 | `agent_runs` | `tasks` / `editorial_runs` / `recipe_runs` | **不改结构，写清父子关系**：`editorial_runs`(决策上下文) → `tasks`(执行) → `agent_runs`(推理) → `recipe_runs`(步骤) → `tool_calls`(工具) | 无（已经是对的，只是没声明） |
| 4 | 阶段顺序 | `editorial/registry.STAGES` | 散落在 deepener / creative_service / article_draft_service 的历史判断 | 已收敛完成（注释记录），**把这条做法列为规范** | 无 |
| 5 | token 估算 | `editorial/tokens.py` | 历史两份（chunker / context_service） | 已完成（`tokens.py` 为唯一实现，另一处改为再导出） | 无 |

**第 3 条值得展开。** 四张 run 表看起来重复，实际是四个不同粒度的账：

```
editorial_runs   一次编辑流程（本篇作品走到哪）
  └ tasks        一次执行单元（可重试、可依赖）
      └ agent_runs   一次推理（有预算、有计划）
          └ recipe_runs   一次能力执行（版本化步骤）
              └ tool_calls   一次工具调用（确定性动作）
```

**层级越深，持续时间越短，重试粒度越细。** 这不是冗余，是正确的分层。
不建第五张表，也不合并任何一张。

---

## 10. 知识子系统：五层（K0–K4）

知识库不是一个模块，是一条**五段流水线**。前四段是"把资料变成可调用的原子"，
第五段是"证明它被用过"。

```
K4 调用层   usage（记账 + 事件 + 报表）                ✅ 三档 + 事件 + `GET /usage`
K3 组织层   library · tags · topic_knowledge · pillar  ✅ 0074/0075 + 批量归档出口
K2 切片层   knowledge_chunks（512/64 + 向量 + tsv）   ✅
K1 原子层   knowledge_items（判断 + 引文 + 时效）      ✅ 但导入资料不抽原子
K0 资产层   knowledge_assets（文件 + sha256 + 状态机） ✅
```

### 10.1 K0 资产层（已实现）

一次上传一行。`sha256` 唯一约束去重；状态机 `PENDING → PARSING → READY /
FAILED`，`READY` 由索引完成置位。

**缺口**：无版本。文件被替换后，旧原子指向哪个版本无法回答。建议加
`knowledge_asset_versions`（P1，非阻塞）。

### 10.2 K1 原子层（已实现，但只覆盖一半）

一条知识 = 一个判断 + 一句原文 + 一个可定位来源。

| 已有约束 | 价值 |
|---|---|
| `quote` 去空白后必须是当前版本正文的子串，不满足即丢弃（不修正） | 引用永远可机检 |
| `source_version_number` | 改稿后旧引文仍可验证并知悉已过期 |
| `evidence_quote` + `valid_from/valid_to` | 时效可查 |

**缺口**：`knowledge/handler.py:122` 里，导入文件 = **一条 item**，
`kind` 写死 `KNOWLEDGE`，`body` 就是全文。所以一本 200 页 PDF 在库里是一条记录，
靠 512 token 机械切块检索。`extractor` 只对自写内容生效。

**这是"原子化"不是增强、是新建一条管线**的直接证据。

### 10.3 K2 切片层（已实现）

`knowledge_chunks`：512 token 一段、64 重叠、`content_tokens` 存应用侧分词、
`tsv` 生成列、`embedding` 1024 维。索引 HNSW + GIN。

检索在 `retrieval/service.py`：向量臂与全文臂同一 CTE，各取 40，RRF(k=60)
融合，默认返回 8。`ef_search=100`、`iterative_scan=relaxed_order` 必须显式设
—— 带 `workspace_id` 过滤时 pgvector 会 post-filter，候选池等于 ef 时会
静默返回不足而不报错。

### 10.4 K3 组织层（0074 分区 + 0075 连接）

| 要回答的问题 | 需要的字段 | 现状（0074 之后） |
|---|---|---|
| 这是干什么用的 | `library`（INBOX/OPINION/MATERIAL/FACT） | ✅ 列 + CHECK + 回填 |
| 属于哪个栏目 | `pillar_id` → `ip_content_pillars` | ✅ 列 + 部分索引 + 6 个栏目（212/213 条已归） |
| 主题是什么 | `knowledge_item_tags`（复用六维词表） | ✅ 表已建（`content_tags`） |
| 它和哪个选题有关 | `topic_knowledge`（含 `relation` / `state` / `weight`） | ✅ 0075 |
| 它有没有被用过 | `knowledge_usage_daily` + `GET /knowledge/usage` | ✅ 三档记账 + 报表出口 |

**六库 = K3 的视图，不是六张表。** 映射：

| 六库 | 物理落点 | 状态 |
|---|---|---|
| 选题库 | `topics` + `external_events` + `creative_ideas` | ✅ 已有 |
| 观点库 | `knowledge_items(library=OPINION)` + `memory_items` + `opinion_stances` | ✅ 分现有 |
| 素材库 | `knowledge_items(library=MATERIAL)` + `knowledge_assets` | ✅ 分区字段已落 |
| 事实核查库 | `claims` + `claim_evidence` + `evidence_spans` | ✅ 已有，⛔ 与 items 不连通 |
| 结构模板库 | `knowledge_templates`（0077） | ✅ 表 + CRUD + `topic.context` 已接 |
| 成品复盘库 | `contents` + `publications` + `performance_snapshots` | ⚠️ 指标表存在，写入为零 |

**事实核查库必须接进来。** `claim_evidence` 带 `SUPPORTS/CONTRADICTS/CONTEXT`
和 `evidence_spans`（offset + quote_hash + verified），挂在 `external_events`
和 `editorial_runs` 上，但**和 `knowledge_items` 不通**。系统里有事实核查，
知识库里的事实却不受它保护。

**K3 的问题已经从「缺字段」变成「缺动作」。** 0074 之后 `pillar_id` 非空
**0 / 411**，而 `ip_content_pillars` 本身是空的（4 个 profile、0 个栏目）——
有列不等于有数据。P7 因此补了 `POST /knowledge/items/bulk-archive`
（一次 ≤200 条）与页面上的「待归档」视图；栏目为空时前端把「起名 → 创建 →
归档」做成一步，否则这个数永远是 0。

### 10.5 K4 调用层（三档 + 人工事件）

检索曾经是纯读：`retrieval/service.py` 不写任何计数，所以"不看存了多少、
看调用率"这个判据，**系统自己答不出来**。0074 之后三档在各自唯一的位置落账。

**三档记账，成本递增**：

| 档 | 判定方式 | 成本 | 表 |
|---|---|---|---|
| `RETRIEVED` | 检索命中 | 一次批量 upsert | `knowledge_usage_daily` |
| `INJECTED` | 进了 prompt（未被 token 预算截断） | builder 里记 id 列表 | `knowledge_usage_daily` |
| `CITED` | 成稿正文含该 `quote` | **纯子串匹配，不调模型** | `knowledge_usage_daily` |
| `ACCEPTED` / `REJECTED` | 人确认 / 明确否掉 | 低频事件 | `knowledge_usage_events` |

三档都不调模型（`CITED` 用 `quote` 字段做子串匹配），第四档才需要人工动作。
**先做三档，`REJECTED` 单独留表** —— 它是最值钱的信号（"被召回但被人否掉"）。

**记账之后必须有出口。** 三档曾经只写不读：`knowledge_usage_daily` 在
`api/v1` 里零端点，「调用率 40%」这条验收指标根本没法算。P7 补的
`GET /knowledge/usage` 把分母（入库 ≥30 天且已归栏目）、分子（`INJECTED`
或 `CITED`，`RETRIEVED` 不算）和「零调用清单」一次返回。口径写在
`UsageSummary` 的 docstring 里，不靠调用方记。

### 10.6 K3/K4 核心 DDL

```sql
-- K3-1 分区（加列，不建表）
ALTER TABLE knowledge_items
  ADD COLUMN library text NOT NULL DEFAULT 'MATERIAL',
  ADD COLUMN pillar_id uuid REFERENCES ip_content_pillars(id) ON DELETE SET NULL,
  ADD COLUMN granularity text NOT NULL DEFAULT 'ATOM',
  ADD COLUMN source_grade text,
  ADD COLUMN source_rank smallint,          -- 见下方说明
  ADD COLUMN rights text NOT NULL DEFAULT 'OWNED';

ALTER TABLE knowledge_items
  ADD CONSTRAINT knowledge_items_library_check
    CHECK (library IN ('INBOX','OPINION','MATERIAL','FACT')),
  ADD CONSTRAINT knowledge_items_granularity_check
    CHECK (granularity IN ('ATOM','PASSAGE','DOCUMENT'));

CREATE INDEX idx_knowledge_items_library ON knowledge_items (workspace_id, library);
CREATE INDEX idx_knowledge_items_pillar  ON knowledge_items (pillar_id)
  WHERE pillar_id IS NOT NULL;

-- K3-2 标签（复用现有六维词表 content_tags）
-- workspace_id 是冗余列：RLS 按它收口，按标签倒查素材也不必回 items 取租户。
CREATE TABLE knowledge_item_tags (
  workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  item_id  uuid NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
  tag_id   uuid NOT NULL REFERENCES content_tags(id) ON DELETE CASCADE,
  source   text NOT NULL DEFAULT 'HUMAN',   -- AI / HUMAN
  confidence real,
  PRIMARY KEY (item_id, tag_id)
);

-- K3-3 选题连接
CREATE TABLE topic_knowledge (
  topic_id uuid NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
  item_id  uuid NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
  relation text NOT NULL DEFAULT 'SUPPORTS',
  state    text NOT NULL DEFAULT 'PENDING',  -- PENDING / CONFIRMED / REJECTED
  note     text,
  created_by uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (topic_id, item_id, relation),
  CONSTRAINT topic_knowledge_relation_check
    CHECK (relation IN ('SUPPORTS','CONTRASTS','CONTEXT','SOURCE')),
  CONSTRAINT topic_knowledge_state_check
    CHECK (state IN ('PENDING','CONFIRMED','REJECTED'))
);

-- K4 记账（日聚合；权威表）
CREATE TABLE knowledge_usage_daily (
  workspace_id uuid NOT NULL,
  item_id      uuid NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
  day          date NOT NULL,
  stage        text NOT NULL,   -- RETRIEVED / INJECTED / CITED
  hits         integer NOT NULL DEFAULT 0,
  PRIMARY KEY (workspace_id, item_id, day, stage)
);

-- K4 事件（低频、高价值）
CREATE TABLE knowledge_usage_events (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  workspace_id uuid NOT NULL,
  item_id uuid NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
  event_type text NOT NULL,     -- ACCEPTED / REJECTED
  topic_id uuid, content_id uuid, agent_run_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT knowledge_usage_events_type_check
    CHECK (event_type IN ('ACCEPTED','REJECTED'))
);
```

**`source_rank` 是必需的，不是可选优化。** v1 文档写的是
`i.source_grade <= :min_grade`（字符串比较），字典序为
`AUTHORITY < EXPERIENCE < MEDIA < PRIMARY < RUMOR`，所以 `min_grade='MEDIA'`
会把 `PRIMARY`（一手）排除 —— 最可信的来源永远搜不到。改为：

```sql
-- 生成列，永不漂移
source_rank smallint GENERATED ALWAYS AS (
  CASE source_grade
    WHEN 'PRIMARY' THEN 1 WHEN 'AUTHORITY' THEN 2 WHEN 'MEDIA' THEN 3
    WHEN 'EXPERIENCE' THEN 4 WHEN 'RUMOR' THEN 5
  END
) STORED
-- 过滤
AND (:max_rank IS NULL OR i.source_rank <= :max_rank)
```

**三个概念必须分开，不能混用**：

| 字段 | 回答 | 谁填 |
|---|---|---|
| `source_grade` | 这是哪类来源 | 人 / 域名白名单推导 |
| `verification_status` | 核验过没有 | 核验流程 |
| `confidence` | 模型对这条判断的把握 | 模型（**绝不可代替前两者**） |

---

## 11. 上下文四类（"记忆是 agent 的"的落点）

| 类别 | 内容 | 生命周期 | 谁编译 |
|---|---|---|---|
| Profile | 定位、受众、边界、栏目策略 | 长期 | `context/builder` |
| Knowledge | 观点、素材、事实、模板 | 长期 | `topic.context(topic_id)`（待建） |
| Task | 当前选题、证据、计划、已否掉的角度 | 一次 run | `agent_run_notes`（0076） |
| Conversation | 当前对话与临时要求 | 一次会话 | `context_service` |

**注入顺序**（写作链路，已有）：profile → 战略文本 → 风格 → 栏目 → 负样例
（最近 5 篇的开头/中段/结尾，防自我重复）→ 证据 → 知识片段。

**本期唯一要改的一处**：`context/builder.build()` 的签名里**没有 `topic_id`**。
证据段是"按 `discovered_at` 取最近的外部事件"，注释直说"这里没做过相关性排序"。
于是深入研究阶段为**这个选题**采的证据，和成稿时喂给模型的证据，
**不是同一批**。

这是链路在语义上断裂的唯一一处，也是最便宜的一处修复：加参数 + 一段排序，
零迁移，一周内可用十个老选题验证。

**Task Context 必须落库。** 现在 `scratch` 是 `orchestrator.py` 里的进程内
`list[dict]`，run 一结束就没了。所以"随时介入"会退化成"随时重来"。
建议一张薄表 `agent_run_notes`，五类：

| type | 作用 |
|---|---|
| `FACT` | 已确认的事实（带 item_id） |
| `DECISION` | 已做的选择 |
| `REJECTED` | **人明确否掉的角度**（防它第三次提同一个） |
| `GAP` | 还缺什么（决定"够了没"） |
| `INSTRUCTION` | 人的中途指令 |

`GAP` 是让检索变"智能"的唯一杠杆：现在 `ToolResult.gaps` 字段存在但基本恒空，
agent 拿不到"够了没"的信号，只能要么早停要么瞎查。

---

## 12. 数据表归属

| 层 | 拥有的表 |
|---|---|
| L5 | `editorial_runs` |
| L4 | `tasks` · `task_retries` |
| L3 | `agent_runs` · `llm_calls` · `agent_run_notes`（新） |
| L2 | `recipes` · `recipe_versions` · `recipe_runs` · `tools` · `tool_versions` · `tool_calls` |
| L1 | 其余业务表（topics · topic_knowledge · contents · knowledge_* · memory_* · claims · publications …） |
| — | **不存在"agent 私有表"**。agent 要数据，经 L2/L1 |

---

## 13. 接口面三分

| 面 | 谁用 | 形态 | 状态 |
|---|---|---|---|
| REST | 前端、外部业务 | `/api/v1/*` | ✅ |
| 内部工具 | 自己的 agent | `@agent_tool` / `@tool_handler` | ✅ |
| MCP | 外部客户端 | — | **不做**（已决定） |

**不做 MCP 的理由**：那层协议解决的是"别人的客户端接进来"，
而这里要的是"它自己跑完整条链"。多一层只多一个故障面。

**但工具契约仍要按可序列化的形状写**（name / description / input_schema /
side_effect），因为这是唯一能让 13 个进程内工具进 `tool_versions` 的形状。

---

## 14. 实施顺序

| 阶段 | 内容 | 迁移 | 周期 | 为什么在这个位置 |
|---|---|---|---|---|
| **P0-a** | `build(topic_id)` + 证据排序 | 无 | 2–3 天 | 修的是正在犯的错；零迁移；可立刻验证 |
| **P0-b** | `task.wait` | 无 | 3–5 天 | 没有它，"跑完整条链"在算术上不成立 |
| **P1** | 0074：`library` + `pillar_id` + `granularity` + `source_rank` + `knowledge_item_tags` + `usage_daily` | 0074 | 1.5 周 | 分区与记账是一切度量的地基 |
| **P2** | 0075：`topic_knowledge` + `topic.context` 复合工具 + `usage_events` — **已完成** | 0075 | 1 周 | 连接层；依赖 P1 的分区 |
| **P3** | 编辑能力补强：`gaps` 回填 + `agent_run_notes` — **已完成** | 0076 | 1–1.5 周 | 让"智能检索"与"中途介入"成立 |
| **P4** | 原子化：导入资料抽原子（`granularity` 已就位） — **已完成** | 无 | 2–3 周 | **最贵，且价值依赖 P2/P3 跑起来** |
| **P5** | `knowledge_templates` + 复盘写入闭环 — **已完成** | 0077 | 1.5 周 | 样本量够之前只出候选 |
| **P6** | 导出补齐（`atoms/*.md` + 原件 + 关系）+ 备份 — **已完成** | 无 | 1 周 | 不锁死的实际保障 |

**为什么原子化排在 P4 而不是第一**：原子的价值是"被谁用"。在 `topic_knowledge`
和记账跑起来之前抽出来的原子，只是更碎的文本，而它是最贵的一项。

**0074 必须先于 0075**：`topic_knowledge` 主键是 `item_id`，而"素材属于哪一类"
是 0074 才定义的。

### 14.1 实施记录

**P0-a（`build(topic_id)`）— 已完成**

| 文件 | 改动 |
|---|---|
| `context/builder.py` | `build()` 增 `topic_id` / `exclude_event_ids`；新增 `_topic_evidence_section`，读 `topic_events` 并按角色排序；`EvidenceLine` 增 `event_id` / `role` |
| `agents/writer.py` | 写作链路传 `topic_id`，并把已作为编号证据的事件 id 传下去，避免同一条事件出现两遍 |
| `agents/briefer.py` | 同一处断链：会话挂着选题时，简报的背景段也按选题取 |

两个必须记住的取舍：

1. **排序不按 `weight` 一把排**，按 `PRIMARY → CONTRADICTING → SUPPORTING →
   BACKGROUND` 再比 weight。反方证据通常 0~1 条、权重还被压低，按权重排会被
   稳定挤掉 —— 而"记录反方观点"的全部意义就在这一条。
2. **没有任何关系行时退回通用背景**（并记 `context.topic_evidence_absent`）。
   空着会让"今天发生了什么"这类写法凭空补设定；有关系就绝不再混入无关事件。

验收：`tests/test_context_topic_evidence.py`（7 条，含"库 → prompt"最后一段）。

**P0-b（`task.wait`）— 已完成**

| 文件 | 改动 |
|---|---|
| `agents/tools/read_tools.py` | 新增 `task.wait`：轮询到终态或超时；`WAITING` 立即返回（等人不是等机器） |
| `docs/MEMORY_AGENT_ARCHITECTURE.md` | §5 工具清单同步 |

三条设计约束：

- **每轮一个短 `WorkerSession`**，不用 `ctx.session`：在请求会话里睡一分钟等于
  让连接长期 `idle in transaction`。绕过 RLS 不等于绕过租户，查询仍按
  `workspace_id` 过滤（有用例）。
- **超时返回 `ok=True` + `coverage=partial` + gap**，不假装成功。
- **产出超过 6000 字符先在工具内裁**并给出 `output_keys` 与原始长度 —— 交给
  `execute_tool` 的 8000 上限会整块换成 `{"preview": ...}`，结构全丢。

验收：`tests/test_agent_tool_task_wait.py`（6 条，走真实 `execute_tool` 审计路径）。

**P1（0074）— 已完成**

| 文件 | 改动 |
|---|---|
| `alembic/versions/0074_knowledge_library.py` | `knowledge_items` 加 `library` / `pillar_id` / `granularity` / `source_grade` / `source_rank`（生成列）/ `rights`；新表 `knowledge_item_tags`、`knowledge_usage_daily`；RLS + grant 同 revision |
| `models/knowledge.py` | `KnowledgeItem` 同步新列（`source_rank` 用 `Computed` 声明，否则 `alembic check` 认为少一列）；新增 `KnowledgeItemTag` / `KnowledgeUsageDaily` |
| `knowledge/usage.py` | `record()`（参与调用方事务）、`record_detached()`（worker 连接短事务）、`cited_item_ids()`（纯子串匹配） |
| `retrieval/service.py` | 命中后记 `RETRIEVED`；检索新增 `libraries` / `max_rank`（用 `source_rank`，不再比字符串） |
| `context/builder.py` | `kept` 确定后记 `INJECTED`（被 token 预算截掉的不算） |
| `agents/writer.py` | 成稿保存事务里记 `CITED` |
| `knowledge/handler.py` | 导入资料落 `granularity='DOCUMENT'` + `library='INBOX'` |
| `schemas/knowledge.py` / `api/v1/knowledge/knowledge.py` | 条目出入参加分区字段；列表可按 `library` / `pillar_id` 过滤 |

五条必须记住的取舍：

1. **`source_rank` 是生成列，不是应用写入。** v1 的 `source_grade <= 'MEDIA'`
   按字典序会把 `PRIMARY` 排除；生成列让「类别」与「顺序」不会各改各的。
2. **`record_detached` 走 worker 连接。** 读路径没有「当前用户」，
   `is_workspace_member()` 恒 false，应用角色写不进去；记账是系统事实，
   而 `workspace_id` 只能来自已鉴权调用方。
3. **`INJECTED` 只记 `kept`。** 记全部命中会让「预算越小、调用率越高」——
   指标与改善方向反着走。
4. **`CITED` 用纯子串、不调模型，也不认改写。** 宁可漏记，不可错记：
   分子虚高会让没被用过的素材看起来像主力。
5. **导入的一份文档不是一条原子。** 不标 `DOCUMENT`，「按原子算调用率」
   的分母会被整篇 PDF 撑坏；`INBOX` 则让「待归类」有内容可做（否则分区
   永远没人碰）。迁移回填同口径：`source_asset_id` → MATERIAL，
   `kind=OPINION` → OPINION，其余 → INBOX。

验收：`tests/test_knowledge_library.py`（10 条：生成列、`max_rank` 留一手、
库过滤、两条 CHECK、记账累加/去重/分档、引用只有真子串、标签唯一、
导入资料是 DOCUMENT）。全量 **675 passed / 2 failed**，两条均为既有失败
（`test_business_chain` 战略关键词 relevance=0；`test_github_button_hidden_without_credentials`
因本机 `.env` 配了 GitHub 凭据）。

**P2（0075）— 已完成**

| 文件 | 改动 |
|---|---|
| `alembic/versions/0075_topic_knowledge.py` | 新表 `topic_knowledge`（relation / state / weight / note）与 `knowledge_usage_events`；`knowledge_items` 补 `(id, workspace_id)` 唯一键供复合外键；RLS + grant 同 revision |
| `models/knowledge.py` | 新增 `TopicKnowledge` / `KnowledgeUsageEvent`；`KnowledgeItem` 同步 `(id, workspace_id)` 唯一键 |
| `services/topic_knowledge_service.py` | `link` / `set_state` / `unlink` / `list_links` / `list_topics_for_item` / `context_pack`；CONFIRMED→ACCEPTED、REJECTED→REJECTED，事件与状态同事务 |
| `agents/tools/read_tools.py` | 新增 `topic.context`：按 weight × recency 排序、quote 截 240 字、`budget_tokens` 真生效、超预算显式 `truncated` |
| `agents/tools/write_tools.py` | 新增 `knowledge.link`：AI 只写 `PENDING`，重复挂载只更新权重与备注 |
| `knowledge/usage.py` | 新增 `record_event()`；事件不参与三档日聚合 |
| `schemas/knowledge.py` / `api/v1/creation/topics.py` / `api/v1/knowledge/knowledge.py` | 选题知识清单 / 人建连接 / 确认否掉 / 删除；原子反查引用它的选题 |
| `docs/MEMORY_AGENT_ARCHITECTURE.md` | 工具清单同步 `topic.context` / `knowledge.link` |

四条必须记住的取舍：

1. **`topic_knowledge` 的 `state` 不删行。** 被否掉的关系是排序最需要的负样本；
   `DELETE` 也是判断，所以删关系前先记 `REJECTED`。
2. **复合外键 `(id, workspace_id)` 是给 worker 的。** 它绕过 RLS，普通外键
   拦不住「A 租户知识挂到 B 租户选题」。
3. **`topic.context` 先裁列表、不换 `preview`。** 结构（topic / coverage /
   每类前几条）必须保留；`truncated=true` 是给模型的诚实信号。
4. **`ACCEPTED` / `REJECTED` 只由人产生。** AI 只能写 `PENDING`；同一状态
   重复提交不重复记事件。

验收：`tests/test_topic_knowledge.py`（6 条：关系分组 / 缺口 / 反查、人工事件
去重、预算裁剪、`knowledge.link` 只写 PENDING、API 确认否掉、跨租户拒绝）。
全量 **681 passed / 2 failed**，两条仍为 P1 已登记的既有失败（`test_business_chain`
战略关键词 relevance=0；`test_github_button_hidden_without_credentials` 因本机
`.env` 配了 GitHub 凭据）。跑全量前需 `docker compose stop worker`，否则队列
用例会与常驻 worker 抢任务。

**P3（0076）— 已完成**

| 文件 | 改动 |
|---|---|
| `alembic/versions/0076_agent_run_notes.py` | 新表 `agent_run_notes`（FACT / DECISION / REJECTED / GAP / INSTRUCTION）；复合外键 `(run_id, workspace_id)`；RLS + grant |
| `models/runtime.py` / `agents/run_notes.py` | `AgentRunNote` 模型；写、读、去重、渲染进 prompt |
| `agents/orchestrator.py` | 工具 gaps 自动落 `GAP`；写工具落 pinned `DECISION`；每步注入 `<run_notes>`；`ask_user` 作为终态 |
| `agents/tools/read_tools.py` | `task.list` / `approval.list` / `memory.recall` / `knowledge.search` / `content.search` 回填 gaps 与 partial |
| `api/v1/creation/agent.py` / `services/agent_service.py` | `GET/POST /agent/runs/{id}/notes`、`POST /agent/runs/{id}/interrupt` |

四条取舍：GAP 去重；`INSTRUCTION` 必须 pinned；`REJECTED` 重复注入但不重复写；工具结果失败不能把回答带崩。

验收：`tests/test_agent_run_notes.py`（3 条：GAP 去重、人工事件、interrupt；以及 orchestrator 自动落 gaps）。

**P4（无迁移）— 已完成**

| 文件 | 改动 |
|---|---|
| `knowledge/handler.py` | `char_count > 4000` 时排 `extract_atoms`；embed 依赖 extract，避免同一文档向量化两次 |
| `knowledge/extractor.py` | `extract_atoms` 支持 `asset_id` 分支；原文保留 DOCUMENT；原子写 INBOX；`MAX_ATOMS_PER_ASSET = 200`；quote 机检复用 `verify_atoms` |

验收：`tests/test_asset_atoms.py`（2 条：长文档抽 8 条且 quote 可定位；短文档只留 DOCUMENT）。

**P5（0077）— 已完成**

| 文件 | 改动 |
|---|---|
| `alembic/versions/0077_templates_and_retro.py` | `knowledge_templates`；`knowledge_items.origin`；`daily_digests.period` 与唯一键改造 |
| `services/knowledge_service.py` / `api/v1/knowledge/knowledge.py` | 模板 CRUD + `use_count`；`topic.context` 已返回 ACTIVE 模板 |
| `services/publication_service.py` / `api/v1/production/publications.py` | 发布登记（production + publication + 活动）；指标按 `(publication_id, age_bucket)` UPSERT |
| `services/retro_service.py` / `api/v1/discovery/digests.py` / `digest/handler.py` | 周复盘四段；高完读段落回流为 `origin='RETRO'`、`INBOX`、未确认候选原子 |

两条取舍：周报第一版只出候选，不输出「哪个模板更好」；RETRO 原子写 worker 连接，因为 `knowledge_items` 的 ACL policy 不允许应用角色凭空插入新原子。

验收：`tests/test_templates_retro.py`（2 条：模板 CRUD + context；发布 / 指标 / 周报 / RETRO 候选）。

**P6（无迁移）— 已完成**

| 文件 | 改动 |
|---|---|
| `services/export_service.py` | `xing.export.v2`；`atoms/*.md`（front matter 含库、来源、可信度、引用、选题关系）；`knowledge/` 原件 + `meta.json`；`relations.json` 增 atom→topic；原子分 10 批 × 200 条 |
| `scripts/backup.sh` / `Makefile backup` | `pg_dump` + 每个 workspace 的导出 ZIP（需 `XING_TOKEN`） |

验收：`tests/test_export_knowledge.py`（1 条：ZIP 含 atoms / 原件 / meta / v2 manifest / atom→topic 关系）。

P3–P6 全量：**689 passed / 2 failed**，两条仍为 P1 已登记的既有失败（`test_business_chain` 战略关键词 relevance=0；`test_github_button_hidden_without_credentials` 因本机 `.env` 配了 GitHub 凭据）。

**P7（无迁移，补两个出口）— 已完成**

P1–P6 让表和动作都存在了，但数据没长起来：`pillar_id` 非空 **0 / 411**、
`CITED` **0**、`knowledge_usage_daily` 在 `api/v1` 里零端点。缺的不是表，
是「让人把数据填进去」和「把它读出来」。

| 文件 | 改动 |
|---|---|
| `knowledge/usage.py` | `DEFAULT_STALE_DAYS = 30`、`usage_rate()`（分母 0 返回 0.0 且不除零） |
| `services/knowledge_service.py` | `usage_summary()`（分库 / 分栏目聚合 + 零调用清单）、`bulk_archive()`（一次 ≤200 条）；`list_items()` 增 `unarchived` |
| `schemas/knowledge.py` | `UsageSummary` / `LibraryUsage` / `PillarUsage` / `PillarOption` / `BulkArchive` / `BulkArchiveOut` |
| `api/v1/knowledge/knowledge.py` | `GET /knowledge/usage`、`POST /knowledge/items/bulk-archive`；列表增 `unarchived` |
| `desktop/src/api/knowledge.ts` | 类型补齐 0074 之后的 7 个字段；`listKnowledgeItems` 支持 `library` / `pillar_id` / `unarchived`；新增 `getKnowledgeUsage` / `bulkArchiveKnowledgeItems` |
| `desktop/src/views/KnowledgeView.vue` | 顶部统计条（总量 / 已归栏目 / 可评估 / 调用率）；`全部 / 待归档 / 零调用` 三视图；详情面板加分区 + 栏目；行首多选 + 底部批量归档条；栏目为空时可直接创建并归档 |

五条取舍：

1. **分母是两个条件的交集**（入库满 `stale_days` **且** 已归栏目）。只取其一，
   就会用「刚入库还没轮到」或「人根本找不到」去惩罚调用率。
2. **`RETRIEVED` 不进分子。** 召回只说明被搜到了；算进调用率，搜得越勤指标越高。
   它单独作为 `by_library.retrieved` 展示。
3. **零调用清单只列已归档的。** 把 400 条未归档的也列进去，「哪条素材该淘汰」
   就永远被淹没 —— 那是「待归档」问题，不是「没被用」问题。
4. **批量归档传显式 id 列表，不传筛选条件。** `WHERE kind='OPINION'` 这样的
   批量更新在误选时无法收场；显式 id 让动作范围等于人看见的范围。
5. **`updated` 用 `RETURNING` 数行，不用 `rowcount`。** 前者是真实命中，
   后者依赖驱动实现（mypy 也不认）。`missing` 单独返回，前端才能区分
   「改成功 3 条」和「你说 5 条，其实只找到 3 条」。

**顺带发现，值得记下来：** 库里 `ip_content_pillars` 是**空的**（4 个 profile，
0 个栏目）。所以 `pillar_id 0/411` 不只是「人没点」——根本没有可归的栏目。
前端因此在栏目为空时把「起个名字 → 创建 → 归档」做成一步，否则这批改完
数据还是 0。

验收：`tests/test_knowledge_usage.py`（12 条：分母两条件、`RETRIEVED` 不算用、
一条原子多档只算一次、空库不除零、`maturing` 区分「没归档」与「没满期」、
零调用清单只收已归档、批量归档后 `archived` 真的变、只改分区、`missing` 计数、
未知栏目 404、无目标 422、超 200 条 422）。

**P8（无迁移，数据回填 + 口径修正）— 已完成**

出口做完，库里还是 `archived 0`，因为 `ip_content_pillars` 是空表。这一批把
「栏目」真正建起来并回填：

| 文件 | 改动 |
|---|---|
| `scripts/db/backfill_pillars.py` | 按战略 `pillars[].name/rule` 建 6 个栏目；按**来源稿件**（41 篇）把 212 条原子归进去；默认 dry-run |
| `schemas/knowledge.py` | `UsageSummary` 增 `archived` / `maturing` / `oldest_archived_days` |
| `services/knowledge_service.py` | 报表算出上述三个数 |
| `desktop/src/api/knowledge.ts` | 类型同步 |
| `desktop/src/views/KnowledgeView.vue` | 「可评估」提示改成「满 30 天后才可评估，还差 N 天」 |

四条取舍：

1. **按来源稿件归类，不按句子关键词。** 一条原子只有 30–60 字，单句里的
   「电影」「医院」都是噪声；它来自哪篇文章是确定的。41 篇文章 → 41 个可复核
   的判断；212 条原子 → 212 个没人能复核的猜测。映射表写死在脚本里，改一次
   可全量重放。
2. **栏目名与说明逐字取自战略的 `pillars[].name/rule`，不另起名字。** 新名字
   会让「栏目」和「战略」成为两套互不相干的分类。
3. **`maturing` 是必需的，不是装饰。** 212 条全部归档后 `eligible` 仍是 0
   （最老的才入库 7 天）。只看 `eligible`，页面会显示「暂无数据」，人会以为
   归档没生效而重做一遍。
4. **测试工作区不回填。** XING Dev 那 165 条原子只有 **6 种不同正文**，是
   E2E 测试留下的样本。给它们造栏目等于往指标里灌假数据。

结果：`archived 212 / maturing 212 / oldest_archived_days 7 / eligible 0`。
另外，`ip_content_pillars` 有数据之后 `builder._pillar_section` 第一次非空
（6 个栏目、138 token 进 prompt），成稿前的写作指引里终于有「内容方向」这一段。

---

## 15. 验收

### 15.1 结构验收（本层新增）

| 检查 | 通过标准 |
|---|---|
| 方向规则 | R1–R5 各有一条自动化测试（import-linter 或简单 AST 扫描） |
| 重叠登记 | §9 五条全部有结论；新增重叠必须进表 |
| 调用链可追 | 给定 `content_id`，能一路查到 `tool_calls`（五层 JOIN 有测试） |
| RLS 完整 | 每张新表在迁移内自带 `ENABLE RLS` + policy + grant |

### 15.2 知识验收

| 指标 | 口径 | 目标（3 个月） |
|---|---|---|
| 调用率 | `CITED` 或 `INJECTED` 的 item / **入库 ≥30 天且有归属的 item** | 40% |
| 复用率 | 被 ≥2 个 topic 关联的 item / 有归属的 item | 25% |
| 栏目覆盖 | 每个栏目有 ≥10 条 `CONFIRMED` 素材的占比 | 80% |
| 可追溯 | 有来源的 item 中能回到原始位置的占比 | 100% |
| 引用机检 | `quote` 子串校验通过率 | 100% |

**分母必须写死。** 若分母取"全部 item"，原子化越成功、调用率越低 ——
指标会和改善方向反着走。

### 15.3 流程验收

| 检查 | 通过标准 |
|---|---|
| 一句话跑完整链 | 从"写一篇关于 X 的文章"到"待人工通过"，不需人工触发任何步骤 |
| 中途改主意 | 插一句话后，已完成的步骤不重跑 |
| 证据不足 | agent 主动输出 `gaps`，而不是硬写 |
| 复盘闭环 | 登记发布 → 录三次数 → 周报产出候选原子 |

---

## 16. 禁止清单

1. 不让 agent 直连数据库，不经 L2/L1。
2. 不做无界 ReAct：`max_steps` / `max_cost` / `reserved_cost` 三件不可全放开。
3. 不建第六张 run 表，不合并现有五张（§9 第 3 条）。
4. 不建六套物理库：六库是 K3 的视图。
5. 不引入自由标签：复用六维受控词表。
6. 不给 RRF 加权重：需要"优先本栏目"就用过滤。
7. 不用 `confidence` 代替 `source_grade` / `verification_status`。
8. 不在 handler 里做决策；不在 `control.py` 里做 IO。
9. 不把复盘做成"自动归因"：样本量够之前只出候选。
10. 不新建第二套工具注册表；新增工具必须能进统一的 name/schema 定义。
11. 不在迁移外补 policy；建表/建 policy/授权三段同 revision。
12. 不暴露 MCP。

---

## 17. 风险

| 风险 | 后果 | 对策 |
|---|---|---|
| `MAX_RESULT_CHARS=8000` 静默截断 | 模型以为拿全了，实际只有前半段 | 复合工具返回前按预算裁剪并回 `truncated: true`；验收线 `trunc_rate < 3%` |
| 开发与线上两套循环 | `deterministic` 由 provider 决定，CI 只覆盖预设链 | 加 `provider=fake-llm` 用例走模型分支 |
| 长跑后段开始编 | 步数越长，`scratch[-6:]` 让早期证据被忘 | 断言必须回指 `item_id`；`GAP` 累积到阈值就停下问人 |
| 复盘样本量不足 | 用噪声改写选题方向 | 第一版只出候选，人工决定留不留 |
| 分区上线后老数据全落 `MATERIAL` | 六库视图失真 | 迁移内回填：有 `source_asset_id` → MATERIAL；`kind=OPINION` → OPINION；其余 → INBOX 待归类 |

---

## 附录 A：与前两版的关系

| 主题 | v1 审计 | v2 方案 | v3（本文档） |
|---|---|---|---|
| 六层打分 | 有 | — | 归纳为七层契约（§1.2） |
| 问题清单 16 条 | 有 | — | 收敛为 5 处重叠 + 2 处缺口（§9 / §10.4） |
| 17 个工具 | — | 有 | 收敛为 13 已有 + 3 组织动词 + 1 `task.wait`（§6 / §14） |
| 6 阶段计划 | — | 有 | 重排为 P0–P6（§14） |
| MCP | 有 | 撤销 | 明确不做（§13） |
| `source_grade` | 字符串比较（**bug**） | — | `source_rank` 生成列（§10.6） |

## 附录 B：需要立刻改的代码

| 文件 | 改动 | 理由 |
|---|---|---|
| `context/builder.py` | ✅ `build()` 加 `topic_id`，证据段按选题排序（见 §14.1） | 修"深入采的证据 ≠ 成稿喂的证据" |
| `agents/tools/read_tools.py` | ✅ 新增 `task.wait`（见 §14.1） | 让等待不烧决策步 |
| `retrieval/service.py` | ✅ 命中后 upsert `knowledge_usage_daily`；检索支持 `libraries` / `max_rank` | 调用率的分母与分子 |
| `knowledge/handler.py` | ✅ 导入资料标 `DOCUMENT` + `INBOX`（按 `granularity` 抽原子仍属 P4） | 一条 PDF 不是一条原子 |
| `services/knowledge_service.py` | ✅ `usage_summary()` + `bulk_archive()`（见 §14.1 P7） | 记了账要能读，有栏目要能归 |
| `api/v1/knowledge/knowledge.py` | ✅ `GET /knowledge/usage`、`POST /knowledge/items/bulk-archive`、列表 `unarchived` | 两个出口 |
| `desktop/src/views/KnowledgeView.vue` | ✅ 分库 / 待归档 / 零调用视图 + 批量归档 + 详情归栏目 | 人从界面上能归档、能看调用率 |
