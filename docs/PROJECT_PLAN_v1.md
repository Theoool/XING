# XING 项目形态、项目结构与开发规划 v1

> 版本：v1.0  
> 日期：2026-12-02  
> 依据：`docs/PRD.md`、当前 `D:\2026\XING` 代码  
> 注意：§1 的产品形态已被 `docs/PRD.md` 取代（资产工作台 → 创作平台）。本文只保留项目结构、架构、测试与运维部分。
> 结论：**收缩为“内容资产工作台”，冻结内容工厂主链路，P0 只证明“导进来 → 问得出 → 用得上”。**

---

## 0. 一页结论

### 0.1 项目形态

**XING = 单人优先、团队可扩展的 Web 内容资产工作台。**

- 桌面优先的 Web 应用
- 资产库是系统记录（system of record）
- RAG 对话是主入口
- 内容生成是动作，不是首页
- 不做发布、运营、绩效、复杂审批
- P0 单人单工作区；多工作区/团队保留架构，但 UI 后置
- 复用现有 FastAPI + Vue 3 + PostgreSQL/pgvector + Redis + MinIO
- 现有“选题—取证—写作—审核”内容工厂链路**冻结**，不进入 P0 主路径

### 0.2 一句话

> **先把“内容资产 + RAG 对话”做成一个可用的闭环，再谈内容工厂、团队协作和 IP 运营。**

### 0.3 P0 成功标准

> 用户导入 3–5 篇内容，5 分钟内问出一个只有这些内容能回答的问题，得到带引用的回答，并愿意把回答保存成资产。

---

## 1. 项目形态确定

> **本章 §1.1 / §1.3 / §1.4 的产品形态已作废，以 `docs/PRD.md` 为准。**
>
> 已知冲突：
> - 本章称首页是"工作台（最近资产/对话）"，新方向首页是**创作台**
> - 本章称"选题台冻结，不进一级导航"，新方向要把选题台改造为**创意板**
> - 本章称"写作台降级为生成动作"，新方向写作是创意链路的一环（brief → 初稿）
>
> §1.2 技术形态与 §2 现状盘点仍然有效。

### 1.1 产品形态

| 维度 | 决定 |
|---|---|
| 形态 | Web 应用，桌面优先，移动端只保证可读 |
| 核心对象 | 内容资产（Asset），不是“文章” |
| 主入口 | 对话 + 内容库 |
| 生成 | 资产详情/对话里的动作，不是独立首页 |
| 组织 | P0 单工作区；多工作区/团队 P1 |
| 协作 | P0 单人；权限/成员 P1 |
| 审批 | 不做审批链；`READY` 署名 |
| 发布 | 不做 |
| 绩效 | 不做 |
| 计费 | 不做 |
| AI 形态 | Skills + Tools + Prompts，不是“更多 Agent” |
| 数据形态 | 资产 + 版本 + 关系 + 分块 + 引用 |

### 1.2 技术形态

| 层 | 选型 | 处理 |
|---|---|---|
| 前端 | Vue 3 + Vite + TS + Pinia + Tailwind 4 | 保留 |
| 后端 | FastAPI + SQLAlchemy async + Pydantic | 保留 |
| 数据库 | PostgreSQL 18 + pgvector | 保留 |
| 缓存/队列 | Redis 7.4 | 保留 |
| 对象存储 | MinIO / S3 | 保留 |
| 检索 | 现有 hybrid + RRF | 扩展 contents 入湖 |
| 模型 | 现有 provider/runtime | 保留；新增 skill 调用 |
| 任务 | 现有 tasks/worker | 保留；新增 ingest/classify handler |
| 租户 | 现有 RLS | 保留；P0 单工作区 UI |

### 1.3 不做什么（项目级）

- 不做通用 Agent 平台
- 不做发布/排期/渠道分发
- 不做阅读/互动/转化/绩效
- 不做多级审批
- 不做视频剪辑/数字人
- 不做计费/套餐/发票
- 不做外部平台 API
- 不做“大而全”的 CMS

### 1.4 关键产品决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 首页是什么 | 工作台（最近资产/对话/首次价值） | 不是空白写作框 |
| 内容库和知识库是否分开 | 合并为一个资产库 | 用户不关心“知识/内容”的工程区分 |
| 选题台是否保留 | 冻结，不进一级导航 | 避免两个产品 |
| 写作台是否保留 | 降级为“生成”动作 | 生成不是主入口 |
| 战略/档案是否保留 | 隐藏，P1 可选 | P0 不需要重配置 |
| 审批是否保留 | 改为 READY 署名 | 降低阻塞 |
| 多工作区是否 P0 | 否 | 先验证单用户闭环 |
| 团队是否 P0 | 否 | 先验证个人价值 |

