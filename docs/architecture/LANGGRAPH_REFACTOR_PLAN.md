# LangGraph + LangSmith 重构计划（Agent 层）

> 状态：已批准（2026-12） · 规范：`docs/architecture/LANGGRAPH_AGENT_SPEC.md`
> 范围：`src/xing/agents/`（自研 runtime）→ `src/xing/llm/` + `src/xing/graphs/` + `src/xing/prompts/`
> 不动：`models/`、`api/`、`services/` 的业务编排、`tasks` 队列、领域规则、RLS、前端

---

## 1. 背景与目标

现在 Agent 层是自研标准（runtime / provider / recipes / prompts / tools 各一套），新人无法对照外部文档阅读，
且结构化输出仍是「prompt 求 JSON + 自写解析修复」。决定整体换到 **LangGraph（图 / loop / 状态 / 中断 / 流式）
+ LangSmith（trace / dataset / prompt hub）**。

**目标**

1. Agent = 显式 `StateGraph`；流程可读、可画、可回放。
2. 结构化输出交给框架/供应商；删掉全部自研 JSON 解析与 `*_SHAPE`。
3. Prompt 版本化（LangSmith Hub），语义与形状分离。
4. 账本（`agent_runs` / `llm_calls` / `tool_calls`）与预算保留——仍是唯一成本明细源。
5. 可观测 + 评测闭环（LangSmith trace + dataset + CI gate）。
6. 迁移完成后 `src/xing/agents/` 清空删除。

---

## 2. 现状评估

### 2.1 规模（实测）

| 项 | 数值 |
|---|---|
| `src/xing` | 429 文件 / 99,259 行；测试 135 文件 / 33,277 行 |
| `models/` + `api/` + `schemas/` | 9,445 / 9,170 / 5,556（**留**） |
| `services/` | 34,603（**留**，顺手拆） |
| `agents/` | 13,638（**重写**） |
| `recipes/` `prompts/` `worker/` `context/` | 2,440 / 1,649 / 1,726 / 692（**重写/替换**） |
| 领域包 `creative/ style/ knowledge/ viral/ editorial/ retrieval/ …` | ~13k（**留**） |
| 数据库 | 103 张表 / 349 条 RLS 策略（**资产**） |

### 2.2 Agent 分类矩阵（决定图形态）

| 形态 | Agent | 难度 | 目标形态 |
|---|---|---|---|
| 单发结构化 | `opinion_checker` `scorer` `title_editor` `briefer` `researcher` `reviewer` `rewriter`(×2) `signal_miner` `idea_generator` `atom_extractor` `daily_digest` `memory_extractor` `lead_judge` `content_ask` `chat` `managing_editor` | 🟢 | 单节点 `StateGraph` + `with_structured_output` |
| 多步 / 循环 | `expander` `deepener` `writer` `illustrator` `planner` `voice` | 🟡 | 多节点 + 条件边 / `Send` |
| ReAct 助手 | `orchestrator`（16 tools、ask_user、流式、run_notes） | 🟠 | agent↔tools 双节点图 + PostgresSaver + `interrupt()` |
| Recipe（15 key） | article.brief/draft、style.humanize、variant.*、ip.*、viral.*、voice.profile | 🟡 | recipe → graph 模板 + LangSmith prompt 版本 |
| 确定性（12 task） | echo、fetch_event_text、capture_style_feedback、weekly_review、parse_knowledge、embed_knowledge、reindex_content、import_job_item、collect_rss、ingest_author_work、transcribe_viral_video、run_recipe | ⚪ | 不动 |

### 2.3 与目标栈的差距

| 维度 | 现状 | 目标 |
|---|---|---|
| 流程表达 | handler if/loop + tasks.depends_on | `StateGraph` 显式图 |
| 状态 | task.input/output + run_notes + 散表 | 图 State + checkpoint |
| 中断/人工 | approvals + 手写 interrupt_run | `interrupt()` / `Command(resume=)` |
| 结构化输出 | json_object + 手写 repair | `with_structured_output` + 能力降级 |
| 工具 | 自研 registry + 手写 input_schema | LangChain `@tool` + Pydantic |
| 提示词 | 代码常量 + recipes 表 | LangSmith Prompt Hub + 本地模板 |
| 观测 | 自写表 + structlog | LangSmith trace + 账本表 |
| 评测 | 9 个离线脚本、无 golden set | LangSmith Datasets + Experiments + CI gate |
| 流式 | 自定义 SSE dict | `astream` → `RunEvent` |

