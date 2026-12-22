# Agent 层开发规范（LangGraph + LangSmith）

> 状态：v1.0（重构期生效）
> 适用：`src/xing/graphs/`、`src/xing/llm/`、`src/xing/prompts/`、`src/xing/worker/` 中与 Agent 相关的部分
> 取代：`docs/archive/AGENT_DESIGN.md` §4（运行时）、§9（代码结构）、§13（任务图）中与「自研 runtime」相关的约定
> 配套：`docs/PROJECT_LAYOUT.md`（目录与分层总规，本规范是它在 Agent 层的细化）、`docs/architecture/LANGGRAPH_REFACTOR_PLAN.md`（实施计划）

## 0. 一页速读

- **Agent = LangGraph `StateGraph`**：一次任务/一轮对话内部的流程显式画成图；不允许写在 handler 的 if/while 里。
- **调度 ≠ 图**：跨进程作业调度仍归 `tasks` 队列（租约 + fencing + 重试）。**禁止用 LangGraph checkpointer 取代 `tasks`**。
- **一个 Agent 一个模块**：`src/xing/graphs/<agent>.py`，文件名 = `agent_name` 的 snake_case。
- **形状只定义一次**：Pydantic 输出模型 + `with_structured_output`；禁止 `*_SHAPE`、禁止 prompt 里写 JSON 示例。
- **一个出网口**：只有 `src/xing/llm/factory.py` 可以实例化模型客户端。
- **可观测是默认值**：每次 `graph.invoke/astream` 带 `run_name` + `tags`，进 LangSmith trace；账本写 `agent_runs` / `llm_calls`。
- **先评测再改 prompt**：任何 prompt 变更必须跑对应 LangSmith Dataset，指标不退步才可合并。

---

## 1. 总则

1. **Agent = 图（LangGraph）**：流程用 `StateGraph` 显式表达。
2. **调度 ≠ 图**：跨进程作业调度归 `tasks` 队列（租约 + fencing + 重试）；LangGraph checkpointer 只解决「图内状态与中断恢复」。
3. **一个 Agent 一个模块**：`src/xing/graphs/<agent>.py`。
4. **形状只定义一次**：Pydantic 模型 + `with_structured_output`。
5. **一个出网口**：只有 `src/xing/llm/factory.py` 可以实例化模型客户端；其它地方出现 `ChatOpenAI(` / `httpx` 调 `/chat/completions` 视为违规。
6. **可观测是默认值**：每次图调用必须带 `run_name` + `tags`；账本写 `agent_runs` / `llm_calls`。
7. **先评测再改 prompt**：prompt 变更必须跑对应 LangSmith Dataset，指标不退步才可合并。

---

## 2. 架构与依赖边界

```
api ─────────────▶ services ─────────────▶ models / db
                     ▲
worker ──▶ graphs ───┘
              │
              ▼
             llm ──▶ models.runtime / core.config
             prompts（纯文本模板，无 IO）
```

**依赖规则（`scripts/dev/check_architecture.py` + `tests/test_architecture.py` 强制）**

| 模块 | 允许 import | 禁止 import |
|---|---|---|
| `xing.graphs.*` | `xing.llm` `xing.prompts` `xing.schemas` `xing.services` `xing.models` `xing.core` | `xing.api`、`xing.worker` |
| `xing.llm` | `xing.models.runtime` `xing.core.config` | `xing.services` `xing.graphs` |
| `xing.prompts` | `langchain_core.prompts`、标准库 | 任何 DB / service / network |
| `xing.services` | `xing.models`、`xing.<domain>` | `xing.graphs`、`xing.llm`、`langchain*` |
| `xing.worker` | `xing.graphs` `xing.services` | `xing.api` |

**langchain / langgraph 的 import 只允许出现在 `xing/llm/` 与 `xing/graphs/`**（lint 规则）。

---

## 3. 目录结构与命名