---

## 2. 现状盘点

### 2.1 可复用资产

| 模块 | 现状 | 处理 |
|---|---|---|
| 认证/会话 | 完整 | 保留 |
| 工作区/成员/RLS | 完整 | 保留；P0 隐藏团队 UI |
| 内容/版本 | 完整 | 扩展为资产 |
| 知识库/解析/分块/embedding | 完整 | 复用为导入链路 |
| 检索 hybrid + RRF | 完整 | 扩展 contents 入湖 |
| 任务队列/租约/worker | 完整 | 复用 ingest/classify |
| 模型 runtime/成本/回放 | 完整 | 复用 |
| Prompt 组装 | 完整 | 扩展模板 |
| 对象存储 | 完整 | 复用 |
| 前端设计系统 | 完整 | 复用 |

### 2.2 需要冻结/隐藏的资产

| 模块 | 原因 | 处理 |
|---|---|---|
| 选题台 TopicStudio | 与“资产+对话”主线冲突 | 隐藏/冻结 |
| 七环选题管线 | 不是 P0 核心 | 冻结，不删代码 |
| 写作台 WritingView | 生成不是主入口 | 降级/隐藏 |
| 内容战略 StrategyView | P0 不需要 | 隐藏，P1 可选 |
| IP 档案 ProfileView | P0 不需要 | 隐藏，P1 可选 |
| 任务流 TaskMonitor | 调试视图 | 收进高级 |
| 取证 TraceView | 调试视图 | 收进高级 |
| 成员 MembersView | P0 单人 | 隐藏，P1 |

**原则：不删除旧代码，先隐藏；避免 P0 被旧链路拖住。**

### 2.3 当前主要问题

1. 产品有“内容工厂”和“资产工作台”两个形态，入口冲突
2. 生成是主路径，资产和对话是附属
3. 分类/管理维度多，但没有主次
4. 审批链重，与“快速资产化”冲突
5. 检索只覆盖 knowledge，不覆盖 contents
6. 会话语义只支持写作，不支持“问全部内容”
7. 前端 8 个一级导航，认知负担高
8. 没有“首次价值”路径，冷启动重

---

## 3. 目标项目结构

### 3.1 仓库结构

