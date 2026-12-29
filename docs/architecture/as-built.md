# XING 现状架构（as-built）

> 基线：2026-12-05，`main@e8efb99`；**§0 规模数字已于 2026-12-26 按实测重算**（`main@3cb1575`）
> 方法：表数、端点数、任务类型、Recipe/Tool 均从运行中的库与 `app.openapi()` 实测，不以文档描述为准；§0 的文件/用例数按仓库文件计数实测
> 与旧文档的关系：`../archive/spec-1.0.md` 是 2026-11-28 的**建设计划**（基线 23 表），`../archive/gap-audit.md` 是当时的**差距审计**。本文只描述**已经跑在代码里的东西**。
> 其余章节（§1–§13）是 2026-12-05 基线的结构描述（授权、RLS 策略条数等未逐项重测）；**规模数字以 §0 为准**，取证见 [`../reports/2026-12-25-engineering-quality-audit.md`](../reports/2026-12-25-engineering-quality-audit.md) §1。

---

## 0. 规模基线

| 维度 | 实测值（2026-12-26） | 说明 |
|---|---|---|
| 数据表 | **114**（含 `alembic_version`） | 运行库 `public` schema；2026-12-25 体检实测（见 [`../reports/2026-12-25-engineering-quality-audit.md`](../reports/2026-12-25-engineering-quality-audit.md) §1） |
| API | **329 路径 / 408 操作 / 405 Schema** | `docs/API.md` 表头（生成于 2026-12-24 08:47）；17 个业务域、6 个废弃操作 |
| 迁移 | **118 个版本文件**，head `0117_topic_series` | `alembic/versions/*.py` |
| 后端模块 | `services/` **101** · `models/` **42** · `api/` **58** · `schemas/` **65** | 均不含 `__init__.py`（`api/` 在体检时为 59，`25fc6fd` 删除 `api/pagination.py` 后为 58） |
| 后端测试 | **183 个** `test_*.py` | `tests/` 递归计数；2026-12-25 收集 1321 条（1316 passed / 3 failed / 2 skipped） |
| 前端 | **21 个 `.vue` 视图**，导航 8 项 | `desktop/src/views/**/*.vue`；Electron + Vue 3 + TS + Vite |
| 桌面端测试 | **22 个测试文件 / 68 条用例** | `desktop/src/**/*.spec.ts`（`npm run test:unit`） |

> 2026-12-05 基线还登记过「任务类型 19 / Recipe 6 个 key / Tool 5 个 key」。三者此后继续变化（`@graph_handler` 现 21 个、`graphs/recipe.py` 15 个 recipe key、`graphs/tools/` 19 个 `@agent_tool`），以代码为准，此处不再登记精确值。
> 取数：`alembic/versions/*.py`、`src/xing/{services,models,api,schemas}/**/*.py`（排除 `__init__.py`）、`tests/**/test_*.py`、`desktop/src/views/**/*.vue`、`desktop/src/**/*.spec.ts` 均为文件计数；API 行取自 `docs/API.md` 表头；数据表行取自体检报告 §1（运行库实测）。

一句话：**两个入口（HTTP / worker）、一个服务层、五个纵切能力域，横切三件事（任务、LLM 记账、租户隔离）。**

---

## 1. 分层