```
src/xing/
  llm/
    factory.py        chat_model(purpose, *, escalate=0) -> BaseChatModel   # 唯一模型实例出口
    structured.py     structured(llm, Schema, *, mode)                      # 结构化输出 + 能力降级
    ledger.py         LedgerCallback（on_llm_start/end/error → 预算 + llm_calls）
    capabilities.py   provider 能力表（json_schema / function_calling / json_mode / tools）
    direct.py         非图路径的模型调用（start_run / begin_step / call_model / call_structured）
    embedding.py      向量化（StubEmbedder / OpenAIEmbedder）+ embed_texts 账本
  graphs/
    state.py          公共 State 片段 + GraphContext（workspace_id, user_id, run_id, session 工厂）
    runtime.py        invoke_graph(graph, task_ctx, *, input, agent_name, ...) -> dict
    events.py         RunEvent 枚举（SSE 契约）
    tools/            内置 16 工具（read_tools / write_tools）+ ALL_TOOLS + tool_calls 审计
    <agent>.py        一个 agent 一张图
  prompts/
    <agent>.py        ChatPromptTemplate（PROMPT_ID / PROMPT_VERSION / PROMPT）
  schemas/
    <domain>.py       跨 agent 复用的 Pydantic 输出契约
```

**命名**

| 对象 | 规则 | 例 |
|---|---|---|
| graph 模块 | `<agent_name>.py` | `opinion.py` `expander.py` `orchestrator.py` |
| State 类 | `<Agent>State` | `OpinionState` |
| 节点函数 | `动词_名词` | `plan_queries` `extract_stances` `judge` `save_draft` |
| 路由函数 | `route_<条件>` | `route_after_round` |
| 输出模型 | `<Agent>Output` 或领域名词 | `OpinionVerdicts` |
| 常量 | `UPPER_SNAKE` | `MAX_ROUNDS` `MAX_QUERIES` |
| prompt 常量 | `PROMPT_ID` `PROMPT_VERSION` `PROMPT` | `"xing/opinion-check"` / `"v3"` |

---

## 4. 图开发规范（State / Node / Edge）

### 4.1 State

- 用 `TypedDict`（`total=False`）或 Pydantic 模型；**只放本图数据**：输入快照、中间产物、最终输出。
- **必须可序列化**：不得放 `AsyncSession`、ORM 实例、`object`。
- 列表合并用 reducer：`Annotated[list[X], operator.add]`；消息用 `add_messages`。
- 循环图必须有计数器字段：`round: int`。

```python
class ExpanderState(TypedDict, total=False):
    seed: SeedInput
    queries: list[str]
    stances: Annotated[list[Stance], operator.add]
    round: int
    candidates: list[TopicCandidate]
```

### 4.2 Node

- 签名：`async def <name>(state: XState, runtime: Runtime[GraphContext]) -> dict[str, Any]`，返回 **partial update**。
- **节点不得开 DB 事务、不得写 SQL、不得直接发 HTTP**；DB 走 `runtime.context` 提供的 service 调用。
- 一个节点只做一件事；副作用必须**幂等**（重跑不产生重复数据）。
- 失败抛 `NonRetryableError` 子类（业务终态）或普通异常（可重试）；不要 `except Exception: pass`。

### 4.3 Edge / 循环 / 扇出

- 条件边集中在 `route_*` 函数；返回字符串标签（`"retry"` / `"done"`）。
- **任何循环必须有上限**：`if state["round"] >= MAX_ROUNDS: return "done"`；并在调用处显式传 `config={"recursion_limit": N}`。
- 扇出用 `Send`；**禁止节点里 `asyncio.gather` 起子图**。
- 图编译结果模块级缓存：`GRAPH = builder.compile()`（需要 checkpointer 的图用 `build_graph(checkpointer)` 工厂，见 §12）。

### 4.4 图模板（新 Agent 照抄）

