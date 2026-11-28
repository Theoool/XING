# XING 1.0 工程规格（8 周）

> 依据：`docs/architecture/gap-audit.md`
> 基线：23 表 / 32 业务端点 / 9 个 handler / 4044 行测试
> 原则：**复用已验证的实现，不新建第二套；每个新依赖都要能说清「为什么不是它替代品」**

---

## 0. 决策冻结

六条按审计建议定案，后续不再讨论：

| # | 决策 | 生效形式 |
|---|---|---|
| 1 | IP Profile 与 `strategies` **并列 1:1** | 新表 `ip_profiles`，不复用 `strategies`；但**复用 `strategy_service` 的版本化实现模式**（不可变插入 + 指针 + 行锁递增） |
| 2 | 知识库解析到 **PDF + DOCX + MD + TXT + URL**，不做 OCR/ASR | 解析器接口预留 `kind`，OCR 与 ASR 后续作为新 kind 接入，不改表 |
| 3 | embedding **与 chat 同源**（同一网关、同一 key） | `text-embedding-v3`，1024 维，写入迁移与 HNSW 索引 |
| 4 | Trend 第一版**接受无平台讨论量** | 只有 RSS / 搜索 API / 用户自定义订阅；`trend_snapshots` 记录 `metric_source`，不伪造量级 |
| 5 | 视频**只做转录**，EDL 与渲染移出 1.0 | 只建 `media_assets` + `media_transcripts`；`productions` / `publications` 保持只有 ORM |
| 6 | 证据表按审计 §5.1 | `external_events` 独占「外部信息」权威；`evidence_items` 只做「引用视图」，不复制 title/url/时间 |

---

## 1. 架构调整

### 1.1 新增四个模块，只加这些

```
src/xing/
├── storage/          # 对象存储抽象（MinIO 实现 + 预签名）
│   ├── base.py       # Storage Protocol: put/get/presign_put/presign_get/delete
│   └── minio.py
├── knowledge/        # 知识域
│   ├── parser.py     # 文件 → 纯文本（按 mime 分派）
│   ├── chunker.py    # 文本 → 带 token 数的块
│   ├── embedding.py  # 批量向量化（走 runtime 记账）
│   └── service.py    # 资产/条目/分块的业务操作
├── retrieval/        # 检索即服务（向量 + 全文 + RRF）
│   ├── fusion.py     # RRF 融合（纯函数，可单测）
│   └── service.py    # search(workspace, query, k, filters)
└── context/          # 上下文装配
    └── builder.py    # WritingContext：IP + 知识 + 证据 + token 预算
```

**为什么不建 PRD 里的 `capabilities/` `orchestration/` `agents/registry/`**：现在真正的新能力只有一个（检索）。建 12 个空目录的成本是「每个人都得先读目录才知道代码在哪」，收益是零。等到第 3 个可复用能力出现（Tool 或 MCP），再抽 `capabilities/`——那时才有可抽的共性。

### 1.2 一条新的数据流

```
用户上传 → storage.put → knowledge_assets(PENDING)
   → worker: parse → chunk → embed → knowledge_chunks(READY)
                                                    │
选题/写作 ──→ retrieval.search(q) ──→ RRF 融合 ─────┘
                    │
                    ▼
            context.builder ──→ WritingContext ──→ Writer / Reviewer
                    ▲
        ip_profiles + ip_content_pillars + external_events + evidence_items
```

关键点：**检索是服务，不是 Agent 内部的一段代码**。现在检索内联在 `expander.py`（1241 行）里，`deepener` 又写一遍；再让 Writer 也去搜，就是第三份。`retrieval.service` 是这条数据流唯一入口。

### 1.3 权限策略（与现有「只增不改」原则的边界）

知识库是**用户可编辑的资产**，不是取证快照，所以不能照抄 `retrieval_traces` 的 append-only：

| 表 | `xing_app` | `xing_worker` | 理由 |
|---|---|---|---|
| `ip_profiles` | SELECT, INSERT, UPDATE | SELECT, INSERT, UPDATE | 用户可改 |
| `ip_profile_versions` | SELECT, INSERT | SELECT, INSERT | 版本不可变 |
| `ip_content_pillars` | SELECT, INSERT, UPDATE, DELETE | SELECT, INSERT | 用户可增删 |
| `knowledge_assets` | SELECT, INSERT, UPDATE | SELECT, INSERT, UPDATE | 状态流转 |
| `knowledge_items` | SELECT, INSERT, UPDATE, DELETE | SELECT, INSERT, UPDATE | 用户确认与编辑 |
| `knowledge_chunks` | SELECT, INSERT, DELETE | SELECT, INSERT, DELETE | 重新解析要覆盖 |
| `trend_sources` | SELECT, INSERT, UPDATE | SELECT, INSERT, UPDATE | 可配置 |
| `trend_snapshots` | SELECT, INSERT | SELECT, INSERT | 时序 append-only |
| `evidence_items` | SELECT, INSERT | SELECT, INSERT | 引用一旦写入不改，改的是重新提取 |

全部按 `workspace_id` 建 RLS policy，模板照 `alembic/versions/0012_retrieval_trace.py` 的段。引用 `event_id` / `item_id` 的表**沿用现有复合外键模式**（`FOREIGN KEY (id, workspace_id) REFERENCES parent (id, workspace_id)`）——这是「跨租户引用」在数据库层被挡住的原因，不是靠应用层记得检查。

### 1.4 一条纪律：让 Agent 变薄

现状是反的：`writer.py`（790 行）里 prompt 拼接、检索调用、入库事务混在一起，`deepener` 同样。后果很具体——**Agent 无法脱离数据库单测**（所以要 mock session），换 Writer 实现要连入库逻辑一起动，同一段检索逻辑存在两份。

1.0 的纪律只约束新代码，不返工旧代码：

- `context/` 与 `retrieval/` 是值对象进、值对象出的纯服务，**不碰 session**
- 新 Agent 只做「值对象 → 值对象」，入库由 service 负责
- 旧 Agent 的入库逻辑 1.0 不动，记入技术债（§8）

理由：全量改造要 2–3 周且零功能产出；新代码守规矩成本为零，且它恰好是未来最可能被复用的部分。