```
┌────────────────────────────────────────────────────────────┐
│ 接入层  api/v1/*.py (19 个路由模块)                          │
│   deps: 身份 / 工作区成员 / 角色 / 分页 / 限流 / 统一错误      │
└───────────────────────────┬────────────────────────────────┘
                            │  只做参数校验与编排，不写业务规则
┌───────────────────────────▼────────────────────────────────┐
│ 应用层  services/ (28 个模块)                                │
│   content / knowledge / creative / variant / recipe / task … │
└──────┬──────────────────────────────────────┬──────────────┘
       │ 同步读                             │ 投递任务（202）
┌──────▼──────────────┐          ┌──────────▼───────────────┐
│ 领域逻辑（纯函数）    │          │ 异步执行                  │
│ retrieval/fusion     │          │ worker/handlers (19 类)   │
│ creative/signals     │          │   ├─ graphs/*  ← 图实现   │
│ creative/ideas       │          │   ├─ llm/*      ← 模型网关 │
│ knowledge/extractor  │          │   └─ recipes/*  ← 直接执行 │
│ recipes/schema        │          └──────────┬───────────────┘
└──────┬──────────────┘                     │
┌──────▼─────────────────────────────────────▼───────────────┐
│ 持久化  models/ (21 模块) → PostgreSQL 16 + pgvector          │
│ 对象存储 storage/minio   缓存/心跳 cache/redis                 │
└────────────────────────────────────────────────────────────┘
```

三条硬边界：

1. **API 不直接调模型、不直接写 `knowledge_items`。** 需要重活一律投任务，接口返回 202 + `TaskRef`。
2. **Agent 与 Recipe 共用一套 Runtime 记账。** 两者都落 `agent_runs` / `llm_calls`，成本可合账。
3. **纯函数与 IO 分离。** 融合、信号门槛、引文机检、Schema 校验都能脱离数据库单测 —— 这是 399 个用例能跑在 60 秒内的原因。

---

## 2. 五个纵切能力域

| 域 | 代码 | 主要表 | 对外 |
|---|---|---|---|
| **底座**（身份 / 租户 / 任务 / 审批 / 版本） | `core/`、`db/`、`services/{auth,workspace,member,task,chain,decision}_service.py` | `users`、`workspaces`、`workspace_members`、`tasks`、`agent_runs`、`llm_calls`、`approvals` | `/auth/*`、`/workspaces/*`、`/tasks/*`、`/decisions/*` |
| **知识** | `knowledge/`、`retrieval/`、`storage/`、`context/`、`search/` | `knowledge_assets`、`knowledge_chunks`、`knowledge_items`、`retrieval_traces`、`query_records` | `/knowledge/*`、`/ask/*`、`/assets/*` |
| **内容生产** | `graphs/{planner,expander,scorer,deepener,researcher,writer,reviewer,rewriter}.py`、`content/` | `contents`、`content_versions`、`content_chunks`、`topics`、`external_events` | `/topics/*`、`/contents/*` |
| **创意（信任链）** | `creative/{signals,ideas}.py`、`graphs/briefer.py` | `creative_sessions`、`creative_signals`、`creative_ideas`、`creative_briefs`、`creative_feedback` | `/creative/*`、`/conversations/*` |
| **能力层** | `recipes/{runtime,tool_gateway,tool_handlers,schema,variant_handler}.py` | `recipes`、`recipe_versions`、`tools`、`tool_versions`、`recipe_runs`、`tool_calls` | `/recipes/*`、`/assets/{id}/variants/*` |

---

## 3. 五条数据流

### 3.1 知识摄取（异步、可重试）

```
上传/URL → storage.put → knowledge_assets(PENDING)
   → parse_knowledge（PDF / DOCX / MD / TXT / HTML，URL 先抓页面再走 HTML 解析）
   → chunk（带 token 数）
   → embed_knowledge（每批一次 llm_calls）
   → knowledge_chunks(READY) + HNSW 索引
```

状态机在 `knowledge_assets.status`；失败原因留在任务 `error` 里，重试不重付已完成的批次。

### 3.2 检索问答

```
question → embed_query（**一次**，P-1 修过的点）
   ├─ 向量臂：embedding <=> vec（ef_search 从默认 40 抬到 100，防租户过滤后返回塌陷）
   └─ 全文臂：trigram / tsvector
        └─ RRF(k=60) 融合 → top-k → context/builder 按预算裁剪
              → LLM 作答 → citations（必须回指 chunk）
              → query_records 记账（只写不读）
```

