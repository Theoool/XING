# XING 架构差距审计

> 基线：2026-11-28，仓库 `D:\2026\XING`（后端 `src/xing`，前端 `web/src`）  
> 审计方向：从「选题与内容生成系统」转向「个人 IP 智能运营平台」  
> 方法：以代码与 OpenAPI 为准，不以文档描述为准

---

## 0. 结论先说

**可复用的比两份 PRD 估计的多，必须新建的比它们估计的少，但有三样基础设施是零。**

- 业务底座（任务队列、租约、RLS、审批、版本）**完整可用**，不需要动。
- 内容生产链（research → brief → write → review → approval）**已跑通并有测试**，是唯一可用的端到端链路。
- 知识层（个人观点、资料库、检索）**完全没有**，而这恰好是「个人 IP」方向的差异化所在。
- 对象存储、任务类型隔离、实时推送、文件解析、向量检索：**五项全是零**，且前两项是知识库的前置。

一句话：**这不是一次架构重构，是一次「在成熟骨架上补一个新器官」的工程。** 骨架别动，器官要新做，且只有一个是真正的器官（知识库）。

---

## 1. 现状基线（实测）

| 维度       | 实测值                | 说明                                                                                                                             |
| -------- | ------------------ | ------------------------------------------------------------------------------------------------------------------------------ |
| 数据表      | **23**             | 11 个域：core / strategy / event / topic / decision / content / task / runtime / trace / production / metrics                     |
| API 端点   | **32** 业务（总路径 36）  | 另有 `/healthz`、`/readyz`、`/ping`、`/dev/users`；业务端点全带 `/workspaces/{id}` 前缀，租户在路径里                                               |
| 任务处理器    | **8** + `echo`     | `plan_content`、`expand_topics`、`check_opinion`、`score_topics`、`deepen_topic`、`research_topic`、`write_content`、`review_content` |
| Agent 模块 | **8**              | expander / opinion / scorer / deepener / researcher / planner / writer / reviewer                                              |
| 前端页面     | **6**              | 选题台、内容库、内容详情、任务流、取证过程、内容战略                                                                                                     |
| 测试       | **4044 行 / 13 文件** | 含 API 全链路、选题管线、worker 租约、链相位、深入、写作、RLS                                                                                         |
| 数据库角色    | **2**              | `xing_app`（只增不改）/ `xing_worker`，均有 RLS 策略                                                                                      |

### 三份 PRD 里已经过期的描述

| 文档说                      | 实际                                                  |
| ------------------------ | --------------------------------------------------- |
| 「只有一个真实 Agent」           | 8 个 handler，其中 5 个必调 LLM                            |
| 「多 Agent 编排尚未实现」         | `planner` 已是 Orchestrator：一条 goal 展开成三个带依赖的任务       |
| 「默认 LLM Provider 是 stub」 | 代码默认值是 stub，运行环境已接真实模型；stub 只是无 key 时的降级路径          |
| 「选题评分仍以规则为主」             | `scorer` 走 `runtime.call_structured`，LLM 打分；只有权重硬编码 |
| 「20 张表」                  | 23 张                                                |

这三条不是小事：按「只有一个 Agent」去做 Phase 1 的 Agent Registry，会把已有的 8 个 Agent 全部重写一遍。

---

## 2. 七模块对照

标记：**✓ 复用**（不改或极少改）· **△ 改造**（扩字段/加端点/换实现）· **✗ 新建**（从零）

### 2.1 IP Workspace → △ 改造

| 已有                                          | 位置                                 |
| ------------------------------------------- | ---------------------------------- |
| 战略主体 + 版本化 + 「一工作区一条生效」部分唯一索引               | `strategies` / `strategy_versions` |
| 版本指针（`current_version_number`，非外键）、行锁内递增版本号 | `strategy_service.py`              |
| 前端字段行编辑器 + 版本历史 + 提示词预算条                    | `views/StrategyView.vue`（718 行）    |

**缺**：身份字段（职业/经历/成就/社媒账号）、内容支柱（列表）、表达风格（voice）、平台配置、受众独立建模。

**判断**：`strategies` 承载的是「内容策略」（方向、平台、频率、禁区），IP Profile 承载的是「我是谁」。两者是 1:1 但语义不同，**不要合并成一张表**，也不要为 Profile 再拆 6 张（见 §3.2）。

