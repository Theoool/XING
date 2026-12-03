# XING P1 后端需求文档与开发计划

> 版本：v1.0  
> 日期：2026-12-03  
> 范围：**仅后端服务**  
> 约束：**不修改 `web/` 下任何文件**；所有改动限定在 `src/xing/`、`alembic/`、`tests/`、`docs/`  
> 当前基线：`8c8e2fb`

---

## 0. 结论

P1 后端的目标不是继续堆功能，而是补齐三件真正需要服务端保证的事：

1. **内容组织可治理**：标签合并、使用次数、批量打标、批量移动集合
2. **内容资产可复用**：从资产抽取观点/证据/案例，形成可确认、可追溯的原子
3. **AI 能力可运营**：Prompt / Tool / Skill 版本化、激活、回滚、执行记录

P1 后端完成后再接前端，避免前端反复适配未稳定的 API。

---

## 1. 范围

### 1.1 做

- 标签治理：合并、使用次数、统计
- 资产批量操作：批量打标、批量移动集合、批量归档
- 资产相似度检测
- 资产合并（归档来源，保留主资产）
- 内容原子抽取：`knowledge_items` 接入 `source_asset_id`
- Prompt / Skill / Tool Registry
- Skill 执行记录与最小评估
- 所有新表 RLS、授权、迁移、测试、OpenAPI/API 文档

### 1.2 不做

- 不改任何前端页面、组件、路由、store、API client
- 不做发布、排期、渠道分发
- 不做阅读/互动/转化/绩效
- 不做视频、数字人、自动剪辑
- 不做复杂审批链
- 不做计费、套餐、发票
- 不做企业 SSO、私有化部署
- 不做通用 Agent 平台

---

## 2. 当前后端基线

已具备：

- 内容资产：`contents` / `content_versions` / `content_chunks`
- 检索：`knowledge_chunks + content_chunks` 双源 + RRF
- ASK：`conversations.kind=ASK` + 引用 + 保存为资产
- 组织：`content_tags` / `content_asset_tags` / `content_collections`
- 变体：`contents.parent_asset_id` + `POST /assets/{id}/variants`
- 权限：RLS + 角色 + 租户路径
- 运行时：`agent_runs` / `llm_calls` / 成本记账

当前缺口：

- 标签不能合并，没有使用次数
- 没有批量打标/批量移动集合
- 没有相似资产与合并
- `knowledge_items.asset_id` 仍是 NOT NULL，无法挂到内容资产
- 没有 Prompt / Skill Registry
- 没有 Skill 执行记录

---

## 3. 工作包

## B1. 标签治理与批量操作（1 周）

### 需求

1. 标签使用次数
2. 标签合并
3. 批量给资产打标/移除标签
4. 批量移动资产到集合
5. 批量归档资产
6. 资产按标签筛选

### API

```text
GET  /workspaces/{ws}/taxonomy/tags?with_usage=true
GET  /workspaces/{ws}/taxonomy/stats
POST /workspaces/{ws}/taxonomy/tags/{tag_id}/merge
POST /workspaces/{ws}/assets/batch/tags
POST /workspaces/{ws}/assets/batch/collection
POST /workspaces/{ws}/assets/batch/archive
GET  /workspaces/{ws}/assets?tag_ids=...
```

### 关键规则

- 合并标签：把来源标签的 `content_asset_tags` 指向目标标签
- 目标标签已存在同一资产 → 去重，不重复插入
- 合并后来源标签 `ARCHIVED`
- 批量操作返回逐条结果：

```json
{
  "succeeded": ["asset-id-1"],
  "failed": [{"asset_id": "asset-id-2", "code": "ASSET_ARCHIVED", "message": "..."}]
}
```

- 批量接口幂等：重复执行不产生重复标签/重复移动
- 单次批量上限 100 个资产
- 所有跨租户资产在服务层返回 404，不暴露存在性

### 验收

- 合并 2 个标签后，资产标签无重复
- 标签使用次数与 `content_asset_tags` 一致
- 100 个资产批量打标 p95 < 2s（本地基准）
- 跨租户批量操作 404
- 归档资产不能被批量打标（逐条失败，不整批失败）

---

## B2. 内容原子提取（1.5 周）

### 需求

从一篇内容资产中抽取：

- 观点（OPINION）
- 证据（KNOWLEDGE）
- 案例（CASE）
- 经历（EXPERIENCE）
- 品牌/产品信息（BRAND / PRODUCT）

原子必须：

- 能回溯到 `source_asset_id`
- 能回溯到来源版本
- quote 必须是原文子串（机检）
- 默认未确认，人工确认后才作为“事实”
- 重跑不重复

### 数据模型

修改 `knowledge_items`：