`retrieval.search` Tool 直接复用这条链，Brief 与事实核查不再写第二套检索。

### 3.3 内容生产链（原有骨架，未改）

```
goal → plan_content → expand_topics → score_topics → deepen_topic
     → research_topic → write_content → review_content
     → approvals(PENDING) → approve/reject
```

任务之间用 `tasks.depends_on` 组成 DAG；`reviewer` 负责建 PENDING 审批，这是「待审」的唯一写入方。

### 3.4 创意链：正文 → 原子 → 信号 → 创意（本轮的主线）

```
content 正文
  │  extract_atoms：quote 去空白后必须是正文子串，逐条丢弃计数
  ▼
knowledge_items（asset_id XOR source_asset_id，带 evidence_quote / 版本号）
  │  mine_signals：quote 必须**完全等于**某条原子 quote
  │  门槛：THEME/POSITION/TENSION/EVOLUTION ≥2 篇不同资产；相似度 ≥0.9 合并出处
  ▼
creative_signals（类型 + 出处数组 + 确定性置信度）
  │  generate_ideas：TENSION > GAP > EVOLUTION/POSITION > THEME
  │  13 字段机检；引文对齐信号；why_you 必引原文；同源/跨会话去重
  ▼
creative_ideas（rank 落库，不现算）→ feedback（采纳/拒绝/编辑）
  → creative_briefs → conversations(kind=DRAFT) → 初稿落回 contents
```

**每一跳都能点回上一跳**，且都是机检而非模型自评。这是整个项目最核心的资产，也是 H1 验证（31 条 quote 全命中）验证过的那条链。

### 3.5 分块的质量边界（`knowledge/chunker.py`）

分块不理解语义，它靠三层约束把「切坏」的概率压低：

1. **解析层**：PDF 取文字流、DOCX 取段落与表格、HTML 走 trafilatura 抽正文；解析失败即任务失败，不产生「半份可检索」的资产。
2. **切分层**：中文标点阶梯（`\n\n → \n → 。！？；… → ，→ 空格 → 硬切`）+ 512 token + 64 重叠 + `MAX_CHUNKS` 拒绝；写入整份替换（先删后插），避免半份文档可检索。
3. **检索层**：块是检索单位，引用回指 `chunk_id`；写作上下文按预算装，**最高分的块装不下就整段为空**，不跳着选后面的。

已知边界（不是 bug，是取舍，但要知道）：

- `keep_separator=True` 把分隔符挂到**下一块开头**，无空行的长中文段落会出现「上一块结尾缺句号、下一块以『。』开头」。
- 512 是上限不是下限：短段落合并到接近 512，可能跨两个主题；只有超长文本才保证被切开。
- 标题/章节不参与切分（`#` 不在分隔符里），也不注入 heading path；写作提示词只渲染 `- {content}`，模型看不到文件名与段序，跨块指代无法解析。
- 表格与双栏 PDF 会被拍平/串行；命中块不自动扩展邻块，跨块连贯性只靠 64 token 重叠。
- 原子（`knowledge_items` 里 `source_asset_id` 非空的行）**没有进向量索引**：只写条目，不投 `embed_knowledge`。创意链直接读库不受影响，但检索与写作上下文里搜不到原子。
- 同一段文字出现在两份资产里（或重叠区间）会各占一个召回席位，没有内容级去重。

### 3.6 能力层：Recipe / Tool

```
POST /recipes/{key}/runs → run_recipe 任务
   → resolve_recipe（按 key + 版本，旧版本不可变）
   → 逐步执行 steps：
        type=tool → call_tool（allowlist 硬拦截 → 输入 schema 校验 → 落 tool_calls）
        type=model → 预算预留 → 调模型 → 结算 → 落 llm_calls
   → 输出 validate；不合规**修一次**，仍不合规才 RecipeOutputInvalid
   → recipe_runs(status, 耗时, 成本)
```