```python
# src/xing/graphs/opinion.py
"""opinion_checker：候选选题的舆论检测（task_type=check_opinion）。

输入：OpinionSnapshot（立场池 + 候选）
输出：OpinionVerdicts
失败：模型输出不合 schema → 框架重试一次 → InvalidOutput（NonRetryable）
"""
from __future__ import annotations
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.runtime import Runtime

from xing.graphs.state import GraphContext
from xing.llm.structured import structured
from xing.prompts.opinion import PROMPT
from xing.schemas.opinion import OpinionSnapshot, OpinionVerdicts

class OpinionState(TypedDict, total=False):
    snapshot: OpinionSnapshot
    verdicts: OpinionVerdicts

async def judge(state: OpinionState, runtime: Runtime[GraphContext]) -> dict:
    llm = structured(runtime.context.model("self_check"), OpinionVerdicts)
    msg = await PROMPT.ainvoke({"snapshot": state["snapshot"].render()})
    return {"verdicts": await llm.ainvoke([msg])}

def build() -> StateGraph:
    g = StateGraph(OpinionState, context_schema=GraphContext)
    g.add_node("judge", judge)
    g.add_edge(START, "judge")
    g.add_edge("judge", END)
    return g.compile()

GRAPH = build()
```

---

## 5. 模型调用与结构化输出

1. **唯一取模型入口**：`runtime.context.model(purpose, escalate=0)`（内部 `llm/factory.chat_model` → 解析 BYOK `model_connections` → `ChatOpenAI(base_url, api_key, model)`）。
2. **结构化输出必须用 `structured(llm, Schema)`**：

   | 档 | method | 何时 |
   |---|---|---|
   | 1 | `json_schema`（strict） | 首选 |
   | 2 | `function_calling` | 网关不支持 json_schema |
   | 3 | `json_mode` | 只有 JSON mode |

   降级由 `xing/llm/structured.py` 做；**每次调用把命中档写入 `llm_calls.output_mode`**（`json_schema` / `function_calling` / `json_mode` / `text`），指标 `schema_fallback_rate` 看板可见。

3. **Schema 规则**
   - `Field(description="…")` 每个字段必填 description（这就是给模型的字段说明）。
   - 可选字段写 `X | None = None`；用 `Literal[...]` 做枚举；`Field(min_length=…, max_length=…)` 做长度。
   - 禁止 `dict[str, Any]` / 自由嵌套；确需时 `model_config = ConfigDict(extra="forbid")`。
   - 每个 Schema 有 `model_json_schema()` 快照测试（`tests/schemas/__snapshots__/*.json`）。
4. **禁止**：`*_SHAPE`、prompt 里的 JSON 示例/字段清单、自写 `_extract_json` / `_quote_bare_values` 补引号、`json_object=True` 直调。
5. `temperature`：结构化判定默认 `0~0.2`；生成类按业务给；`max_output_tokens` 必填。

---

## 6. Prompt 规范

```python
# src/xing/prompts/opinion.py
from langchain_core.prompts import ChatPromptTemplate

PROMPT_ID = "xing/opinion-check"
PROMPT_VERSION = "v3"          # 对齐 LangSmith Hub 的 commit / tag

PROMPT = ChatPromptTemplate.from_messages([
    ("system", "你是 XING 的舆论检测 Agent。\n判定标准：……（只写语义与判据）"),
    ("human", "立场池：\n{stances}\n\n候选：\n{candidates}"),
])
```

1. **只写语义**：角色、判据、边界；**不写** JSON 形状、字段清单、「不要 Markdown 代码块」。
2. **一个 prompt 一个 `ChatPromptTemplate`**，变量用 `{name}`；模块 docstring 列出变量表。
3. **版本源**：LangSmith Prompt Hub 的 `PROMPT_ID`（`prod` 标签上线）；仓库保留本地快照供离线/测试；上线前 CI 校验 `PROMPT_VERSION` 与 Hub 标签一致。
4. **变更流程**：改模板 → 跑该 agent 的 Dataset → 指标不退 → Hub commit + 打标签 → 更新 `PROMPT_VERSION`。
5. **禁止**在 prompt 里写能用代码判定的规则（子串校验、去重、下标越界、覆盖率）——这些进 `post_check` 纯函数。
6. 禁止在 `graphs/`、`services/` 里内联 `SYSTEM_PROMPT = """…"""` 字面量（lint）。

---

## 7. Tool 规范