```text
D:\2026\XING
├─ src/xing/
│  ├─ api/v1/
│  │  ├─ assets.py              # 新增：资产 CRUD/列表/版本/READY
│  │  ├─ ingest.py              # 新增：upload/url/paste
│  │  ├─ chat.py                # 新增：ASK 对话/保存为资产
│  │  ├─ search.py              # 新增：统一搜索
│  │  ├─ taxonomy.py            # P1：分类治理
│  │  ├─ collections.py         # P1：集合
│  │  ├─ contents.py            # 保留：兼容旧内容接口
│  │  ├─ conversations.py       # 扩展：WRITING/ASK
│  │  ├─ knowledge.py           # 保留：知识库
│  │  ├─ topics.py              # 冻结：旧选题管线
│  │  ├─ tasks.py               # 保留：任务/高级
│  │  └─ ...
│  ├─ services/
│  │  ├─ asset_service.py       # 新增：资产领域服务
│  │  ├─ ingest_service.py      # 新增：导入编排
│  │  ├─ chat_service.py        # 新增：ASK 对话
│  │  ├─ classification_service.py # 新增：自动分类
│  │  ├─ content_service.py     # 扩展：资产/版本/READY
│  │  ├─ conversation_service.py# 扩展：会话分裂
│  │  ├─ knowledge_service.py   # 保留
│  │  └─ ...
│  ├─ skills/
│  │  ├─ base.py                # Skill 协议/输入输出
│  │  ├─ ingest.py              # 导入/摘要/分类
│  │  ├─ classify.py            # 多维分类
│  │  ├─ chat.py                # RAG 问答
│  │  ├─ generate.py            # 从资产/对话生成
│  │  └─ registry.py            # P1：注册/版本/评估
│  ├─ tools/
│  │  ├─ registry.py            # Tool 注册
│  │  ├─ asset_tools.py         # 资产读写
│  │  ├─ knowledge_tools.py     # 知识检索
│  │  └─ chat_tools.py          # 引用/保存
│  ├─ prompts/
│  │  ├─ templates/
│  │  │  ├─ chat_with_content.md
│  │  │  ├─ classify_content.md
│  │  │  ├─ ingest_summary.md
│  │  │  └─ generate_content.md
│  │  └─ registry.py            # P1：Prompt Registry
│  ├─ models/
│  │  ├─ content.py             # 扩展：asset_type/asset_kind/status/ready_*
│  │  ├─ conversation.py        # 扩展：kind=ASK + scope
│  │  ├─ knowledge.py           # 扩展：source_asset_id
│  │  └─ ...
│  ├─ worker/handlers/
│  │  ├─ ingest_content.py      # 新增：解析/分块/embedding/摘要
│  │  ├─ classify_content.py    # 新增：自动分类
│  │  └─ ...
│  ├─ retrieval/                # 扩展：knowledge + contents 双源
│  ├─ storage/                  # 保留
│  ├─ context/                  # 保留：上下文装配
│  ├─ search/                   # 保留：外部检索
│  └─ ...
├─ web/src/
│  ├─ views/
│  │  ├─ HomeView.vue           # 新增：工作台
│  │  ├─ LibraryView.vue        # 新增：内容库
│  │  ├─ AssetDetailView.vue    # 新增：资产详情
│  │  ├─ ChatView.vue           # 新增：对话
│  │  ├─ SettingsView.vue       # 保留
│  │  ├─ TopicStudio.vue        # 隐藏/冻结
│  │  ├─ WritingView.vue        # 隐藏/可选
│  │  ├─ StrategyView.vue       # 隐藏
│  │  ├─ ProfileView.vue        # 隐藏
│  │  ├─ TaskMonitor.vue        # 高级
│  │  ├─ TraceView.vue          # 高级
│  │  └─ MembersView.vue        # P1
│  ├─ components/
│  │  ├─ library/ AssetCard/AssetList/FilterBar/IngestDialog
│  │  ├─ asset/ AssetHeader/AssetBody/AssetMeta/AssetRelations
│  │  ├─ chat/ ChatPanel/Message/CitationCard/ScopePicker/SaveAsAsset
│  │  └─ common/
│  ├─ api/
│  │  ├─ assets.ts
│  │  ├─ ingest.ts
│  │  ├─ chat.ts
│  │  ├─ search.ts
│  │  └─ ...
│  ├─ stores/
│  │  ├─ library.ts
│  │  ├─ chat.ts
│  │  └─ ...
│  └─ router.ts                 # 4 个一级路由 + 旧路由兼容
├─ alembic/versions/
│  └─ 0019_asset_workspace.py   # 新增
├─ tests/
│  ├─ test_asset_service.py
│  ├─ test_asset_api.py
│  ├─ test_ingest.py
│  ├─ test_classification.py
│  ├─ test_chat_rag.py
│  ├─ test_ready_status.py
│  ├─ test_asset_rls.py
│  └─ ...
├─ docs/
│  ├─ PRD.md
│  ├─ PROJECT_PLAN_v1.md
│  └─ ...
└─ ...
```

### 3.2 模块边界

| 层 | 职责 | 不做什么 |
|---|---|---|
| `api/v1` | HTTP 契约、鉴权、参数校验 | 不写业务逻辑 |
| `services` | 领域逻辑、事务、权限 | 不拼 prompt |
| `skills` | 内容能力编排：导入/分类/问答/生成 | 不直接写 SQL |
| `tools` | 确定性函数：检索/读写资产 | 不做模型决策 |
| `prompts` | 模板、变量、版本 | 不写业务规则 |
| `agents` | 模型/provider/runtime | 不再扩业务 Agent |
| `retrieval` | 混合检索/融合 | 不感知产品页面 |
| `worker` | 长任务执行 | 不做同步请求 |
| `web` | 交互与展示 | 不做权限判断 |

### 3.3 数据模型目标

**复用：**

- `workspaces` / `workspace_members`
- `contents` / `content_versions`
- `knowledge_assets` / `knowledge_items` / `knowledge_chunks`
- `conversations` / `conversation_messages`
- `tasks` / `agent_runs` / `llm_calls`
- `approvals`（可选）

**扩展：**

