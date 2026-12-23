# Recipe（配方）：可调用的生成单元

> 原名 **skill**（2026-12 改名为 recipe）。改名原因：这一层不是 Anthropic
> Agent Skills 那种「模型可发现、按需加载」的 skill，而是「输入 schema → 输出
> schema 的可调用单元」，继续叫 skill 会和业界语义打架。

## 一句话

**Workflow 编排阶段 → 调 Recipe（配方）→ Recipe 内部调 Tool（原子工具）→ Provider（模型网关）。**

| 层 | 在哪 | 负责什么 |
|---|---|---|
| Workflow（流程） | `editorial_service` / `workflow_service` | 阶段状态机、门禁、人工终审、重试 |
| Recipe（配方） | `src/xing/recipes/` | 固定 steps（tool / model）+ 提示词 + 工具白名单 + 预算 + 输出契约 |
| Tool（原子工具） | `src/xing/recipes/tool_gateway.py`、`tool_handlers.py` | 确定性函数：`content.read`、`style.slop_scan`、`fact.check` …… |
| Provider（模型网关） | `src/xing/llm/factory.py`、`src/xing/llm/ledger.py` | 模型路由、预算预留、记账 |

## 数据表（迁移 0030 建表，0092 由 skill* 改名）

| 表 | 作用 |
|---|---|
| `recipes` | 配方本体：`key`、`name`、`status`、`current_version`（全局 built-in 或工作区覆盖） |
| `recipe_versions` | **不可变**版本：`definition`（steps / routing）、`input_schema`、`output_schema`、`prompt_fragments`、`tool_allowlist`、`model_policy`、`budget` |
| `recipe_runs` | 一次执行（挂在 `agent_runs` 下，对应一个 `task`） |
| `tool_calls` | 工具调用审计（`recipe_run_id` 可空：Agent 内部工具也写这张表） |
| `tools` / `tool_versions` | 原子工具注册表：`handler_key` 指向 `tool_handlers.py` 的 `@tool_handler(...)` |

## 运行时

- `resolve_recipe(workspace_id, key, version?)`：从 `recipes` / `recipe_versions`
  取当前版本；工作区专属覆盖全局。
- `run_recipe(...)`：解析并校验输入后统一经 `worker/graph_recipe.py` → `graphs/recipe.py`
  （resolve → step 自环 → validate）
  - `{"type": "tool", "tool": "content.read", "input": {"asset_id": "$input.source_asset_id"}}`
    —— 经 `tool_gateway.call_tool`，校验白名单 + 输入/输出 schema，记录 `tool_calls`
  - `{"type": "model", "purpose": "GENERATE"}`
    —— `prompts.recipe_runtime.render` 生成 `INSTRUCTION` + `INPUT` + `PREVIOUS_STEP_OUTPUT`，
    输出形状由 `output_schema` 生成的 Pydantic 模型 + `structured()` 约束（提示词不抄 OUTPUT_SCHEMA）
  - 输出过 `output_schema` 校验；结构化调用失败由框架重试一次
  - `budget`：`max_steps` / `max_tokens` / `max_cost`
- 错误类型：`RecipeError` / `RecipeNotFound` / `RecipeInputInvalid` / `RecipeOutputInvalid`

## API（`src/xing/api/v1/creation/recipes.py`，tag=capabilities）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/workspaces/{workspace_id}/recipes` | 可用配方列表（含当前版本的 schema / prompt / allowlist / budget） |
| GET | `/api/v1/workspaces/{workspace_id}/recipes/{key}` | 配方详情 |
| POST | `/api/v1/workspaces/{workspace_id}/recipes/{key}/runs` | 执行配方：排 `task_type="run_recipe"` |
| GET | `/api/v1/workspaces/{workspace_id}/recipe-runs/{recipe_run_id}` | 执行审计：输入/输出/成本 + `tool_calls` |
| GET | `/api/v1/workspaces/{workspace_id}/tools` | 可用工具列表 |

## 内置配方

| key | 当前版本 | 说明 |
|---|---:|---|
| `article.brief` | 1 | 选题 → 创作简报 |
| `article.draft` | 1 | 简报 → 初稿 |
| `style.humanize` | 3 | 按作者声音重写（v3）：`INPUT.voice` 是主约束，`slop_scan` 只做质检 |
| `variant.post` / `variant.note` / `variant.script` / `variant.summary` | 4 / 2 / 2 / 2 | 平台变体：差异契约 + 作者声音（v4/v2） |
| `voice.profile` | 1 | 作者风格档案 |
| `ip.profile` / `ip.opinion_map` | 1 | IP 画像 / 观点地图 |
| `recipe.echo` | 1 | 测试用回显（原 `skill.echo`） |

## 提示词写在代码里（0102 起）

`variant.*` 与 `style.humanize` 的提示词正文在 `src/xing/prompts/recipes/*.py`；
`recipe_versions.prompt_fragments` 只存一个指针：`{"builder": "variant.post"}`。
`resolve_recipe` 按版本号调 `xing.prompts.recipes.render_prompt(builder, version=...)`
取正文 —— 提示词和 schema / 代码在同一个 PR 里评审，`git diff` 看得到改了什么。

数据库里仍抄着英文提示词的是更早的配方（`article.brief` / `article.draft` /
`ip.*` / `voice.profile` 等），它们没动；新版本按上面的指针方式走。

## 新增 / 修改一版配方

1. **提示词**：在 `src/xing/prompts/recipes/<builder>.py` 里加一个版本
   （`_PROMPTS[N] = "..."` 与 `build(version)`），共享块放 `_shared.py`。
2. **版本行**：写 Alembic 迁移（参考 `0102_recipe_prompt_v2.py`）：
   - 新配方：`INSERT INTO recipes` + `INSERT INTO recipe_versions`；
   - 改已有：`INSERT INTO recipe_versions(version = N+1)` + `UPDATE recipes SET current_version = N+1`；
     `prompt_fragments` 写 `{"builder": "<key>"}`，`input_schema` / `output_schema`
     两边的字段要一致（stub provider 直接按 `output_schema` 合成响应，不再另写 shape）。
3. 历史版本不可变（历史 `recipe_runs` 仍引用旧版本）；旧版本的提示词也留在代码里。
4. 重启 `xing-api`（启动时 `RUN_MIGRATIONS=1` 自动 `alembic upgrade head`）与
   `xing-worker`（worker 不热重载）。
5. 文档：`python scripts/dev/generate_api_doc.py` 重新生成 `docs/API.md`。