---

## 3. 目标架构

```
src/xing/
  llm/        factory.py · structured.py · ledger.py · capabilities.py
  graphs/     state.py · runtime.py · events.py · tools/ · <agent>.py
  prompts/    <agent>.py（ChatPromptTemplate）
  worker/     保留：tasks 队列、lease/fencing、@handler（42 个 task_type）
  services/   保留：事务 + 编排
  agents/     → 逐步清空删除
```

```
api ─────────────▶ services ─────────────▶ models / db
                     ▲
worker ──▶ graphs ───┘
              │
              ▼
             llm ──▶ models.runtime / core.config
             prompts（纯文本模板，无 IO）
```

---

## 4. 待拍板 ADR（第一周必须定）

| ID | 决策 | 建议 |
|---|---|---|
| D1 | **LangSmith 数据合规**：云端 trace 会收到 prompt/response 原文（多租户内容） | 自托管 LangSmith；或只送元数据 + 正文脱敏/抽样。**默认脱敏** |
| D2 | `tasks` 队列是否保留 | **保留**（lease/fencing/retry）；不用 checkpointer 当队列 |
| D3 | checkpointer 范围 | 仅 `orchestrator`（`thread_id=conversation_id`）；批量 agent 用 `durability="exit"` 或不用 |
| D4 | 结构化输出降级链 | `json_schema` → `function_calling` → `json_mode`；结果写 `llm_calls.output_mode` |
| D5 | 账本保留 | 保留 `agent_runs` / `llm_calls` / `tool_calls`；由 `LedgerCallback` 写 |
| D6 | 新目录名 | `xing/llm/` + `xing/graphs/`；`agents/` 只减不增 |

---

## 5. 迁移策略（已收口）

- 原双轨开关 `settings.agent_backend` / `AGENT_BACKEND` 与 `use_langgraph()` 已删除；`get_handler()` **图优先**，只有没有图实现的 task_type 才回落到旧 handler。
- 迁移按 task_type 逐个完成：契约测试 + golden set 通过 + 对照实跑 → 删旧文件；`src/xing/agents/` 已清空。
- `invoke_graph`（`graphs/runtime.py`）是唯一入口：起 `agent_runs`、设 contextvar、挂 `LedgerCallback`、填 LangSmith config、`recursion_limit`、收尾。

---

## 6. 阶段计划

| 阶段 | 周次 | 内容 | 验收 |
|---|---|---|---|
| **R0 底座** | W1–W2 | 依赖、`llm/factory`、`llm/ledger`（callback→账本+预算）、`graphs/state`、`invoke_graph`、LangSmith 接入（env/project/tags）、RLS 上下文 | dummy 1-node 图在 `@handler` 跑通：`agent_runs`/`llm_calls` 有行、LangSmith 有 trace |
| **R1 契约** | W2–W3 | `structured.py`（`with_structured_output` + 降级链）、删 22 个 `*_SHAPE`、prompt 迁 `ChatPromptTemplate` 并推 LangSmith Hub（`agent.purpose@vN`）、删 `_try_parse/_quote_bare_values` | `grep` 不到 `_SHAPE` / `json_object`；`output_mode` 有数 |
| **R2 单发 Agent** | W3–W6 | 17 个单发 agent 全量迁（C1–C3 三包并行），逐个切开关 | 每个 agent：契约测试 + golden set 回归通过 |
| **R3 多步图** | W4–W8 | `expander`（loop）、`deepener`（3 步）、`writer`（rewrite 循环）、`illustrator`（多节点）、`planner`（`Send` 扇出）、`voice`、viral 链 | 与旧实现对照一致；图可在 LangGraph Studio 看到 |
| **R4 助手** | W5–W8 | `orchestrator` → agent↔tools 双节点图；16 工具改 `@tool`；`AsyncPostgresSaver`；`interrupt()`↔approvals；`astream`→SSE；`agent.delegate` | 对话端到端；中断/恢复可跑；trace 有每步 |
| **R5 评测观测** | W3–W10（并行） | LangSmith Datasets（迁 4 个既有 eval + 每 agent golden set）；Experiments 进 CI 阈值门禁；成本/latency/invalid 看板 | 改 prompt 可回滚；CI 有阈值 |
| **R6 清理** | W9–W12 | 删 `agents/runtime.py` `provider.py` `pricing.py` `routing.py` `recipes/runtime.py` `tools/registry.py`；测试改 `FakeListChatModel`；重写架构文档 | `agents/` 清空；全部门禁绿 |