```python
# src/xing/graphs/tools/task_tools.py
from pydantic import BaseModel, Field
from langchain_core.tools import tool

class DelegateArgs(BaseModel):
    agent_key: str = Field(description="能力目录里的 agent_key，如 write_content")
    input: dict = Field(description="该 agent 的输入（按目录里的 input_schema）")

@tool("agent.delegate", args_schema=DelegateArgs)
async def delegate(args: DelegateArgs, runtime: Runtime[GraphContext]) -> dict:
    """把一个后台任务交给工作流执行；返回 task_id 与状态。"""
    ...
```

1. 工具用 `@tool` + **Pydantic `args_schema`**；`description` 写清「做什么 / 参数语义 / 何时用」。
2. `side_effect`：`read` 或 `write`；**写工具只能是「投任务」或写 `PENDING`**（如 `knowledge.link`），不得直接写业务表。
3. 写工具按 `mode`（`read` / `act`）门控；模型不得越权。
4. 每次调用写 `tool_calls` 审计（包装器自动做）+ LangSmith trace。
5. 工具清单集中在 `xing/graphs/tools/__init__.py: ALL_TOOLS`；按意图/模式提供子集。
6. 原生 tool calling（`llm.bind_tools`）优先；模型不支持时退回结构化决策节点。
7. 模型**永远没有裸 DB / 裸 HTTP**；工具内部才有。

---

## 8. 账本、预算与 purpose

| 项 | 规则 |
|---|---|
| 账本 | 保留 `agent_runs` / `llm_calls` / `tool_calls` 表；由 `LedgerCallback` 写入（LangSmith 只管 trace/eval） |
| 新增列 | `llm_calls.output_mode` `prompt_id` `prompt_version` `schema_id` `schema_hash` |
| purpose | 只用 `LlmPurpose` 枚举（`plan/tool_decision/generate/analyze/self_check/repair/extract/signal/ideate/embed`）；新增必须改枚举 + 迁移注释 |
| 预算 | `on_llm_start` 预留上界 → `on_llm_end` 结算 / `on_llm_error` 释放；耗尽抛 `BudgetExceeded`（`NonRetryableError`） |
| 步数 | `agent_runs.max_steps` → 图的 `recursion_limit`；超限 → `StepBudgetExceeded` |
| 关联 | `LedgerCallback(run_id)` 从 `config["configurable"]["run_id"]` 取；`call_seq` 由 callback 递增 |

**红线**：`ChatOpenAI(` / 任何模型客户端只能出现在 `xing/llm/factory.py`；`llm_calls` 一定有行，否则视为缺陷。

---

## 9. 租户 / RLS 规范

1. `invoke_graph` 负责设置 contextvar：`workspace_id` / `user_id` / `run_id`，`finally` 里 reset。
2. 节点不拿 session；通过 `GraphContext` 的 service 方法访问 DB（内部用 `WorkerSession()` 绑定 `xing_worker_scoped`）。
3. API 路径继续用 `bind_rls`；worker 用 `bind_worker_tenant`。
4. 任何 query 必须带 `workspace_id` 条件；**禁止跨租户读写**。
5. LangGraph checkpointer 自建表（`checkpoints` 等）必须：纳入 alembic、`thread_id = str(conversation_id)`（UUIDv7 全局唯一）、评估并落实 RLS（见 ADR）。

---

## 10. 任务队列与 handler 规范

```python
@handler("check_opinion")
async def check_opinion(task: TaskContext) -> dict[str, Any]:
    snapshot = await opinion_service.load_snapshot(task.workspace_id, task.input["seed_task_id"])
    out = await invoke_graph(
        OPINION_GRAPH, task,
        agent_name="opinion_checker",
        input={"snapshot": snapshot},
    )
    return await opinion_service.apply(snapshot, out["verdicts"])
```

1. `@handler(task_type)` 仍是唯一注册表（42 个 task_type 不变）。
2. handler 只做三件事：**取输入 → `invoke_graph` → 用 service 落结果**。禁止 prompt、禁止 LLM 调用、禁止业务规则。
3. 幂等沿用：`tasks.attempt` + `agent_runs(task_id, attempt)` 唯一；`dedupe_key`。
4. `invoke_graph` 负责：起 `agent_runs`、设 contextvar、注入 `LedgerCallback`、填 `run_name/tags`、`recursion_limit`、收尾 `finish_run/fail_run`。
5. G1/G2 收口后无迁移期开关：`get_handler()` **图优先**，有图实现的 task_type 只走图；没有图实现才回落旧 handler。需要显式取图实现时用 `get_graph_handler()`。