- `contents`：`asset_type`、`asset_kind`、`summary`、`source_type`、`source_ref`、`parent_asset_id`、`collection_id`、`visibility`、`language`、`ready_at`、`ready_by`
- `conversations`：`kind=ASK`、`scope_type`、`scope_id`
- `knowledge_items`：`source_asset_id`

**新增：**

- `content_chunks`（P0）
- `asset_events`（P0）
- `content_collections`（P1）
- `content_asset_links`（P1）
- `content_tags` / `content_asset_tags`（P1）
- `prompt_templates`（P1）
- `skills` / `skill_runs`（P1）

**迁移：**

- `contents.status` 收为 `DRAFT/READY/ARCHIVED`
- `sync_content_status_from_approval` 的 `REJECTED/CANCELLED` 落点改为 `DRAFT`
- `content_service.add_version` 不再写 `REVIEW`
- 删除 `PRODUCING/PUBLISHED` 死值
- `trg_contents_approval_guard` 可保留，不挡 `READY`

---

## 4. 目标架构

### 4.1 系统架构

```text
Vue 3 Web
  ├─ HomeView
  ├─ LibraryView
  ├─ AssetDetailView
  ├─ ChatView
  └─ SettingsView
        │
        ▼
FastAPI /api/v1
  ├─ assets
  ├─ ingest
  ├─ chat
  ├─ search
  └─ ...
        │
        ├─ services
        │   ├─ asset_service
        │   ├─ ingest_service
        │   ├─ chat_service
        │   └─ classification_service
        │
        ├─ skills
        │   ├─ ingest
        │   ├─ classify
        │   ├─ chat
        │   └─ generate
        │
        ├─ tools
        │   ├─ search_assets
        │   ├─ get_asset
        │   ├─ create_asset
        │   └─ ...
        │
        ├─ retrieval
        │   ├─ knowledge_chunks
        │   └─ content_chunks
        │
        └─ agents/runtime
            ├─ provider
            ├─ llm_calls
            └─ cost
        │
        ▼
PostgreSQL + pgvector / Redis / MinIO
```

### 4.2 核心数据流

#### 导入

```text
upload/url/paste
→ storage/parse
→ contents(asset_kind=SOURCE)
→ chunk
→ embedding
→ content_chunks
→ classify (asset_type/topic/audience)
→ asset_events
```

#### 对话

```text
ASK conversation
→ query understanding
→ retrieval(knowledge_chunks + content_chunks)
→ context builder
→ LLM
→ citations
→ answer
→ save as asset (optional)
```

#### 生成

```text
selected assets / collection / conversation
→ generate skill
→ new contents(asset_kind=DERIVED)
→ chunk + embed
→ link to sources
```

#### 状态

```text
DRAFT → READY (ready_by/ready_at) → ARCHIVED
```

### 4.3 关键架构决策

| 编号 | 决策 | 理由 |
|---|---|---|
| ADR-01 | 用 `contents` 做资产表，不新建 `assets` | 复用版本/权限/RLS，避免双写 |
| ADR-02 | 新增 `content_chunks`，扩展现有 retrieval | 不重写已调好的 RRF/HNSW |
| ADR-03 | 会话拆 `WRITING`/`ASK` | 避免写作动作链污染 RAG |
| ADR-04 | 原子写 `knowledge_items`，不建 `SNIPPET` | 复用现有知识模型 |
| ADR-05 | `READY` = 署名，不是审批链 | 降低阻塞，保留责任 |
| ADR-06 | P0 单工作区，多租户 schema 保留 | 先验证单用户价值 |
| ADR-07 | `skills`/`tools`/`prompts` 分层 | 避免 prompt 散落、工具重复 |
| ADR-08 | 不做发布/绩效 | 先闭合“资产+对话” |

---

## 5. 开发规划

### 5.1 Phase 0：验证（1 周，不写代码）

**目标：** 确认 L1–L3，避免做错方向。

任务：

- 找 3 位真实创作者
- 每人导入 5 篇
- 观察第一句话
- 记录导入耗时、是否保存、是否二次使用
- 确认 READY 语义、主入口、标签维度

**Go/No-Go：**

- 5 篇导入 <30 分钟
- 第一句话是“问内容”，不是“帮我写”
- 至少 1 次保存/复用
- 否则暂停 P0，改产品形态

### 5.2 P0：资产 + 对话闭环（6–8 周，1.5 人）

#### Sprint 1（W1–W2）：资产地基