**总工期**：3–4 人 × 12 周；关键路径 = R0 → R1 → R3/R4 → R6。

---

## 7. 工作分发（WBS）

| ID | 工作包 | 依赖 | 范围（文件） | 交付 | 估时 |
|---|---|---|---|---|---|
| **A1** | 依赖与配置 | — | `pyproject.toml` `uv.lock` `core/config.py` | `langgraph` `langchain-core` `langchain-openai` `langsmith` `langgraph-checkpoint-postgres` 钉版本；`LANGSMITH_*` | 0.5d |
| **A2** | BYOK → ChatOpenAI 工厂 | A1 | `llm/factory.py`、`agents/model_resolver.py`、`agents/provider.py` | `chat_model(purpose, escalate)` 返回 `ChatOpenAI`；兼容 `model_connections` | 2d |
| **A3** | 账本/预算 callback | A1 | `llm/ledger.py`（新）、`models/runtime.py` | LangChain callback → `llm_calls` + 预留/结算；新增列 `output_mode/prompt_id/prompt_version/schema_id/schema_hash` | 3d |
| **A4** | 图执行器 + 租户上下文 | A1 | `graphs/state.py`、`graphs/runtime.py` | `invoke_graph`：起 `agent_runs`、注入 configurable、contextvar 绑 RLS | 2d |
| **A5** | 冒烟竖切 | A2–A4 | dummy 图 + `worker/handlers.py` | 跑通 + LangSmith trace + 账本一行 | 1d |
| **B1** | 结构化输出适配 | A1 | `llm/structured.py`、`agents/schemas.py`（删 `*_SHAPE`） | `with_structured_output` + 三级降级；写 `output_mode` | 3d |
| **B2** | Prompt → ChatPromptTemplate + Hub | A1 | `prompts/**`、`recipes/**` builder | 19 个 `SYSTEM_PROMPT` 迁模板；Hub 命名/版本/标签；本地 fallback | 4d |
| **B3** | 删除手写解析 | B1 | `agents/runtime.py`（`_try_parse/_quote_bare_values`） | 解析/修复只剩框架一处 | 1d |
| **C1** | 单发：产线 | B1 B2 | `opinion` `scorer` `titles` `briefer` `researcher` `reviewer` `rewriter` | 7 个图 + 切开关 + 契约测试 | 4d |
| **C2** | 单发：洞察/知识/记忆 | B1 B2 | `creative/signals` `creative/ideas` `knowledge/extractor` `digest` `memory` `voice` | 6 个图 | 4d |
| **C3** | Recipe 类 | B1 B2 | `recipes/`（brief/draft/humanize/variant/insights/viral） | recipe → graph 模板；15 key 迁完 | 5d |
| **D1** | `expander` 循环图 | C1 | `agents/expander.py` | 检索→立场→补采 loop→候选 的 StateGraph | 4d |
| **D2** | `deepener` 3 步图 | C1 | `agents/deepener.py` | 计划→检索→证据+brief | 3d |
| **D3** | `writer` 图 | C1 | `agents/writer.py` | context→draft→rewrite 循环 | 4d |
| **D4** | `illustrator` 多节点 | C1 | `agents/illustrator.py` | plan→(库/网/视觉/决策/生成/挂图) | 5d |
| **D5** | `planner` 扇出 | C1 | `agents/planner.py` | `Send` 扇出 3 子任务（仍走 tasks） | 2d |
| **E1** | 助手 Agent 图 | A4 B1 B2 | `agents/orchestrator.py`、`agents/tools/*` | agent↔tools 双节点图；16 工具 `@tool`；native tool calling | 5d |
| **E2** | Checkpointer + 中断 | E1 | `graphs/orchestrator.py` | `AsyncPostgresSaver`（thread=conversation）；`interrupt()`↔approvals；alembic + RLS | 4d |
| **E3** | 流式 + delegate | E1 | `services/agent_service.py`、`agents/tools/write_tools.py` | `astream`→SSE 映射；`agent.delegate` + `parent_run_id` | 3d |
| **F1** | LangSmith tracing | A1 | `core/config.py`、`graphs/**` | project/tags/metadata；隐私开关 | 2d |
| **F2** | Datasets 迁移 | F1 | `scripts/eval/*` → LangSmith datasets | 4 个既有 eval + 新 golden sets | 5d |
| **F3** | Experiments + CI gate | F2 | `Makefile` / CI | 阈值门禁；prompt 版本对比 | 3d |
| **G1** | 删旧运行时 | C/D/E 全绿 | `agents/runtime.py` `provider.py` `recipes/runtime.py` `tools/registry.py` | 删除 + 引用清理 | 3d |
| **G2** | 测试迁移 | G1 | `tests/test_agent_*.py` 等 | `FakeListChatModel`；全绿 | 4d |
| **G3** | 文档重写 | G1 | 新架构文档；`AGENTS.md`、`PROJECT_LAYOUT.md` | 一页架构图 + 新目录规范 | 2d |