---

## 11. 流式事件规范

- 用 `graph.astream(..., stream_mode=["updates", "messages", "custom"])`；事件统一成 `xing/graphs/events.py` 的 `RunEvent`：

```python
class RunEvent(BaseModel):
    type: Literal["intent", "tool", "tool_result", "delta", "answer", "done", "error"]
    # 各 type 的字段见 events.py
```

- 前端 SSE 只认 `RunEvent`；禁止临时拼 dict。
- 决策步骤不发 `delta`；回答步骤才发 `delta`。

---

## 12. 中断与人工审批

- 只有**编译了 checkpointer 的图**（orchestrator、带审批的 editorial 流程）可以 `interrupt(payload)`。
- `payload` 必须可 JSON 序列化，并对应创建一条 `approvals(PENDING)` 记录。
- 人处理完 → approvals service 调 `graph.ainvoke(Command(resume=...), config)` 恢复；**不要在 node 里自己造恢复逻辑**。
- `interrupt()` 之前的副作用必须幂等（恢复会重放该节点）。

---

## 13. LangSmith 可观测规范

1. 全局：`LANGSMITH_TRACING=true`、`LANGSMITH_API_KEY`、`LANGSMITH_PROJECT=xing-{env}`、`LANGSMITH_ENDPOINT`（自托管时填）。
2. 每次调用 `config`：

```python
config = {
    "run_name": agent_name,
    "tags": [agent_name, task_type, env],
    "metadata": {"workspace_id": str(workspace_id), "task_id": str(task_id), "run_id": str(run_id)},
    "callbacks": [LedgerCallback(run_id)],
    "configurable": {"thread_id": thread_id},   # 仅带 checkpointer 的图
    "recursion_limit": max_steps,
}
```

3. **数据合规（ADR 已定）**：自托管 LangSmith，或 trace 只送元数据（prompt 正文脱敏/抽样）——按环境开关。
4. 线上 feedback（用户拒绝/换图/人工改判）通过 LangSmith feedback API 回写。
5. 测试环境 `LANGSMITH_TRACING=false`。

---

## 14. 评测规范

- Dataset 命名：`xing/<agent>/golden@v1`；失败样本：`xing/<agent>/failing`。
- Experiment 命名：`<agent>-<prompt_version>-<date>`。
- 每个 Agent 至少一条 golden set（20–50 条）；指标写进 `evals/` 门禁配置：

| Agent | 指标 | 阈值示例 |
|---|---|---|
| opinion_checker | 与人工标签一致率 | ≥ 0.80 |
| expander | 候选引用立场合法率 | = 1.0 |
| writer | 引文子串命中率 | = 1.0 |
| 全量 | `invalid_output_rate` | ≤ 0.02 |
| 全量 | `schema_fallback_rate` | ≤ 0.05 |

- CI：`make eval-gate` 跑离线 dataset（不花钱）；`XING_ALLOW_PAID_EVALS=1` 才允许 live。
- prompt 版本变更必须附一次 experiment 对比。

---

## 15. 测试规范

| 层 | 文件 | 内容 |
|---|---|---|
| 节点单测 | `tests/graphs/test_<agent>_nodes.py` | 纯函数，直接给 state dict |
| 图测试 | `tests/graphs/test_<agent>.py` | `graph.ainvoke(...)` + `FakeListChatModel` / `GenericFakeChatModel`，**禁网络** |
| 契约快照 | `tests/schemas/__snapshots__/<schema>.json` | `model_json_schema()` 快照 |
| 端到端 | `tests/test_<flow>.py` | 含 RLS、账本（`llm_calls` 有行）、预算 |
| 评测 | LangSmith Dataset | 见 §14 |

- 禁止在 CI 调真实模型。
- 新图必须有：node 级至少 1 条 + 图级至少 1 条 + schema 快照。