```text
asset_id              → 允许 NULL（原文知识仍关联 knowledge_assets）
source_asset_id       → 新增，关联 contents(id) ON DELETE SET NULL
source_version_number → 新增
extraction_run_id     → 新增
CHECK (asset_id IS NOT NULL OR source_asset_id IS NOT NULL)
```

新增索引：

```text
(source_asset_id, source_version_number)
(workspace_id, kind, confirmed_by_user)
```

### API

```text
POST  /workspaces/{ws}/assets/{asset_id}/atoms:extract
GET   /workspaces/{ws}/assets/{asset_id}/atoms
GET   /workspaces/{ws}/atoms?kind=OPINION&confirmed=true
PATCH /workspaces/{ws}/atoms/{atom_id}
POST  /workspaces/{ws}/atoms/{atom_id}/confirm
```

### 执行方式

- `POST atoms:extract` 返回 `202 + task_id`
- worker task：`extract_atoms`
- 输入：`asset_id`、`base_version`、`max_atoms`
- 输出：原子列表 + 被丢弃的 quote 数
- 重跑策略：
  - 同一资产同一版本，先删未确认的旧原子
  - 已确认原子保留
  - 用内容 hash 去重

### Prompt 规则

- 只允许从正文抽，不允许补全
- 每条原子必须带 `quote`
- 无法给出原文 quote 的候选直接丢弃
- 输出结构化 JSON，走 `runtime.call_structured`

### 验收

- 一篇 2000 字文章至少抽出 3 条有效原子
- 伪造 quote 被丢弃
- 每条原子 `source_asset_id` 正确
- 未确认原子不进入“事实”检索
- 重跑不产生重复原子
- 跨租户抽取 404
- ASK 能引用原子来源

---

## B3. Prompt / Tool / Skill Registry（1.5 周）

### 需求

把散落在代码里的 prompt 与 skill 变成可版本化、可激活、可回滚的注册表。

P1 只做三件事：

1. 版本化
2. 激活/回滚
3. 执行记录

不做可视化编排、不做市场、不做任意 DAG。

### 数据模型

#### `prompt_templates`

```text
id, workspace_id (NULL = 全局), name, version, template,
variables jsonb, model_config jsonb, status, eval_score,
created_by, created_at
UNIQUE (workspace_id, name, version)
```

#### `skills`

```text
id, workspace_id (NULL = 全局), name, version, description,
prompt_template_id, tools jsonb, input_schema jsonb,
output_schema jsonb, status, eval_score, created_at
UNIQUE (workspace_id, name, version)
```

#### `skill_runs`

```text
id, workspace_id, skill_id, agent_run_id,
input jsonb, output jsonb, status, error,
latency_ms, cost, created_at
```

### API

```text
GET  /workspaces/{ws}/prompts
POST /workspaces/{ws}/prompts
POST /workspaces/{ws}/prompts/{id}/activate
POST /workspaces/{ws}/prompts/{id}/rollback

GET  /workspaces/{ws}/skills
POST /workspaces/{ws}/skills
POST /workspaces/{ws}/skills/{id}/activate
POST /workspaces/{ws}/skills/{id}/run
GET  /workspaces/{ws}/skill-runs
```

### 关键规则

- 同一 `name` 同时只能有一个 `ACTIVE` 版本
- 激活新版本不删除旧版本
- 回滚 = 激活历史版本
- Skill 只能引用本工作区或全局 Prompt
- Skill run 记录成本、耗时、输入输出摘要
- 不在 `skill_runs` 里存思维链

### 验收

- 同一 Skill 切换 Prompt 版本后行为可复现
- 回滚后旧版本重新生效
- 每次 run 可在 `skill_runs` 查到
- 跨租户 Skill/Prompt 404
- 现有 Agent 行为不变（Registry 只服务新 Skill）

---

## B4. 相似资产与合并（1 周）

### 需求

1. 找相似资产
2. 合并重复/派生资产
3. 保留标签、集合、关系
4. 来源资产归档而不是删除

### 数据模型

`contents` 新增：

```text
merged_into_id uuid NULL REFERENCES contents(id) ON DELETE SET NULL
```

### API

```text
GET  /workspaces/{ws}/assets/{asset_id}/similar?k=5
POST /workspaces/{ws}/assets/{asset_id}/merge
```

Merge 请求：

```json
{
  "source_asset_ids": ["..."],
  "mode": "archive_sources"
}
```

### 合并规则

- 主资产保留
- 来源资产：
  - 标签并入主资产（去重）
  - 若主资产没有集合，继承第一个来源集合
  - `parent_asset_id` 不覆盖
  - `merged_into_id = 主资产`
  - 状态 `ARCHIVED`