**并行泳道（3–4 人）**

| 角色 | 主线 | 支援 |
|---|---|---|
| A（平台） | A1→A2→A3→A4→A5 → B1/B2 | G1 |
| B（产线/洞察） | C1→C2→D1→D2 | — |
| C（多步/助手） | A 完成后 → D3→D4→E1→E2→E3 | — |
| D（评测/观测） | W3 起 F1→F2→F3，与 C/D/E 并行 | 看板 |

**排期（周）**

| 周 | A 平台 | B 产线 | C 多步/助手 | D 评测 |
|---|---|---|---|---|
| W1 | A1 A2 | — | — | F1 设计 |
| W2 | A3 A4 A5 | — | — | F1 |
| W3 | B1 B2 | C1 | — | F2 |
| W4 | B3 | C1 C2 | D1 | F2 |
| W5 | 支援 | C2 C3 | D1 D2 | F3 |
| W6 | 支援 | C3 | D3 | F3 |
| W7 | 支援 | D2 | D3 D4 | 看板 |
| W8 | 支援 | — | D4 E1 | 看板 |
| W9 | G1 备份 | E1 | E1 E2 | 回归 |
| W10 | G1 | E2 E3 | E2 E3 | 回归 |
| W11 | G1 G2 | — | 观察 | 看板 |
| W12 | G2 G3 | — | 观察 | 验收 |

---

## 8. 验收标准（量化）

| 项 | 目标 |
|---|---|
| `agents/` 目录 | 清空删除 |
| `*_SHAPE` | 0 处 |
| prompt 内 JSON 示例 | 0 处（lint） |
| 模型客户端实例化 | 仅 `llm/factory.py` 1 处 |
| JSON 解析/修复实现 | 1 处（框架内），自写 0 |
| 每个 agent | 有 node 测 + 图测 + schema 快照 + golden set |
| `invalid_output_rate` | ≤ 2% |
| `schema_fallback_rate` | ≤ 5%（`output_mode != json_schema` 占比） |
| 账本完整性 | 每次模型调用都有 `llm_calls` 行（对账 0 差异） |
| 评测 | 每个 agent 至少 1 次 LangSmith experiment 通过 |
| 回归 | 旧测试全绿（迁移后） |
| 时长 | 任一 agent 图调用与旧实现耗时差 ≤ 20% |