变体是能力层的第一个真实消费者：`variant.post` v3 用 `content.evidence` 取「母文当前版本 + 原子账本」，原子覆盖不足时**确定性回退**到截断正文并标 `body_truncated`，不让模型自己选。写入仍走 `write_variant`：`facts_used` 的每条 quote 必须回指母文正文，输出里任何嵌套 `quote` 还必须先属于 `facts_used`。

---

## 4. 数据模型分域（2026-12-05 基线：52 张业务表）

> 本表是 2026-12-05 的分域快照，未含此后新增的表；当前总表数见 §0（114）。

| 域 | 表 | 张数 |
|---|---|---|
| 身份与租户 | `users`、`user_oauth_accounts`、`user_sessions`、`auth_tokens`、`workspaces`、`workspace_members`、`workspace_invites` | 7 |
| 战略与 IP | `strategies`、`strategy_versions`、`ip_profiles`、`ip_profile_versions`、`ip_content_pillars` | 5 |
| 事件与选题 | `external_events`、`topics`、`topic_stances`、`topic_events`、`opinion_stances` | 5 |
| 决策 | `decisions`、`decision_traces` | 2 |
| 内容 | `contents`、`content_versions`、`content_chunks`、`content_tags`、`content_asset_tags`、`content_collections`、`approvals`、`asset_events`、`feedback` | 9 |
| 任务与运行时 | `tasks`、`agent_runs`、`llm_calls`、`retrieval_traces`、`query_records` | 5 |
| 知识 | `knowledge_assets`、`knowledge_chunks`、`knowledge_items` | 3 |
| 创意与对话 | `creative_sessions`、`creative_signals`、`creative_ideas`、`creative_briefs`、`creative_feedback`、`conversations`、`conversation_messages` | 7 |
| 能力层 | `recipes`、`recipe_versions`、`tools`、`tool_versions`、`recipe_runs`、`tool_calls` | 6 |
| 占位（只有 ORM，1.0 未启用） | `productions`、`publications`、`performance_snapshots` | 3 |

设计模式在三处重复出现，是有意的：

- **不可变版本 + 指针**：`strategy_versions`、`ip_profile_versions`、`content_versions`、`recipe_versions`、`tool_versions`。改内容永远插新行，指针递增。
- **JSONB 账本而非关系表**：`creative_signals.evidences`、`creative_ideas.basis`、`recipe_runs.output`。这些东西只整块读写、不按字段查询，拆表只会增加 join。
- **XOR 二选一**：`knowledge_items` 的 `asset_id` / `source_asset_id` 恰好一个非空，用 CHECK 表达而不是「至少一个」。

---

## 5. 任务系统与 worker

`tasks` 表本身就是队列（无外部队列中间件）：

| 机制 | 实现 |
|---|---|
| 领取 | `FOR UPDATE SKIP LOCKED` + `available_at <= now()` |
| 租约 | `locked_by` / `lease_expires_at` / `lease_generation`（fencing token，防旧持有者写入） |
| 重试 | `retry_count < max_retries`，指数退避写 `available_at` |
| 去重 | `dedup_key`（如 `atoms:{content_id}:v{version}`），`force=true` 为逃生口 |
| DAG | `depends_on`，前置未完成不领取 |
| 回收 | 运维协程每 30 秒回收过期租约；每 120 秒对账僵尸 `agent_runs` |

worker 进程结构：**N 个消费协程 + 1 个运维协程 + 1 个心跳协程**。LLM 应用 90% 时间在等网络，串行消费会把吞吐绑死在进程数上，而 `SKIP LOCKED` 让多协程领取天然安全。

---

## 6. LLM 记账（横切）