### 2.2 Trend Center → △ 改造 + 2 张新表

| 已有                                                  | 位置                                                |
| --------------------------------------------------- | ------------------------------------------------- |
| 事件标准化（`source_type` × `source_kind` 双层分类）           | `external_events`                                 |
| 幂等采集（`(workspace_id, source_type, external_id)` 唯一） | `external_events_source_unique`                   |
| 全文检索索引（`to_tsvector`）                               | `external_events.search_vector`                   |
| 事件聚类 + 选题生成 + 三段打分                                  | `topics` / `topic_events` / `expander` + `scorer` |
| 检索轨迹（每条 query、每篇文档的保留/丢弃原因）                         | `retrieval_traces`                                |

**缺**：正文（只有 `summary`）、趋势时间序列、跨平台量级指标。RSS 来源注册表与定时调度已由 0042 的 `rss_sources` / `rss_fetch_runs` + worker 内到期扫描覆盖。

**判断**：`external_events` 已承担「Document」角色，**不要新建 `trend_documents`**。需要新增的只有 `trend_sources`（来源注册）和 `trend_snapshots`（时间序列）。正文是给 `external_events` 加一列（或加一张 `document_bodies` 旁表），不是新开一个事实域。

### 2.3 Knowledge Center → ✗ 新建（本次最大新增）

**现状：零。** 无文件上传、无解析、无分块、无 embedding、无向量列。

pgvector 扩展与 Python 依赖**已装**（`docker-compose.yml` 用 `pgvector/pgvector:pg18`，`pyproject.toml` 有 `pgvector>=0.3.6`），但**全库没有一处 `vector` 列**，检索走的是 `to_tsvector` 全文。这不是「已有资产」，是「装好了没用」。

**前置**：对象存储（见 §4.1）。

**最小可用集**（4 张表）：`knowledge_assets`（文件元数据 + `storage_uri`）、`knowledge_items`（结构化知识条目 + 类型 + 置信度 + 是否用户确认）、`knowledge_chunks`（分块 + `embedding vector(1024)`）、`knowledge_relations`（可选，第一版可空着）。

### 2.4 Strategy Center → △ 改造

| 已有                                                    | 位置                         |
| ----------------------------------------------------- | -------------------------- |
| 选题状态（CANDIDATE → SELECTED …）+ 选择/驳回端点                 | `topics` / `topic_service` |
| 决策记录绑定战略版本（`decisions.strategy_version_id` 必填）        | `decisions`                |
| 决策轨迹（可回放的推理步骤）                                        | `decision_traces`          |
| brief（`topics.brief` JSONB：angle / audience / thesis） | `topics`                   |
| 前置校验：没有生效战略不能选定                                       | `topic_service.select`     |

**缺**：`ip_fit_score` 与「为什么适合我」（可解释理由）、内容日历、企划的多角度派生（一个热点 → 多个企划）。

**判断**：`brief` 继续留 JSONB。它没有独立查询需求，拆表只换来 join。加两列（`ip_fit_score`、`fit_reason`）比新建 `content_briefs` 划算。

### 2.5 Content Studio → ✓ 复用

| 已有                                                                               | 位置                                            |
| -------------------------------------------------------------------------------- | --------------------------------------------- |
| Writer（吃 `brief` + `research` + `evidence`，写 contents + version v1 + event，同一事务） | `agents/writer.py`                            |
| Reviewer（事实/逻辑/风格/风险四类检查 + 字数机检 `_length_gate`）                                  | `agents/reviewer.py`                          |
| 内容 + 版本 + 审批（`stage=CONTENT`，每 stage 只能一条 PENDING）                               | `contents` / `content_versions` / `approvals` |
| 前端内容库 + 详情 + 审批按钮                                                                | `ContentLibrary.vue` / `ContentDetail.vue`    |

**缺**：多平台格式（现在只有 article / 口播稿）、驳回后带意见重写（`reject` 只写状态，不重新排产）、Editor Agent。

**判断**：这是全仓最完整的一段，改动量最小。**不要重写 Writer**，只换上下文来源（知识库检索结果注入 `evidence` 位）。

### 2.6 Video Studio → ✗ 新建（建议移出 1.0）