---

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| LangSmith 数据出境（多租户正文） | D1 第一周定：自托管 / 脱敏 / 只送元数据 |
| LangGraph checkpointer 表绕过 RLS & alembic | 显式纳管迁移；`thread_id=conversation_id`；补 RLS 或确认无跨租户数据 |
| LangChain/LangGraph 版本迭代快 | `uv.lock` 钉死；只引 `langchain-core` `langchain-openai` `langgraph` 最小集 |
| BYOK 网关不支持 `json_schema` / tool calling | B1 降级链 + 实测（DashScope/Qwen 先测）；`output_mode` 指标 |
| 账本/预算被框架绕过 | 模型客户端只允许 `llm/factory.py`（lint） |
| 迁移后旧 handler 残留 | `get_handler()` 图优先：同一 task_type 有图实现就只走图；旧 handler 只在无图实现时兜底，契约测试断言 `get_handler() is get_graph_handler()` |
| 旧测试 1300+ 行绑定旧 runtime | G2 专项；先写新测试再删旧测试 |
| 进度滑 | 每阶段结束评审；滑期只砍 R3 的非关键 agent，不砍 R0/R1 |

---

## 10. 门禁

```
ruff check · mypy · pytest · alembic check · contract-check
grep 门禁（CI 已接入）：ChatOpenAI( 只允许在 llm/ ｜ 禁止 *_SHAPE / schema_to_shape / stub_shape
                    ｜ recipes/worker/graphs 禁止 json_object=True ｜ graphs/ 禁止 SYSTEM_PROMPT 字面量
schema 快照测试（tests/schemas）
eval gate（离线；LangSmith experiment 阈值需凭据）
```

已接入 CI：`scripts/dev/check_architecture.py` + `tests/test_architecture.py` 守依赖方向（历史债务基线只减不增）；
prompt JSON-example lint 由 `tests/test_prompt_lint.py` 覆盖（随 pytest 跑）。
`services/brief_service.py` / `services/lead_service.py` / `search/qwen.py` /
`media/vision.py` / `services/ask_service.py` 已清掉旧 JSON prompt 并迁到结构化 schema；
worker / editorial / search / media / services 的独立提示词已迁入 `prompts/`
（illustrator / managing_editor / search_qwen / vision / ask）；`lead_service` /
`digest_service` / `brief_service` / `editorial/compiler` 仍有一句话 system 串内联。

---

## 11. 立刻可以开工的三件事（不依赖任何 ADR）

1. **A1**：依赖与配置（`pyproject.toml` / `uv.lock` / `core/config.py`）。
2. **F1 设计**：LangSmith tracing 的 project/tags/metadata 方案（先本地或自托管验证）。
3. **文档重写提纲**：新架构文档（替换 `docs/archive/AGENT_DESIGN.md` 的 §4/§9/§13）+ `docs/PROJECT_LAYOUT.md` 的目录增补。
---

## 9. 落地进度（2026-12 收尾记录）