- `agent_runs`：一次逻辑执行（Agent 或 Recipe），带 `max_steps` / `max_tokens` / `/ max_cost` 预算。
- `llm_calls`：每次模型调用（含失败与回放命中），带 token、单价、金额。
- **先占后花**：调用前条件 UPDATE 预留 `reserved_cost`（真实花费的上界），调用后结算。不会出现「明细回滚、账实脱节」。
- **调用在事务外**：预留 / 结算 / 失败收尾三个独立事务，30 秒的模型调用不占连接、不阻塞租约回收。
- 预算耗尽抛 `NonRetryableError` 子类，worker 据此决定重试还是终态。

---

## 7. 多租户与安全

- 所有业务表带 `workspace_id`，**116 条 RLS 策略**；租户上下文由 `SET LOCAL` 注入，不靠应用层 `WHERE`。
- 两个运行角色：`xing_app`（API，只增不改的列级授权，如 `query_records` 只允许改 `outcome`）、`xing_worker`（异步）；`xing` 仅用于迁移。
- 认证：邮箱密码（Argon2）+ GitHub OAuth + 邮箱验证 + 找回密码 + 邀请链接。
- 授权：路由不判角色，只判权限点（`authz.Perm`）；`OWNER/ADMIN/EDITOR/VIEWER` 只是权限集合的命名，改「谁能删稿」只改映射表。

---

## 8. 前端

`desktop/`（2026-12-05 时写作 `web/`，现已改为 Electron 桌面端）：Electron + Vue 3 + TypeScript + Vite，**21 个 `.vue` 视图**（`desktop/src/views/`），导航 8 项（今天 / 发现 / 选题 / 创作 / 资产 / 发布 / 洞察 / 运营，见 `desktop/src/components/SideRail.vue`）。状态在 `desktop/src/stores/app.ts`；接口封装在 `desktop/src/api/`，前后端契约由 `scripts/dev/check_frontend_api.py` 校验（不再手工对齐 `types.ts`）。

---

## 9. 部署

`docker compose` 六个服务：`db`（Postgres 16 + pgvector）、`redis`（心跳/缓存）、`minio`（对象存储）、`api`（FastAPI）、`worker`、`adminer`。开发入口 `./dev.sh`（`up` / `test` / `test-local` / `logs`）。LLM / embedding / search 三个 provider 默认 `stub`，无 key 也能跑通全链；生产用环境变量切换。

---

## 10. 当前边界与已知缺口

| # | 缺口 | 影响 |
|---|---|---|
| 1 | `fact.check`（S3.4）未做 | 变体没有事实核查，只有引文回指；伪造的事实若无原文依据仍可能通过 |
| 2 | F7 短路（L1/L2 结果复用）未做 | 每次提问都全量检索；`query_records` 只写不读，还没有数据支撑要不要做 |
| 3 | `content_collections` 没有成员表（TODO 4.14） | 集合目前靠 `contents.collection_id` 单属，不支持多集合 |
| 4 | ~~`docs/API.md` 停在 39 端点~~（2026-12-25 已由 `scripts/dev/generate_api_doc.py` 重新生成，表头 329 路径 / 408 操作） | 已解决；之后改接口要重跑 `make apidoc`，`make apidoc-check` 会拦过期 |
| 5 | 手写内容没有「提交待审」入口（TODO 1.6） | 待审只属于机器产出，手写内容只能直接 approve/reject |
| 6 | `productions` / `publications` / `performance_snapshots` 只有 ORM | 发布与效果回流未实现，闭环止于初稿 |
| 7 | `../archive/TODO-2026-12-03.md` §0 的规模数字是各阶段快照 | 「46 表 / 148 端点 / 382 passed」不代表当前，以本文 §0 为准 |
| 8 | 本地领先 `origin/main` 5 个提交 | `074a103`、`e8efb99` 等尚未推送 |

---

## 11. 读代码的推荐顺序

