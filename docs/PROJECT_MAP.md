# 代码地图

> 目的：先看这一页，知道**系统怎么跑**、**要改的东西在哪**，再打开具体文件。
> 目录规则见 [PROJECT_LAYOUT.md](PROJECT_LAYOUT.md)；接口细节见 [API.md](API.md)。

## 1. 两条主链路

**在线请求**

```
HTTP
 └─ api/v1/<域>/<资源>.py      # 鉴权、参数校验、序列化
     └─ services/*_service.py   # 事务、权限、编排
         ├─ models/             # ORM（表结构唯一真相）
         └─ <domain>/           # 纯逻辑：content / editorial / knowledge / style ...
             └─ PostgreSQL / Redis / MinIO
```

**后台任务**

```
worker/runner.py               # N 个消费协程 + 心跳 + 回收
 └─ worker/handlers.py         # 按 task_type 注册与分发
     └─ <domain>/handler.py    # digest / rss / knowledge / memory / insights
         └─ services/
```

## 2. 目录职责

| 目录 | 一句话 | 什么时候进去 |
|---|---|---|
| `api/` | HTTP 边界：6 个业务域 + 探针 | 加/改接口、鉴权、分页 |
| `services/` | 应用服务：事务 + ORM + 领域编排 | 改业务规则、跨表操作 |
| `models/` | ORM 映射，一域一文件 | 加表、加字段 |
| `schemas/` | Pydantic 出入参，与 models 同名对齐 | 改请求/响应结构 |
| `core/` | 配置、日志、错误、鉴权、限流 | 改全局行为 |
| `db/` | 引擎、会话、RLS 上下文 | 改连接、事务、行级权限 |
| `worker/` | 队列、领取、续租、回收、分发 | 改任务调度与重试 |
| `graphs/` | LangGraph 图：一图一模块（`<agent>.py`）+ `tools/` | 改 Agent 行为 |
| `llm/` | 模型网关：factory、structured、embedding、ledger | 改模型调用与记账 |
| `recipes/` | 配方运行时与工具网关 | 加配方、改工具调用 |
| `content/` | 正文纯逻辑：证据、意图、篇幅、分段 | 改文本算法 |
| `editorial/` | 编辑流水线：编译、闸门、状态机 | 改流程推进规则 |
| `creative/` | 创意挖掘：多样性、信号、交接 | 改选题灵感 |
| `knowledge/` | 解析、切块、向量、词频 | 改知识库处理 |
| `media/` | 取图、生图、视觉判定 | 改图片链路 |
| `retrieval/` | 向量 + 全文 + RRF 融合 | 改召回 |
| `search/` | 检索后端（tavily / qwen / stub） | 换搜索供应商 |
| `rss/` | RSS 抓取、解析、入库 | 改采集 |
| `style/` | 文风度量、GEPA、标题 | 改文风评估 |
| `storage/` | 对象存储（MinIO） | 改文件上传下载 |
| `prompts/` | 提示词片段与拼装 | 改 prompt |
| 其他领域包 | `cache/` `context/` `digest/` `evals/` `factcheck/` `hotlist/` `imports/` `insights/` `memory/` `sources/` `topics/` `viral/` | 按目录名即职责 |

## 3. services 索引（101 个文件，按业务域）

**身份与权限**：`auth_service` `member_service` `workspace_service` `acl_service` `model_connection_service` `oauth` `mail`

**发现与情报**：`event_service` `event_embedding` `hot_topic_service` `lead_service` `lead_relevance` `story_momentum` `recommendation_service` `recommendation_tracking` `ranking_eval` `feedback_prior` `rss_service` `digest_service` `insight_service`

**选题与创作**：`topic_service` `topic_gate` `topic_knowledge_service` `decision_service` `creative_service` `chain_service` `brief_service` `context_service` `conversation_service` `query_record_service`

**内容生产**：`content_service` `asset_service` `ingest_service` `export_service` `trash_service` `article_brief_service` `article_draft_service` `editorial_service` `illustration_service` `illustration_export_service` `media_service` `publication_service`

**知识库**：`knowledge_service` `collection_service` `taxonomy_service` `reindex_service` `atom_service`

**Agent 与风格**：`agent_service` `ask_service` `memory_service` `memory_graph_service` `voice_service` `recipe_service` `ip_profile_service` `ip_insight_service`

**平台与观测**：`task_service` `activity_service` `analytics_service` `retro_service` `trace_service` `strategy_service` `variant_service` `wechat_templates`

**补录（2026-12-25 对齐源码，原索引漏列 38 个）**：`author_service` `author_body_service` `author_cover` `viral_service` `comment_service` `comment_question_service` `narrative_service` `ip_narrative_service` `today_service` `topic_ledger_service` `topic_series_service` `topic_feedback_service` `topic_gap_service` `publish_job_service` `publish_collection_service` `browser_device_service` `agent_approval_service` `agent_notes_service` `agent_router` `editorial_recovery` `lead_listing` `lead_cache` `lead_fields` `lead_output` `hotlist_candidates` `import_service` `voice_samples` `workflow_service`；子包成员 `creative/{assets,briefs,ideas,scope,sessions,shared}`、`workflow/{actions,common,discovery,works}`。

## 4. 常见任务 → 改哪里

| 我要… | 先看 | 通常还要改 |
|---|---|---|
| 加一个接口 | `api/v1/<域>/` | `schemas/`、`services/`，再重新生成 `docs/API.md` |
| 加表 / 加字段 | `alembic/versions/` 新迁移 | `models/`、`schemas/` |
| 加后台任务 | `worker/handlers.py` 注册 | `<domain>/handler.py`、`services/` |
| 改检索效果 | `retrieval/service.py` | `search/`、`knowledge/embedding.py` |
| 改写作 prompt | `prompts/writer.py` | `graphs/writer.py`、`worker/graph_writer*.py` |
| 改文风评分 | `style/` | `services/voice_service.py` |
| 改发布与数据回流 | `services/publication_service.py` | `api/v1/production/publications.py` |
| 改权限 | `services/acl_service.py` | `core/authz.py`、`api/deps.py` |
| 改行级隔离（RLS） | `db/session.py` | `tests/test_rls_context.py` |
| 改桌面端页面 | `desktop/src/views/` | `desktop/src/components/`、`stores/` |

## 5. 新人阅读顺序

1. 根目录 [README.md](../README.md) —— 怎么跑起来；
2. 本文 —— 全局地图；
3. [PRD.md](PRD.md) —— 产品要解决什么问题；
4. [architecture/as-built.md](architecture/as-built.md) —— 现在实际长什么样；
5. [architecture/LANGGRAPH_AGENT_SPEC.md](architecture/LANGGRAPH_AGENT_SPEC.md) 或 [TOPIC_PIPELINE.md](TOPIC_PIPELINE.md) —— 选一条主线深入（旧 `AGENT_DESIGN.md` 已归档）；
6. 代码：`api/v1/router.py` → 任选一个业务域 → `services/` → `models/`。