| 状态 | 项 |
|---|---|
| ✅ 已落地 | A1–A5、B1/B2、C1/C2、D1–D5、E1–E3（含 `POST /agent/runs/{id}/resume`）、F1–F3（离线门禁；datasets 上传需 `LANGSMITH_API_KEY`） |
| ✅ 已落地（续） | **C3**：`graphs/recipe.py` 通用配方图模板（`run_recipe` → 15 个 recipe key 共用：resolve → step 自环 → validate）；`illustrate_content`（D4 的另一半，`ILLUSTRATOR_PLAN_GRAPH`） |
| ✅ 已落地（C3 收口） | `recipes.runtime.run_recipe()` **始终**经 `worker/graph_recipe.py::run_recipe_via_graph()` 走 `graphs/recipe.py`；8 个 recipe 入口 task_type（`write_article_brief` / `write_article_draft` / `humanize_content` / `write_variant` / `analyze_viral` / `generate_viral_draft` / `viral_angles` / `viral_video_structure`）是旧 handler 包装器，内部调 `run_recipe`，因此同样走图 —— 它们本身**没有**独立的 `@graph_handler` |
| ✅ G1/G2 收口（2026-12-21） | `get_handler()` 改为图优先；`mine_signals` / `generate_ideas` / `extract_atoms` 删除旧 `@handler`，测试迁到图 handler + `tests/_chat_stub.py` 模型接缝；`*_SHAPE` / `schema_to_shape` / `stub_shape` 全删；recipe 手写 JSON 解析/修复循环删除；recipe 图补 step_count、预算与 FAILED 收尾 |
| ✅ G1/G2 收口补齐（2026-12-22） | `brief_service` / `lead_service` / `qwen` / `vision` 迁到结构化 schema；`digest_service` / `memory_service` 移除 shape 与 JSON prompt 示例；`provider` / `task_runtime` 删除 `fill` / `json_object` 兼容；worker / editorial 提示词去掉 JSON 示例 |
| ✅ G3 已完成 | `AGENT_DESIGN.md` 归档；本文与 `as-built.md` / `LANGGRAPH_AGENT_SPEC.md` 按现状更新；`agent_backend` 死开关与 `use_langgraph()` 删除 |
| ⏳ 需要凭据 | LangSmith Dataset 上传与 experiment 跑分（`LANGSMITH_API_KEY` + `XING_ALLOW_PAID_EVALS=1`） |
| ✅ 收口（2026-12-22 续） | illustrator / managing_editor 提示词迁入 `prompts/`；删除 expander / deepener 无调用方的旧提示词常量与 `_supplement` 死路径；`tests/test_prompt_lint.py` 接入 prompt JSON-example lint |
| ✅ 收口（2026-12-22 续 2） | illustrator `_ask_plan`/`_decide` 改走 `current_context().model()`（不再嵌套 task_runtime run）；writer 旧 `_reduce_repetition`/`_rewrite_structure` 删除，`tests/test_writer_diversity.py` 改测 `graphs/writer.py` 节点；`search/qwen.py` / `media/vision.py` / `services/ask_service.py` 提示词迁入 `prompts/`；golden dataset 补 writer / illustrator / planner / recipe / orchestrator（25 datasets / 415 examples） |
| ✅ 收口（2026-12-22 续 3） | `llm/task_runtime.py` / `task_embed_io.py` 删除 → 非图调用迁到 `llm/direct.py`、向量化迁到 `llm/embedding.py`（14 个调用方改名 + 测试同步）；`llm/provider.py` / `routing.py` / `schemas.py` 删除（embedding 客户端在 `llm/embedding.py`，连接检测走 `factory.chat_model` / `OpenAIEmbedder`；契约统一到 `xing/schemas/*`）；16 个工具迁到 `graphs/tools/`（`registry.py` + `read_tools.py` + `write_tools.py` + `RegistryToolBridge`，删 `services/agent_tools` 与 `legacy_bridge.py`）；4 处内联 system 串迁入 `prompts/` |
| ✅ 收口（2026-12-22 续 4） | managing_editor 迁到 `graphs/managing_editor.py` 单节点图（`EditorChoice` 进 `xing/schemas/editorial.py`，`consult` 经 `invoke_graph`，节点测 + consult 降级分支测试） |
| ✅ 收口（2026-12-22 续 5） | 剩余 3 个单发调用迁图：`graphs/content_ask.py`（ask_service 走 invoke_graph / stream_graph，delta 经 stream_writer → RunEvent）、`graphs/chat.py`（conversation_service._chat_reply）、`graphs/lead_judge.py`（Send 扇出，事件一次 structured(LeadJudge)，LeadClue/LeadJudge 进 `xing/schemas/lead.py`）；`graphs/runtime._to_event` 支持 custom delta；相应测试改走图模型接缝 |
| ⏳ 唯一剩余 | LangSmith Dataset 上传与 experiment 跑分（需 `LANGSMITH_API_KEY`）；`llm/direct.py` 仍服务 embedding / brief 编译 / 摘要兜底 / 记忆抽取 / qwen 检索等非图调用 |

已迁到 LangGraph 的 task_type（`@graph_handler`）：`check_opinion` `score_topics` `generate_titles`
`generate_brief` `research_topic` `review_content` `rewrite_content` `rewrite_segment`
`extract_atoms` `extract_memories` `mine_signals` `generate_ideas` `build_daily_digest` `derive_voice`
`expand_topics` `deepen_topic` `write_content` `illustrate_slot` `illustrate_content` `plan_content` `run_recipe`，外加对话图
（无开关，始终带 checkpointer + 审批中断 + 流式）。