1. `src/xing/models/` —— 先看表，业务边界基本都在字段上（XOR、状态机、版本号）。
2. `src/xing/services/creative_service.py` + `src/xing/creative/signals.py` —— 最完整的一条业务链，含范围冻结、门槛、幂等替换。
3. `src/xing/recipes/runtime.py` —— 能力层的执行语义（step、预算、修复、记账）。
4. `src/xing/worker/main.py` —— 异步侧的全部机制（多协程、运维、心跳）。
5. `src/xing/retrieval/service.py` + `fusion.py` —— 一条 SQL 同时算两臂与 RRF，注释解释了每个参数的取值理由。

---

## 12. 记忆与 Agent

P0–P7 的落地说明见 [`docs/MEMORY_AGENT_ARCHITECTURE.md`](../MEMORY_AGENT_ARCHITECTURE.md)：活动账本、每日摘要、时态记忆、上下文编译器、只读/写工具、Agent 循环与图谱投影。

---

## 13. LangGraph 平台层（A 泳道落地，G1 已收口）

规范：[`LANGGRAPH_AGENT_SPEC.md`](LANGGRAPH_AGENT_SPEC.md)；计划：[`LANGGRAPH_REFACTOR_PLAN.md`](../archive/LANGGRAPH_REFACTOR_PLAN.md)（已归档，G1 已收口）。
旧 `xing/agents/`（自研 runtime / provider / tools registry）已清空删除；`recipes/runtime.py` 只服务无 `task_type` 的直接调用。

### 13.1 目录

```
src/xing/llm/
  factory.py        chat_model(...) —— 唯一实例化 ChatOpenAI 的地方；resolve_model() 走 BYOK
  structured.py     structured(llm, Schema) —— with_structured_output + 三级降级 + 重试一次
  ledger.py         LedgerCallback → agent_runs / llm_calls；open_run / finish_run / fail_run
  capabilities.py   provider 能力表（json_schema / function_calling / json_mode）+ 运行时降级记忆
  stub.py           StubChatModel —— 确定性、不联网，支持 with_structured_output / bind_tools
  direct.py         非图路径的模型调用（start_run / begin_step / call_model / call_structured）
  embedding.py      向量化：StubEmbedder / OpenAIEmbedder + embed_texts（预留 → 调用 → 结算）
  model_resolver.py 向量化连接解析（BYOK 优先），供 embedding / retrieval 共用
  observability.py  LangSmith 环境变量导出 + trace config（默认 HIDE_INPUTS/OUTPUTS）
src/xing/graphs/
  state.py          GraphContext（租户 / run / model / session）+ contextvar
  runtime.py        invoke_graph/stream_graph：模型解析 → 开 run → 绑租户 → 挂账本 → LangSmith → 收尾
  events.py         RunEvent（SSE 契约）
  orchestrator.py   对话双节点图（prepare → agent ↔ tools → answer，写工具走 approve 中断）
  tools/            ToolBridge + 内置 16 工具（read_tools / write_tools，@agent_tool 注册 + tool_calls 审计）
  smoke.py          agent_smoke 冒烟图（单节点）
src/xing/prompts/
  hub.py            VersionedPrompt（ChatPromptTemplate + prompt_id/version）+ Hub 装载 + 本地兜底
  blocks.py / compose.py / render.py  可拼装的提示词块（语义与形状分离）
  smoke.py / opinion.py  首批提示词模块（PROMPT_ID / PROMPT_VERSION / PROMPT）
```

### 13.2 一次图调用的账

`invoke_graph` 是唯一入口，它把 7 件事一次做齐：解析模型（BYOK 优先）→ 开 `agent_runs` →
绑租户（`xing_worker_scoped` + RLS 上下文）→ 挂 `LedgerCallback` → 填 LangSmith `run_name/tags/metadata` →
`recursion_limit = max_steps + 8` → 收尾（成功 `finish_run` / 异常 `fail_run` / contextvar 必 reset）。

