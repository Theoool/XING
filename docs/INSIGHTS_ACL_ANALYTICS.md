# IP 证据、ACL、分析与重试

本批后端新增五组能力，前端已接入。

接入位置：
- 画像证据与观点分析：`desktop/src/views/InsightView.vue`
- 任务原地重试：`desktop/src/views/SettingsView.vue`
- 资产 / 集合 ACL：`desktop/src/components/ResourcePermissionsModal.vue`、`desktop/src/views/LibraryView.vue`
- 质量 / 成本看板：`desktop/src/views/operations/DashboardPanel.vue`
- 变体通用参数：`desktop/src/views/LibraryView.vue` 的派生变体弹窗

旧的同步 `POST /ip-profiles/derive` 已删除；画像只走带证据的异步 Recipe。

## 1. IP 画像字段证据

- `ip_profiles.evidence` / `evidence_gaps`
- `ip_profile_versions.evidence` / `evidence_gaps`
- `POST /workspaces/{workspace_id}/ip-profiles/derive-evidence` → 202 TaskRef（前端已接）
- 任务：`derive_profile_evidence`
- Recipe：`ip.profile`

Handler 会：
- 调用 `content.evidence_multi` 读取最近或指定资产（最多 20 篇）；
- 用 `ip.profile` 生成字段与逐字段引文；
- 逐条校验 quote 是否回指来源当前版本；
- 每个字段有效证据不足 2 条时写入 `evidence_gaps`，但不伪造证据；
- `voice` 用 `style.measure` 的确定性指标覆盖模型自述。

## 2. 观点聚类与变化

- 表：`ip_insight_snapshots`（`kind=OPINION_MAP`）
- Recipe：`ip.opinion_map`
- `POST /workspaces/{workspace_id}/ip-profiles/opinion-analysis` → 202（前端已接）
- `GET /workspaces/{workspace_id}/ip-profiles/opinion-analysis` → 最新快照

输出包含 clusters、points、changes、warnings。模型只给 `asset_id + quote + statement`；时间、标题由服务端补齐，非法引文会被丢弃。

## 3. 任务原地重试

- 表：`task_retries`
- `POST /workspaces/{workspace_id}/tasks/{task_id}/retry`
- `GET /workspaces/{workspace_id}/tasks/{task_id}/retries`
- 只允许 `FAILED` / `CANCELLED`
- 重置同一 task_id、清空租约与错误、递增 lease generation、保留 agent_runs 的 attempt 序号

## 4. 内容 / 集合 ACL

- `content_collections.visibility` / `created_by`
- `resource_acl`：资源类型 CONTENT/COLLECTION，主体 USER/ROLE，能力 READ/WRITE/MANAGE
- `GET/PUT /assets/{asset_id}/permissions`
- `GET/PUT /collections/{collection_id}/permissions`

语义：
- `WORKSPACE`：所有成员按角色读取；EDITOR+ 可写。
- `SHARED`：创建者、管理员、显式 USER/ROLE 授权可见；集合授权可继承给 SHARED 成员内容。
- `PRIVATE`：仅创建者与 OWNER/ADMIN。

RLS 已覆盖 contents、content_versions、content_chunks、asset_events、knowledge_items、knowledge_chunks、content_collections、content_collection_items、approvals。

## 5. 质量 / 成本看板

- `GET /workspaces/{workspace_id}/analytics/quality`
- `GET /workspaces/{workspace_id}/analytics/cost`
- 质量：WAGO、创意采纳率、创意→初稿、初稿→变体、导出使用率、信号/创意 groundedness、查询复用率
- 成本：按日、模型、purpose、task_type、agent 汇总
- 质量指标所有成员可读；成本仅 OWNER/ADMIN（`analytics:cost`）

## 6. 变体通用参数

`VariantGenerate.params` 接收任意 Recipe 输入字段，后端按该 Recipe 当前 `input_schema` 校验；`source_asset_id` 始终由服务端覆盖。