**现状**：`productions` 表有 `production_type` / `output_uri` / `duration_ms` + 状态机，`publications` 有 `platform` / `external_post_id` / `publish_url`。**两张表零 service、零端点**，完全不可达。

**必需但完全不存在**：上传、对象存储、FFmpeg、ASR、场景检测、EDL 校验器、时间线编辑器（最难的前端）、渲染队列。

**判断**：见 §3.4。

### 2.7 Growth Center → ✓ 复用 ORM，补 service

| 已有                                                                                                                                                                                        | 位置              |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| `performance_snapshots`：`age_bucket` / `views` / `likes` / `comments` / `shares` / `saves` / `followers_gained` / `watch_time_ms` / `completion_rate` / `engagement_rate` / `raw_metrics` | `metrics.py`    |
| `feedback`：`feedback_type` / `source` / `rating`                                                                                                                                          | `metrics.py`    |
| `publications`：平台、账号、外部 id、发布 url                                                                                                                                                         | `production.py` |

**判断**：**PRD 的 `content_performance_snapshots` 与 `user_feedback` 与现有两张表是同一件事**，只是换了个名字。现有表字段更细（`age_bucket` 支持「发布后 1h/24h/7d」对齐比较，这是跨内容对比的前提）。**不要新建，补 service + 2 个端点即可。**

---

## 3. 三色表（全量）

### 3.1 可复用（不动）

| 资产                                               | 为什么不要动                                                           |
| ------------------------------------------------ | ---------------------------------------------------------------- |
| `tasks` + `queue.py` + `reaper.py` + `runner.py` | `SKIP LOCKED` + 租约 + `lease_generation` + 心跳失代即停手，这套已经比大多数自研队列严谨 |
| RLS + 双角色（`xing_app` 只增不改 / `xing_worker`）       | 改造成本高、收益为零                                                       |
| `approvals` 的「每 stage 一条 PENDING」部分唯一索引          | 并发审批的正确性保证                                                       |
| `contents` / `content_versions` + Writer 单事务写三表  | 断点在三处但机制是对的                                                      |
| `retrieval_traces` + 取证页                         | 是「可解释」的物理基础，新模块应写它而不是另开日志表                                       |
| `external_events` 作为事实唯一来源                       | 见 §5.1                                                           |
| 4044 行测试                                         | PRD 的 Phase 0「建立端到端测试」已完成约 70%                                   |

### 3.2 需改造

| 对象                             | 改动                                                                           | 量级  |
| ------------------------------ | ---------------------------------------------------------------------------- | --- |
| `strategies`                   | 保留为「内容策略」；新增 `ip_profiles`（1:1 workspace）与之并列                                | 小   |
| `topics`                       | 加 `ip_fit_score` / `fit_reason`；`brief` 加深字段（format / platform / cta / risk） | 小   |
| `external_events`              | 加正文（列或旁表）+ `first_seen_at`                                                   | 小   |
| `tasks`                        | 加 `queue` 列（见 §4.2）                                                          | 小→中 |
| Writer                         | 上下文来源从 `task.input.evidence` 改为知识库检索 + 证据                                    | 中   |
| `StrategyView.vue`             | 抽出「字段行编辑 + 版本历史 + 预算条」为通用组件，Profile 页复用                                      | 中   |
| `productions` / `publications` | 补 service + 端点（现在只有 ORM）                                                     | 中   |

### 3.3 必须新建

| 对象                                                          | 理由              | 依赖                |
| ----------------------------------------------------------- | --------------- | ----------------- |
| `ip_profiles` + `ip_profile_versions`                       | 身份与内容策略不同构      | —                 |
| `ip_content_pillars`                                        | 列表且被选题引用，需要独立行  | `ip_profiles`     |
| `knowledge_assets` / `knowledge_items` / `knowledge_chunks` | 全新能力            | 对象存储              |
| `trend_sources`                                             | 来源注册与健康度        | —                 |
| `trend_snapshots`                                           | 趋势要时间序列，不能只有当前值 | `external_events` |

**共 8 张，不是 25 张。** 被砍掉的 17 张里有 6 张是现有表的改名（见 §2.7 与 §5.1）。

### 3.4 建议移出 1.0

`media_assets` / `media_transcripts` / `media_scenes` / `edit_decisions` / `edit_timeline_versions`（5 张）+ 整条 FFmpeg 流水线 + 时间线编辑器。