- 不物理删除内容与版本
- 合并幂等
- 合并后来源资产不能再被单独编辑

### 相似度

- 复用 `content_chunks` 向量
- 按 `content_id` 聚合最高分
- 排除自己、已归档、其他租户
- 返回分数 + 标题 + 集合 + 状态

### 验收

- 合并后主资产标签无重复
- 来源资产归档且 `merged_into_id` 正确
- 合并可重复执行
- 跨租户合并 404
- 相似资产不跨租户

---

## B5. 团队与统计（0.5–1 周）

### 需求

- 工作区资产统计
- 按状态/类型/集合/标签聚合
- 成员角色复用现有权限
- 所有新表 RLS 与授权

### API

```text
GET /workspaces/{ws}/stats/assets
GET /workspaces/{ws}/stats/taxonomy
GET /workspaces/{ws}/stats/usage
```

返回：

- 资产总数/READY/ARCHIVED
- 按类型/集合分布
- 标签使用次数
- 近 7 天新增/更新
- 模型/检索成本汇总（来自 `llm_calls`）

### 验收

- 统计与明细查询一致
- 跨租户不可见
- 空工作区返回 0 而不是 404

---

## 4. 迁移计划

| 迁移 | 内容 |
|---|---|
| `0022_atoms_source_asset` | `knowledge_items.asset_id` 可空；新增 `source_asset_id` / `source_version_number` / `extraction_run_id`；索引与 CHECK |
| `0023_skill_registry` | `prompt_templates` / `skills` / `skill_runs`；RLS；授权 |
| `0024_asset_merge` | `contents.merged_into_id`；索引；合并约束 |
| `0025_stats_indexes` | 统计所需索引（如缺失） |

要求：

- 每个迁移可 downgrade
- 先加列/加表，后改约束
- 迁移前检查数据分布
- 所有新表有 RLS
- `alembic check` 空 diff

---

## 5. 开发排期

### 单人后端（约 5–6 周）

| 周 | 内容 | 交付 |
|---|---|---|
| W1 | B1 标签治理 + 批量操作 | API + 测试 |
| W2 | B2 原子数据模型 + 抽取 worker | 迁移 + worker + 测试 |
| W3 | B2 原子 API + 确认 + ASK 接入 | API + 验收 |
| W4 | B3 Prompt/Skill Registry | 三张表 + API + 测试 |
| W5 | B4 相似/合并 + B5 统计 | API + 测试 |
| W6 | 回归、OpenAPI、API.md、性能 | 全绿 + 文档 |

### 1.5 人后端（约 3.5–4.5 周）

- 一人负责 B1+B4+B5
- 一人负责 B2+B3
- 最后一周合并验收

---

## 6. 测试计划

### 单元

- 标签合并去重
- 批量结果逐条返回
- 原子 quote 子串机检
- 原子重跑去重
- Skill 激活唯一
- 合并幂等

### 集成

- API + PostgreSQL + RLS
- worker + task + agent_runs
- ASK 引用原子来源
- 统计与明细一致

### 安全

- 跨租户读/写/合并/抽取全部 404
- 新表 RLS 回归
- 批量接口不能跨租户
- Skill 不能引用其他租户 Prompt

### 性能

- 100 资产批量打标 p95 < 2s
- 相似资产检索 p95 < 500ms（10 万 chunk）
- 原子抽取任务可重试、可取消

### 文档

- `docs/API.md` 更新
- OpenAPI 快照
- 错误码表更新
- 迁移说明

---

## 7. 风险

| 风险 | 应对 |
|---|---|
| 原子抽取质量不稳 | quote 机检 + 人工确认 + 置信度 |
| 标签合并误伤 | 先预览影响数量，再执行；合并可回滚 |
| 批量操作部分失败 | 逐条结果，不整批回滚 |
| 合并后数据丢失 | 只归档不删除；`merged_into_id` 可追溯 |
| Registry 过度设计 | 只做版本/激活/回滚/执行记录 |
| `knowledge_items.asset_id` 改可空影响旧查询 | 全量回归 knowledge API；CHECK 保证至少一个来源 |
| 统计拖慢主库 | 先实时聚合，后续再物化 |

---

## 8. 完成定义（DoD）

每个工作包完成必须满足：

- 迁移可升级/降级
- `alembic check` 空 diff
- 新表 RLS + 授权
- 单元 + 集成 + 跨租户测试
- `ruff` / `mypy` 通过
- `docs/API.md` 更新
- 不改 `web/` 任何文件
- 现有 API 向后兼容

---

## 9. 立即执行

从 B1 开始：

1. 标签使用次数
2. 标签合并
3. 批量打标
4. 批量移动集合
5. 批量归档
6. 标签筛选

完成 B1 后进入 B2。