- P0-01 数据模型与迁移 `0019`
- P0-02 资产服务/API
- P0-03 内容库 UI
- P0-04 资产详情/版本

**交付：** 可以创建、列表、打开、编辑、版本化资产。

#### Sprint 2（W3–W4）：导入与分类

- P0-05 upload/url/paste 导入
- P0-06 解析/分块/embedding worker
- P0-07 自动分类（asset_type/topic/audience）
- 首次价值路径：导入 3 篇 → 提问

**交付：** 导入 5 篇，自动分类，5 分钟内可问。

#### Sprint 3（W5–W6）：RAG 对话

- P0-08 `ASK` 会话 + scope
- P0-09 双源检索 + citations
- P0-10 保存为资产
- ChatView / CitationCard / SaveAsAsset

**交付：** 问内容 → 带引用回答 → 保存为资产。

#### Sprint 4（W7–W8）：轻状态与验收

- P0-11 `READY` / `ARCHIVED` + audit
- P0-12 权限/RLS/错误处理
- P0-13 E2E/性能/验收
- 空态/加载/错误/引导

**交付：** P0 内测版。

### 5.3 P0 WBS

| ID | 任务 | 估算 | 依赖 |
|---|---|---|---|
| P0-01 | 数据模型与迁移 | 3d | — |
| P0-02 | 资产服务/API | 4d | P0-01 |
| P0-03 | 内容库 UI | 5d | P0-02 |
| P0-04 | 资产详情/版本 | 3d | P0-02 |
| P0-05 | 导入 upload/url/paste | 5d | P0-01 |
| P0-06 | 解析/分块/embedding | 4d | P0-05 |
| P0-07 | 自动分类 | 3d | P0-06 |
| P0-08 | ASK 会话/scope | 3d | P0-01 |
| P0-09 | 双源检索/citations | 4d | P0-06 |
| P0-10 | 保存为资产 | 2d | P0-09 |
| P0-11 | READY/状态迁移/audit | 3d | P0-01 |
| P0-12 | 权限/RLS/错误处理 | 2d | P0-02 |
| P0-13 | E2E/性能/验收 | 4d | 全部 |

**合计约 45 人日。**  
1.5 人约 6–7 周；1 人约 9 周；加缓冲为 6–8 周 / 8–10 周。

### 5.4 P1：丰富度（4–6 周）

- 完整标签治理（5 个标签维度，6–8 上限）
- 集合管理（系列/项目/客户）
- 变体生成 + 父子关系
- 内容原子提取 → `knowledge_items`
- 批量操作
- Prompt/Tool/Skill Registry
- 相似资产合并
- 多工作区/团队基础

### 5.5 P2：进阶（4–6 周）

- 资产图谱
- 对比/找矛盾
- 多 IP 组合视图
- Content Recipe
- Skill 评估/A/B
- 外部 API

---

## 6. 质量与测试

### 6.1 测试金字塔

| 层 | 内容 | 工具 |
|---|---|---|
| 单元 | service、schema、chunker、fusion、classification | pytest |
| 集成 | API、DB、RLS、worker、storage | pytest + Postgres |
| E2E | 导入 3 篇 → 提问 → 引用 → 保存 | Playwright/脚本 |
| 评估 | 分类/检索/引用黄金集 | pytest + JSONL |

### 6.2 黄金集

- **分类**：100 个资产，人工标注 `asset_type/topic/audience`，一致率 ≥75%
- **RAG**：50 个问答对，回答有依据率 ≥90%
- **引用**：30 个对抗问题，引用准确率 ≥90%
- **无依据**：0 条明显编造（抽检）

### 6.3 性能

- 检索 p95 <500ms
- 首 token <3s
- 完整回答 p95 <15s
- 1MB PDF 解析 <30s
- 50 个资产导入 <10 分钟（不含人工复制）

### 6.4 安全

- 跨工作区访问 403/404
- RLS 回归测试
- 资产内容视为不可信，防提示词注入
- 工具写操作需明确意图
- 成本/调用记录可追溯

### 6.5 质量门禁

每次合并必须通过：

```bash
make lint
make typecheck
make test
make ormcheck
make dbsmoke
make rlscheck
cd web && npm run typecheck && npm run build
```

---

## 7. 发布与运维

### 7.1 发布阶段

