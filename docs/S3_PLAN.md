# S3 多形态与创作能力层设计

> 状态：S3.0–S3.3 已实现（`0030`–`0039`，含 `voice.profile`、variant 四形态、`content.evidence`、`fact.check`、`article.brief`、`article.draft`）；S3.4 待开始
> 前置：S2 已完成（W1–W6，382 passed）
> 目标：在不变更前端的前提下，为「初稿 → 多形态变体」建立可扩展的 Skill / Tool 能力层，后续新增创作能力不需要改任务表、执行器或数据库结构

---

## 0. 一句话结论

S3 不应该把「帖子 / 脚本 / 清单 / 摘要」写成四个硬编码 handler，也不应该做一个通用 Agent 框架。

正确做法是：

> **把「怎么创作」抽象成可版本化的 Skill，把「能调用什么」抽象成受权限约束的 Tool；Agent 只负责解析 Skill、调用 Tool、执行校验和记账。**

变体是这套能力层的第一个消费者，不是能力层本身。

---

## 1. 边界：什么做，什么不做

| 做 | 不做 |
|---|---|
| Skill 注册表、版本、输入输出契约 | 任意 DAG / 任意工具 / 任意模型的通用编排框架 |
| Tool 注册表、JSON Schema、权限、预算、审计 | 让用户上传并执行任意代码 |
| Agent 通过 Skill 生成内容，通过 Tool 做检索/事实校验/格式转换 | 让模型自由决定调用哪个写库接口 |
| 新增形态 = 新增一条 Skill，不改执行器 | 新增形态 = 新增一个 Python handler 并复制一份 prompt |
| MCP 以后作为 Tool 适配器接入 | S3 直接接 MCP 或第三方工具市场 |
| 内置 Skill 由代码/迁移管理 | S3 开放工作区自定义 Tool |

一句话：**这是创作能力注册表，不是 Agent 平台。**

---

## 2. 三个概念必须先分清

| 概念 | 回答的问题 | 例子 | 是否可独立版本化 |
|---|---|---|---|
| Skill | 这类内容**怎么做** | `variant.post.v1`、`variant.script.v1`、`article.write.v1` | 是 |
| Tool | Agent **能调用什么确定性能力** | `retrieval.search`、`fact.check`、`format.markdown` | 是 |
| Prompt Template | Skill 内部的**一段提示词材料** | 「你是公众号编辑…」 | 否，属于 Skill 版本的一部分 |

Prompt 不再单独成为产品对象。否则会出现「Skill 引用了某个 Prompt 的旧版本」这种无法复现的问题。

---

## 3. 数据模型

### 3.1 `skills` / `skill_versions`

```text
skills
  id, workspace_id NULL, key, name, description,
  status ACTIVE/ARCHIVED, current_version, created_at, updated_at
  -- workspace_id NULL = 内置；非空 = 以后的工作区自定义 Skill
  -- 全局 key 唯一：partial unique (key) WHERE workspace_id IS NULL
  -- 工作区 key 唯一：unique (workspace_id, key) WHERE workspace_id IS NOT NULL

skill_versions
  id, skill_id, version, definition jsonb,
  input_schema jsonb, output_schema jsonb,
  prompt_fragments jsonb, tool_allowlist text[],
  model_policy jsonb, budget jsonb,
  created_by, created_at
  unique (skill_id, version)
```

`definition` 示例：

```json
{
  "key": "variant.post",
  "version": 1,
  "input": {
    "source_asset_id": "uuid",
    "source_version": 3,
    "target_format": "POST",
    "audience": "带团队的技术负责人",
    "instruction": "保留核心判断，压缩到 300 字以内"
  },
  "output": {
    "title": "str",
    "body": "str",
    "facts_used": [
      {
        "key": "core_claim",
        "value": "签字不是技术判断，是责任转嫁",
        "source_asset_id": "uuid",
        "source_quote": "原文里的那一句"
      }
    ],
    "new_facts": [],
    "self_check": {
      "within_length": true,
      "no_new_facts": true
    }
  },
  "steps": [
    {"type": "model", "purpose": "GENERATE"},
    {"type": "tool", "tool": "fact.check", "required": true}
  ],
  "guards": ["no_new_facts", "inherit_evidence", "target_length"]
}
```