---

## 2. 技术选型

每一行都标注许可证，因为许可证决定能不能长期用。

| 用途 | 选型 | 许可证 | 为什么不是替代品 |
|---|---|---|---|
| 对象存储 | **MinIO** | AGPL-3.0 | compose 加一个 service 即可，S3 兼容，支持预签名直传。替代 Garage（LGPL）更轻但生态与文档弱；自建 FTP 不值当 |
| S3 客户端 | **minio-py** | Apache-2.0 | 与 MinIO 同源，预签名 API 比 boto3 少一半代码。若未来换 S3/R2，boto3 通用性更好——但第一版没有多云需求 |
| PDF 文本 | **pypdf** | BSD-3 | 纯 Python、零系统依赖。**不用 PyMuPDF**：AGPL 且体积大；若未来需要版面分析再单独评估 |
| PDF 表格 | **pdfplumber** | MIT | pypdf 取不到表格结构，pdfplumber 可以。只在检测到表格时调用，避免全量变慢 |
| DOCX | **python-docx** | MIT | 能直接读到段落 style（Heading 1/2），保住层级；mammoth 转 HTML 也行但要再解析一层 |
| TXT 编码 | **charset-normalizer** | MIT | 中文 GBK/UTF-8 混杂是真实问题，`errors="ignore"` 会静默丢内容 |
| 文件类型 | **puremagic** | MIT | 纯 Python 嗅探魔数。**不用 python-magic**：它要系统 libmagic，容器里多一层 apt/apk 依赖 |
| 分块 | **langchain-text-splitters** | MIT | 只用 `RecursiveCharacterTextSplitter`，不引入 langchain 核心。若不想加 langchain-core 依赖，用 120 行递归切分替代，**验收标准不变** |
| 向量索引 | **pgvector HNSW** | PostgreSQL | 镜像已有 `pgvector/pgvector:pg18`，零新服务。`m=16, ef_construction=64` |
| 全文检索 | **PG tsvector** + `websearch_to_tsquery` | 内置 | 已有 `external_events.search_vector` 的先例，复用同一手法 |
| 混合排序 | **RRF**（SQL CTE 实现） | — | 不需要额外 rerank 服务，两路排名倒数相加即可；比调权重稳，冷启动就能用 |
| SSE | **sse-starlette** | MIT | FastAPI 生态事实标准，自动处理心跳与断连重连 |
| 前端上传 | 原生 `XMLHttpRequest` + 预签名 PUT | — | 只需进度条，uppy 会带 ~200KB 依赖。文件多了再换 |
| 定时调度 | **系统 cron 调 API** | — | 第一版不需要进程内调度器；APScheduler 会把「任务是否真的跑了」变成进程存活问题 |
| 后台任务 | **现有 `tasks` + worker** | — | 不引入 Celery/RQ：现有队列有租约、fencing、失代即停，比 Celery 的 visibility timeout 更严格 |

### 2.1 明确不引入

`LangChain`（除 text-splitters 单包）、`LlamaIndex`、`Celery`、`Neo4j`、`Elasticsearch`、`Milvus/Qdrant`、`LangGraph`。前六个在 1.0 无对应需求；LangGraph 等 Agent 内部出现真实的分支/循环需求再上（见审计 §8）。

---

## 3. 数据模型

三个迁移，按周落地，每个都能独立回滚。

### 3.1 `0013_ip_profile.py`（W1）

```sql
CREATE TABLE ip_profiles (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL UNIQUE REFERENCES workspaces(id) ON DELETE CASCADE,
    display_name text NOT NULL,
    headline text,                    -- 一句话身份
    bio text,
    domain text,                      -- 专业领域
    positioning text,                 -- 核心定位
    differentiation text,             -- 差异化优势
    target_audience text,
    audience_pain text,
    business_goal text,
    voice jsonb NOT NULL DEFAULT '{}'::jsonb,   -- tone/rhythm/preferred/banned
    current_version_number int NOT NULL DEFAULT 1,
    lock_version bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ip_profile_versions (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    profile_id uuid NOT NULL REFERENCES ip_profiles(id) ON DELETE CASCADE,
    version_number int NOT NULL,
    snapshot jsonb NOT NULL,          -- 全字段快照
    change_summary text,
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (profile_id, version_number)
);

CREATE TABLE ip_content_pillars (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    profile_id uuid NOT NULL REFERENCES ip_profiles(id) ON DELETE CASCADE,
    name text NOT NULL,
    description text,
    weight numeric(4,3) NOT NULL DEFAULT 0.25,
    status text NOT NULL DEFAULT 'ACTIVE',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (profile_id, name)
);
```

`weights` 之和不必等于 1——它只用于排序加权，硬性归一化会让「只想加一个支柱」变成「必须重算全部」。

### 3.2 `0014_knowledge.py`（W3–W4）

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE knowledge_assets (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    filename text NOT NULL,
    mime text NOT NULL,
    size_bytes bigint NOT NULL,
    sha256 text,                              -- 可空：presign 时还没见到字节
    storage_key text NOT NULL,
    status text NOT NULL DEFAULT 'PENDING',   -- PENDING/PARSING/READY/FAILED
    error text,
    char_count int NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, sha256)             -- NULL 互不相等 → 上传中不冲突
);