| 阶段 | 范围 | 周期 | 目标 |
|---|---|---|---|
| 内部 alpha | 3 个创作者 | 2 周 | 验证闭环 |
| 封闭 beta | 10 个创作者 | 4 周 | 验证留存/复用 |
| P0 release | 小范围 | 视数据 | 进入 P1 |

### 7.2 特性开关

- `ASSET_WORKSPACE_ENABLED`
- `ASK_CHAT_ENABLED`
- `AUTO_CLASSIFY_ENABLED`
- `CONTENT_CHUNKS_ENABLED`
- `READY_STATUS_ENABLED`

### 7.3 观测

- API 错误率/延迟
- 任务失败率/重试
- LLM 成本/调用
- 检索命中率/引用准确率
- “找不到”率
- 导入成功率/耗时

### 7.4 迁移策略

- 先加列/加表，后改约束
- 破坏性迁移带 feature flag
- 迁移前查数据分布
- 每个迁移有 downgrade
- 生产迁移前备份

---

## 8. 团队与分工

### 8.1 最小配置

| 角色 | 投入 | 职责 |
|---|---|---|
| 产品/设计 | 0.5 | PRD、交互、验收 |
| 后端 | 1.0 | 模型/迁移/API/检索/worker |
| 前端 | 1.0 | 4 个页面/组件/交互 |
| QA | 0.25 | 黄金集/E2E/回归 |

### 8.2 单人模式

顺序：

1. 数据模型/迁移
2. 资产服务/API
3. 内容库 UI
4. 导入/分类
5. 对话/引用/保存
6. READY/验收

预计 8–10 周。

### 8.3 协作节奏

- 周一：计划/拆任务
- 周三：Demo/风险
- 周五：验收/回顾
- 每个 Sprint 结束必须可演示

---

## 9. 里程碑与验收

| 里程碑 | 交付 | 验收 |
|---|---|---|
| M0 | 验证报告 | 3 位用户，5 篇导入，第一句话 |
| M1 | 资产地基 | 创建/列表/详情/版本 |
| M2 | 导入分类 | 5 篇导入，自动分类 |
| M3 | RAG 对话 | 10 问，8 个带引用 |
| M4 | 保存资产 | 对话结果可保存/关联 |
| M5 | P0 内测 | 验收标准全过 |

### P0 验收清单

- [ ] 导入 5 个资产，全部解析成功
- [ ] 4/5 有自动分类
- [ ] 10 个问题，8 个引用 ≥1 资产
- [ ] 抽查 0 条无依据断言
- [ ] 对话保存为资产，关联来源
- [ ] READY 一键，无需审批
- [ ] 跨工作区 403/404
- [ ] 首次价值 <5 分钟
- [ ] 六道质量门禁全绿

---

## 10. 风险与应对

| 风险 | 概率 | 影响 | 应对 |
|---|---|---|---|
| 旧链路拖累 P0 | 高 | 高 | 冻结，不重构；新路由隔离 |
| 冷启动导入太重 | 高 | 高 | 3 篇首次价值路径 |
| RAG 胡编 | 中 | 高 | Grounded、引用校验、找不到就说 |
| 分类漂移 | 中 | 中 | 5 维、6–8 上限、治理 |
| 权限泄漏 | 低 | 高 | RLS/scope 测试 |
| 提示词注入 | 中 | 中 | 不可信数据、边界、工具权限 |
| 成本/延迟 | 中 | 中 | 预算、缓存、rerank、p95 |
| 范围膨胀 | 高 | 高 | P0 只 4 项；其他 P1/P2 |
| 迁移失败 | 中 | 高 | 先查数据、可回滚、备份 |
| UI 复杂 | 中 | 中 | 4 个一级导航、渐进披露 |

---

## 11. 立即执行的 10 个动作

1. 确认项目形态：内容资产工作台，不是内容工厂
2. 隐藏旧导航：选题台/写作台/战略/档案/任务流/取证
3. 跑 3 用户验证，记录第一句话
4. 写迁移 `0019_asset_workspace`
5. 建 `asset_service` + `/assets` API
6. 建 `LibraryView` + `AssetDetailView`
7. 建 `ingest` + `content_chunks`
8. 建 `ASK` 会话 + 双源检索 + citations
9. 建 `READY` + audit
10. 跑 P0 验收清单

---

## 12. 一句话总结

> **把 XING 从“内容工厂”收缩成“内容资产工作台”：先让用户导进来、问得出、用得上；内容工厂、团队协作、发布运营都往后放。**