关键约束：

- `skill_versions` 不可变；修改 = 新增版本，不 UPDATE 旧行。
- `output_schema` 是机检契约，不是提示词建议。模型输出不过 schema 就不入库。
- `tool_allowlist` 是硬白名单，运行时不在名单里的 Tool 调用直接拒绝，不靠提示词自觉。
- `budget` 包含 `max_cost` / `max_steps` / `max_output_tokens`，由 Runtime 执行。
- `steps` 让 Skill 可以是「生成 → 校验 → 修复」多步，但仍然是**预定义步骤**，不是自由规划。

### 3.2 `tools` / `tool_versions`

```text
tools
  id, workspace_id NULL, key, name, description,
  kind INTERNAL/MCP/HTTP, side_effect READ/WRITE/EXTERNAL,
  status ACTIVE/ARCHIVED, current_version, created_at, updated_at

tool_versions
  id, tool_id, version, input_schema jsonb, output_schema jsonb,
  handler_key text, timeout_ms int, cost_policy jsonb,
  created_by, created_at
  unique (tool_id, version)
```

`handler_key` 是**代码内注册表里的键**，例如 `xing.tools.fact_check:run`。不是用户提供的 import path，也不是动态 `eval`。

S3 首批 Tool：

| key | side_effect | 作用 |
|---|---|---|
| `retrieval.search` | READ | 按母文/选题检索相关资产片段 |
| `fact.check` | READ | 抽取变体中的数字、人名、时间、专有名词，与母文事实集比对 |
| `format.markdown` | READ | 统一输出格式，去掉模型带出的多余标记 |
| `content.read` | READ | 读取母文当前版本、标签、集合、证据 |

`fact.check` 的具体实现见 §6。

### 3.3 `skill_runs` / `tool_calls`

```text
skill_runs
  id, workspace_id, run_id (agent_runs), task_id,
  skill_id, skill_version,
  status RUNNING/SUCCEEDED/FAILED/SKIPPED,
  input jsonb, output jsonb, error jsonb,
  step_count int, cost numeric, started_at, completed_at

tool_calls
  id, workspace_id, run_id, skill_run_id,
  tool_id, tool_version,
  status RUNNING/SUCCEEDED/FAILED,
  input jsonb, output jsonb, error jsonb,
  latency_ms int, cost numeric, created_at
```

边界：

- `agent_runs` 继续表示「一次 Agent 执行」。
- `skill_runs` 表示「这次执行里跑了哪个 Skill 的哪个版本」。
- `tool_calls` 表示「Skill 调用了哪个 Tool、传了什么、返回什么」。
- 正文不写进这三张表；正文只进 `contents` / `content_versions`。

### 3.4 `contents` 的变体字段

```sql
ALTER TABLE contents
  ADD COLUMN variant_group_id uuid NULL,
  ADD COLUMN detached_at timestamptz NULL;

CREATE INDEX idx_contents_variant_group
  ON contents (variant_group_id)
  WHERE variant_group_id IS NOT NULL;
```

语义：

- `parent_asset_id`：直接来源（可以是母文，也可以是另一个变体）。
- `variant_group_id`：同一事实基底。根资产自己也可以为空；第一个变体创建时，把根 id 作为 group id。
- 脱钩：清空 `variant_group_id`，写 `detached_at`，保留 `parent_asset_id` 作为历史来源。
- 标签、集合在创建时复制，不做活联动；改动母文标签不自动改已生成变体，避免「用户改了一个标签，十个变体同时变」的隐性副作用。

---

## 4. 执行链

```text
Task(write_variant)
  → Skill Runtime 解析 skill_key + current_version
  → 校验 input_schema
  → 组装上下文（母文当前版本 + 标签 + 集合 + 证据）
  → 按 steps 执行：
       model 步骤：用 skill 的 prompt_fragments + model_policy 调模型
       tool 步骤：经 Tool Gateway 校验 allowlist / schema / 预算后执行
  → 校验 output_schema
  → 机检 guards（no_new_facts / target_length / inherit_evidence）
  → 落 contents + content_versions（asset_kind=DERIVED）
  → 继承标签/集合，设置 parent_asset_id / variant_group_id
  → 写 skill_runs / tool_calls / asset_events
```