理由不是「难」，是**它验证的不是核心假设**。产品要验证的是「系统理解创作者，推荐的机会值得做」。视频粗剪验证的是「系统会剪片子」——另一个假设，另一个团队。

若必须保留，只做 `media_assets` + `media_transcripts`：转录稿能直接变成 Writer 的素材（口播稿 → 文章），是唯一能回流到核心闭环的部分。EDL 与渲染推迟。

---

## 4. 六条基础设施缺口

按「阻塞程度」排序，不是按重要性。

### 4.1 对象存储（阻塞 3 个模块）

grep 不到 `s3` / `minio` / `boto` / `upload` / `multipart` 任何一处。知识库上传、视频、渲染产物全部依赖它。

**这是链头。** 两份 PRD 都把它画进架构图当既有能力，实际是零。

最小实现：MinIO（compose 加一个 service）+ `storage_service`（`put` 返回 key、`signed_url` 给前端直传）+ `knowledge_assets.storage_uri`。**不要让大文件过 API 内存。**

### 4.2 任务类型隔离（阻塞视频与知识解析）

`claim_one` 现在的过滤条件是：

```python
if agent is not None:
    stmt = stmt.where(or_(Task.assigned_agent.is_(None), Task.assigned_agent == agent))
```

**不传 `agent` 就领任何类型。** `tasks` 表也没有 `queue` 列。所以今天一个 worker 会领到未来的视频任务，然后卡住整个池子。

需要：`tasks.queue`（默认 `default`）+ `claim_one(queues=[...])` + `runner` 启动参数 + compose 多 service。**改动不大但必须做，且要在第一个重任务出现之前做。**

### 4.3 实时进度（阻塞长任务体验）

无 SSE / WebSocket。前端纯轮询（`task_service` + `chain.ts` 的相位推导都建立在轮询上）。

40 分钟的渲染任务靠轮询不可接受。建议先加 **SSE 单端点**（`GET /tasks/{id}/stream`，读 `tasks.status` + `agent_runs`），不要一步上 WebSocket。

### 4.4 文件解析（阻塞知识库）

无 PDF / DOCX / 文本抽取，无 OCR，无 ASR。都是纯新增依赖，无架构冲突。

### 4.5 向量检索（阻塞知识库的「语义」部分）

pgvector 装了但零列、零索引、零查询。需要：`knowledge_chunks.embedding vector(N)` + HNSW 索引 + `embedding` 调用。

**注意**：现有 `provider` 只有 chat completions，没有 embeddings 端点。要么扩 `provider`（与现有重试/记账/回放体系打通，推荐），要么在 service 里直连 SDK（**违反「所有模型调用走 Runtime」原则，不做**）。

### 4.6 无 embedding 维度的既定事实

选型时维度会写进迁移和索引，改起来要重算全量向量。建议与现有 chat provider 同源（同一家的 embedding 接口），少一套 key、少一套故障域。这条要在写第一行代码前定。

---

## 5. 两处与现有架构的直接冲突

### 5.1 「第二个事实来源」

`agents/researcher.py` 的文件头注释写着：

> 产出落在 `external_events` —— 不新建「调研结果表」。理由：这张表已经是「外部世界的一条信息」的权威表示（带来源、时间、全文检索索引），调研结论就是其中一种。为它单开一张表会立刻产生第二个「事实从哪来」的答案。

两份 PRD 都要新建 `trend_documents`（1.0）和 `documents` / `evidence_items`（2.0）。**这正是那条注释明确拒绝的事。**

不是不能建证据表，而是**必须先回答「哪张表是权威」**。建议：

- `external_events` 继续是「外部信息」的权威（含正文）。
- 新增 `evidence_items` **只做一件事**：把 `topic_events.quote` 提升为一等对象，使其可跨选题复用（现状一份引文只能挂一个选题，这是真缺陷）。
- `evidence_items.event_id → external_events.id`，**不复制 title/url/published_at**，只存 `quote` + 原文偏移 + `stance`。

这样只有一个事实来源，证据表是「引用视图」而非「第二份事实」。

### 5.2 同名不同前缀

`performance_snapshots` vs `content_performance_snapshots`、`feedback` vs `user_feedback`。同一个概念两张表，一年后没人说得清 Growth Center 该读哪张。**照 PRD 建表 = 主动制造这个问题。**