`llm_calls` 新增五列（迁移 `0107_langgraph_ledger_columns`）：`output_mode` / `prompt_id` /
`prompt_version` / `schema_id` / `schema_hash`。旧运行时写的行这些列为空，不计入
`schema_fallback_rate`。`output_mode` 是**实际命中**的档位（`json_schema` / `function_calling` /
`json_mode` / `text`），由 `structured()` 写进 config metadata，回调只读不猜。

预算语义与旧运行时一致（先预留上界 → 调用 → 结算）；差别只有一条：**步数 = 模型调用次数**，
在 `on_chat_model_start` 里与预留同一个事务递增。

### 13.3 handler 写法（照 `agent_smoke` 抄）

```python
@handler("agent_smoke")
async def agent_smoke(task: TaskContext) -> dict[str, Any]:
    return await invoke_graph(
        SMOKE_GRAPH, task, agent_name="smoke",
        input={"question": str(task.input.get("question") or "")},
        max_steps=SMOKE_MAX_STEPS,
    )
```

G1/G2 收口后已无 `agent_backend` 双轨开关：`worker.handlers.get_handler()` **图优先**，
同一 task_type 有 `@graph_handler` 就只走图；只有没有图实现的确定性任务才回落到旧
handler。`get_graph_handler()` 仍保留给契约测试显式取图实现。

`recipes.runtime.run_recipe()` 现在也经 `run_recipe_via_graph()` 走 `graphs/recipe.py`，
因此 recipe 入口 task_type（`write_article_brief` / `write_article_draft` / `run_recipe` / `ip.profile` / `ip.opinion_map`）
不再有独立的旧执行循环。

### 13.4 还没做的（不在这轮）

- **B2 提示词**：`xing/prompts/` 已承接各图与服务的提示词（含 illustrator / managing_editor /
  search_qwen / vision / ask / lead_judge / brief_compiler / compiler）；Hub 推送仍需
  LangSmith 凭据（`LANGSMITH_API_KEY`）。
- **C（多步/助手）已落地 E1–E3 + D3 + D4**（见 §13.5 / §13.6）。D3 writer / D4 illustrator 的
  图在 `graphs/writer.py`、`graphs/illustrator.py`；叶子操作由 `worker/graph_writer.py` /
  `worker/graph_illustrator.py` 调 `worker/graph_*_support.py` 的取数/落库 helper。
- **G1 删除旧运行时已完成**：`agents/` 目录清空，旧运行时 / provider / routing / 旧契约
  （`llm/schemas.py`）已删；非图调用统一走 `llm/direct.py`，向量化走 `llm/embedding.py`；
  `recipes/runtime.py` 只保留解析/审计 helper 与兼容入口，执行统一路由到 `graphs/recipe.py`；
  16 个工具已迁到 `graphs/tools/`（`registry.py` + `read_tools.py` + `write_tools.py`）。
- **E2 的 HTTP 入口**：已开 —— `POST /workspaces/{ws}/agent/runs/{run_id}/resume`
  （`AgentResumeCreate{approved}` → `AgentResumeOut{status: COMPLETED|PENDING}`），
  底层是 `graphs.orchestrator.resume_chat` 的 `Command(resume=...)`。
- **C3（Recipe 类）**：已迁 —— `graphs/recipe.py` 是**通用模板**（一条定义驱动的
  `resolve → step ⇄ step → validate` 小图），15 个 recipe key（article.brief/draft、
  style.humanize、variant.*、ip.*、viral.*、voice.profile、recipe.echo）共用；
  `model` 步走 `structured`（`output_schema` 动态生成 Pydantic 契约），`tool` 步走
  `recipes.tool_gateway.call_tool`，`recipe_runs` 由 `worker/graph_recipe.py` 收尾。
  legacy 的 `run_recipe`（recipes/runtime.py）仍在，供无 task_type 的直接调用使用。

### 13.5 助手图（E1/E2/E3，`graphs/orchestrator.py`）