失败策略：

- schema 不通过：最多一次修复重试；仍失败则任务 `FAILED`，不落半成品。
- `fact.check` 不通过：不直接失败，先把冲突项写进版本 `metadata.fact_check`，返回「需人工确认」；用户可回退。
- Tool 超时：按 Tool 的 `timeout_ms` 失败，不拖垮整个 run；`required=true` 的 Tool 失败则 Skill 失败。
- 预算耗尽：沿用现有 `agent_runs` 预算机制，不另起一套。

---

## 5. 与现有代码的接入方式

不重写现有 Agent，先包装：

| 现有 handler | 包装成 Skill | 说明 |
|---|---|---|
| `write_content` | `article.write.v1` | 现有写作链路成为第一个内置 Skill |
| `generate_ideas` | `idea.generate.v1` | 出题逻辑不变，只把 prompt 与校验放进 Skill 版本 |
| `mine_signals` | `signal.mine.v1` | 信号挖掘同理 |
| `extract_atoms` | `atom.extract.v1` | 原子提取同理 |

迁移顺序：

1. 先让 Runtime 能执行「单步 model + 可选 tool」的 Skill。
2. 把 `write_content` 包成 `article.write.v1`，行为与现在逐字节一致。
3. 新增 `variant.post.v1`，验证 Skill 层能承载新形态。
4. 再逐步把 `generate_ideas` / `mine_signals` 迁进来，不要求 S3 一次迁完。

这样不会出现「两套生成引擎」；旧 handler 只是 Skill 的一个执行入口。

---

## 6. 事实一致性怎么落

S3 不先建一张复杂的事实表。先做**可版本化的事实检查 Tool**：

1. `content.read` 读取母文当前版本。
2. `fact.check` 从母文抽事实：
   - 数字、百分比、金额
   - 人名、组织名
   - 日期、时间
   - 专有名词/产品名
3. 从变体抽同类事实。
4. 只比较「母文有、变体也有」的事实；变体新增的事实单独列 `new_facts`，不直接判错。
5. 结果写入 `content_versions.metadata.fact_check`：

```json
{
  "checked_at": "...",
  "source_version": 3,
  "conflicts": [
    {"type": "number", "source": "30%", "variant": "50%", "sentence": "..."}
  ],
  "new_facts": ["2027 年"],
  "passed": false
}
```

验收：

- 抽 20 组人工对照，冲突检出率 ≥98%。
- 任何变体不得静默引入母文没有的数字/人名/时间；发现即标红。
- `fact.check` 自身失败不能阻止变体落库，但必须标「未校验」，不能假装通过。

如果 S3 后发现需要跨版本复用事实集，再单独加 `content_facts` 表；不要在规划阶段先摊开。

---

## 7. API 规划

### 7.1 能力注册表（只读）

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/skills` | 列出内置/可用 Skill 及当前版本 |
| GET | `/skills/{key}` | Skill 详情与输入输出契约 |
| GET | `/tools` | 列出可用 Tool 及权限/副作用 |

S3 不开放 `POST /skills` 给普通用户；内置 Skill 由迁移/代码管理。工作区自定义 Skill 放到 S3 之后。

### 7.2 变体

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/assets/{id}/variants` | 生成变体；body 增加可选 `skill_key`，缺省按目标形态映射 |
| GET | `/assets/{id}/variants` | 现有接口，返回同组变体 |
| POST | `/assets/{id}/detach` | 脱钩；清空 `variant_group_id`，写 `detached_at` |
| GET | `/assets/{id}/variant-group` | 查看同组资产与关系 |

`POST /assets/{id}/variants` 的请求：

```json
{
  "target_format": "POST",
  "skill_key": "variant.post",
  "instruction": "保留核心判断，压到 300 字以内",
  "inherit_tags": true,
  "inherit_collection": true
}
```

返回 `202 + task_id`，与现有异步任务一致。