CREATE TABLE knowledge_items (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    asset_id uuid NOT NULL REFERENCES knowledge_assets(id) ON DELETE CASCADE,
    kind text NOT NULL,          -- EXPERIENCE/KNOWLEDGE/OPINION/CASE/PRODUCT/BRAND
    title text,
    body text NOT NULL,
    confidence numeric(4,3) NOT NULL DEFAULT 1.0,
    confirmed_by_user boolean NOT NULL DEFAULT false,
    visibility text NOT NULL DEFAULT 'PRIVATE',
    valid_from date, valid_to date,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE knowledge_chunks (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    item_id uuid NOT NULL REFERENCES knowledge_items(id) ON DELETE CASCADE,
    asset_id uuid NOT NULL,
    seq int NOT NULL,
    content text NOT NULL,
    token_count int NOT NULL,
    embedding vector(1024) NOT NULL,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (item_id, seq)
);

CREATE INDEX knowledge_chunks_vec_idx ON knowledge_chunks
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX knowledge_chunks_tsv_idx ON knowledge_chunks USING gin (tsv);
```

`tsv` 用 **generated column** 而不是触发器：PG 12+ 原生支持，少一套「忘了更新」的故障模式。`to_tsvector('simple', ...)` 与现有 `external_events.search_vector` 保持一致——中文用 `simple` 比 `english` 正确（不词干化）。

> 实施后修正两处：`sha256` 改为可空（摘要由 commit 阶段的服务端计算，presign 时还没有字节），三张表都补了 `updated_at` + 触发器（状态机与人工校订都会改行）。W3 落地时 `knowledge_chunks` 已建表但**不写入**，W4 只补 `embed_knowledge` handler 与检索端点。

### 3.3 `0015_topics_evidence_queues.py`（W6–W8）

```sql
CREATE TABLE trend_sources (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kind text NOT NULL,              -- RSS / SEARCH / SITE
    name text NOT NULL,
    url text,
    config jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'ACTIVE',
    last_run_at timestamptz,
    last_error text,
    consecutive_failures int NOT NULL DEFAULT 0,
    UNIQUE (workspace_id, kind, name)
);

CREATE TABLE trend_snapshots (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    event_id uuid NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT now(),
    doc_count int NOT NULL DEFAULT 0,
    source_count int NOT NULL DEFAULT 0,
    metric_source text NOT NULL,     -- SEARCH_HITS / RSS_COUNT，禁止伪装平台热度
    UNIQUE (event_id, captured_at)
);

ALTER TABLE tasks ADD COLUMN queue text NOT NULL DEFAULT 'default';
CREATE INDEX tasks_queue_claim_idx ON tasks (queue, status, available_at);

ALTER TABLE topics
    ADD COLUMN ip_fit_score numeric(4,3) CHECK (ip_fit_score BETWEEN 0 AND 1),
    ADD COLUMN fit_reason text;

-- 审计 §5.1 的窄迁移：evidence_items 是「引用视图」，不是第二份事实
CREATE TABLE evidence_items (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    event_id uuid NOT NULL,           -- 权威仍在这里，title/url/时间一律不复制
    topic_id uuid,                    -- 首次引用的选题，可为空（跨选题复用）
    quote text NOT NULL,
    char_offset int,                  -- 在原文中的位置，没有正文时为空
    stance text,                      -- SUPPORT / OPPOSE / CONTEXT
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX evidence_items_event_idx ON evidence_items (event_id);
CREATE INDEX evidence_items_topic_idx ON evidence_items (topic_id);
```

`evidence_items` 只有 8 个字段，且**没有任何描述性列**——这正是它与 `external_events` 的区别：想知道这条引文出自哪家媒体、什么时候发的，join 回去查，永远只有一个答案。

### 3.4 与 `performance_snapshots` / `feedback` 的关系

**不新建任何 Growth 表。** 现有 `performance_snapshots` 有 `age_bucket` / `watch_time_ms` / `completion_rate`，`feedback` 有 `feedback_type` / `source` / `rating`，比 PRD 的设计更细。1.0 只补 service + 端点（见 W8）。

---

## 4. API 契约

24 个新端点，另 1 处为现有端点扩展（`GET /topics/{id}`）。全部落 `/api/v1/workspaces/{workspace_id}/` 下，与现有风格一致。

### 4.1 IP Profile

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/ip-profiles` | 创建（一工作区一条，重复返回 409 `PROFILE_EXISTS`），同时落 v1 |
| GET | `/ip-profiles/current` | 当前 Profile + 版本号 + 在用支柱（一个加载点） |
| PATCH | `/ip-profiles/{id}` | 增量改：只传改动字段，行锁内合并当前快照并写新版本 |
| POST | `/ip-profiles/{id}/versions` | 整体替换：给全量快照（「以旧版为底稿」走它） |
| GET | `/ip-profiles/{id}/versions` | 版本列表（含 `is_current`，服务端判定） |
| GET/POST | `/ip-profiles/{id}/pillars` | 内容支柱列表 / 新增 |
| PATCH/DELETE | `/ip-profiles/{id}/pillars/{pid}` | 改 / 归档（**不删行**；重复归档返回 204） |

### 4.2 Knowledge

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/knowledge/assets/presign` | 入参 filename/size/mime → 返回 `asset_id` + `upload_url`（15 分钟）+ `headers` |
| POST | `/knowledge/assets/{id}/commit` | 核对对象存在与大小、服务端算 sha256、置 `PENDING`、排 `parse_knowledge` |
| GET | `/knowledge/assets` | 列表（status / char_count / 失败原因） |
| DELETE | `/knowledge/assets/{id}` | 删对象 + 级联 items/chunks |
| POST | `/knowledge/url` | 抓网页存为资产，走同一条解析链路（**W3 新增**，原表没有） |
| GET | `/knowledge/items` | 按 `kind` / `confirmed` / `asset_id` 过滤，只返回摘要 |
| GET | `/knowledge/items/{id}` | 单条详情（含 `body`） |
| PATCH | `/knowledge/items/{id}` | 确认 / 改 kind / 改 visibility / 修正正文（**AI 推断不能自升为事实**） |
| GET | `/knowledge/search` | `q` / `k` / `kinds` / `min_score` → chunk + 来源 + 命中路径（`VEC`/`FTS`/`BOTH`） |

`search` 返回命中路径是刻意的：调不调得准，用户看得见。

### 4.3 Trend / Strategy / Ops

| 方法 | 路径 | 说明 |
|---|---|---|
| POST/GET | `/trend-sources` | 注册 / 列表 |
| PATCH | `/trend-sources/{id}` | 启停、改频率 |
| GET | `/topics/{id}` | **响应新增** `ip_fit_score` + `fit_reason` |
| POST | `/topics/{id}/plan` | 生成 brief（多角度派生，返回 2–3 个 angle） |
| GET | `/tasks/{id}/stream` | SSE，事件 `phase` / `progress` / `done` / `error` |
| POST | `/performance` | 记录表现（写 `performance_snapshots`） |
| POST | `/feedback` | 记录反馈（写 `feedback`） |
| GET | `/growth/overview` | 按 `age_bucket` 对齐的内容表现对比 |

---

## 5. 现有文件改动清单

精确到文件与函数，避免实现时到处找。

| 文件 | 改动 | 风险 |
|---|---|---|
| `docker-compose.yml` | 加 `minio` service + `S3_*` 环境变量；`x-app-env` 补 `EMBEDDING_MODEL` | 低 |
| `src/xing/core/config.py` | 加 `s3_endpoint` / `s3_access_key` / `s3_secret_key` / `s3_bucket` / `embedding_model` / `embedding_dim` | 低 |
| `src/xing/agents/provider.py` | 新增 `class EmbeddingProvider(Protocol)`（**独立 Protocol**，不污染 `LlmProvider`，否则 stub 要凭空实现一个）；`OpenAIProvider.embed(texts) -> list[list[float]]`；`StubProvider.embed` 返回确定性哈希向量（维度一致即可，测试不依赖语义） | **中**：维度写错要重算全量 |
| `src/xing/agents/runtime.py` | 加 `embed_texts(...)`，复用 `llm_calls` 记账与预算预留；`LlmPurpose` 加 `EMBED = "embed"` | 中 |
| `src/xing/models/task.py` | 加 `queue` 列 | 低 |
| `src/xing/worker/queue.py` | `claim_one(..., queues: list[str] \| None = None)`，条件 `Task.queue.in_(queues)` | **中**：改错会让 worker 领不到任务 |
| `src/xing/worker/runner.py` / `main.py` | 从环境变量读 `WORKER_QUEUES`，传给 `claim_one` | 低 |
| `src/xing/agents/expander.py` | 把内联检索换成 `retrieval.service.search`（**保留原有落库与去重逻辑**） | **中**：这是 1000+ 行文件里的热路径 |
| `src/xing/agents/writer.py` | `_build_prompt` 参数 `evidence` → `context: WritingContext`；新增 `KnowledgeLine`；提示词分「材料 / 我的观点」两段 | **中**：改签名会牵动 `test_agent_writer.py`（308 行） |
| `src/xing/agents/reviewer.py` | 加一条检查：正文里的个人观点能否在 `knowledge_items` 找到来源 | 低 |
| `src/xing/agents/scorer.py` | 输入加 IP Profile；输出加 `ip_fit` / `fit_reason` | 低 |
| `src/xing/services/topic_service.py` | `ip_fit_score` / `fit_reason` 落库；`plan` 端点 | 低 |
| `src/xing/services/content_service.py` | `reject` 带 `reason` 时排 `write_content` 新任务（`input.revision_instructions`），不覆盖旧版本 | **中**：这是审计里的断点 2 |
| `scripts/app_role.sql` / `worker_role.sql` | 新表授权（按 §1.3） | **中**：漏一条就是 403 或越权 |
| `src/xing/models/__init__.py` | 注册新模型（`alembic check` 依赖它） | 低 |
| `src/xing/models/profile.py` / `knowledge.py`（新） | 新表的 ORM。**字段、comment、index、复合外键必须与迁移逐项对齐**——少写 comment 或索引会让 `alembic check` 一直红（这个坑踩过一次） | **中** |
| `web/src/views/` | 新增 `ProfileView.vue`、`KnowledgeView.vue`；`TopicStudio.vue` 加「为什么适合我」 | 中 |
| `web/src/components/` | 从 `StrategyView.vue`（718 行）抽出 `FieldsEditor.vue` + `VersionHistory.vue` | 中 |

---

## 6. 八周计划

每周结束都必须有可演示的东西，不允许「本周只有重构」。

### W1 · 存储 + Profile 底座 ✅ 已完成（2026-11-28）

- 加 MinIO 到 compose；`storage/base.py` + `storage/minio.py`（`put` / `presign_put` / `presign_get` / `delete`）
- 迁移 `0013`；`ip_profile_service`（复用 `strategy_service` 的版本化写法，逐行对照移植）
- **验收**：`pytest tests/test_storage.py`（用 `moto` 或 MinIO 容器）通过；`alembic check` 空 diff；能力：`PUT` 一个 20MB 文件 → 取回 sha256 一致

**交付与偏差（实施后补记）**

| 项 | 结果 |
|---|---|
| 存储 | `storage/` 三文件；6 个用例全绿（20MB 往返、预签名 PUT/GET 真发 HTTP、空文件与「不存在」区分） |
| 迁移 | `0013_ip_profile` 三表 + RLS + append-only 授权；`alembic check` 空 diff |
| 服务 | `ip_profile_service`：create / get / patch / add_version / list_versions / 支柱 CRUD；10 个用例 |
| 测试 | `tests/test_storage.py` 6 passed、`tests/test_profile_service.py` 10 passed；`ruff` / `mypy` 干净 |

四处与原文不同，都有理由：

1. **新增 `s3_public_endpoint`**（原文没有）。SigV4 的签名**包含 Host**，签完再换域名必然 403。容器里 API 连 `minio:9000`，浏览器必须拿到 `localhost:9000`，所以用对外地址建**第二个客户端专门签 URL**，而不是改字符串。
2. **`ip_profiles` 对 `xing_app` 收回 DELETE**。`scripts/app_role.sql` 的 `ALTER DEFAULT PRIVILEGES` 会给新表自动加 DELETE；不显式 REVOKE，「Profile 只随工作区级联消失」就只是注释。
3. **worker 对 `ip_content_pillars` 只给 SELECT**（原文是 SELECT+INSERT）。1.0 没有任何「自动生成支柱」的路径，给 INSERT 只扩大攻击面，换不到能力。
4. **MinIO 镜像钉 `RELEASE.2023-03-20T20-16-18Z`**，不是 latest：`minio/minio:latest` 在当前网络下拉不到，且 compose 里其余镜像都钉版本。

另外加了一条原文没要求的测试：**直接 `select count(*) from ip_profiles`（不带 where）**，让 RLS 成为唯一的过滤器。按 `workspace_id` 查的服务层测试抓不到「新表忘了开 RLS」，这条能。

`ip_profiles` 主表字段与版本快照是同一份数据的两种形态（当前值 / 历史），所以两者**只在 `_write_version` 一个函数里同时写**。测试 `test_create_writes_v1_and_materializes` 逐个字段比对，防止分叉。

### W2 · Profile API + 前端 ✅ 已完成（2026-11-28）

- 9 个端点（§4.1 的八行里有一行是 GET/POST 两个方法）；`app_role.sql` 授权
- 抽 `VersionHistory.vue`，`StrategyView` 改用抽出的组件（**回归验证策略页没坏**）
- `ProfileView.vue`
- **验收**：浏览器走一遍「建 Profile → 改定位 → 看版本 1/2 差异」；`tests/test_api_profile.py` 覆盖 409 `PROFILE_EXISTS` 与「版本号并发递增」

**交付与偏差（实施后补记）**

| 项 | 结果 |
|---|---|
| 端点 | 9 个：`POST /ip-profiles`、`GET /current`、`PATCH /{id}`、`GET|POST /{id}/versions`、`GET|POST /{id}/pillars`、`PATCH|DELETE /{id}/pillars/{pid}` |
| 授权 | `app_role.sql` 补幂等 REVOKE（见下） |
| 测试 | `tests/test_api_profile.py` 9 passed（含并发 PATCH 得到 v2/v3、换用户 404/403） |
| 前端 | `ProfileView.vue` + `VersionHistory.vue` + `lib/profile.ts`；`vue-tsc` 与 `vite build` 通过 |
| 端到端 | puppeteer 实跑：空状态 → 建 v1 → 改定位 → 保存 v2 → 展开差异；支柱增/改权重/归档均通 |

三处与原文不同：

1. **`DELETE /pillars/{pid}` 是归档，不是删行**。历史选题的 `fit_reason` 存的是支柱**名字**，删行会让那些引用指向虚空；支柱又不是版本化对象，别处查不到它曾经叫什么。重复 DELETE 返回 204（幂等）。
2. **没有抽 `FieldsEditor.vue`**。战略的编辑器是「任意键值 + 增删行 + 预算条 + 旧字段改名提示」，档案是「十个固定字段 + 类型化控件 + 只提交改动项」——做成一个组件需要为两种模式各留一套 props 和分支，比两份各自 60 行的模板更难读。真正同构的只有版本历史，那一个抽了。
3. **差异做成字段级，不是 JSON 逐行**。右栏只有 296px，逐行 diff 会把一行 JSON 折成三行，加减号对不上。改用 `diff`（jsdiff）的 `diffChars` 在每个字段内做字符级高亮：中文没有空格，按词切会把整句判成「全改了」，按字切才对。

`app_role.sql` 那一处值得单记：脚本里 `GRANT ... ON ALL TABLES` 会把 0013 里的 `REVOKE` 无声覆盖，而两个脚本谁先跑是不确定的。所以补了一段幂等的 `REVOKE`（`ip_profile_versions` 去 UPDATE/DELETE/TRUNCATE，`ip_profiles` 去 DELETE/TRUNCATE），并用 `has_table_privilege` 实测过三张表的四种权限。

`GET /ip-profiles/current` 在「还没建档」时返回 **404** 而不是空对象：前端把它当成一种状态（画建立表单），不是错误。代价是浏览器控制台会有一条 404，这是有意的 —— 换成 200 + null 会让「资源不存在」和「读失败」在客户端变成同一个分支。

### S0 · 调度加固（插在 W2 与 W3 之间）✅ 已完成（2026-11-28）

不在原八周计划里。做它的理由：W3 起会往队列里塞解析、分块、向量化三类任务，
如果调度还是「一个模型 + 一条 FIFO + 串行消费 + 二分失败处置」，新任务一上线就会
把这些缺陷放大成事故。改动不引入任何依赖，也不改表结构。

| 决策点 | 改造前 | 改造后 |
|---|---|---|
| 选模型 | `settings.llm_model` 全局一个值 | `purpose → 档位 → 模型`（`agents/routing.py`），修复调用升一档，预算不足降一档 |
| 失败处置 | `isinstance(NonRetryableError)` 二分 | 三档处置表（`worker/failures.py`），限流/5xx/超时**不消耗重试额度**，有宽限上限 |
| 退避 | `10 × n` 线性、无抖动 | `10s × 2^(n-1)`、封顶 300s、×0.5~1 抖动 |
| 排序 | `priority DESC, available_at`（`priority` 恒为 0） | `priority × 60 + min(等待分钟, 240)`，防饿死 |
| 并发 | `serve` 一次一个 | 一个运维协程 + N 条消费泳道（`WORKER_CONCURRENCY`，默认 4） |
| 优先级来源 | 无人设置 | 派发者透传：plan → research/write/review，deepen → write/review 等 |

**关键实现说明**

- **分档默认是关的。** `LLM_MODEL_FAST` / `LLM_MODEL_SMART` 留空时两档解析到同一个
  模型，行为与改造前逐字节一致。要启用必须先给新模型补价格（`agents/pricing.py`）——
  价格猜错会让「预留是花费上界」不成立，而那是静默错误，所以宁可让它报
  `UnknownModel`。这条约束来自现有代码，不是新增的洁癖。
- **降档只降一次，且不覆盖显式指定的模型。** 调用方写 `model="gpt-4o"` 时预算不足
  就照原样失败：替它换模型是擅自改变行为。
- **限流宽限有上限。** 不消耗额度不等于无限重试，次数记在 `tasks.error.grace_attempts`
  里（没有为它加列：这条信息只服务于同一个错误的重试决策）。
- **排序用了表达式，`idx_tasks_claimable` 的前缀失效。** 队列规模是几十条量级，
  `SKIP LOCKED` 扫一遍足够；真到几万条要换 generated column + 索引。这是显式接受的代价。

**验收**：`tests/test_routing.py` 14 passed（档位、升档、降档、分类、退避）；
`tests/test_worker.py` 16 passed（+ 限流不消耗额度、宽限上限、优先级排序、防饿死、
四泳道并行）；`tests/test_agent_runtime.py` 8 passed（+ 预算不足降档、显式模型不降档）。
`ruff` / `mypy`（101 files）干净。

### W3 · 上传与解析 ✅ 已完成（2026-11-28）

- 迁移 `0014_knowledge`（三表 + RLS + 授权）；`knowledge/parser.py`（pdf/docx/md/txt/url）
- `presign` / `commit` / 列表 / 删除 / items 读写；handler `parse_knowledge`
- 前端 `KnowledgeView.vue`（拖拽上传 + 进度 + 状态轮询 + 条目确认）
- **验收**：上传 PDF/DOCX/MD 各一份，`char_count` 与原文误差 < 2%；同一个文件二次上传命中 `UNIQUE(workspace_id, sha256)`，不重复解析

**交付与偏差（实施后补记）**

| 项 | 结果 |
|---|---|
| 迁移 | `0014_knowledge`：assets / items / chunks 三表 + RLS + 授权；`alembic check` 空 diff |
| 解析 | `knowledge/parser.py`：pypdf / python-docx / trafilatura / 自行解码，魔数优先于扩展名 |
| 端点 | 8 个（见 §4.2）；`commit` 幂等，重复文件返回既有资产 |
| 测试 | `test_knowledge_parser.py` 10 passed、`test_api_knowledge.py` 8 passed（真 PUT 到 MinIO） |
| 实测 | MD 193B→69 字、PDF 1083B→145 字、DOCX 36KB→47 字，**与原文逐字节相同（误差 0%）**；同字节二次上传返回 `duplicate=true`，资产数不增 |

七处与原文不同，都有理由：

1. **`sha256` 可空，摘要在 commit 时由服务端算。** presign 阶段服务器还没见到字节。PG 的唯一索引把 NULL 视为互不相等，所以「未完成上传」不会互相冲突，而一旦提交，重复文件立刻撞上 UNIQUE。让客户端上报摘要看起来更省事，但那是去重的唯一依据，不能由客户端给。
2. **新增 `POST /knowledge/url`。** 原计划里 parser 有 url 分支却没有端点 —— 那会是一段永远不执行的代码。抓取前解析域名并拒绝内网/回环/链路本地地址，跟随重定向后**再校验一次最终地址**（302 到 `169.254.169.254` 是标准绕过手法）。
3. **`parse_knowledge` 里用 `asyncio.to_thread` 解析。** W3 落在 S0 之后，worker 已有 4 条消费泳道；一份 PDF 转文本是纯 CPU，直接 await 会把另外三条一起冻住。
4. **一个文件产出**一条** `kind=KNOWLEDGE` 条目**，`confirmed_by_user=false`。「按经历/观点/案例拆分」是 LLM 抽取，属于后面的事；现在写多条只是把同一段原文复制几遍。
5. **`PATCH` 里 `confirmed=false` 返回 422 `CONFIRM_IRREVERSIBLE`。** 确认是对真实性的背书，撤回应当是删掉重来，而不是留一条「曾经确认过」的记录。
6. **三张表都加了 `updated_at` + `set_updated_at` 触发器**（原文只有 `created_at`）。资产的状态机与条目的校订都会改行，没有这个列就只能靠 `status` 猜「什么时候变的」。
7. **`knowledge_chunks` 在 0014 就建好**（原文本来也把 W3–W4 合在一个迁移里），但 W3 一行不写。分开建表会让 W4 再补一次 RLS 与授权，而它们与另外两张表是同一条策略。

两处实现细节值得单记：

- **presign 先向数据库要一个 `uuidv7()`**，用它拼对象键。`storage_key` 是 NOT NULL，等 flush 后再补键就必须先插一个占位值 —— 那会让「键里带 asset_id」变成两步写入，中间态可被观察到。
- **并发提交同一文件靠唯一索引兜底。** 两个请求同时提交，前一步的 SELECT 都看不到对方，`flush` 时才撞上冲突；捕获 `IntegrityError` 后回滚、取回赢家、删掉自己的占位行，返回 `duplicate=true`。这不是错误 —— 用户要的结果已经达成。

`scripts/app_role.sql` 又补了一段：`knowledge_chunks` 对应用角色**收回 INSERT/UPDATE**（向量是 worker 算的），worker 侧对 items/chunks 保留 DELETE（重解析要清掉自己上次写坏的结果），对 assets 不给 DELETE（用户传的东西只有用户能删）。

### W4 · 分块 + 向量 ✅ 已完成（2026-11-28）

- `chunker.py`（递归切分，512 token / 64 重叠）；`embedding.py`（按模型行数上限分批，走 `runtime.embed_texts`）
- ~~迁移 `0014` 的 `knowledge_chunks` + HNSW + GIN~~ —— W3 已建表，W4 直接写数据
- handler `embed_knowledge`
- **验收**：10 万字文档切块后全部有 `embedding`（维度 1024，无 NULL）；维度或条数不符即失败；`llm_calls` 里有 `purpose=embed` 的记账行

**交付与偏差（实施后补记）**

| 项 | 结果 |
|---|---|
| 切分 | `knowledge/chunker.py`：`RecursiveCharacterTextSplitter`（中文分隔符）+ 512/64 + token 估算 |
| 向量化 | `knowledge/embedding.py`：分批 → `runtime.embed_texts`；`provider.EmbeddingProvider` + `get_embedder()` |
| 记账 | `LlmPurpose.EMBED`；每批一条 `llm_calls`（`purpose=embed`、`output_tokens=0`）；价格表补 `text-embedding-v3` |
| 任务 | `embed_knowledge`：解析成功后自动排产，`dedup_key=knowledge:{asset}:embed` |
| 测试 | `test_chunker.py` 9 passed、`test_embedding.py` 7 passed、`test_api_knowledge.py` 13 passed（含 10 万字端到端） |
| 实测 | 10.7 万字 → 208 块，`vector_dims` 全为 1024、`embedding is null` 计数 0、20 次 embed 调用按 10/批整好切分 |

与原文不同的地方：

1. **批量是 10 条，不是 16。** `text-embedding-v3` 单次最多 10 行（v1/v2 才是 25），发 16 直接 400，而报错只写「超出最大行数」。已改为配置 `EMBEDDING_BATCH`，默认 10。这条限制不写进配置就会在第一次传大文件时才暴露。
2. **READY 改由 `embed_knowledge` 置位。** `parse_knowledge` 只回填 `char_count`，状态停在 `PARSING`。理由：一份只读出文本、没有切片的文档，在检索里等于不存在；把它标成 READY 会让「为什么我的资料查不到」变成一个查不出原因的问题。代价是 `PARSING` 覆盖「解析 + 建索引」两段（前端文案随之改为「解析与建索引中」），但不新增状态、不新增迁移。
3. **切分器用现成的，不自己写。** 递归下沉 / 带重叠合并 / 二分找最大前缀，三件都是边界条件密集的事；自己写一遍等于把它的每个 bug 重犯一遍。`langchain-text-splitters` 属于已装的 langchain 生态（1.x 起拆成独立分发），只是把已装的东西用起来。
4. **token 数是估算的，不是真分词。** qwen 没有本地分词器，装 tiktoken 只有 OpenAI 词表（对中文更不准）。口径：CJK 字符 ≈ 1 token，其余 4 字符 ≈ 1 token。它只决定切在哪，不参与计费（真实 token 由供应商 `usage` 给出）；块上限 512 对 8192 的模型上限有 16 倍余量，估歪了也不会越界。
5. **向量不落 `llm_calls`，也不做回放。** 一批 10 条 × 1024 维约 200KB 一行，而向量已经在 `knowledge_chunks` 里；再存一份只会让成本表变成第二个向量库。既然不存响应，回放无从命中 —— 也就不假装有。
6. **embedding 走独立 Protocol、独立模型，不进档位路由。** 维度写死在列类型与 HNSW 索引里，换模型是「迁移 + 重算全量」的动作，不能像 chat 模型那样改个环境变量就换。所以它读 `settings.embedding_model`，与 `llm_model_fast/smart` 无关。
7. **向量化有一个短命的 `agent_run`（`knowledge_indexer`，`max_steps=1`）。** `llm_calls.run_id` 是 NOT NULL 且带 `(run_id, workspace_id)` 复合外键 —— 记账必须挂在一次执行上。顺带的好处：成本明细能回答「这份文件索引花了多少」。
8. **只有不可重试的失败才把资产标 `FAILED`。** 一次 429/503 就把资产标成失败，会在重试成功的那一刻自相矛盾。判断来自 `worker.failures.classify`。
9. **`MAX_CHUNKS = 4000`（≈200 万字）**，超过即拒绝并给出可读原因。否则一次上传会变成几千次向量化调用，而用户看到的是一个不动的进度条。

一条要在 W5 之前决定的事：**PG 的 `simple` 配置对中文只按标点切分**。实测 `to_tsvector('simple','定价不是成本加成，用户在比较')` 只得到两个词元，搜「定价」命中 0 条。也就是说全文那一路目前只能命中「完整分句」。W5 要么在应用侧先分词再拼 `tsquery`，要么装 `zhparser`/`pg_jieba`（新的数据库扩展），要么承认第一版只有向量臂有效 —— 但不能假装 `tsv` 已经能用。

**已解决（W5）**：选第一条，应用侧 jieba 分词写进 `content_tokens`，`tsv` 改为由它生成。见下一节的 0015。

### W5 · 混合检索 + Context Builder ✅ 已完成（2026-11-28）

- `retrieval/fusion.py`（RRF，纯函数）+ `retrieval/service.py`（一条 SQL 完成两臂候选与融合）
- `context/builder.py`：`build(...)` → `WritingContext`，按预算裁剪并记录丢弃数
- 迁移 `0015_chunk_tokens` + `knowledge/tokenize.py`（中文分词，见下）
- `GET /knowledge/search`：`q` / `k` / `kinds` / `min_score` → chunk + 来源 + `hit_path`
- **验收**：三种 `hit_path`（`VEC` / `FTS` / `BOTH`）各一条用例；Builder 预算不足时丢弃顺序稳定

**交付与偏差（实施后补记）**

| 项 | 结果 |
|---|---|
| 分词 | `knowledge/tokenize.py`：jieba `cut_for_search` + 功能词过滤；`tsv_source()` 入库、`to_tsquery()` 查询 |
| 迁移 | `0015_chunk_tokens`：加 `content_tokens`，`tsv` 改为 `to_tsvector('simple', coalesce(content_tokens, content))`，重建 GIN |
| 融合 | `service.py` 单条 SQL：`vec_cand` / `fts_cand`（各 40）→ `ranked`（`row_number()`）→ `merged`（`SUM(1/(60+r))`） |
| 端点 | `GET /knowledge/search`，`kinds` 下推到候选 CTE，`min_score` 在 `HAVING` 阶段过滤 |
| 上下文 | `build(session, *, workspace_id, query, purpose, budget_tokens, kinds)` → profile / pillars / knowledge / evidence |
| 测试 | `test_retrieval.py` 11 passed（含 SQL 与 `fusion.fuse` 逐条对拍） |

八处与原文不同，都有理由：

1. **中文分词走 jieba，不装 `zhparser`。** 后者需要在 PG 镜像里编译 SCWS，会把部署复杂度抬一个台阶；jieba 是纯 Python，`uv add` 就完事。代价是分词结果固化在库里 —— 换分词器要重算全量 `content_tokens`，与换 embedding 维度同级，都是必须走迁移的事。
2. **`tsv` 仍是 generated column，只是自变量换成了 `content_tokens`。** 没有变成「触发器维护的普通列」：W3 注释里承诺的「不存在正文变了而 tsv 不变的路径」依然成立，变的只是表达式的输入。
3. **`content_tokens` 可空，`coalesce` 兜底。** 0015 之前索引的行没有分词结果，退回按标点匹配（即 W4 的行为）。比让迁移失败好，也比假装它们已经分词了诚实。重跑 `embed_knowledge` 会给它们补上。
4. **`query` 侧用 OR 不是 AND。** `cut_for_search` 把「定价策略」切成「定价 / 策略」，而文档里可能是「定价不是成本加成」——AND 会让这条查询命中 0 条。召回交给 OR，精确性交给 `ts_rank_cd` 与 RRF。
5. **显式设置 `hnsw.ef_search = 100` 与 `iterative_scan = relaxed_order`。** 规格里没写，但默认 `ef_search = 40` 恰好等于候选池：一旦加上 `WHERE workspace_id = ...`，PG 会 post-filter，返回条数随租户数据占比塌陷，极端情况返回 0 条且不报错。`iterative_scan` 是 0.8.0+ 的能力，低版本用 `current_setting(..., true)` 探测后再设，避免 `SET` 失败让事务进入 aborted。
6. **`search_by_vector` 单独一层。** 测试要构造「纯 `VEC` / 纯 `FTS` / `BOTH`」三种情形，而 stub provider 的向量是文本哈希、没有语义 —— 靠它构造等于靠运气。拆开后测试能直接喂受控向量。
7. **检索不记 `llm_calls`。** `agent_runs` 的语义是「一次 agent 执行」（有 task、有 attempt、可重试），一次 HTTP 搜索三样都没有；给它建 run 会把这本账变成请求日志。查询向量约 20 token，token 数记在日志里。
8. **Builder 的预算是「按顺序分配」不是「按比例分配」。** 比例在预算 1000 时会给出「我是谁」200 token —— 那是半句话。顺序分配保证砍掉的总是最不重要的那段。

两处实现细节：

- **`fusion.py` 的 Python 实现是 SQL 的规格说明。** 生产只走 SQL，但有一致性用例拿同一组输入跑两边、逐条比分数 —— 它拦的是「k 改了一处」「某臂排序方向写反」这类只有对拍才能发现的问题。没有它，SQL 的正确性只能靠读。
- **`knowledge_items.kind` 的过滤下推到候选 CTE。** 放在最终 `JOIN` 之后过滤会减少返回条数（等于变了 `k`），放在 CTE 里才是「在这个范围内找」。

**已知限制（W6 处理）**

RRF 分数只反映名次，不含相关性。库里没有相关内容时，向量臂仍会返回 40 条最相近的（都很远），融合后照样填满 `k` 条 —— 用户看到的是「搜什么都有结果」。要修得给向量臂加余弦距离阈值（`text-embedding-v3` 下约 0.75），但阈值依赖模型：换 embedding 必须重新校准，现在定一个数等于埋一个换模型就失效的常量。这在 W6 接入评分链路时要一起定。

另外 `hit_path = FTS` 只在「库里的切片多于候选池（40）」时才可能出现：数据少时向量臂把它们全收进候选，每条都是 `BOTH`。那是数据量的事实，不是融合写错了。

### W6 · 机会匹配

- `scorer` 接入 Profile，输出 `ip_fit` + `fit_reason`（一句话，必须引用支柱名）
- `topics` 加 `ip_fit_score` / `fit_reason`；`GET /topics/{id}` 返回
- `TopicStudio.vue` 加「为什么适合我」区块
- `trend_sources` 表 + 3 个端点（迁移 `0015` 的一半）
- **验收**：随便取 10 个选题，`fit_reason` 每条都能对上某个 pillar；无 pillar 时明确返回「未配置内容支柱」而不是编一个

### W7 · 写作链路改造

- Writer 改吃 `WritingContext`；提示词分「材料」「我的观点」「风格」三段
- Reviewer 加「个人观点可溯源」检查（找不到来源 → 标记为 `UNSOURCED_OPINION`，不阻断但计入 `review_issues`）
- `reject(reason)` → 排 `write_content` 新任务（`revision_instructions`），旧版本不动
- **验收**：`test_agent_writer.py` 全绿（改签名后）；端到端：上传 10 篇个人文章 → 选定一个选题 → Writer 正文里至少 1 处引用个人知识且能回溯到 `knowledge_items.id`；驳回带意见 → 生成 v2 且 v1 仍在

### W8 · 隔离 + 实时 + 反馈

- `tasks.queue` + `claim_one(queues)` + compose 多 worker（`default` / `agent` / `parse`）
- SSE `/tasks/{id}/stream`
- `POST /performance`、`POST /feedback`、`GET /growth/overview`（复用现有表）
- 全量回归 + 文档同步（`docs/API.md`、`web/README.md`、`docs/knowledge.md` 新建）
- **验收**：塞一个 30 分钟的长任务到 `parse` 队列，`agent` 队列的写作任务不受影响（并发验证）；SSE 在页面刷新后能重连并补齐当前相位

---

## 7. 验收（整个 1.0）

五个端到端场景，全部跑通才算交付：

| # | 场景 | 断言 |
|---|---|---|
| 1 | 建 IP | 建 Profile → 改两次 → 版本历史有 3 条 → 生效版本可回滚 |
| 2 | 灌知识 | 上传 10 个文件（PDF/DOCX/MD/TXT/URL）→ 全部 READY → 搜索任意一个专有名词能命中 |
| 3 | 发现机会 | 推荐 6 个选题 → 每个都有 `ip_fit_score` 与可读的 `fit_reason` |
| 4 | 写作 | 选定 → brief → 成稿 → 正文含个人观点且可溯源 → 驳回带意见 → v2 生成 |
| 5 | 隔离 | 长任务不堵短任务；SSE 相位与实际状态一致 |

**回归基线**：现有 4044 行测试全绿，`alembic check` 空 diff，`ruff` / `mypy` 干净。

---

## 8. 不做（1.0 边界）

| 不做 | 原因 |
|---|---|
| 视频剪辑（EDL / 渲染 / 时间线编辑器） | 验证的是另一个假设；只留转录稿回流到写作 |
| 多平台采集（抖音/小红书/B站/知乎） | 无个人开发者 API；RSS + 搜索 + 自定义订阅已够验证 |
| 内容日历 | 排期是运营需求，不是理解创作者的需求 |
| Growth 分析页 | 表已经有了，先只留 API，页面等有数据再说 |
| Agent Registry / LangGraph / MCP / Tool Registry | 没有对应需求；`planner` 已承担业务编排 |
| OCR / ASR | 各自是独立工程，接口预留但 1.0 不实现 |
| 向量库外置（Qdrant/Milvus） | 10 万级 chunk 用 pgvector HNSW 足够；外置会引入第二套一致性 |
| 自动发布 | 平台授权复杂，且审批后人工发布不影响闭环验证 |
| 旧 Agent 的入库逻辑下沉（技术债） | 改造 8 个 Agent 要 2–3 周、零功能产出；1.0 只让新代码守纪律（§1.4） |

---

## 9. 一句话总结

**八周只做一件事：让系统在提笔之前，已经知道「你是谁、你怎么想」。** 其余都是它的下游。