```
START → prepare → agent ─┬─(tool_calls)─→ tools ─→ agent     （循环，MAX_STEPS 封顶）
                         ├─(写工具未批)─→ approve ─┬─→ tools
                         │                        └─→ answer
                         └─(直接回答)──→ answer → END
```

| 包 | 落地 |
|---|---|
| E1 | `graphs/orchestrator.py` 双节点图；`graphs/tools/` 内置 16 个工具（12 只读 + 4 写，`@agent_tool` 注册、`tool_calls` 审计），`RegistryToolBridge` 经 `ToolBridge` 适配成 `StructuredTool`（`args_schema` 由工具声明的 JSON Schema 生成），模型用原生 `bind_tools` 选工具；`services/agent_notes_service.py` 提供 run 笔记的 prompt 渲染 |
| E2 | `graphs/checkpointer.py` 的 `AsyncPostgresSaver`（`psycopg` 连接池）+ 迁移 `0108`（四张 checkpoint 表按 langgraph 的 DDL 建好并预置版本行；`thread_id` → 会话所属工作区的 RLS）；`agent_approvals` 表 + `agent_approval_service`（幂等建单/结单）；`request_approval` 节点 `interrupt()` ↔ 审批单；`resume_chat(Command(resume=...))` 恢复 |
| E3 | `graphs/runtime.stream_graph()`：`astream(stream_mode=["custom","updates","messages"])` → `RunEvent`；`agent_service.stream_message` 始终走图并发 SSE；`agent.delegate` 工具（写工具，走审批）投子任务并把 `parent_run_id` 写进任务输入 |

对话链路无开关：旧 `agents/orchestrator.py` 已删，`send_message` / `stream_message` 只有图实现。
挂起（interrupt）的 run **保持 RUNNING**，由 `resume_chat` 走完后收尾 —— 恢复时的账本回调
不会撞「run 已终结」。


### 13.6 多步图（D3 / D4）

**D3 writer（`graphs/writer.py`，`graph_handler("write_content")`）**

```
START → prepare ─(已有稿件)──────────────────────────→ persist → END
                └(新稿)→ draft → review ─┬(开头/结尾太像)→ rewrite_edge ─┐
                                          ├(整篇结构太像)→ rewrite_structure ┤→ 回 review
                                          └(没问题/到上限)─→ persist ←──────┘
```

`review_draft()` 是纯函数（`diversity` 的同一套阈值：`SIMILARITY_THRESHOLD` /
`STRUCTURE_REWRITE_THRESHOLD`），`MAX_ROUNDS=2` 封顶；`persist` 做段落归因（embedding）→
`_write_draft` → 回挂会话 → 打 grounding 标记。起草走 `xing/prompts/writer.py`
（system = `compose.article_system()`，逐字相同），prompt_id 记进 `llm_calls.prompt_id`。

**D4 illustrator（`graphs/illustrator.py`，`graph_handler("illustrate_slot")`）**

```
START → open → search → inspect → decide ─┬(USE_LIBRARY)→ use_library ─┐
                                          ├(USE_WEB)────→ use_web ──────┤
                                          ├(GENERATE)───→ generate ─────┤→ attach → finish → END
                                          └(SKIP / 未知)─→ skip ────────→ END
```

`route_after_decide` 是显式条件边（不认识的 action 一律跳过，绝不误生图）；
`generate` 失败退回 `best_existing_fallback`，无素材则 `finish` 把槽位标 SKIPPED/FAILED。

**D5 planner（`graphs/planner.py`，`graph_handler("plan_content")`）**

```
START → plan ─(Send ×3)→ dispatch[research|write|review] → finish → END
```

三步链路是代码常量，模型只填四段计划（`ContentPlan`）。三张子任务**并行派发**：
每个 dispatch 自己补齐依赖前缀（`create_task` 的 `dedup_key` 幂等），
所以三条分支任意顺序跑完都是同一套任务。