### 7.3 审计

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/skill-runs/{id}` | 查看一次 Skill 执行的输入、输出、tool_calls、成本 |
| GET | `/assets/{id}/fact-check` | 查看当前版本的事实校验结果 |

---

## 8. 分阶段计划

### S3.0 能力层骨架（3–4 天）

- `0030_capability_registry`：`skills` / `skill_versions` / `tools` / `tool_versions`
- `0031_skill_execution`：`skill_runs` / `tool_calls`
- 内置 Skill/Tool 种子数据
- Skill Runtime + Tool Gateway 最小实现
- `GET /skills`、`GET /tools`
- 验收：能执行一个 echo skill（输入 → 模型/假模型 → 输出 schema 校验 → skill_run 落库）

### S3.1 变体组与第一个真实 Skill（3–4 天）

- `0032_variant_group`：`contents.variant_group_id` / `detached_at`
- `variant.post.v1`：长文 → 帖子
- 标签/集合继承、`parent_asset_id` / `variant_group_id` 写入
- 脱钩接口
- 验收：一篇长文生成帖子，同组可查，脱钩后母文不变

### S3.2 四种形态（5–6 天）

- `variant.script.v1` / `variant.note.v1` / `variant.summary.v1`
- 每个 Skill 独立 `output_schema` 与长度约束
- 验收：同一母文四种形态各出一版，均不改母文

### S3.3 事实校验（4–5 天）

- `fact.check` Tool
- 版本 `metadata.fact_check`
- 冲突项返回与前端标红数据
- 验收：20 组人工对照，冲突检出率 ≥98%

### S3.4 F7 L1/L2 短路（可后置）

- 意图归一化 + 快照校验 + 复用可见
- 不阻塞 S3 创作主链路；如果时间不够，单独排到 S3 之后

---

## 9. 扩展点矩阵

| 以后要加什么 | 需要改什么 | 不需要改什么 |
|---|---|---|
| 新内容形态（如 FAQ） | 新增 `skills` + `skill_versions` 行 | 执行器、任务表、API 路由 |
| 新工具（如翻译、图片生成） | 新增 `tools` + `tool_versions` + handler 注册 | Skill 表结构、Agent Runtime |
| 新模型/降级模型 | 修改 Skill 的 `model_policy` 新版本 | 代码分支 |
| 工作区自定义 Skill | 插入 `workspace_id` 非空的 Skill 行 | 表结构 |
| MCP Tool | `tools.kind='MCP'` + 适配器 | `tool_calls` 表结构 |
| 新审核规则 | 新增 Tool 或 guard | 内容表结构 |
| 新创作链路 | 新增 Skill 的 `steps` | `agent_runs` / `tasks` |

---

## 10. 验收总表

| 项 | 标准 |
|---|---|
| 能力注册表 | 新增一个形态只插数据，不改执行器 |
| 契约 | 所有 Skill 有 input/output schema，未通过不入库 |
| 权限 | Tool 调用受 allowlist + side_effect + 工作区权限约束 |
| 审计 | 每次 Skill/Tool 调用可查到输入、输出、耗时、成本 |
| 变体 | 同组可查、可脱钩、母文不变 |
| 事实 | 冲突可检出、可回退、未校验必须显式标记 |
| 回归 | 现有 382 passed 不降；新增用例覆盖注册表、执行、变体、事实校验 |

---

## 11. 主要风险

| 风险 | 应对 |
|---|---|
| 能力层做成通用 Agent 框架 | 冻结「Skill 是预定义步骤，Tool 是白名单能力」，不引入自由规划 |
| 过早开放自定义 Tool | S3 只做内置 Tool；工作区自定义放到后续 |
| Skill 版本膨胀 | 只允许新增版本，不允许改旧版本；UI 只显示 current_version |
| 事实校验误报 | 先只比数字/人名/时间/专有名词，不做语义等价判断 |
| 变体与母文漂移 | 共享事实基底 + `fact.check` + 版本 metadata 留痕 |
| 成本失控 | 每个 Skill 有独立 budget，沿用 `agent_runs` 预算上限 |

---

## 12. 最终判断

S3 的关键不是「四种形态」，而是**把创作能力从代码里搬到可版本化的注册表里**。

只要 S3.0 的 Skill/Tool 契约立住，后面加第五种、第十种形态，加翻译、配图、事实核查、MCP 工具，都不需要再动任务表和执行器。

如果 S3 直接写四个 handler，短期能交付，但每加一种形态都会复制一份 prompt、一份校验、一份记账逻辑，三个月后必然变成第二套生成引擎。