---

## 16. 代码体量与风格红线

| 项 | 上限 |
|---|---|
| 单个 graph 模块 | ≤ 250 行 |
| 单个 node 函数 | ≤ 40 行 |
| prompt 模块 | ≤ 80 行 |
| 普通 .py | ≤ 400 行（超过进 `tests/file_size_baseline.json`，只减不增） |
| 函数参数 | ≤ 5（多了用 Pydantic 入参） |

- 模块 docstring：做什么 / 输入输出 / 失败模式 / 边界（≤ 15 行）。
- 禁 `Any`（外部边界除外）；禁 `# type: ignore` 不带原因。
- 命名见 §3；常量不散落。

---

## 17. 迁移收口（G1 已完成）

1. `src/xing/agents/` 已清空：旧 runtime / provider / tools registry 全部删除，提示词与图实现在 `prompts/` / `graphs/` / `llm/`。
2. `settings.agent_backend` / `AGENT_BACKEND` 与 `graphs.runtime.use_langgraph()` 已删除；不再有配置切流。
3. `worker.handlers.get_handler()` 图优先：有 `@graph_handler` 的 task_type 只走图，没有图实现的确定性任务才回落旧 handler；`get_graph_handler()` 显式取图实现。
4. `recipes/runtime.py::run_recipe()` 统一调 `worker/graph_recipe.py::run_recipe_via_graph()` 走 `graphs/recipe.py`；旧实现只剩解析/审计 helper 与兼容入口。
5. 后续新增 Agent 只写 `graphs/` / `llm/` / `prompts/`，不再恢复第二实现。

---

## 18. PR 审查清单 & CI 门禁

**PR 清单（勾完才能合）**

- [ ] 新 agent：schema（`Field(description)`）× 无 `_SHAPE` × 无 prompt JSON 示例
- [ ] prompt 在 `prompts/`，有 `PROMPT_ID` / `PROMPT_VERSION`，已同步 Hub
- [ ] 模型调用只经 `llm/factory` + `structured()`；`LedgerCallback` 已挂
- [ ] 节点内无 DB / 无 HTTP；循环有上限 + `recursion_limit`
- [ ] 有 node 单测 + 图测试 + schema 快照
- [ ] 改了 prompt/模型 → LangSmith Dataset 已跑、指标没退
- [ ] 文件在体量红线内；无新增跨层 import

**CI 门禁**

```
ruff check · mypy · pytest · alembic check · contract-check
architecture-check（§2 依赖表；历史债务在 baseline，禁止新增）
grep 门禁：ChatOpenAI( 只允许在 llm/ ｜ 禁止 *_SHAPE ｜ 禁止 graphs/ 内 SYSTEM_PROMPT 字面量
prompt lint：ChatPromptTemplate 文本不得含 JSON 示例（正则 {" 或 "verdicts":）
schema 快照测试
eval gate（LangSmith experiment 阈值）
```

---

## 附录 A：新 Agent「五件套」清单

| 文件 | 必填 |
|---|---|
| `src/xing/graphs/<agent>.py` | State、nodes、`build()`、`GRAPH`、docstring（输入/输出/失败模式） |
| `src/xing/prompts/<agent>.py` | `PROMPT_ID` `PROMPT_VERSION` `PROMPT` |
| `src/xing/schemas/<domain>.py` | 输出 Pydantic（`Field(description)` 全） |
| `tests/graphs/test_<agent>.py` | node 测 + 图测（fake model） |
| `tests/schemas/__snapshots__/<schema>.json` | json schema 快照 |
| LangSmith Dataset `xing/<agent>/golden@v1` | ≥ 20 条 |

## 附录 B：禁止清单（速记）

✗ `httpx` / `openai` 直调模型 ✗ 新建 `*_SHAPE` ✗ prompt 写 JSON 示例 ✗ node 里开 session/SQL ✗ 无限循环 ✗ `asyncio.gather` 起子图 ✗ 在 `graphs/` 里 import `api`/`worker` ✗ 用 checkpointer 当任务队列 ✗ CI 调真模型 ✗ 迁移期给 `agents/` 加新代码