---

## 6. 建议的 1.0 范围（8 周，单人）

判断依据：**先证明「系统理解我」，再证明「它会剪片子」。**

| 周   | 内容                                                                                                                   | 验收                             |
| --- | -------------------------------------------------------------------------------------------------------------------- | ------------------------------ |
| 1–2 | MinIO + `storage_service`；`ip_profiles` / `ip_profile_versions` / `ip_content_pillars`；Profile 页（复用 StrategyView 组件） | 能建 IP、改定位、看版本历史                |
| 3–5 | Knowledge：上传 → 解析（pdf/docx/md/txt/url）→ 分块 → embedding → 混合检索（向量 + 全文）→ 注入 Writer                                    | 上传 10 篇历史文章，Writer 能引用其中观点且可溯源 |
| 6   | `topics.ip_fit_score` + `fit_reason`；热点详情页显示「为什么适合我」                                                                 | 每个选题有可解释的匹配理由                  |
| 7   | brief 结构化 + Writer 上下文改造 + 驳回带意见重写                                                                                   | 驳回后能进入重写，而不是死掉                 |
| 8   | `tasks.queue` 隔离 + SSE 单端点 + 反馈记录端点                                                                                  | 视频/解析任务不堵文章任务；进度实时             |

**明确不做**：多平台采集（只有 RSS / 搜索 / 自定义订阅）、视频粗剪、内容日历、Growth 分析页、通用进程内调度器（RSS 用 `next_run_at` + worker 维护协程，也可由外部 cron 调 `/rss/collect-due`）。

**为什么这个顺序**：第 3–5 周交付的东西是唯一无法被竞品复制的部分——热点榜谁都能做，知道「你会怎么看这件事」只有你自己能积累。而它恰好也是当前零覆盖的部分。

---

## 7. 待决策（需要拍板，不宜由实现方默认）


| # | 问题                           | 选项                                | 建议                                   |
| - | ---------------------------- | --------------------------------- | ------------------------------------ |
| 1 | IP Profile 与 strategies 的关系  | 并列 1:1 / 合并 / Profile 内嵌 strategy | 并列。合并会让「一工作区一条 ACTIVE」的语义错位          |
| 2 | 知识库解析范围                      | 纯文本 / +PDF+DOCX / +OCR / +ASR     | 第一版到 PDF+DOCX。OCR 与 ASR 各是独立工程       |
| 3 | embedding 选型                 | 与 chat 同源 / 独立供应商                 | 同源，少一套 key 与故障域                      |
| 4 | Trend 第一版接受度                 | 接受「无平台讨论量」/ 必须有多平台                | 接受。抖音/小红书/B站/知乎不给个人 API，「跨平台传播度」算不出来 |
| 5 | 视频是否彻底移出 1.0                 | 是 / 只做转录                          | 只做转录，能回流到写作                          |
| 6 | 证据表与 `external_events` 的权威划分 | 按 §5.1 / 另立                       | 按 §5.1，单事实来源                         |

---

## 8. 附录：不需要做的事

这些看起来该做、实际已有或不必做，写下来避免重复投入：

| 看起来要做          | 实际                                                                                                                |
| -------------- | ----------------------------------------------------------------------------------------------------------------- |
| Agent Registry | 8 个 handler 用装饰器注册已够；收益要到 10+ Agent 且多版本并存才出现。现在该做的是把 8 个的输入输出 schema 固化成契约测试（已有 test_agent_contracts.py 55 行，扩它） |
| 业务编排层          | `planner` 已经在做（goal → 3 个带依赖的任务）。要加的是「Agent 内部的分支/循环」，不是「业务任务的编排」                                                 |
| 任务队列重写         | 不要。现有队列比多数自研的严谨（fencing、失代即停、租约回收）                                                                                |
| 内容版本机制         | 已有（不可变插入 + 指针 + 事务内写）                                                                                             |
| 审批机制           | 已有（每 stage 一条 PENDING 的部分唯一索引）                                                                                    |
| 端到端测试          | 已有 4044 行。缺的只是真实 Provider 的集成测试（默认 stub 掩盖了这条）                                                                    |
| Growth 数据模型    | 已有，且比 PRD 设计的细。缺的是 service 与端点                                                                                    |
