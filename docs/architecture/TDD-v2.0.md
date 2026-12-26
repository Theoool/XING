# XING 技术设计文档 v2.0（TDD）

> 状态：**待评审**　｜　基线：`main@c6248a2`，迁移 head `0059_style_exemplar_embedding`　｜　成文：2026-12-09
> 范围：产品线定义、现状审计、目标架构、上下文工程、RAG/证据、Agent 编排、数据模型、代码清理、仓库与 Git 治理、开源选型、分期落地
> 方法：**一切以代码与实测数据为准**。凡本文与旧文档冲突，以本文标注的实测值为准，并在 §3 给出取证方式。
>
> **本文定位（2026-12-25 加注）**：这是 2026-12-09 的技术评审稿（基线 `main@c6248a2`），**不是现状**：现状以 [`as-built.md`](as-built.md) 为准，分层结构以 [`layers-v3.md`](layers-v3.md) 为准；文中规模数字已过期（当前实测见 [`../reports/2026-12-25-engineering-quality-audit.md`](../reports/2026-12-25-engineering-quality-audit.md) §1）。

## 文档定位

| 文档 | 回答什么 | 本文与它的关系 |
|---|---|---|
| `docs/PRD.md` | 为谁做、做什么、验收什么 | 本文继承其产品定位与六条硬标准，不改需求 |
| `docs/architecture/as-built.md` | 现在跑着什么 | 本文在其基础上补测到 12-09，并给出**目标态** |
| `docs/archive/gap-audit.md` | 离目标差什么 | 本文把它升级为**可执行的技术方案** |
| `docs/architecture/semantic-fidelity.md` | 偏离发生在哪一跳 | 本文的 P0 全部来自它的实测结论 |
| `docs/architecture/agent-refactor-plan.md` | 对话侧主 Agent 怎么接 | **已落地**（迁移 0051–0055）。本文不复述，只在其上补"创作侧主控" |
| `docs/GITHUB_RECIPE_RESEARCH.md`（已归档，见 git 历史） | 外部 Recipe 生态有什么 | 本文 §10、§19 引用其结论，不重复调研 |

**读者**：本项目唯一的开发者 + 未来可能加入的 1–2 名工程师。因此本文不写"给领导看的愿景"，只写"下一个人能照着做的东西"。

### 十分钟读法

| 你有多少时间 | 读哪里 | 能得到什么 |
|---|---|---|
| 3 分钟 | §0.1 + §0.2 | 三个问题的答案 + 十二条决策 |
| 15 分钟 | §0 + §3.1 + §20.1 | 为什么现在乱 + 先做什么 |
| 1 小时 | §0–§7 | 完整判断链（产品 → 根因 → 架构 → 上下文） |
| 要动手 | §20 + §15 + §18 + 附录 A | 分期、迁移、Git、阶段速查 |

---

# 0. 一页决策

## 0.1 先回答三个问题

### 问题一：现在的 Agent 如何了？在上下文工程中起到作用了吗？

**一句话：Agent 数量够了，上下文没有共享，所以"起作用"是局部的、不可复现的。**

- 系统里已有 **23 类任务 / 11 个内容生产 Agent / 8 个 Tool handler / 6–7 个 Recipe key**，对话侧还有一个已落地的 orchestrator（`agents/orchestrator.py` + `agents/router.py` + `agent_service`）。
- 但创作链上的每个 Agent 各自拼 prompt、各自查库，**没有一份共同的"这篇文章的当前状态"**。同一篇稿子，deepener 知道的、writer 知道的、reviewer 知道的，是三份不同的现实（见 §3.4 逐条对照）。
- 因此上下文工程目前处在 **C1（全局拼装）向 C2（分层打包）过渡**的阶段，尚未到 C3（编译 + 校验）。成熟度模型见 §7.1。

### 问题二：我现在是否需要"一个主 Agent"去统筹所有工作链、tools、recipes、状态、上下文、RAG？

**需要主控层，不需要全能主 Agent。** 这是本文最重要的一条判断。

```text
需要                                   不需要
─────────────────────────────          ─────────────────────────────
一个决定"下一步做什么"的地方            一个直接写文章、直接查库的超级 Agent
一份所有阶段共享的 EditorialContext     一个把所有上下文塞进 system prompt 的黑洞
一套确定性质量门禁（可测、可回归）       一个"自我评估写得不错"的模型判断
一个薄的路由 Agent（8 种动作）           多 Agent 自由对话（角色扮演）
```

理由（每一条都对应现有代码事实）：

1. **状态已经有三套真相**：`tasks.status`、`agent_runs.status`、`contents.status`。再加一个"主 Agent 的记忆"就是第四套。主控必须是**读这三套、写一套**的确定性层，不能是又一个状态容器。
2. **写路径受 RLS 约束**：`xing_app` 是 `NOBYPASSRLS`，API 进程不能直接写业务表；写入必须投 `tasks` 由 worker 执行（`agent-refactor-plan.md` §1③ 已论证）。一个"能直接动手"的主 Agent 会立刻撞上这条边界。
3. **预算是先占后花**：`agent_runs.max_cost / reserved_cost` + `_reserve_cost`。自由 Agent 循环会绕过记账。
4. **可复现性是产品承诺**（PRD T2/T4）：同一输入两次运行必须能解释差异。LLM 自由编排做不到，确定性 DAG + 明确的 LLM 调用点做得到。
5. **调试成本**：现在 23 类任务的失败已经要靠 `agent_runs`/`llm_calls` 反查；再加一层自由编排，故障定位会从"看一个 handler"变成"看一场对话"。

所以目标形态是：

```text
        ┌──────────────────────────────────────────┐
        │  Workflow Control Plane（确定性，纯代码）  │
        │  router · state · gates · compiler        │
        └───────────────┬──────────────────────────┘
                        │ 只做 8 种动作的路由决策
        ┌───────────────▼──────────────────────────┐
        │  Managing Editor（薄 Agent，可选 LLM）     │
        │  run_stage | research_more | revise |     │
        │  replan | split_topic | ask_human |       │
        │  finish | abandon                         │
        └───────────────┬──────────────────────────┘
                        │ 每次只调一个专职 Agent
   Researcher · Briefer · Writer · Reviewer · Rewriter …
```

**关键原则：Master architecture, not master agent.**（要主控架构，不要主控 Agent）

### 问题三：提示词工程是否符合优秀创作者的创作习惯？

**部分符合，且不是当前瓶颈。** 逐项打分（1–5）与证据见 §3.5，结论：

| 维度 | 分 | 判断 |
|---|---|---|
| 角色设计 | 4 | 已按 Writer / Briefer / Reviewer 分角色，但 Reviewer 缺"审的对象" |
| 任务定义 | 4 | 每阶段任务清晰，但阶段之间靠 `depends_on` 硬连，没有"该不该进入下一阶段"的判断 |
| 思考方法 | 3 | deepener 已有 COUNTER 检索与 counterpoints（做对了），但 expander 的立场池没被下游使用 |
| 证据规范 | 4 | `FACT_DISCIPLINE` 十条很硬；缺的是**证据在到达 writer 前就消失**（实测 43% 成稿零锚点） |
| 观点形成 | 3 | 有 thesis / counterpoints，但没有 claim 级（断言级）结构，模型可以自由裁量"说什么" |
| 叙事设计 | 3 | 选题链有结构化 outline；创意链是固定三节模板（`_brief_from_idea`） |
| 风格控制 | 4 | 有 voice profile（`voice_service` + `style.measure`），是全项目最扎实的一块 |
| 输出约束 | 4 | Pydantic schema + 修复重试；但缺"输出是否被下游消费"的契约测试 |

**瓶颈排序**：输入（证据缺失/带宽不足） > 门禁（没有修订闭环） > 评测（没有金标集） > 提示词措辞。

---

## 0.2 十二条决策（ADR 摘要）

| # | 决策 | 结论 | 影响面 |
|---|---|---|---|
| D1 | 是否引入"主 Agent" | **引入主控层 + 薄 Managing Editor**，不引入全能 Agent | 新增 `src/xing/editorial/` |
| D2 | 是否换编排框架 | **不换**。保留 `tasks` DAG + worker 租约 | 零 |
| D3 | 是否换 Agent 框架 | **不换**。保留 `agents/runtime.py` 的预算/记账 | 零 |
| D4 | 上下文是否统一 | **统一为 `EditorialContext` + Context Compiler**，废弃两套并存 | 删 `context/builder.py`、`services/context_service.py` |
| D5 | 证据是否升级到原文层 | **是**。`external_events` 增全文与偏移，新增 `claims` 断言层 | 2 张表 + 1 次回填 |
| D6 | 创意链是否补证据 | **是**。`_brief_from_idea` 下线，创意链走同一套 EvidenceBundle | `creative_service` |
| D7 | 驳回后是否自动修订 | **是**。`review → revise → re-review`，最多 2 轮 | `content_service`、`reviewer`、`rewriter` |
| D8 | 是否引入向量数据库 | **否**。pgvector + HNSW 够用 | 零 |
| D9 | 是否引入 RAG 框架（LlamaIndex/RAGFlow/Dify） | **否（运行时）**；LlamaIndex 仅作离线实验对照 | 零 |
| D10 | 是否引入工作流引擎（Temporal/LangGraph） | **否**。理由见 §19.2 | 零 |
| D11 | 评测 | **引入 promptfoo（dev-only）** + 自建金标集与 rubric | 新增 `evals/` |
| D12 | 仓库治理 | 清 48 个入库临时文件、补 `.gitignore`、短分支 + 约定式提交 + CI 门禁 | 仓库根 |

**明确不做的十件事**（防止反复讨论，详见 §22.3）：全能 Agent、多 Agent 自由对话、向量数据库、微服务拆分、图数据库记忆、自动发布、通用爬虫矩阵、把 `query_records` 当记忆、把 `contents.status` 加回 `REVIEW`、用 LLM judge 做全量事实核查。

---

# 1. 产品线与产品方向

## 1.1 定位（继承 PRD，不重新发明）

> XING 是一个用户可以托付的内容资产与创作平台：把散落的想法和内容变成可检索、可引用的资产，从资产与热点的交集中找出值得写的选题，再生成多形态的内容。

六条硬标准（PRD §2.4）：**不丢、不假、不锁、可回溯、可交接、可积累**。

本文只加一条工程解释：

> **"可托付"在技术上等于三件事：每个结论有出处（evidence provenance）、每次修改有版本（immutable history）、每个阶段可重跑（idempotent stage）。**

## 1.2 产品线拆解

现有代码能力已经超出文档描述，但产品线从未被明确命名，导致"下一步做什么"每次都要重新论证。以下是建议的五条产品线 + 一条底座线：

| 线 | 名称 | 一句话 | 核心对象 | 现状（实测） | 本期 |
|---|---|---|---|---|---|
| **P0** | 底座 Platform Core | 身份、租户、任务、审批、版本、审计 | `workspaces` `tasks` `agent_runs` `approvals` | ✅ 完成，质量高（租约围栏 / RLS / 预算） | 只加不改 |
| **P1** | 资产库 Asset Vault | 你有什么：导入、解析、检索、引用、导出 | `knowledge_assets` `knowledge_chunks` `contents` `knowledge_items` | ✅ 约 80%（导入/检索/导出/回收站齐全） | 补"资产→证据"接口 |
| **P2** | 研究台 Research Desk | 这事到底怎么回事：取证、立场、反例、断言 | `topics` `topic_events` `topic_stances` `opinion_stances` `claims`(新) | ⚠️ 约 40%（有取证与反例，无断言层） | **本期核心** |
| **P3** | 创作工坊 Editorial Studio | 这篇怎么写才成立：简报、初稿、评审、修订 | `briefs` `contents` `content_versions` `review`(新) | ⚠️ 约 60%（能出稿，不能收敛） | **本期核心** |
| **P4** | 交付层 Delivery | 一稿多形态、导出、发布、回流 | `contents.variant_group_id` `recipes variant.*` | ⚠️ 约 70%（变体有，发布无） | 后置 |
| **P5** | 学习回路 Learning Loop | 越写越像你：声音、偏好、编辑记忆 | `voice` `memory_items` `creative_feedback` | ⚠️ 约 30%（有 voice，无编辑记忆） | 本期只埋点 |

**为什么这样拆**：P2 与 P3 是唯一无法被通用写作工具复制的部分——它们依赖"你的素材"和"你的判断"。P4 谁都能做，P5 需要 P2/P3 先产生足够的高质量信号。

## 1.3 产品方向的三个判断

### 判断一：从"生成文章"转向"收敛判断"

现在系统的隐含目标是"更快地产生一篇 2000 字"。这个目标会系统性地奖励模板化：模板产出稳定，稳定就能通过审核。

正确目标应该是：**在有限材料下，产出一个能被反驳但没被反驳掉的判断。**

这直接决定架构：如果目标是产文，优化点在 prompt 与文风；如果目标是收敛判断，优化点在**证据充分性门禁**与**修订闭环**。本文全部按后者设计。

### 判断二：差异化不在模型，在"证据 + 声音 + 编辑记忆"

| 资产 | 竞品能否复制 | 复制的成本 |
|---|---|---|
| 通用写作能力 | 能 | 接近零（换更强的模型） |
| 你的历史文章与观点 | 不能 | 需要你本人持续导入 |
| 你的声音画像（可测量） | 不能 | 需要 5+ 篇已采纳稿件 |
| 你的编辑偏好（哪类修改反复出现） | 不能 | 需要 20+ 次真实修订 |
| 你的选题判断（什么值得写） | 不能 | 需要采纳/否决记录 |

所以产品投入顺序必须是：**证据链 → 声音 → 编辑记忆**，而不是"更多模板"。

### 判断三：v2.0 只承诺"可信"，不承诺"爆款"

| 版本 | 主题 | 承诺 | 不承诺 |
|---|---|---|---|
| **v2.0（本文）** | 可信创作 | 每篇成稿可回溯到证据；每轮修订可复现；零证据不产出"事实句" | 阅读量、传播效果 |
| v2.1 | 研究台 | 一个议题能在 10 分钟内拿到"支持/反对/缺口"三张清单 | 自动发现爆款选题 |
| v2.2 | 交付与学习 | 一稿多形态；编辑意见沉淀为可复用规则 | 自   动发布、自动涨粉 |

## 1.4 非目标（写下来防止漂移）

1. **不做通用 AI OS**。不做插件市场、不做任意 Agent 编排、不做"什么都能问"的助手。
2. **不做多平台内容矩阵**。抖音/小红书/B站/知乎无个人 API，"跨平台传播度"算不出来，不做假指标。
3. **不做一键爆文**。任何以"爆款率"为卖点的功能都会把系统推回模板化。
4. **不做团队协作**。1.0 是单人创作者工具；`workspace_members` 已有四角色，够用即可。
5. **不做自动发布**。发布涉及平台风控与账号安全，收益远小于风险。

## 1.5 北极星与守门指标

| 指标 | 定义 | 当前 | v2.0 目标 | 采集方式 |
|---|---|---|---|---|
| **WAGO**（北极星） | 每周每活跃创作者，由自有资产作为来源/证据产出且被采纳的内容数 | 未统计 | ≥3 | `content_versions.metadata.evidence_event_ids` + `approvals` |
| 零锚点成稿率 | 成稿中 `[n]` 锚点为 0 的占比 | **43%**（9/21） | **0%** | `content_versions.metadata.grounding` |
| 证据带宽 | 注入证据字数 / 正文字数（中位） | **8.5%** | ≥30% | 同上 |
| 断言可归属率 | 正文段落能匹配到 claim 的比例 | 未测 | ≥90% | 段落 embedding 最近邻 |
| 修订收敛轮次 | 从 review 到人工通过的平均轮次 | ∞（无闭环） | ≤2 | `editorial_runs.attempt` |
| 评审有效率 | reviewer 提出的 issue 中被采纳的比例 | 未统计 | ≥60% | 人工标注（每周 10 篇抽样） |

> 说明：零锚点率与证据带宽**必须先降下来**，否则其他指标都是噪声。这两个数已经在 `scripts/eval/audit_semantic_fidelity.py` 里可复跑。

---

# 2. 现状审计（as-built 复核，2026-12-09）

## 2.1 规模基线

| 维度 | 实测值 | 取证方式 |
|---|---|---|
| ORM 表 | **65** | `Select-String src/xing/models/*.py -Pattern "__tablename__"` 计数 |
| Alembic 迁移 | **60**，head `0059_style_exemplar_embedding` | `ls alembic/versions` |
| 任务类型（handler） | **23**（含 `echo`） | `@handler("...")` 全仓计数 |
| 内容生产 Agent | **11** | `agents/{planner,expander,scorer,opinion,deepener,researcher,briefer,writer,reviewer,rewriter,titles}.py` |
| Agent 基础设施 | **9** | `agents/{runtime,provider,pricing,router,routing,schemas,orchestrator,upstream,voice}.py` |
| Tool handler | **8** | `recipes/tool_handlers.py` 中 8 个 `async def` 业务函数 |
| Recipe key | **6–7** | `variant.post`(v3) `variant.note` `variant.script` `variant.summary` `voice.profile` `article.brief` `article.draft` |
| API 路由文件 | **30**（29 业务模块 + 汇总 router） | `src/xing/api/v1/*.py` |
| 测试文件 | **55** + `conftest.py` | `tests/` |
| 后端服务模块 | **45 个文件**（44 个模块 + `__init__`） | `src/xing/services/*.py` |
| 前端视图 | **13**（另有 `operations/` 下 5 个面板） | `desktop/src/views/**` |
| 仓库跟踪文件 | **566** | `git ls-files` 行数 |

> 与旧文档的差异：`gap-audit.md`（11-28）记 23 表 / 32 端点 / 8 handler，`as-built.md`（12-05）记 53 表 / 126 路径 / 19 任务类型。**三份文档给出三个数（23 / 53 / 65），且都在最近两周内**——无论哪个数准确，都说明"文档追代码"已经不可持续。§18 的 CI 门禁里加一条：`as-built` 的规模表由脚本生成，不手写。

## 2.2 分层与三条硬边界

```text
接入层   api/v1/*.py（30 个路由文件）
           deps: 身份 / 工作区成员 / 角色 / 分页 / 限流 / 统一错误
              │ 只做参数校验与编排，不写业务规则
应用层   services/（44 个模块）
              │ 同步读 → 直接返回
              │ 重活   → 投递 task，返回 202 + TaskRef
领域层   纯函数：retrieval/fusion、creative/signals、creative/ideas、
           knowledge/extractor、recipes/schema、factcheck/checker
执行层   worker/handlers（23 类任务） → agents/* / recipes/*
持久层   models/（29 个模块，65 表） → PostgreSQL 16 + pgvector
           storage/minio · cache/redis
```

三条硬边界（必须保持，本文所有方案都不得破坏）：

1. **API 进程不调模型、不直接写业务表**（`xing_app` 是 `NOBYPASSRLS`）。
2. **Agent 与 Recipe 共用一套记账**（`agent_runs` / `llm_calls` / `recipe_runs` / `tool_calls`）。
3. **纯函数与 IO 分离**（这是 55 个测试文件能在一分钟内跑完的原因，也是重构时最容易丢的东西）。

## 2.3 任务类型全集（23）与其 Agent 归属

| 任务类型 | Agent / 模块 | 阶段 | 是否调 LLM |
|---|---|---|---|
| `plan_content` | planner | 编排 | 是 |
| `expand_topics` | expander | 选题 | 是 |
| `score_topics` | scorer | 选题 | 是（结构化） |
| `check_opinion` | opinion | 选题 | 是 |
| `deepen_topic` | deepener | 研究 | 是（计划 + 摘要两次） |
| `research_topic` | researcher | 研究（仅 ①′ 链） | 是（**无检索**） |
| `generate_brief` | briefer | 简报 | 是 |
| `write_content` | writer | 写作 | 是（分段） |
| `review_content` | reviewer | 评审 | 是 |
| `rewrite_content` / `rewrite_segment` | rewriter | 修订 | 是 |
| `generate_titles` | titles | 写作 | 是 |
| `derive_voice` / `capture_style_feedback` | voice | 学习 | 部分是 |
| `write_article_brief` / `write_article_draft` | article_brief/draft_service | 资产链 | 是（经 Recipe） |
| `write_variant` | variant_service | 交付 | 是（经 Recipe） |
| `run_recipe` | recipes/runtime | 通用 | 视 Recipe |
| `parse_knowledge` / `reindex_content` | knowledge | 资产 | 否（解析/向量） |
| `extract_memories` | memory_service | 记忆 | 是 |
| `build_daily_digest` | digest_service | 摘要 | 是 |
| `echo` | — | 冒烟 | 否 |

## 2.4 数据流（只列与本文相关的三段）

**① 选题链（唯一有证据的入口）**

```text
expand_topics → check_opinion → score_topics → select（人工挑选）
      → deepen_topic（检索 + COUNTER + 引文机检 + 写 topic_events + 建后续任务）
      → write_content → generate_titles → review_content → approvals(PENDING)
```

> 阶段顺序的权威定义在 `services/chain_service.py::_ORDER`：
> `("expand", "opinion", "score", "select", "deepen", "write", "review")`。本文 §5.1 的 S1 把 opinion 与 score 合成一个阶段（两者都服务于"值不值得写"），但执行顺序不变。

**①' `plan_content` 直连链（无选题，无检索）**

```text
goal → plan_content → research_topic（❌ 无检索，模型写"事实摘要"）
     → write_content → review_content
```

> 两条链共用 `write_content`，但入口不同决定了证据有无。`research_topic` 目前**只**出现在 ①' 里——它没有检索能力，产出的"事实"已被 writer 降级为"仅背景"（`writer.py` 已改标签），但这条链本质仍是"无材料写作"，v2.0 用 G3 门禁把它挡住。

**② 创意链（零证据入口）**

```text
content 正文 → extract_atoms → mine_signals → generate_ideas
   → 用户采纳 → creative_service.create_brief → _brief_from_idea（❌ 固定三节）
   → enqueue_draft → write_content（topic_id 为空 → 证据为空）
```

**③ 对话链（已落地的主 Agent，但只读）**

```text
POST /agent/sessions/{id}/messages → task(agent_turn)
   → agents/router.classify（7 意图）→ orchestrator 步进循环
   → 读工具（activity/task/approval/memory/system）
   → 回答 / 反问
```

> 注意：③ 是"主 Agent"在**对话侧**的正确答案（薄、只读、有预算、有审计）。本文要做的是把同样的形状搬到**创作侧**，而不是再造一个更强的 Agent。

## 2.5 文档已过期的部分（避免按旧文档返工）

| 旧文档说 | 实际（12-09） |
|---|---|
| 「多 Agent 编排尚未实现」 | `planner` 展开 DAG；对话侧 `orchestrator` 已落地（0051–0055） |
| 「默认 Provider 是 stub」 | 默认值仍是 stub，运行环境接真实模型；stub 是降级路径 |
| 「前端在 `web/src`」 | 实际在 `desktop/src`（Electron + Vue 3 + TS + Vite），`web/` 已不存在 |
| 「32 个端点」 | v1 下 30 个路由文件，端点数以 `app.openapi()` 为准 |
| 「23 张表」 | 65 张表、60 个迁移 |

## 2.6 前端现状（会影响 API 设计）

| 文件 | 体积 | 问题 |
|---|---|---|
| `views/StudioView.vue` | **83 KB** | 单文件承担选题→简报→初稿→评审全流程 |
| `views/LibraryView.vue` | **61 KB** | 列表 + 详情 + 批量操作 |
| `views/SettingsView.vue` | **54 KB** | 8 个面板塞一个文件 |
| `api/index.ts` | 42 KB | 前端类型与调用混杂 |
| `api/demo.ts` | 36 KB | **demo 数据被打进生产包**（有 `demoMode` 分支） |

结论：任何"阶段化"的 API 改造，都要求前端同步拆组件；否则新端点会被塞进同一个 83 KB 文件，重构收益归零。拆分方案见 §14.3。

---

# 3. 根因分析：偏离不是模型写坏了

## 3.1 根因总览

| # | 根因 | 一句话证据 | 修复章节 |
|---|---|---|---|
| R1 | **两套上下文并存，互不知道对方存在** | `context/builder.WritingContext` 与 `services/context_service.ContextBundle` 各查各的库；后者 `compile()` 第一行 `del intent` | §7 |
| R2 | **证据在到达 writer 之前就消失** | 创意链 9/9 成稿零锚点；`external_events` 13,276 条全文留存 0 条 | §9 |
| R3 | **阶段产物不被下游消费** | expander 写 `topic_stances`，deepener 的 `_plan_prompt(topic)` 只读 4 个字段 | §5.4、§8 |
| R4 | **编辑没有可审的对象** | reviewer 的 focus 要求"检查反例是否被回应"，但 prompt 里没有 counterpoints | §8.4 |
| R5 | **驳回即终点，没有修订闭环** | `content_service.reject_content()` 只写审批与活动，不投任务 | §12 |
| R6 | **没有内容质量评测** | 无 `evals/`；55 个测试全是工程契约，没有一条测"这篇文章好不好" | §13 |
| R7 | **全局没有主控** | `planner` 只展开一次 DAG，之后没有任何组件判断"该不该继续" | §4、§5 |
| R8 | **仓库与代码债** | 48 个临时文件入库（7.3 MB）；`StudioView` 83 KB；文档路径漂移 | §16 |

**这八条的排序不是随意的**：R2 是止血（当天可修），R1/R3/R4 是结构（一周），R5/R7 是架构（两周），R6 是长期能力（持续）。

## 3.2 R1：两套上下文，且意图被丢弃

```python
# src/xing/context/builder.py（13 KB）
class WritingContext:
    profile_text: str
    pillars: tuple[PillarLine, ...]
    knowledge: tuple[SearchHit, ...]
    evidence: tuple[EvidenceLine, ...]
    budget: int
    used_tokens: int
    dropped: dict[str, int]

# src/xing/services/context_service.py（12 KB）
class ContextBundle:
    sections: list[ContextSection]   # rules / profile / digest / memory / history / state
    truncated: list[str]

async def compile(session, workspace_id, user_id, conversation_id, query, intent, budget=24000):
    del intent  # reserved for intent-specific rules   ← 意图分类出来了，但没被使用
```

后果：

1. Writer 拿到的是 `WritingContext`（档案 + 支柱 + 知识切片 + 证据），**没有** digest / memory / 系统状态。
2. 对话 Agent 拿到的是 `ContextBundle`（规则 + 档案 + 摘要 + 记忆 + 历史 + 状态），**没有**选题证据与反例。
3. 两套都做"预算裁剪"，但预算口径不同（token 估算函数各写一份），同一篇稿子在两条链上成本不可比。
4. `del intent` 意味着 7 类意图（LOOKUP/STATUS/PLAN/CREATE/EDIT/REVIEW/CHITCHAT）对上下文**零影响**——意图分类目前只影响工具白名单，不影响"给它看什么"。这是上下文工程里最典型的"传了但没用"。

## 3.3 R2：证据衰减发生在入口，不在写作

来自 `docs/architecture/semantic-fidelity.md`（2026-12-09 实测，可复跑 `scripts/eval/audit_semantic_fidelity.py --days 120`）：

| 指标 | 实测 | 含义 |
|---|---|---|
| 原文留存 | **0 / 13,276（0.0%）** | `external_events` 只存 `title` + `summary`（均 536 字）+ `raw_payload` |
| 单条证据长度 | 均 81 字，最长 155 | "引文"是一句话，不是一段论证 |
| 证据带宽 | 中位 **8.5%**（3.7%–51.2%） | 2200 字正文里约 190 字有出处 |
| 零锚点成稿 | **43%（9/21）** | 集中在对话/创意链，该链 9 篇全部零锚点 |
| 校验覆盖 | 正文版本 1,026 条，带 `fact_check` 0 条，带 `grounding` 0 条 | 校验代码存在，但从未在真实链路上落库 |

三条入口的对比（同一份 `write_content` handler，产出看起来一样）：

| 入口 | 任务 | 有证据 | 成稿 | 零锚点 | 锚点/千字 |
|---|---|---|---|---|---|
| 选题链 | 15 | **15** | 12 | 0 | 2.20 |
| 对话 / 创意链 | 13 | **0** | 9 | **9** | 0.00 |

**结论：`[n]` 契约本身没坏——有证据时 12 篇全部有锚点，最多 11 个。坏的是"证据能不能到达 writer"。**

三个具体断点：

1. **B1 原文从未入库**：`deepen_topic` 的引文截自搜索结果 `doc.snippet`（≤600 字），机检只校验 `quote ⊂ snippet`。一段被截断的引文 + 模型补全的上下文 = 读起来通顺、机检通过、事实错误。
2. **B2 分配是全局的**：`content/evidence.py` 取 `topic_events` 按 `weight` 前 8 条（`EVIDENCE_LIMIT = 8`）一次性全给 writer。8 × 81 字 = 648 字，只够支撑 3–4 段，而文章有 8–12 段。brief 每一节需要哪几条，writer 要自己猜。
3. **B3 创意链根本没有 `topic_id`**：`load_citable_evidence(topic_id=None)` 直接返回 `[]`（这是**正确**的实现，不该去猜"最近的材料"），但上游 `conversation_service.enqueue_draft` 从不给创意会话挂证据。

## 3.4 R3：阶段产物不被下游消费（Agent × 上下文矩阵）

这是本文最重要的一张表。它回答"现在的 Agent 在上下文工程中是否起作用"。

| Agent | 实际拿到的上下文 | 消费了哪些上游结构化产物 | 缺口 |
|---|---|---|---|
| `planner` | goal + 战略摘要 | 无 | 只拆任务，不做编辑判断（该不该写） |
| `expander` | profile + pillars + strategy + recent assets | 无（起点） | 产出 `topic_stances` / `source_mix` / `missing_camps`，**下游不用** |
| `scorer` | 候选 + 战略关键词 | expander 候选 | 规则分 + LLM 分混用，权重硬编码 |
| `opinion` | 选题 | expander 候选 | verdict 只做门槛，不进 brief |
| `deepener` | **`topic.brief` 的 4 个字段**（angle/audience/thesis/why_now） | ❌ 不读 `topic_stances` | 从零重新规划检索，立场池与 `missing_camps` 全部浪费 |
| `researcher` | 一段 brief 文本 | ❌ 无检索 | 让模型凭知识写"事实摘要"（已改为"仅背景"，但流程仍在） |
| `briefer` | topic + evidence（同一套编号） | ✅ deepener 产物 | 选题链与对话链（`enqueue_brief`）都调它；**创意卡入口（`_brief_from_idea`）绕过它** |
| `writer` | brief 渲染文本 + 全局 8 条证据 + `WritingContext` | ⚠️ 部分（有 counterpoints） | 无按节证据分配；无 claim 约束 |
| `reviewer` | title + type + focus + facts + body | ❌ 无 brief / 无 thesis / 无 counterpoints / 无 gaps | **被要求检查它看不见的东西** |
| `rewriter` | segment + 用户指令 | ⚠️ 无 review issue 绑定 | 修订与评审不闭环 |
| `titles` | 草稿正文 | ✅ | 与 brief 的 `title_options` 不校验一致性 |
| `orchestrator`（对话） | `ContextBundle` | ⚠️ `del intent` | 不涉及创作链 |

**一句话**：每个 Agent 都有"一些上下文"，但没有"同一份上下文"。信息在阶段之间不是被传递，而是被**重新猜测**。

## 3.5 R4：提示词与编辑能力审计（8 维度 × 证据）

审计对象：`src/xing/prompts/{blocks,compose,render}.py`（23 KB + 10 KB + 8 KB）与 11 个 Agent 的内联 prompt。

| 维度 | 分 | 现状证据 | 具体缺陷 |
|---|---|---|---|
| **角色设计** | 4 | `blocks.py` 有 `ROLE` / `ROLE_BRIEFER` / `ROLE_SEGMENT_EDITOR` / `ROLE_CHAT`，按职责分开 | Reviewer 是"评审者"，但没有"评审依据"的输入契约 |
| **任务定义** | 4 | 每段 prompt 开头一句话说清阶段目标 | 任务之间没有"完成判据"；模型无法判断"这一阶段该不该结束" |
| **思考方法** | 3 | `deepener` 有 `purpose=COUNTER` 强制找反例、`counterpoints` 1–3 条、"想不出反例的论点通常是废话" | 反向思考只在 deepen 一次发生；expander 的立场池没被复用；writer 阶段没有"再质疑一次"的机制 |
| **证据规范** | 4 | `FACT_DISCIPLINE` 十条（禁补事实/禁虚构/区分事实-推论-观点-未知/矛盾必须呈现） | 规范是"给模型看的"，不是"被程序校验的"；`_grounding()` 只统计数量与锚点，不校验 `[n]` 是否越界、是否支持该句 |
| **观点形成** | 3 | thesis 要求"一句可被反驳的判断"；counterpoints 必填 | 没有 claim 级结构：模型可以自由决定"哪句话算论点"，brief 与正文之间无法逐条对账 |
| **叙事设计** | 3 | 选题链有结构化 outline（3–6 节，每节 purpose 必须是"读者会问什么"） | 创意链 `_brief_from_idea` **固定三节**（为什么现在写 / 核心判断 / 怎么用）+ 8 个近义标题变体 |
| **风格控制** | 4 | `voice_service` + `style.measure` + `style_exemplar_embedding`（迁移 0058/0059）：可测量的包络，不是形容词 | 只作用于 reviewer 的 style gate；writer 侧只拿到一段 `style` 文本 |
| **输出约束** | 4 | Pydantic schema + `call_structured` 修复重试 + `StubProvider` 契约测试 | 没有"输出被下游消费"的契约测试（字段写了没人读，测试不会红） |

三个最容易被忽略的问题（对应用户原文的三问）：

**① 是否存在真正的反向思考？—— 部分存在，但只用了一次。**
`deepener.py` 第 87–88 行明确要求"至少一条 `purpose=COUNTER`：专门去找与论点相反的事实、失败案例、反例。找不到反例的选题不值得写。"这是全项目最正确的一段 prompt。但：
- expander 已经花了一次调用产出立场分布（`topic_stances`、`missing_camps`），deepener 不看；
- reviewer 被要求检查"论点是否被反例拆掉却没有回应"，但它拿不到 counterpoints；
- writer 拿到了 counterpoints（`render_brief` 会渲染"必须回应的反例"），但没有任何校验确认正文真的回应了。

**② 是否允许研究结果推翻原来的选题假设？—— 技术上允许，流程上不允许。**
deepener 可以改 thesis，但改了之后：`score_topics` 的分数不回写、`check_opinion` 的 verdict 不重算、用户看到的仍是旧简报。系统没有"假设被推翻 → 退回选题阶段"的边。

**③ 是否拥有独立的编辑能力？—— 有独立 Agent，没有独立依据。**
`reviewer._build_prompt(snapshot, focus, facts, title_candidates)` 的签名就是全部输入。`facts` 是"写作时可用的事实"（证据编号列表），不是 brief。所以 reviewer 只能判断"正文有没有超出事实基线"，无法判断"这篇文章是否值得发表"——后者需要 thesis、反例、证据缺口、读者承诺。

## 3.6 R5：驳回即终点

```python
# src/xing/services/content_service.py:613
async def reject_content(...):
    await _lock_content(...)
    await _record_approval(..., approve=False, comment=comment)
    await activity_service.record(..., event_type="approval.rejected", ...)
    await session.commit()
    return await get_content(...)          # ← 结束。没有 rewrite 任务
```

现状是 `write → review → 人审通过/驳回`。驳回后评论落库、活动留痕，但**不产生任何后续动作**。用户要么手动再点一次"重写"，要么这篇就死了。

对比同文件的 `approve_content()`：它会 `voice_service.enqueue_rebuild()`——说明"审批后触发后续动作"的模式已经存在，只是驳回路径没接。

## 3.7 R6：没有内容质量评测

- `tests/` 55 个文件，全部是工程契约（API、RLS、租约、schema、引文子串）。
- 没有 `evals/` 目录；没有金标文章；没有 rubric；没有"改 prompt 前后对比"的机制。
- `scripts/eval/eval_intent_router.py` 只评意图分类（7 类），不评内容。
- `test_gepa.py` + `scripts/eval/gepa_voice.py` 说明做过 prompt 自动优化实验，但没有沉淀为回归集。

后果：任何 prompt 改动都是"看起来变好了"。这与 PRD 的"可回溯"直接冲突——**连自己的改动都无法回溯**。

## 3.8 R7：全局没有主控（"核心非常乱"的技术解释）

用户说"现在的核心非常乱，全局没有把控的 agent"。技术上是准确的：

1. **控制流是静态的**：`planner.plan_content` 展开一次 DAG，之后靠 `tasks.depends_on` 硬连线。没有任何组件在运行时回答"这一步的结果够不够进入下一步"。
2. **失败处理是局部的**：每个 handler 自己决定重试/降级（`NonRetryableError`）。没有"整篇稿子质量不达标 → 回到上一阶段"的概念。
3. **状态读取是分散的**：前端 `StudioView` 直接调 `GET /contents/{id}`、`/tasks/{id}`、`/creative/*` 拼接视图；后端没有一个"这篇稿子现在处于哪一步、卡在哪、下一步建议是什么"的端点。
4. **编排知识散落在代码里**：阶段顺序写在 `deepener._enqueue_chain()`、`creative_service`、`article_draft_service` 三处，改一处漏两处。

这就是"没有主控"的具体含义：**不是缺一个聪明的 Agent，是缺一个所有阶段都认的"当前状态 + 下一步"的定义。**

## 3.9 R8：仓库与代码债（摘要，详见 §16）

| 项 | 实测 | 影响 |
|---|---|---|
| 入库临时文件 | **48 个 / 7.3 MB**（`.tmp-inspect/`、`.tmp-shot/`、`desktop/.tmp-shot/`） | 克隆变慢；`git log` 噪声；可能含 LLM 原始响应与截图 |
| `.gitignore` 缺口 | 未忽略 `.tmp-inspect/` `.tmp-shot/` `.workbuddy/` `.design-directions/` `.research/` | 每次 `git status` 都脏 |
| God 组件 | `StudioView.vue` 83 KB、`LibraryView.vue` 61 KB | 改一处要读全文件；无法单测 |
| 生产包含 demo | `desktop/src/api/demo.ts` 36 KB | 包体与心智负担 |
| 文档漂移 | `as-built.md` 写 `web/src`，实际 `desktop/src` | 新人（或未来的你）会找错目录 |
| 无标签 | `git tag` 为空 | 无法回答"三个月前的版本在哪" |

---

# 4. 目标架构

## 4.1 总图

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ 接入层                                                                    │
│   HTTP API（202 + TaskRef）        桌面端（Editorial Studio）              │
│   对话 Agent（已有，只读工具）       脚本 / CLI（smoke_flow）               │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ 只投任务、只读状态
┌───────────────────────────────▼──────────────────────────────────────────┐
│ Workflow Control Plane（新增 · 纯确定性代码 · src/xing/editorial/）        │
│                                                                          │
│   ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌──────────────────┐   │
│   │ Workflow   │  │ Editorial  │  │ Quality    │  │ Context          │   │
│   │ Router     │→ │ State      │→ │ Gates      │→ │ Compiler         │   │
│   │ (下一步)    │  │ (当前真相)  │  │ (能不能过)  │  │ (给它看什么)      │   │
│   └────────────┘  └────────────┘  └────────────┘  └──────────────────┘   │
│          ↑                                               │               │
│   ┌──────┴──────┐                              ┌─────────▼───────────┐    │
│   │ Managing    │                              │ Stage Registry      │    │
│   │ Editor      │  ← 可选 LLM，只做 8 选 1       │ stage → task_type   │    │
│   │ (薄 Agent)   │                              │        → agent      │    │
│   └─────────────┘                              └─────────────────────┘    │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ 每个 stage = 一个 task（复用现有租约/预算/审计）
┌───────────────────────────────▼──────────────────────────────────────────┐
│ 执行层（已有）                                                             │
│   worker/handlers（23 类） → agents/*（11 个） → runtime（预算/记账/重试）  │
│                            → recipes/*（Recipe Runtime + Tool Gateway）      │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ 读写
┌───────────────────────────────▼──────────────────────────────────────────┐
│ 数据层（已有 + 新增）                                                      │
│   PostgreSQL 16（65 → 70 表）· pgvector · Redis · MinIO                    │
│   新增：editorial_runs · claims · claim_evidence · evidence_spans ·        │
│         context_manifests（或 jsonb 落 stage_runs）                        │
└──────────────────────────────────────────────────────────────────────────┘
```

## 4.2 七个组件：职责、输入、输出、落点

| 组件 | 职责（一句话） | 输入 | 输出 | 实现位置 | 状态 |
|---|---|---|---|---|---|
| **Workflow Router** | 给定当前状态与门禁结果，决定下一个动作 | `EditorialState` + `GateResult` | `Action`（8 选 1） | `editorial/control.py` | 新建 |
| **Editorial State** | 一篇作品从选题到通过的唯一真相 | DB 中的 artifacts | `EditorialState`（只读投影） | `editorial/state.py` | 新建 |
| **Quality Gates** | 用机器可判定的规则回答"能不能进下一步" | 阶段产物 | `GateResult{pass, blocking, findings[]}` | `editorial/gates.py` | 新建 |
| **Context Compiler** | 按阶段/角色生成"最小充分包"，并输出清单 | `EditorialState` + `StageSpec` + 预算 | `ContextPack` + `ContextManifest` | `editorial/compiler.py` | 新建（替代两套旧上下文） |
| **Stage Registry** | 阶段 → 任务类型 → Agent → 产物 schema 的唯一映射 | — | 声明式表 | `editorial/registry.py` | 新建 |
| **Managing Editor** | 在规则无法判定时做一次受限判断 | 打包后的摘要 + 可选项 | 枚举动作 + 理由 | `agents/managing_editor.py` | 新建（薄） |
| **Tool Gateway / Recipe Runtime** | 工具白名单、schema、超时、审计；Recipe 版本化执行 | — | — | `recipes/*` | **已存在，不改** |

### 为什么这些必须是"代码"而不是"Agent"

| 组件 | 若交给 LLM | 后果 |
|---|---|---|
| Router | "你觉得下一步该干嘛" | 不可复现、不可单测、每次多一次调用 |
| State | "记住我们做到哪了" | 上下文一长就漂；与 DB 形成两套真相 |
| Gates | "自我评估一下质量" | 模型自评通过率高、区分度低；无法回归 |
| Compiler | "自己决定看哪些材料" | 无法保证"证据没被漏掉"；成本不可控 |
| Registry | "自己找工具" | 白名单失效，审计断裂 |

**结论：只有"规则判不了、且错了代价可控"的决策才交给 Managing Editor。** 首版它只处理三类：`research_more` vs `ask_human`、`revise` vs `accept`、`split_topic` vs `continue`。

## 4.3 不拆服务

新增的 `editorial/` 是**同一进程内的一个包**，不是新服务。理由：

1. 65 张表在同一个库、同一套 RLS；拆服务立刻引入分布式事务。
2. 单人维护，运维复杂度是真实成本。
3. 现有 worker 已能水平扩展（`SKIP LOCKED` + 租约围栏），没有性能动机。

唯一可能的拆分点是**检索**（embedding 与向量查询吃 CPU/内存）。触发条件：单机 CPU 持续 >70% 或检索 P95 >2s。在此之前不拆。

## 4.4 复用 / 改造 / 新建

| 现有资产 | 处理 | 说明 |
|---|---|---|
| `tasks` 队列（租约、围栏、DAG、dedup、retry 审计） | **复用，不改** | 比多数开源方案严谨（见 `agent-refactor-plan.md` §1④） |
| `agents/runtime.py`（预算预留、`llm_calls` 记账、结构化修复） | **复用，不改** | 所有 LLM 调用必须经过它 |
| `recipes/tool_gateway.py` | **复用，不改** | 新增工具 = handler + 注册行 |
| `agents/{planner,expander,scorer,opinion,deepener,writer,reviewer,rewriter,titles}` | **改造输入契约** | 不改调用方式，改"收到什么、输出什么" |
| `content/evidence.py` | **重构为 EvidenceBundle** | 保留"简报编号 = 正文编号"不变量 |
| `context/builder.py` | **废弃** | 能力并入 Compiler |
| `services/context_service.py` | **拆分** | `rules/digest/memory/history/state` 各自成为 Pack 的一段 |
| `creative_service._brief_from_idea` | **删除** | 改走 `briefer` + EvidenceBundle |
| `planner` | **降级** | 从"一次性展开 DAG"改为"创建 `editorial_run` + 第一个 stage" |
| `deepener` | **拆分职责** | 一次任务产出两个产物：EvidenceDossier + ArgumentMemo |
| `reviewer` | **改造** | 输入补 brief/thesis/counterpoints/gaps；输出结构化 `ReviewReport` |
| `rewriter` | **改造** | 必须绑定 `review_issue_ids`，修订后自动回评审 |

---

# 5. 工作流与状态模型

## 5.1 十个阶段（对齐"优秀创作者的实际工作过程"）

| # | Stage | 做什么 | 产物 | 执行者 | 门禁 | 失败处理 |
|---|---|---|---|---|---|---|
| S0 | `intake` | 明确目标/读者/约束 | `EditorialBrief` | API（同步） | G0 完整性 | 返回 422 |
| S1 | `topic_judgment` | 这题值不值得写 | `TopicDecision` | scorer + opinion | G1 价值 | 退回候选池 |
| S2 | `research_plan` | 要查什么、查谁的、查反方 | `ResearchPlan` | deepener(plan) | G2 计划质量 | 重规划 ≤1 |
| S3 | `evidence` | 取证、落原文、标角色 | `EvidenceDossier` | deepener(collect) | G3 证据充分性 | 补检索 ≤2 → 问人 |
| S4 | `argument` | 形成可被反驳的断言集 | `ArgumentMemo` | deepener(digest) | G4 可反驳性 | 回 S2/S3 |
| S5 | `editorial_plan` | 每节说清解决什么疑问、用哪条断言 | `OutlineDoc`（BriefDoc 扩展） | briefer | G5 结构 | 重写 ≤1 |
| S6 | `draft` | 按节写，按节给证据 | `Draft` | writer | G6 接地 | 修订 ≤2 |
| S7 | `review` | 独立评审：逻辑/证据/独特/叙事 | `ReviewReport` | reviewer | G7 评审 | — |
| S8 | `revise` | 按 issue 改，不改别的 | `Draft vN` | rewriter | 回 G6/G7 | ≤2 轮 |
| S9 | `human_approval` | 人签字 | `Approval` | 人 | — | 驳回 → S8 |
| S10 | `memory_update` | 声音/编辑记忆 | `VoiceUpdate` | voice / memory | — | 失败不阻断 |

> **与用户原文的 10 步映射**：Topic Discovery→S1；Editorial Judgment→S1；Research Planning→S2；Evidence Collection→S3；Insight Formation→S4；Editorial Planning→S5；Writing→S6；Editorial Review→S7；Fact Check & Revision→G6+G7+S8；Human Approval & Memory Update→S9+S10。
>
> **与现有代码的映射**：S1=`check_opinion`+`score_topics`；S2/S3/S4 合并进 `deepen_topic`（一次任务两个产物，省一次调用）；S5=`generate_brief`；S6=`write_content`；S7=`review_content`；S8=`rewrite_content`；S9=`approvals`；S10=`derive_voice`+`extract_memories`。

## 5.2 双层账本：tasks 记"怎么跑的"，editorial_runs 记"写到哪了"

```sql
-- 新增：作品级状态（一篇作品一行，跨多次任务）
CREATE TABLE editorial_runs (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    topic_id        uuid REFERENCES topics(id) ON DELETE SET NULL,
    content_id      uuid REFERENCES contents(id) ON DELETE SET NULL,
    brief_asset_id  uuid REFERENCES contents(id) ON DELETE SET NULL,
    origin          text NOT NULL,              -- TOPIC | CREATIVE | MANUAL | ARTICLE_ASSET
    stage           text NOT NULL,              -- intake … memory_update
    status          text NOT NULL,              -- RUNNING | WAITING_HUMAN | PASSED | FAILED | ABANDONED
    attempt         smallint NOT NULL DEFAULT 0,-- 修订轮次
    max_rounds      smallint NOT NULL DEFAULT 2,
    state           jsonb NOT NULL DEFAULT '{}',-- 轻量投影（不算术真相）
    cost_total      numeric(18,8) NOT NULL DEFAULT 0,
    created_by      uuid NOT NULL REFERENCES users(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_editorial_runs_active
    ON editorial_runs (workspace_id, updated_at DESC)
    WHERE status IN ('RUNNING','WAITING_HUMAN');
```

| 账本 | 回答 | 权威字段 |
|---|---|---|
| `tasks` | 这次执行成功了吗？重试了几次？花了多少？被谁领走？ | `status` `retry_count` `lease_generation` `dedup_key` |
| `agent_runs` / `llm_calls` | 哪个模型、哪段 prompt、多少 token？ | `purpose` `request` `response` `cost` |
| `editorial_runs` | 这篇作品走到哪一步？为什么停？ | `stage` `status` `attempt` |

**红线：`editorial_runs.stage/status` 只能由 Control Plane 写，handler 不得直接改。** handler 只写自己的产物，然后投"推进"任务（或由 runner 在 task 成功后调用 `control.advance(run_id)`）。

## 5.3 状态机

```text
                    ┌──────────────┐
   create ─────────►│   RUNNING    │◄──────────────┐
                    └──────┬───────┘               │
                           │ gate.pass             │ resume
                    ┌──────▼───────┐         ┌─────┴──────┐
                    │ stage += 1   │         │WAITING_HUMAN│
                    └──────┬───────┘         └─────┬──────┘
                           │                       │ approve
                    ┌──────▼───────┐               │
                    │  PASSED      │◄──────────────┘
                    └──────────────┘
                           │ reject
                    ┌──────▼───────┐
                    │  → S8 revise │
                    └──────────────┘

 任一阶段：gate.blocking & 不可修复 → FAILED（error.code 结构化）
          attempt > max_rounds      → WAITING_HUMAN（强制人介入）
          用户放弃                   → ABANDONED
```

不变式：

1. `stage` 只能单调前进，**除了** `revise → draft` 与 `argument → evidence` 两条显式回边。
2. `attempt` 只用于内容版本号（Draft vN）；限流不用它，用 `state.counters[action]`（见 §5.4）。
3. `PASSED` 之后不允许再改 `stage`；再改就是新 `editorial_run`（`origin=REVIVE`）。
4. 所有转移写 `activity_events`（表已存在，迁移 0052），保证前端活动流可见。

## 5.4 Router：确定性优先

```python
# src/xing/editorial/control.py（示意）
ACTION = Literal[
    "run_stage",      # 正常推进
    "research_more",  # 证据不足，补检索
    "revise",         # 评审未过，修订
    "replan",         # 假设被推翻，回研究计划
    "split_topic",    # 议题过大，拆分
    "ask_human",      # 规则判不了 / 超轮次 / 高风险
    "finish",         # 通过
    "abandon",        # 明确不值得写
]

def decide(state: EditorialState, gate: GateResult) -> Decision:
    if gate.blocking:
        if gate.repairable and state.attempt < state.max_rounds:
            return Decision(REPAIR_ACTION[state.stage], reason=gate.summary)
        return Decision("ask_human", reason=gate.summary)
    if state.stage == "human_approval":
        return Decision("finish" if state.approved else "revise")
    return Decision("run_stage")
```

`REPAIR_ACTION` 映射（唯一允许的"回边"）：

| 阶段 | 可修复问题 | 动作 | 上限 |
|---|---|---|---|
| `evidence` | 证据不足 / 缺反例 | `research_more` | 2 |
| `argument` | thesis 不可反驳 / 与证据矛盾 | `replan` | 1 |
| `editorial_plan` | 某节无断言也无"无证据理由" | `replan`（重写 outline） | 1 |
| `draft` | 接地失败 / 越界引用 | `revise` | 2 |
| `review` | verdict=REVISE | `revise` | 2 |
| 任意 | 成本超预算 | `ask_human` | — |

**计数器是分动作的**：`state.counters = {"research_more": 0, "replan": 0, "revise": 0}`，各自按上表的"上限"独立计数。否则"补了两次检索"会让"修订轮次"提前耗尽，两个预算互相污染。

**当规则无法判定时**（例如"证据够但角度平庸"），才调用 Managing Editor，且**只允许返回上表中的一个动作**。返回非法动作 → 落 `ask_human` 并记 `INVALID_ACTION`（这条要进评测集）。

## 5.5 预算模型

| 层级 | 上限来源 | 默认值 | 超限行为 |
|---|---|---|---|
| 单次 LLM 调用 | `runtime.call_*` | provider 默认 | 重试/降级 |
| 单个 stage | `tasks.input.max_cost` | 0.8–1.5 元（按阶段） | `NonRetryableError(BUDGET)` |
| 单篇作品 | `editorial_runs` + `agent_runs.max_cost` | **6 元**（约 12–18 次调用） | `WAITING_HUMAN` |
| 每日 | `agent_daily_turn_limit`（已有） | 由配置 | 拒绝新 run |

成本可观测性：每个 `editorial_run` 的 `cost_total` 由 `llm_calls` 汇总（`purpose` 前缀带 `stage:` 即可分组）。

## 5.6 幂等与重跑

| 场景 | 机制 |
|---|---|
| 同一 stage 重复投递 | `tasks.dedup_key = f"{run_id}:{stage}:{attempt}"`（部分唯一索引） |
| worker 崩溃后重领 | 现有 `lease_generation` 围栏；产物写入用"整体替换 + 版本号"，不追加 |
| 用户手动重跑某阶段 | 新 `attempt`，旧产物保留在 `content_versions` / `claims` 的历史版本 |
| 迁移/回滚 | 每个 stage 的产物表都带 `created_at` 与 `superseded_by`，不做物理删除 |

## 5.7 把散落的编排知识收进 Registry

现状：阶段顺序写在三处（`deepener._enqueue_chain`、`creative_service`、`article_draft_service`）。目标：一处声明。

```python
# src/xing/editorial/registry.py（示意）
@dataclass(frozen=True)
class StageSpec:
    name: str
    task_type: str | None          # None = 同步阶段（intake/human）
    agent: str | None
    produces: tuple[str, ...]      # artifact kinds
    gate: str                      # G0..G7
    max_cost: Decimal
    next: str | None

STAGES: dict[str, StageSpec] = {
    "intake":          StageSpec("intake", None, None, ("EditorialBrief",), "G0", 0, "topic_judgment"),
    "topic_judgment":  StageSpec(..., task_type="score_topics", ...),
    "research_plan":   StageSpec(..., task_type="deepen_topic", ...),   # 同任务，不同产物
    "evidence":        StageSpec(..., task_type="deepen_topic", ...),
    "argument":        StageSpec(..., task_type="deepen_topic", ...),
    "editorial_plan":  StageSpec(..., task_type="generate_brief", ...),
    "draft":           StageSpec(..., task_type="write_content", ...),
    "review":          StageSpec(..., task_type="review_content", ...),
    "revise":          StageSpec(..., task_type="rewrite_content", ...),
    "human_approval":  StageSpec("human_approval", None, None, ("Approval",), "—", 0, "memory_update"),
    "memory_update":   StageSpec(..., task_type="derive_voice", ...),
}
```

`deepen_topic` 出现三次是刻意的：一个任务、三个逻辑阶段、三个门禁。这样既不增加 LLM 调用，又能在状态机上区分"计划没写好"与"证据没找够"。

---

# 6. 阶段产物与数据契约

## 6.1 产物清单

| Kind | 生产者 | 消费者 | 落点 | 现状 |
|---|---|---|---|---|
| `EditorialBrief` | API | 全部 | `editorial_runs.state` + `contents`(BRIEF) | 新建 |
| `TopicDecision` | scorer/opinion | briefer | `topics.brief` 扩展 | 部分有 |
| `ResearchPlan` | deepener(plan) | deepener(collect) | `topics.brief.research_plan` | 隐式（prompt 内） |
| `EvidenceDossier` | deepener(collect) | briefer/writer/reviewer | `topic_events` + `evidence_spans` + `claims` | 部分有 |
| `ArgumentMemo` | deepener(digest) | briefer | `topics.brief` 扩展 | 部分有（thesis/counterpoints） |
| `OutlineDoc` | briefer | writer | `contents`(BRIEF).metadata | 有（BriefDoc） |
| `Draft` | writer | reviewer | `content_versions` | 有 |
| `ReviewReport` | reviewer | rewriter/human | `content_versions.metadata.review` | **无结构**（只有文本） |
| `Approval` | 人 | control | `approvals` | 有 |
| `VoiceUpdate` | voice | writer/reviewer | `voice_*` | 有 |

## 6.2 关键 schema 变更

### ① `BriefDoc` 增加断言绑定（向后兼容）

```python
# src/xing/schemas/brief.py
class BriefSection(BaseModel):
    heading: str
    purpose: str
    key_points: list[str]
    evidence_refs: list[int] = []          # 已有
    claim_ids: list[str] = []              # 新增：本节依赖哪几条断言
    no_evidence_reason: str | None = None  # 新增：没有断言时必须写理由
    est_chars: int = 300

class BriefDoc(BaseModel):
    ...
    thesis_claims: list[str] = []          # 新增：thesis 由哪几条 claim 支撑
    counterpoints: list[str] = []          # 新增（从 topic.brief 提升为一等字段）
    evidence_gaps: list[str] = []          # 已有
```

校验规则（服务端，Pydantic `model_validator`）：

1. 每个 `outline[].claim_ids` 必须存在于本次 `claims` 集合；
2. 某节 `claim_ids` 为空 且 `no_evidence_reason` 为空 → 拒绝；
3. `thesis_claims` 中任一 claim 的 `support == NONE` → 拒绝（推断不能当论点）。

### ② `ReviewReport`（新增，替代自由文本）

```python
class ReviewIssue(BaseModel):
    id: str
    kind: Literal["EVIDENCE", "LOGIC", "ORIGINALITY", "NARRATIVE", "VOICE", "COMPLIANCE"]
    severity: Literal["BLOCKING", "MAJOR", "MINOR"]
    target: str            # 段落锚点："p3" 或引文片段
    problem: str           # 具体问题，不许写"可以更好"
    evidence: str          # 依据（引用 brief/claim/证据编号）
    suggestion: str

class ReviewReport(BaseModel):
    verdict: Literal["PASS", "REVISE", "REJECT"]
    worth_publishing: bool          # 编辑判断：值不值得发（与"有没有错"分开）
    issues: list[ReviewIssue]
    strengths: list[str]            # 至少 1 条，防止只输出负面
    # 机检结果随报告一起落库
    checks: dict[str, Any]          # citation_range / unsupported_ratio / ...
```

### ③ `ArgumentMemo`

```python
class Claim(BaseModel):
    id: str
    text: str                       # 一句可被反驳的话
    kind: Literal["FACT", "INFERENCE", "OPINION"]
    support: Literal["FULL", "PARTIAL", "NONE"]
    evidence_ids: list[str]
    contradicts: list[str] = []     # 与之冲突的其他 claim/evidence

class ArgumentMemo(BaseModel):
    thesis: str
    claims: list[Claim]
    counterpoints: list[str]        # 必须 ≥1
    rebuttals: dict[str, str]       # counterpoint → 如何回应（可空 = 承认局限）
    gaps: list[str]
    confidence: Literal["HIGH", "MEDIUM", "LOW"]
```

## 6.3 契约测试（防止"字段写了没人读"）

新增 `tests/test_stage_contracts.py`，对每个 stage 断言：

```python
@pytest.mark.parametrize("stage", STAGES)
async def test_stage_consumes_upstream_artifacts(stage):
    """下游 prompt 必须包含上游产物的关键字段——用字符串断言，不用语义判断。"""
    pack = compile_pack(run=fixture_run(stage), spec=STAGES[stage])
    for field in REQUIRED_INPUTS[stage]:
        assert field in pack.render(), f"{stage} 未消费 {field}"
```

`REQUIRED_INPUTS` 示例：

| stage | 必须出现在 pack 中的内容 |
|---|---|
| `research_plan` | 立场池摘要、`missing_camps`、反方检索要求 |
| `draft` | 每节 claim 文本 + 该节证据窗口 + counterpoints |
| `review` | thesis、counterpoints、evidence_gaps、brief 的读者承诺 |

**这一条能直接抓住 R3**：expander → deepener 的断裂会让 `test_stage_consumes_upstream_artifacts[research_plan]` 立刻红。

---

# 7. 上下文工程：EditorialContext 与 Context Compiler

## 7.1 成熟度模型：现在在哪一级

| 级别 | 定义 | 判据 | XING |
|---|---|---|---|
| **C0** | 无上下文 | 只有用户输入 | — |
| **C1** | 全局拼装 | 把所有材料拼成一个大 prompt，靠预算裁剪 | ← `builder.py` / `context_service.py` 各自停在这里 |
| **C1.5** | 拼装 + 角色区分 | 不同 Agent 拼不同内容，但各拼各的 | ← **现状** |
| **C2** | 分层打包 | 上下文有明确分层（身份/战略/研究/任务/反馈），按层裁剪 | 部分（`blocks.py` 的分层思路对，但实现散落） |
| **C3** | 编译 + 校验 | 按阶段生成最小充分包；下游必须消费上游产物；有 manifest 可审计 | ← **目标 v2.0** |
| **C4** | 编译 + 学习 | 根据历史修订自动调整打包权重（哪类材料更容易被采纳） | v2.2+ |

**从 C1.5 到 C3 的三件事**：统一数据源（一份 `EditorialContext`）、按阶段声明输入（`StageSpec.requires`）、输出清单（`ContextManifest`）。

## 7.2 六层上下文（对齐 L0–L5）

| 层 | 用户定义 | XING 中的实体 | 变化频率 | 进入哪些 Pack |
|---|---|---|---|---|
| **L0 系统** | 创作原则、事实规范 | `prompts/blocks.py` 常量 | 极少 | 全部（固定，不占可变预算） |
| **L1 创作者记忆** | 身份、表达习惯、价值观 | `ip_profiles` + `voice_*` | 月 | Writing / Review |
| **L2 战略** | 账号定位、选题方向、边界 | `strategies` + `ip_content_pillars` | 周 | Research / Writing |
| **L3 研究** | 材料、立场、证据、反驳、时间线 | `topic_events` `topic_stances` `claims` `evidence_spans` | 天 | Research / Argument / Writing / Review |
| **L4 任务** | 本篇的目标、读者、篇幅、平台 | `EditorialBrief` + `BriefDoc` | 每篇 | 全部（除 Memory） |
| **L5 反馈记忆** | 修改、否决、成功经验 | `creative_feedback` `memory_items` `review_issues`(历史) | 每篇 | Review / Revise（以及 Writing 的"常见问题"段） |

**关键设计：L0 不参与预算竞争。** 现在的实现里，`FACT_DISCIPLINE` 这类硬约束与证据抢 token，结果是最该保留的被裁掉。规则：**L0 固定注入，剩余预算才在 L1–L5 之间分配。**

## 7.3 ContextPack：五种包，不是一种包

| Pack | 消费者 | 必需字段 | 禁止字段 | 典型预算 |
|---|---|---|---|---|
| `ResearchPack` | deepener(plan/collect) | 目标读者、初步假设、立场池、`missing_camps`、反方要求、时间窗 | 完整 voice 规则、历史对话 | 6–8k |
| `ArgumentPack` | deepener(digest) | 证据清单（含 role/quote）、矛盾对、缺口、原假设 | 平台规则、标题候选 | 8–10k |
| `WritingPack` | writer | brief（含 claims）、按节证据窗口、counterpoints、voice 摘要、读者状态 | 检索原始日志、其他选题 | 10–14k |
| `ReviewPack` | reviewer | 正文、brief、thesis、counterpoints、evidence_gaps、事实基线、机检结果 | 完整 voice 包络（只给阈值） | 8–12k |
| `RevisionPack` | rewriter | 正文分段、**本次 issues（含 target 锚点）**、相关证据窗口 | 全量 brief（只给受影响节） | 4–6k |

设计原则：

1. **每个 Pack 有"禁止字段"**——这比"必需字段"更重要。现在 reviewer 拿到 `facts` 却拿不到 brief，就是缺少"必须给"的清单；writer 拿到全局 8 条证据，是缺少"不该给全局、该给本节"的规则。
2. **Pack 是纯数据**（Pydantic model），渲染是独立函数。这样 Pack 可单测、可快照、可 diff。
3. **Pack 不跨阶段复用缓存**。证据窗口可按 `(event_id, start, end)` 缓存，但 Pack 本身每次重编译（成本是毫秒级）。

## 7.4 Compiler 五步

```python
# src/xing/editorial/compiler.py（示意）
async def compile_pack(
    *, session, run: EditorialRun, spec: StageSpec, budget: int
) -> tuple[ContextPack, ContextManifest]:
    # 1. resolve：按 spec.requires 从 DB 取产物（typed，不取字符串）
    arts = await load_artifacts(session, run, spec.requires)

    # 2. validate：缺必需产物 → 直接失败（不允许"降级成通用写作"）
    missing = arts.missing_required()
    if missing:
        raise ContractViolation(stage=spec.name, missing=missing)

    # 3. allocate：固定层先扣，其余按权重分（见 §7.5）
    alloc = allocate(budget=budget, fixed=arts.l0_tokens, weights=spec.weights)

    # 4. select & trim：按"整项"取舍，不切引文；去重；标冲突
    selected, dropped = select_within(arts, alloc)
    conflicts = detect_conflicts(selected)      # SUPPORTS vs CONTRADICTS 同一 claim

    # 5. render & manifest：渲染 + 记录"给了什么、丢了什么、为什么"
    pack = render_pack(spec.kind, selected, conflicts)
    manifest = ContextManifest(
        stage=spec.name, budget=budget, used=pack.tokens,
        included=[item.ref for item in selected],
        dropped=[DropReason(ref=d.ref, reason=d.reason) for d in dropped],
        conflicts=conflicts,
    )
    return pack, manifest
```

**`raise ContractViolation` 是刻意的**：缺 brief 就不该写稿。现状是"缺什么就降级成通用写作"，这正是零证据成稿的机制。

## 7.5 预算分配

以 `WritingPack`（14k tokens）为例：

| 段 | 权重 | 上限 | 下限 | 裁剪顺序 |
|---|---|---|---|---|
| L0 规则 | 固定 | 1.5k | 1.5k | 不裁 |
| L4 brief（含 claims） | 20% | 2.8k | 1.5k | 最后 |
| L3 本节证据窗口 | **35%** | 4.0k | 2.0k | 倒数第二 |
| L3 反例与矛盾 | 10% | 1.2k | 0.8k | 倒数第三 |
| L1 voice 摘要 | 10% | 1.2k | 0.8k | 中 |
| L2 战略 | 5% | 0.5k | 0.3k | 先裁 |
| L5 历史反馈 | 5% | 0.5k | 0 | 先裁 |
| 余量 | 15% | 2.1k | — | — |

（上限合计 11.7k + 余量 2.1k = 13.8k，剩余约 200 token 作为渲染误差缓冲。）

规则：

- **证据段有下限**。若证据总量 < 2k tokens，说明"证据不足"，应触发 G3 而不是硬写。这是把"带宽 8.5%"变成可执行约束的地方。
- **voice 只给摘要**（规则 + 3 条 exemplar 片段），不给全文包络。全文包络是 reviewer 的比对基准，不是 writer 的阅读材料。
- **历史反馈只给"与本篇类型相同"的 3 条**（避免"上次写金融，这次写科技，却拿到金融的教训"）。

## 7.6 裁剪策略（决定"证据会不会被丢掉"）

| 策略 | 现状 | 目标 |
|---|---|---|
| 单位 | 字符串截断（`_truncate` 按 token 切） | **整项丢弃**（一条证据要么完整，要么不进） |
| 排序 | 按 `weight` 全局排序 | 按"本节 claim 相关性 × 来源质量 × 新鲜度" |
| 去重 | 无 | `(source_id, normalized_quote)` 哈希去重 |
| 冲突 | 无 | 同一 claim 的支持/反驳证据**必须同时保留或同时丢弃** |
| 记录 | `dropped: dict[str,int]` 只记数量 | 记 `ref + reason`，落 manifest |

**为什么"整项丢弃"是硬要求**：一段被截断的引文 + 模型补全 = 读起来通顺、机检可能通过、事实错误（语义保真文档 B1 的原话）。宁可少一条，不可残一条。

## 7.7 ContextManifest：让"给它看了什么"可审计

```python
class ContextManifest(BaseModel):
    id: UUID
    stage: str
    pack_kind: str
    budget: int
    used: int
    included: list[str]            # "evidence:ev_123" / "claim:c_4" / "voice:v7"
    dropped: list[DropReason]      # {ref, reason: BUDGET|DEDUP|STALE|LOW_RELEVANCE}
    conflicts: list[ConflictPair]
    artifact_versions: dict[str, int]   # brief v3, voice v7, claims v2 …
    prompt_key: str
    prompt_hash: str
```

用途：

1. **调试**："为什么这篇没引用第 3 条证据" → 看 manifest 是被 drop 还是根本没进。
2. **评测**：对比两次运行，diff manifest 就能解释输出差异。
3. **成本**：manifest 的 token 分布直接指导预算调参。
4. **合规**：PRD T4"可回溯"要求三个月后能查出"当时用了什么材料"。

落点：先放 `tasks.output.context_manifest`（jsonb）；数据量大了再独立成表。**先不建表**——避免为不确定的需求加迁移。

## 7.8 两套旧上下文怎么合并（不留兼容层）

| 步骤 | 动作 | 验收 |
|---|---|---|
| M1 | 新建 `editorial/compiler.py` + `packs.py`，只被新链路使用 | 新链路单测通过 |
| M2 | `context_service.compile()` 改为 `return compile_pack(kind="chat")` 的薄包装，删除 `del intent` | 对话侧 20 条金标问句答案不变 |
| M3 | `builder.build()` 改为 `compile_pack(kind="writing")` 的薄包装 | 写作侧 12 篇样本的 prompt diff 可解释 |
| M4 | 删除 `WritingContext` / `ContextBundle` 两个类 | `grep` 无引用；两文件删除 |
| M5 | 删除 `estimate_tokens` 的重复实现，统一为一个 | 成本报表前后差异 <2% |

**不做"双写双读"过渡**。两套并存的每一天都在制造新的不一致；M2/M3 是包装层，改完即删。

## 7.9 新鲜度与失效

| 材料 | 新鲜度规则 | 失效行为 |
|---|---|---|
| 证据 | `exp(-age_days/30)`，超过 180 天标 `STALE` | 仍在 Pack 中，但渲染时标"（较早材料）" |
| 立场池 | 随 `topic.updated_at` | topic 变则重算 |
| voice | 每次审批通过后重建（已有 `enqueue_rebuild`） | 版本号进 manifest |
| 记忆 | 评分衰减（见 §11.3） | 低分不进 Pack |

---

# 8. Agent 职责与提示词规范

## 8.1 每个 Agent 的 I/O 契约

| Agent | 输入 Pack | 输出 | 明确禁止 |
|---|---|---|---|
| `planner` | 无（只读 goal + 战略摘要） | `EditorialRun` + 首个 stage | 拆具体任务链（交给 Registry） |
| `expander` | ResearchPack（战略层） | `TopicCandidate[]` + 立场池 + `missing_camps` | 给候选打分（scorer 的事） |
| `scorer` | 候选 + 战略关键词 | `TopicScore[]` | 改候选措辞 |
| `opinion` | 选题 + 立场池 | `OpinionVerdict[]` | 写正文 |
| `deepener(plan)` | ResearchPack | `ResearchPlan`（含 reverse queries） | 直接写摘要 |
| `deepener(collect)` | ResearchPack + plan | `EvidenceDossier`（含原文窗口） | 判断"够不够"（gate 的事） |
| `deepener(digest)` | ArgumentPack | `ArgumentMemo` | 写文章结构 |
| `briefer` | ArgumentPack + EditorialBrief | `OutlineDoc`（BriefDoc 扩展） | 自己找证据（必须用给定编号） |
| `writer` | WritingPack | `Draft`（按节） | 改 thesis、加未经证据支持的事实 |
| `reviewer` | ReviewPack | `ReviewReport` | 改正文 |
| `rewriter` | RevisionPack | `Draft vN`（只改 affected） | 顺手润色未提及段落 |
| `titles` | 正文 + brief 承诺 | `TitleCandidate[]` | 承诺正文没有的内容 |

**共同约束**（写进每个 prompt 的输出契约）：输出必须是 schema 合法的 JSON；无法完成时返回 `{"insufficient": true, "reason": "..."}` 而不是编造。

## 8.2 Managing Editor（薄 Agent）

**触发条件**（只有三种，其余一律走规则）：

1. G3 证据充分性处于阈值边缘（0.5–0.7）；
2. G4 论点可反驳性"形式合格但平庸"（机检无法判定）；
3. 用户指令与 brief 冲突（"改成另一个角度"）。

**输入**（不超过 1.5k tokens）：

```text
当前阶段 + 门禁摘要（findings 全文）
3 条候选动作 + 每个动作的后果
作品的 1 段摘要（thesis + gaps）
```

**输出**：

```json
{"action": "research_more", "reason": "反例只有 1 条且来自单一来源", "confidence": 0.62}
```

**失败处理**：非法动作 / 置信度 <0.5 / 超时 → `ask_human`，并落 `INVALID_ACTION`。这条路径**必须**出现在评测集里（否则会静默退化）。

**为什么不用它做主控**：它看到的是摘要，不是事实。让它决定"证据够不够"，等于让它替 gate 背书；而 gate 的价值恰恰是可复现。

## 8.3 提示词六段式规范

每个 prompt 必须包含六段，顺序固定：

```text
① ROLE      你是谁，你不是谁（一句职责 + 一句禁止越界）
② TASK      这一阶段要产出什么，完成判据是什么（可判定）
③ INPUT     输入是什么、每段的来源与可信级别（FACT / INFERENCE / BACKGROUND）
④ METHOD    3–5 个显式思考动作（含"找反例"这一步）
⑤ OUTPUT    严格 schema + 一个反例（什么样的输出会被拒绝）
⑥ QUALITY   自检清单（3–5 条，可机器复核）
```

反模式清单（代码评审时逐条对）：

| 反模式 | 为什么不行 | 替代 |
|---|---|---|
| "写得深刻一点" | 不可判定 | "每节至少一个具体数字或具体场景" |
| "注意不要编造" | 模型会点头 | "只能使用编号 [1]–[8]；没有编号的句子不得含数字与专名" |
| "结构要清晰" | 无标准 | "每节 purpose 必须是『读者会问：…』" |
| 把所有规则堆在 system | 规则互相稀释 | 分层：L0 固定 + Pack 按需 |
| 一个 Agent 干三件事 | 输出无法校验 | 拆阶段，每阶段一个 schema |

## 8.4 Reviewer 改造：从"看不见"到"有依据"

**现状**：

```python
def _build_prompt(snapshot: Snapshot, focus: str, facts: str, title_candidates: str) -> str
```

focus 里有"论点是否被反例拆掉却没有回应"，但 prompt 里没有 counterpoints。

**目标**：

```python
def _build_prompt(pack: ReviewPack) -> str:
    # ① 正文（带段落锚点 p1..pn）
    # ② brief 的读者承诺：goal / audience_state / thesis
    # ③ 必须回应的反例（逐条）+ 正文中是否回应的机检结果
    # ④ 证据缺口（evidence_gaps）+ 正文是否越界
    # ⑤ 机检结果：citation_range / unsupported_ratio / anchor_density / style_envelope
    # ⑥ 输出 ReviewReport schema
```

**评审分两问，分开答**（这是"编辑不是润色"的落地）：

1. **有没有错**（EVIDENCE / LOGIC / COMPLIANCE）→ 机检 + LLM；
2. **值不值得发**（ORIGINALITY / NARRATIVE）→ 只能 LLM，但必须给"与同类内容的差异"作为参照（来自 `creative_ideas.differentiation` 或 `topic.brief.differentiator`）。

## 8.5 提示词版本化与实验

| 项 | 现状 | 目标 |
|---|---|---|
| 版本 | 常量在 `blocks.py`，改了就覆盖 | 每次调用记录 `prompt_key` + `prompt_hash`（进 `llm_calls.request.meta`） |
| 回归 | 无 | `evals/` 金标集 + promptfoo |
| 自动优化 | `scripts/eval/gepa_voice.py` 实验过 | **不纳入主线**（编译期缓存导致不可复现，见 §19.2） |
| 灰度 | 无 | 按 `workspace_id` 哈希分流两个 prompt 版本（仅评测期） |

`prompt_hash` 的最小实现：`sha256(rendered_system_prompt)[:16]`，落到 `llm_calls.request`。**一行代码，但让"这次输出是哪版 prompt 产生的"第一次可回答。**

---

# 9. RAG 与证据架构

## 9.1 三层证据模型

```text
┌─────────────────────────────────────────────────────────────┐
│ L1 原文层  external_events(full_text, content_hash, offsets) │
│    一条事件 = 一份可定位的原文（或明确的"仅摘要"标记）          │
└───────────────────────┬─────────────────────────────────────┘
                        │ 抽取 + 机检（数字/日期/专名必须出现在窗口内）
┌───────────────────────▼─────────────────────────────────────┐
│ L2 断言层  claims(text, kind, support, evidence_ids)         │
│    一条断言 = 一句可被反驳的话 + 它凭什么成立                  │
└───────────────────────┬─────────────────────────────────────┘
                        │ 绑定（SUPPORTS / CONTRADICTS / CONTEXT）
┌───────────────────────▼─────────────────────────────────────┐
│ L3 引用层  evidence_spans(event_id, start, end, quote)      │
│    一条引用 = 原文中的确定区间（±300 字窗口进 prompt）         │
└─────────────────────────────────────────────────────────────┘
```

**为什么必须三层**：现在只有 L3（`topic_events.quote`，均长 81 字）和半个 L1（摘要）。缺 L2 导致"论点 ↔ 证据"无法对账；缺 L1 全文导致"引文准确"只保证"它出现在一段 600 字摘要里"。

## 9.2 L1：原文层

`external_events` 现有字段：`title` / `summary`(均 536 字) / `raw_payload`。新增：

```sql
ALTER TABLE external_events
  ADD COLUMN full_text     text,
  ADD COLUMN content_hash  text,
  ADD COLUMN fetched_at    timestamptz,
  ADD COLUMN fetch_status  text NOT NULL DEFAULT 'SUMMARY_ONLY';
  -- SUMMARY_ONLY | FULL | BLOCKED | PAYWALL | TOO_LARGE

CREATE INDEX idx_external_events_hash
  ON external_events (workspace_id, content_hash)
  WHERE content_hash IS NOT NULL;
```

抓取策略（`retrieval/fetch.py` 新增）：

| 项 | 规则 |
|---|---|
| 触发 | 仅对"进入 `topic_events` 的候选"抓全文（不是所有搜索结果） |
| 上限 | 单篇 200 KB / 20k 字；超限截断并标 `TOO_LARGE` |
| 去重 | `content_hash` 相同则复用，不重复抓 |
| 失败 | `BLOCKED/PAYWALL` 时**保留摘要但禁止作为唯一证据**（见 G3） |
| 合规 | 遵守 robots；不抓付费墙；只存用于引用的必要片段 + 全文缓存 90 天 |

回填：脚本 `scripts/db/backfill_event_full_text.py`，按 `topic_events` 反查涉及的 event，优先回填近 90 天（预计 <800 条，可控）。

## 9.3 L2：断言层

```sql
CREATE TABLE claims (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    editorial_run_id uuid REFERENCES editorial_runs(id) ON DELETE CASCADE,
    topic_id        uuid REFERENCES topics(id) ON DELETE SET NULL,
    text            text NOT NULL,
    kind            text NOT NULL,          -- FACT | INFERENCE | OPINION
    support         text NOT NULL,          -- FULL | PARTIAL | NONE
    confidence      numeric(4,3),
    section_key     text,                   -- brief 中的节，可空
    superseded_by   uuid REFERENCES claims(id),
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT claims_kind_check   CHECK (kind IN ('FACT','INFERENCE','OPINION')),
    CONSTRAINT claims_support_check CHECK (support IN ('FULL','PARTIAL','NONE'))
);

CREATE TABLE claim_evidence (
    claim_id    uuid NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    event_id    uuid NOT NULL REFERENCES external_events(id) ON DELETE CASCADE,
    span_id     uuid,                        -- 指向 evidence_spans
    relation    text NOT NULL,               -- SUPPORTS | CONTRADICTS | CONTEXT
    strength    numeric(4,3),
    PRIMARY KEY (claim_id, event_id, relation)
);
```

生成时机：deepener(digest) 一次结构化调用，输出 `ArgumentMemo`，服务端落 `claims` + `claim_evidence`。

**机检（不调模型）**：

```python
def verify_claim(claim: Claim, spans: list[Span]) -> Claim:
    # 1) claim 中的数字/日期/专名必须出现在至少一个 SUPPORTS 窗口内
    #    复用 factcheck.extract_facts
    # 2) 不命中 → kind=INFERENCE, support=NONE
    # 3) support=NONE 的 claim：禁止进入 thesis；正文中禁止写成事实句
```

这条规则是"把模型裁量从『说什么』压到『怎么说』"的关键。它不判断"来源本身是否真实"（那是人的事），只判断"这句话有没有出处"。

## 9.4 L3：引用层（窗口注入）

```sql
CREATE TABLE evidence_spans (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    event_id    uuid NOT NULL REFERENCES external_events(id) ON DELETE CASCADE,
    start_offset int NOT NULL,
    end_offset   int NOT NULL,
    quote        text NOT NULL,
    window_text  text NOT NULL,      -- quote ±300 字，渲染用
    quote_hash   text NOT NULL,      -- 去空白后 sha256
    verified     boolean NOT NULL DEFAULT false,  -- quote ⊂ full_text[start:end]
    created_at   timestamptz NOT NULL DEFAULT now()
);
```

规则：

1. **落库前校验** `full_text[start:end] == quote`（规范化空白后）。失败 → 该 span 不入库，计数告警。
2. **进 prompt 的是 `window_text`（±300 字），不是 `quote`**。判断"这句话是否被支持"需要上下文，一句话不够。
3. **不给全文**。5000 字 × 8 条 = 4 万字，成本不可接受（语义保真文档 §6 已论证）。

## 9.5 检索：保留主干，加三件事

现有检索（`retrieval/`）：向量臂 + 全文臂（trigram/tsvector）→ RRF(k=60) → top-k → `context/builder` 裁剪。**这套不换。**

新增：

| 能力 | 做什么 | 实现 |
|---|---|---|
| **查询规划** | 一个选题拆成 3–6 条检索式（事实/数据/反例/背景） | `ResearchPlan.queries[]`，deepener(plan) 产出 |
| **反例检索** | 强制至少 1 条 `purpose=COUNTER`，检索式含"失败/反对/质疑/相反" | 已有雏形（deepener），补"必须命中"门禁 |
| **按节检索** | 某节缺证据时，用该节 claim 文本单独检索 | `compile_pack` 发现某节证据不足 → 投 `research_more`（只补该节） |

**不做的**：多跳推理检索（GraphRAG）、查询改写（HyDE）、rerank 模型。理由：当前瓶颈是"证据总量不足"（13k 事件 0 全文），不是"检索不准"。先补料，再调算法。

> **与 `semantic-fidelity.md` F4 的差异**：那份文档建议新增 `EvidenceBundle(source=ASSET|TOPIC|NONE)` 抽象。本文改为"把创意证据写成 `topic_events`，让会话继承 `topic_id`"——效果相同，但复用既有不变量（简报编号 = 正文编号 = 可回溯的 `topic_events`），少一条并行的证据通路。少一条通路，就少一处会漂的地方。

## 9.6 分块与索引

| 项 | 现状 | 建议 |
|---|---|---|
| 分块 | `langchain-text-splitters` + token 计数 | 保持；chunk 512/overlap 64 |
| 向量 | pgvector + HNSW | 保持；`ef_search` 已从 40 抬到 100（P-1 修过） |
| 维度 | 与 chat 同源 embedding | 保持（少一套 key 与故障域） |
| 全文 | trigram + tsvector | 保持；中文补 `jieba` 分词列（已有依赖） |
| 重排 | 无 | **暂不做**（见上） |

## 9.7 段落归因（grounding 从"描述"变"校验"）

```python
async def attribute_paragraphs(draft: str, claims: list[Claim]) -> list[Attribution]:
    # 每段取 embedding（复用 runtime.embed_texts），与本次注入的 claims 求最近邻
    # sim < 0.55 → UNSUPPORTED
    # 段内含 [n] 且 n 不在注入集合 → CITATION_RANGE（直接 FAILED）
```

落库：

```json
{
  "grounding": {
    "evidence_count": 9,
    "bandwidth": 0.34,
    "anchors": 21,
    "anchor_density": 3.1,
    "unsupported_paragraphs": 1,
    "unsupported_ratio": 0.08,
    "citation_range_ok": true,
    "degraded": false
  }
}
```

**为什么用 embedding 而不是 LLM judge**：可复现、零额外成本、毫秒级。它只能回答"这段像不像在说这件事"，不能回答"说得对不对"——所以它是**闸门**，不是**裁判**。

## 9.8 成本与延迟预算

| 环节 | 增量调用 | 增量成本（估） | 增量延迟 |
|---|---|---|---|
| 全文抓取 | 0（HTTP） | 0 | 0.5–2s/篇，并行 |
| claim 生成 | 1 次结构化 | ~0.05 元 | 3–5s |
| 段落归因 | 0（embedding 批量） | ~0.001 元 | <1s |
| 重评审（revise 后） | 1 次 | ~0.08 元 | 5–8s |
| **单篇合计** | +2 次 | **+0.13 元** | +10s |

对照：现在单篇约 1.5–3 元。增量为 5%–8%，可接受。

---

# 10. 工具与 Recipe 体系

## 10.1 三层能力模型（不要混）

| 层 | 是什么 | 谁调用 | 例子 | 版本化 |
|---|---|---|---|---|
| **Tool** | 确定性函数，无 LLM，可审计 | Agent / Recipe | `content.evidence` `retrieval.search` `style.measure` | `tool_versions` |
| **Recipe** | 一个可复用的生产能力（可能调 LLM），有输入/输出 schema | 用户 / 任务 | `variant.post` `article.brief` `voice.profile` | `recipe_versions` |
| **Stage Agent** | 创作流水线中的一个阶段，有上下文契约 | Control Plane | writer / reviewer | 代码版本 |

判断标准：

- 能写成纯函数 + 一次查询 → **Tool**；
- 需要 LLM 但"可独立复用"（同一能力被多个入口调用）→ **Recipe**；
- 只服务于"这篇文章"的某个阶段 → **Stage Agent**。

**反模式**：把 reviewer 做成 Recipe（它依赖整篇作品的状态）；把 `format.markdown` 做成 Agent（它是纯函数）。

## 10.2 现有能力清单

| Tool key | handler | 用途 |
|---|---|---|
| `content.read` | `read_content` | 读正文/片段 |
| `content.evidence` | `read_evidence` | 读单资产证据 |
| `content.evidence_multi` | `read_evidence_many` | 多资产证据 |
| `brief.evidence` | `read_brief_evidence` | 简报来源证据 |
| `retrieval.search` | `retrieval_tool` | 混合检索 |
| `style.measure` | `measure_style` | 声音包络测量 |
| `format.markdown` | `format_markdown` | 格式转换 |
| `fact.check` | `fact_check_tool` | 数字/日期/专名冲突机检 |

> 文档口径不一（`as-built.md` 记 5 个 key），以 `tool_handlers.py` 的 8 个 handler 为准。§18 的 CI 里加一条：Tool/Recipe 清单由 DB 查询生成。

## 10.3 本期新增（按需，不预先建）

| 新能力 | 类型 | 阶段 | 说明 |
|---|---|---|---|
| `claims.verify` | Tool | G4/G6 | 断言机检（§9.3） |
| `evidence.window` | Tool | S6 | 按 claim 取 ±300 字窗口 |
| `draft.attribute` | Tool | G6 | 段落归因（embedding） |
| `review.issues` | Tool | S8 | 读历史 issues（按类型/严重度） |
| `outline.coverage` | Tool | G5 | 检查"每节有 claim 或无证据理由" |

**写工具一律投任务**（现有规矩，保持不变）：

```python
async def write_tool_handler(workspace_id: UUID, payload: dict) -> dict:
    task = await task_service.create_task(...)   # 返回 TaskRef
    return {"task_id": str(task.id), "status": "QUEUED"}
```

## 10.4 MCP 暴露（可选，P4）

现有 Tool 注册表已有 JSON Schema，可 1:1 映射为 MCP server。价值：桌面端/外部客户端复用同一套工具；风险：多一个进程、多一套鉴权。

**触发条件**：出现"外部客户端要调用 XING 工具"的真实需求。在此之前不做（YAGNI）。

---

# 11. 记忆架构

## 11.1 四类记忆（分开存，不要混）

| 类型 | 回答 | 存储 | 现状 |
|---|---|---|---|
| **身份记忆**（是谁） | 我是谁、写给谁 | `ip_profiles` + `voice_*` | ✅ 有 |
| **情节记忆**（发生过什么） | 上次那篇为什么被驳回 | `conversations` + `creative_feedback` + `approvals` | ⚠️ 有数据无提炼 |
| **语义记忆**（知道什么） | 我写过什么观点 | `knowledge_items`（atoms）+ `memory_items` | ✅ 有 |
| **程序记忆**（怎么做） | 我改稿时的固定偏好 | **新增：`editorial_memories`** | ❌ 无 |

**用户原文的提醒是对的**："长期记忆不应该把某次文章的观点永久固化成创作者的立场。" 所以：

- atoms 里的 OPINION 是**带时间戳的观点快照**，不是"当前立场"；
- `ip_profiles` 的价值观是**用户显式确认**的，不自动更新；
- 程序记忆只存"修改模式"，不存"内容结论"。

## 11.2 写入规则

| 来源 | 可写入 | 不可写入 |
|---|---|---|
| 审批通过 | voice 样本；`editorial_memories`（本篇的成功要素） | 把 thesis 写成"我的立场" |
| 驳回 + 评论 | `editorial_memories`（差评模式）；review issue 归因 | 把评论原文当规则（需提炼） |
| 手工编辑 diff | 程序记忆候选（需 ≥3 次同类才提升为规则） | 单次修改即固化 |
| 对话问答 | `query_records`（只写不读） | 不进记忆 |

## 11.3 检索与衰减

```text
score = 0.5 * relevance(query, memory)
      + 0.3 * recency(exp(-age_days/90))
      + 0.2 * usefulness(采纳次数 / 出现次数)
```

- `usefulness` 低（被采纳 <20%）的记忆**降权但不删除**；
- 每条记忆带 `kind`（PREFERENCE / PATTERN / PITFALL / STYLE_RULE），Pack 只取与本篇 `content_type` 匹配的；
- 上限：进入 Pack 的 ≤3 条 / ≤700 tokens。

## 11.4 编辑记忆（新增表）

```sql
CREATE TABLE editorial_memories (
    id           uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    kind         text NOT NULL,     -- PREFERENCE | PATTERN | PITFALL | STYLE_RULE
    content_type text,              -- 可空 = 通用
    rule         text NOT NULL,     -- "开头不要用设问句"
    evidence     jsonb NOT NULL,    -- 支撑这条规则的 issue/approval id 列表
    hit_count    int NOT NULL DEFAULT 0,
    accept_count int NOT NULL DEFAULT 0,
    status       text NOT NULL DEFAULT 'CANDIDATE',  -- CANDIDATE | ACTIVE | RETIRED
    created_at   timestamptz NOT NULL DEFAULT now()
);
```

提升规则：`CANDIDATE` → `ACTIVE` 需 ≥3 条独立证据；`ACTIVE` 在连续 5 次未命中后 → `RETIRED`。

## 11.5 为什么不引入 Mem0 / Graphiti

| 方案 | 吸引力 | 否决理由 |
|---|---|---|
| Mem0 | 开箱即用的记忆抽取与检索 | 引入第二个存储与第二套 schema；与 `memory_items`/`knowledge_items` 职责重叠；它的"自动抽取"正是本项目明确反对的"未经确认即固化" |
| Graphiti / Zep | 时序知识图谱，适合"观点演化" | 图数据库运维成本高；当前"观点迁移"需求用 `knowledge_items` 按时间排序 + `ip_insights` 已能回答 |
| 自建（本文） | 可控、可审计、复用 RLS | 需要自己写提炼规则（约 200 行） |

**重新评估的触发条件**：出现"跨 50 篇以上、多跳关系"的真实查询需求（例如"我哪些观点在 2025 年后发生过反转，原因是什么"），且现有 SQL 查询无法在 2s 内完成。

---

# 12. 质量门禁与修订闭环

## 12.1 门禁定义

| Gate | 阶段 | 检查项 | 判定 | 失败动作 |
|---|---|---|---|---|
| **G0** | intake | goal/reader/constraints 非空；目标可判定 | 必填齐全 | 422 |
| **G1** | topic_judgment | 价值分 ≥ 阈值；风险可接受；与定位匹配 | 分数 + 理由 | 回候选池 |
| **G2** | research_plan | ≥3 条检索式；≥1 条反例式；时间窗明确 | 结构完整 | 重规划 ≤1 |
| **G3** | evidence | ① 全文覆盖 ≥60%；② 至少 2 个独立来源；③ ≥1 条 CONTRADICTING；④ 带宽预估 ≥20% | 四项全过 | `research_more` ≤2 → 问人 |
| **G4** | argument | ① thesis 可被反驳（含具体对象/条件）；② 每条 claim 有 support；③ counterpoints ≥1 且有 rebuttal 或"承认局限" | 结构 + 机检 | `replan` ≤1 |
| **G5** | editorial_plan | 每节有 claim_ids 或 `no_evidence_reason`；outline 3–6 节；每节 purpose 是"读者会问…" | schema 校验 | 重写 ≤1 |
| **G6** | draft | ① 引用编号全部在范围内；② 无未支持的事实句；③ 带宽 ≥20%；④ 锚点密度 ≥2/千字 | 机检 | `revise` ≤2 |
| **G7** | review | verdict ∈ {PASS, REVISE, REJECT}；issues 均带 target 与 evidence；`worth_publishing` 有值 | schema + 人工 | 按 verdict 分流 |

> G3 与 G6 是新增的"硬闸门"。现状是"零证据也照写"，这两道门把"没有材料的 2000 字比没有文章更贵"变成代码。

## 12.2 机检清单（全部可单测）

| 检查 | 实现 | 失败等级 |
|---|---|---|
| `citation_range` | 正则提取 `\[(\d+)\]`，均在注入集合内 | BLOCKING |
| `unsupported_ratio` | 段落 embedding 最近邻 <0.55 的占比 ≤15% | MAJOR |
| `anchor_density` | 锚点数 / 千字 ≥2 | MAJOR |
| `bandwidth` | 证据字数 / 正文字数 ≥0.20 | MAJOR |
| `claim_coverage` | 有 claim 的节 / 总节数 ≥0.7 | MAJOR |
| `counter_answered` | 每个 counterpoint 在正文中有对应段落（关键词 + embedding 双判） | MAJOR |
| `style_envelope` | `voice_service.evaluate_text` 偏离 ≤2σ | MINOR |
| `forbidden_patterns` | 破折号滥用、购买引导 CTA、绝对化用词 | MINOR |

**阈值不是拍脑袋**：先按现状跑一遍（零锚点 43%、带宽 8.5%），把阈值设在"现状与目标之间"，每季度上调一次。阈值写进 `editorial/gates.py` 的常量表，不散落。

## 12.3 修订闭环

```text
write_content ──► review_content ──► verdict?
                      ▲                 │ PASS ──► approvals(PENDING) ──► 人
                      │                 │ REVISE ──► rewrite_content（带 issues）
                      │                 │             │
                      └─────────────────┘             │ attempt += 1
                        重新评审（最多 2 轮）           │
                                                        └─► attempt > 2 → WAITING_HUMAN
                      REJECT ──► ask_human（附 review 理由，供人决定重开或放弃）
```

实现要点：

1. `review_content` 成功后不再直接建 PENDING 审批；**由 Control Plane 根据 verdict 决定**。
2. `rewrite_content` 的输入新增 `review_id`，从 `ReviewReport.issues` 取 `severity != MINOR` 的项，逐条映射到段落。
3. `rewrite_content` 完成后**自动**投 `review_content`（`depends_on` 新草稿），`attempt` 由 `editorial_run` 维护。
4. 修订只改 `target` 命中的段落；未命中段落做 diff 校验，改动超过 20% → 告警（防止"顺手重写全文"）。

## 12.4 驳回路径的代码改动（P0 可当天上）

**P0 版本：不依赖 `editorial_runs`，按 content 去重，只自动修订一次。**

```python
# src/xing/services/content_service.py::reject_content（P0）
async def reject_content(...):
    ...existing...
    approval = await _record_approval(..., approve=False, comment=comment)

    # 新增：有理由 + 尚未自动修订过 → 投一次修订
    if comment and len(comment.strip()) >= 10:
        already = await _has_auto_revision(session, workspace_id, content_id)  # 查 tasks.input.auto_revision
        if not already:
            await task_service.create_task(
                session,
                workspace_id=workspace_id,
                created_by=user_id,
                payload=TaskCreate(
                    task_type="rewrite_content",
                    input={
                        "content_id": str(content_id),
                        "instruction": comment,
                        "affected_only": True,
                        "auto_revision": True,
                    },
                    dedup_key=f"content:{content_id}:auto-revise:1",
                ),
                assigned_agent="rewriter",
            )
    await session.commit()
```

**P2 版本：接上 `editorial_run` 后按轮次限流。**

```python
    run = await editorial_service.get_run_by_content(session, workspace_id, content_id)
    if run and run.counters["revise"] < run.max_rounds and comment:
        await task_service.create_task(..., dedup_key=f"{run.id}:revise:{run.counters['revise']+1}")
        await editorial_service.bump_counter(session, run.id, "revise")
        await editorial_service.set_status(session, run.id, "RUNNING")
```

设计要点：**自动修订必须可识别**（`input.auto_revision=True`），这样统计"自动修订采纳率"时才不会把人工重写算进去。
## 12.5 人工审批界面要求

| 要求 | 理由 |
|---|---|
| 显示 `ReviewReport.issues` 并按 severity 排序 | 人不需要重读全文就能定位 |
| 每条 issue 可"接受/忽略"并留痕 | 忽略理由是程序记忆的原料 |
| 显示 `grounding` 指标（带宽/锚点/未支持段落） | 让人判断"是不是材料不够"而不是"文笔不好" |
| 显示本次注入的证据清单（manifest 摘要） | 让人能说"你漏了第 5 条" |
| 驳回必须填理由（≥10 字） | 无理由驳回无法进入修订闭环 |

---

# 13. 评测体系

## 13.1 三层评测

| 层 | 评什么 | 工具 | 频率 | 失败后果 |
|---|---|---|---|---|
| L1 契约 | schema、阶段消费、门禁规则 | pytest（新增 40+ 用例） | 每次提交 | 阻断合并 |
| L2 金标 | 内容质量、编辑判断 | promptfoo + 人工 rubric | 每次改 prompt | 阻断合并（阈值） |
| L3 在线 | 零锚点率、带宽、修订轮次、采纳率 | `analytics_service` + 看板 | 每日 | 告警，不阻断 |

## 13.2 金标集（`evals/golden/`）

最小可用规模：**12 个选题 × 3 种形态 = 36 个样本**。

```text
evals/
  golden/
    topics/
      001-ai-layoff/topic.json          # 输入：选题 + 约束
      001-ai-layoff/evidence.json       # 人工确认的证据包（含 3 条反例）
      001-ai-layoff/expected.json       # 期望：thesis 方向、必须回答的 3 个问题、禁忌
      001-ai-layoff/notes.md            # 为什么这样标（给人看）
    creative/
      010-reuse-of-old-piece/...
    revise/
      020-review-to-revision/...
  rubrics/
    editorial.md                        # 8 维评分表 + 锚点描述
    review_quality.md                   # 评审报告质量（issue 是否可执行）
  promptfoo/
    writer.yaml
    reviewer.yaml
    router.yaml
    gates.yaml
```

每个 `expected.json` 只写**可判定的期望**，不写"应该写得好"：

```json
{
  "must_answer": ["为什么裁员发生在盈利期", "反方：AI 是否真的替代了人"],
  "must_cite_min": 4,
  "forbidden_claims": ["AI 导致 2026 年失业率上升 3%"],
  "thesis_contains_any": ["成本结构", "组织冗余", "叙事"],
  "max_chars": 2600
}
```

## 13.3 Rubric（8 维，1–5 分）

| 维度 | 1 分 | 3 分 | 5 分 |
|---|---|---|---|
| 问题价值 | 人人都知道 | 有具体矛盾 | 揭示了一个未被讨论的机制 |
| 证据充分 | 无出处 | 有出处但单薄 | 多源交叉，含反例 |
| 判断独立 | 复述材料 | 有立场但常见 | 可被反驳且回应了反驳 |
| 结构服务论点 | 模板三段 | 结构完整但可替换 | 每一节都在推进论点 |
| 读者收获 | 读完无新认知 | 有一个新事实 | 改变了对某事的理解 |
| 语言与声音 | 通用 AI 腔 | 清晰但无个性 | 与作者历史稿件同源可辨 |
| 诚实度 | 有夸大 | 基本准确 | 明确标注不确定与局限 |
| 可发表性 | 需要重写 | 小修可发 | 可直接发 |

评分方式：**人工盲评**（不知道是哪个版本），每次抽 6 篇 × 3 个版本（现状 / P1 后 / P2 后）。两人独立打分，差值 >1 分时讨论定锚。

**为什么必须人工**：LLM-as-judge 在本项目的历史实验里区分度不足（同分率高），且与被评模型同源会系统性偏好同类文风。人工成本：6 篇 × 20 分钟 = 2 小时/轮，每两周一轮可接受。

## 13.4 promptfoo 落地

```yaml
# evals/promptfoo/writer.yaml
prompts:
  - file://../../src/xing/prompts/_rendered/writer_pack.txt
providers:
  - id: openai:gpt-4.1-mini
    config: { temperature: 0.3, max_tokens: 3000 }
tests:
  - vars:
      pack: file://../golden/topics/001-ai-layoff/pack.txt
    assert:
      - type: javascript
        value: |
          const out = output;
          const cites = [...out.matchAll(/\[(\d+)\]/g)].map(m => +m[1]);
          return cites.length >= 4 && Math.max(...cites) <= 9;
      - type: javascript
        value: |
          return !output.includes('失业率上升 3%');   // forbidden claim
      - type: llm-rubric
        value: 是否回应了「AI 是否真的替代了人」这个反方观点
        threshold: 0.6
```

关键：**前两条是机检，最后一条才是 LLM rubric**。先机检后语义，避免"用模型判断模型"。

## 13.5 CI 门禁

| 检查 | 阈值 | 说明 |
|---|---|---|
| pytest | 100% 通过 | — |
| `alembic check` | 无 diff | 模型与迁移一致 |
| 迁移 upgrade/downgrade | 双向成功 | 每个新迁移 |
| ruff / mypy | 零错误（新包 strict） | — |
| `vue-tsc --noEmit` | 零错误 | 前端 |
| promptfoo `gates.yaml` | 100% | 门禁规则是确定性的，必须全过 |
| promptfoo `writer.yaml` | ≥85% | 机检断言通过率 |
| promptfoo `router.yaml` | ≥85% | 意图准确率（已有 40 条） |
| 零锚点率（离线跑 12 篇） | **= 0** | 硬指标 |

## 13.6 评测成本

| 项 | 每次 | 频率 | 月成本 |
|---|---|---|---|
| 12 篇 × 全链路 | ~36 元 | 每周 | ~150 元 |
| 人工盲评 | 2 小时 | 每两周 | — |
| promptfoo 断言 | ~5 元 | 每次 PR | ~40 元 |

结论：**评测成本低于一次返工**。这是本项目最值得花的钱。

---

# 14. API 与前端影响

## 14.1 新增端点

| 方法 | 路径 | 用途 | 返回 |
|---|---|---|---|
| `POST` | `/workspaces/{id}/editorial/runs` | 创建作品运行（选题/创意/手写） | `EditorialRunOut` |
| `GET` | `/workspaces/{id}/editorial/runs/{run_id}` | 当前阶段 + 门禁 + 建议 | `EditorialRunDetail` |
| `POST` | `/workspaces/{id}/editorial/runs/{run_id}/advance` | 手动推进（重试/跳过，需权限） | `TaskRef` |
| `GET` | `/workspaces/{id}/editorial/runs/{run_id}/manifest/{stage}` | 上下文清单（调试用） | `ContextManifest` |
| `GET` | `/workspaces/{id}/contents/{id}/review` | 结构化评审报告 | `ReviewReport` |
| `POST` | `/workspaces/{id}/contents/{id}/review/{issue_id}/resolve` | 接受/忽略 issue | `204` |

**设计原则**：`advance` 是唯一的"手动推进"入口，且必须写 `activity`。不做"任意跳阶段"（会破坏状态机不变式）。

## 14.2 变更端点（需前端同步）

| 端点 | 变更 | 兼容性 |
|---|---|---|
| `POST /contents/{id}/approve` | 返回体增加 `editorial_run` 摘要 | 向后兼容（新增字段） |
| `POST /contents/{id}/reject` | 语义变更：可能触发自动修订 | **行为变更**，需在 UI 明示"将自动修订 1 次" |
| `POST /creative/{session}/brief` | 不再返回固定三节 brief；改走 `generate_brief` 任务 | **破坏性**，需前端适配轮询 |
| `POST /article-briefs` | 增加 `claims` 与 `evidence_gaps` 字段 | 向后兼容 |

## 14.3 前端拆分（`StudioView.vue` 83 KB → 6 个组件）

```text
views/StudioView.vue（容器，<200 行：路由参数 + 数据加载 + 布局）
  components/studio/
    StageRail.vue          # 阶段进度条（S0..S10，含门禁状态）
    BriefPanel.vue         # brief 编辑 + claim 绑定
    EvidencePanel.vue      # 证据清单（带 manifest 来源标注）
    DraftEditor.vue        # 正文 + 段落锚点 + 引用悬浮
    ReviewPanel.vue        # ReviewReport（issue 列表 + 接受/忽略）
    RunSummary.vue         # 成本 / 轮次 / 门禁历史
```

拆分顺序（每步可独立合并）：

1. 先抽 `StageRail` 与 `RunSummary`（纯展示，零风险）；
2. 再抽 `ReviewPanel`（新 API 已就绪时）；
3. 最后抽 `DraftEditor`（最复杂，涉及编辑器状态）。

## 14.4 demo 数据剥离

`desktop/src/api/demo.ts`（36 KB）当前被打进生产包。方案：

1. 移到 `desktop/src/dev/demo.ts`；
2. 用 `import.meta.env.DEV` 动态导入（Vite 会 tree-shake 生产构建）；
3. 验收：`vite build` 产物中 `grep "demoBrief"` 为空。

---

# 15. 数据模型与迁移

## 15.1 迁移清单（0060 起）

| 编号 | 名称 | 内容 | 依赖 | 可回滚 |
|---|---|---|---|---|
| `0060` | `asset_source_type` | `external_events.source_type` 增加 `ASSET`（P0 已落地） | — | ✅（ASSET→MANUAL） |
| `0061` | `editorial_runs` | 新表 + 3 索引 + RLS（P2 已落地） | — | ✅ |
| `0062` | `event_full_text` | `external_events` 增 4 列 + 1 索引（P3 已落地） | — | ✅（删列） |
| `0063` | `claims` | `claims` + `claim_evidence` + RLS（P3 已落地） | 0061, 0062 | ✅ |
| `0064` | `evidence_spans` | 新表 + 唯一约束 `(event_id, quote_hash)`（P3 已落地） | 0062 | ✅ |
| `0065` | `review_reports` | 新表（或先落 jsonb，二选一）（P3） | 0061 | ✅ |
| `0066` | `editorial_memories` | 新表 + 状态机约束（P5） | 0061 | ✅ |
| `0067` | `content_versions_grounding_idx` | 表达式索引（`metadata->'grounding'`） | — | ✅ |

> 每个迁移一个关注点。**不要把"加列 + 回填 + 改约束"塞进同一个迁移**——回填失败时无法只回滚数据。

## 15.2 RLS 模板（所有新表必须照抄）

```python
def upgrade():
    op.execute("""
        ALTER TABLE editorial_runs ENABLE ROW LEVEL SECURITY;
        CREATE POLICY editorial_runs_tenant ON editorial_runs
          USING (workspace_id = current_setting('app.workspace_id', true)::uuid)
          WITH CHECK (workspace_id = current_setting('app.workspace_id', true)::uuid);
        GRANT SELECT, INSERT, UPDATE ON editorial_runs TO xing_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON editorial_runs TO xing_worker;
    """)
```

验收（每个新表一条测试）：用非表 owner 且 `NOBYPASSRLS` 的 `xing_app` 连接，跨租户查询返回 0 行。迁移当前不做 `FORCE ROW LEVEL SECURITY`；表 owner / 超级用户 / `BYPASSRLS` 角色（包括 `xing_worker` 的队列与无 actor 系统任务）不受 policy 保护，必须另有显式 workspace 过滤与复合外键。

## 15.3 回填顺序

```text
0061（加列，可空）
  → 脚本回填近 90 天事件全文（幂等，按 content_hash）
  → 统计覆盖率；<60% 则先不启用 G3（用 feature flag）
0063（evidence_spans）
  → 对现有 topic_events 的 quote 尝试定位到 full_text
  → 定位失败的保留"仅摘要"标记（不删除）
0062（claims）
  → 只对新产生的 editorial_run 生成；历史不回溯
```

**历史数据不强行补 claim**。理由：旧稿的 thesis 是模型自由生成，补 claim 等于用今天的标准改写昨天的结论，会产生"看起来有据、其实事后合理化"的假象。

## 15.4 回滚策略

| 场景 | 回滚方式 | 数据影响 |
|---|---|---|
| 新功能导致错误 | 关闭 `editorial_enabled` flag，回退到旧链路 | 无（新表保留） |
| 迁移有问题 | `alembic downgrade -1` | 新表删除；`external_events` 删 4 列（**先备份**） |
| 门禁误杀 | 阈值常量热更新（配置表） | 无 |
| 自动修订失控 | `max_rounds=0` | 修订不触发，退回人工 |

**flag 清单**：`editorial_enabled`、`require_evidence`（G3）、`auto_revise`（R5）、`grounding_gate`（G6）。全部默认关，按工作区灰度。

## 15.5 迁移纪律

1. 每个迁移必须写 `downgrade()`，并在 CI 里跑 `upgrade → downgrade → upgrade`。
2. 禁止在迁移里调用应用代码（`from xing.services...`）——迁移是历史快照，应用代码会变。
3. 大表加列用 `ADD COLUMN ... NULL`（PG 11+ 不重写表）；加 `NOT NULL` 分两步（先默认值，再改）。
4. 索引用 `CREATE INDEX CONCURRENTLY`（在迁移外用 `op.execute` + `autocommit`）。

---

# 16. 代码与仓库清理

## 16.1 现状量化

| 项 | 实测 | 取证 |
|---|---|---|
| 入库的临时/调试文件 | **48 个，7.3 MB** | 见 §16.2 的取证命令 |
| 其中截图/LLM 原始响应 | `.tmp-shot/*.png`、`.tmp-inspect/write_prompt.txt`、`write_response.txt`、`llm2.json` | 同上 |
| 未被忽略的目录 | `.tmp-inspect/` `.tmp-shot/` `.workbuddy/` `.design-directions/` `.research/` `desktop/.tmp-shot/` `desktop/.audit-xing/` | `git status --short` |
| God 组件 | `StudioView.vue` 83 KB / `LibraryView.vue` 61 KB / `SettingsView.vue` 54 KB | `ls -l` |
| 生产包含 demo | `desktop/src/api/demo.ts` 36 KB | `package.json` 无 tree-shake 配置 |
| 未打标签 | `git tag` 为空 | — |

## 16.2 清理步骤（可逐条执行，全部可逆）

**第一步：停止跟踪（不删除本地文件）**

```powershell
# 在 D:\2026\XING 下执行
git rm -r --cached .tmp-inspect .tmp-shot .workbuddy .design-directions .research
git rm -r --cached desktop/.tmp-shot desktop/.audit-xing
git commit -m "chore(repo): untrack local scratch artifacts"
```

`--cached` 只从索引移除，**磁盘文件保留**。这样即使有人还在用这些脚本，也不会丢。

**第二步：归档到仓库外**

```powershell
$dst = "$env:USERPROFILE\xing-scratch\2026-12-09"
$src = "D:\2026\XING"
# 先确认目标在预期位置，再移动
if ((Resolve-Path $src).Path -ne "D:\2026\XING") { throw "unexpected repo path" }
New-Item -ItemType Directory -Force -Path $dst | Out-Null
foreach ($d in @(".tmp-inspect", ".tmp-shot", ".workbuddy", ".design-directions", ".research")) {
  if (Test-Path (Join-Path $src $d)) { Move-Item -LiteralPath (Join-Path $src $d) -Destination $dst }
}
```

**第三步：补 `.gitignore`**

```gitignore
# Scratch / debug（仓库内不允许）
.tmp-*/
tmp/
scratch/
*.tmp

# Agent 本地状态
.workbuddy/
.research/
.design-directions/

# 前端构建与截图
desktop/.shots/
desktop/.tmp-shot/
desktop/.audit-xing/
desktop/dist/
desktop/release/

# 评测产物（可复现，不入库）
evals/.runs/
evals/.cache/

# 本地数据库转储
*.dump
*.sql.gz
```

**第四步：`.gitattributes`（防止再犯）**

```gitattributes
* text=auto eol=lf
*.png binary
*.jpg binary
*.pdf binary
*.woff2 binary
*.sqlite binary
```

**第五步：验收**

```powershell
git status --short          # 应为空（或仅剩预期改动）
git ls-files | Measure-Object -Line   # 应从 566 降到 ~518
```

## 16.3 死代码清理（保守流程）

仓库里已有 vulture 分析产物（`.tmp-inspect/vulture-*.txt`），但**不要照着删**。流程：

1. 跑 `vulture src/xing --min-confidence 80`（只报高置信度）；
2. 对每条结果 `grep -rn "名字" src tests scripts`，确认零引用；
3. 删除后跑全量测试；
4. 一次 PR 只删一类（未用的函数 / 未用的导入 / 未用的模块），便于回滚。

已知的重复实现（TODO 4.13 记录）：

| 重复 | 位置 | 处理 |
|---|---|---|
| token 估算 | `context/builder.py` 与 `services/context_service.py` 各一份 | 统一到 `editorial/tokens.py` |
| embedding 入口 | `retrieval/content.py` 与 `retrieval/service.py` | 保留一个，另一个改薄包装 |
| 阶段编排 | `deepener._enqueue_chain` / `creative_service` / `article_draft_service` | 收进 `editorial/registry.py` |

## 16.4 God 组件拆分

| 文件 | 拆分方式 | 验收 |
|---|---|---|
| `StudioView.vue` 83 KB | 6 个子组件（§14.3） | 容器 <200 行；每个子组件 <400 行 |
| `LibraryView.vue` 61 KB | `AssetList` / `AssetDetail` / `BulkActions` / `FilterBar` | 同上 |
| `SettingsView.vue` 54 KB | 每面板一个组件（已有 8 个面板） | 同上 |
| `api/index.ts` 42 KB | 按域拆（已有 `topics.ts` `knowledge.ts` 等，只需停用 index 的聚合导出） | 无循环依赖 |

## 16.5 文档债务

| 文档 | 问题 | 处理 |
|---|---|---|
| `as-built.md` | 记 53 表 / 126 端点 / 19 任务类型；写 `web/src` | 规模表改为脚本生成；路径改 `desktop/src` |
| `API.md` | 停在 39 个端点（实际 130+） | 标注"仅覆盖前 9 组"，正文指向 `/openapi.json` |
| `PRD.md` §10.4 | "与代码的差距"已过期 | 删除该节，指向本文 §2 |
| `TODO.md` | 与 PRD/本文重复 | 收敛为"本期任务清单"，长期内容移入本文 |

## 16.6 模块边界（用工具强制，不靠自觉）

引入 `import-linter`（dev 依赖，纯静态检查）：

```toml
# pyproject.toml
[tool.importlinter]
root_package = "xing"

[[tool.importlinter.contracts]]
name = "分层：api → services/editorial → domain → models"
type = "layers"
layers = [
    "xing.api",
    "xing.services | xing.editorial",
    "xing.agents | xing.content | xing.creative | xing.knowledge | xing.retrieval",
    "xing.models | xing.db | xing.core",
]

[[tool.importlinter.contracts]]
name = "agents 不得直接 import services"
type = "forbidden"
source_modules = ["xing.agents"]
forbidden_modules = ["xing.services"]
```

> 最后一条会立刻暴露现有的循环依赖。**先加 `ignore_imports` 白名单，再逐条还债**，不要在重构 PR 里同时改边界和改行为。

---

# 17. 目录与模块组织

## 17.1 后端目标树

```text
src/xing/
  editorial/                 # ★ 新增：控制面（纯确定性，无 IO 之外依赖）
    __init__.py
    state.py                 # EditorialState / EditorialRun 投影
    control.py               # Router：8 种动作
    gates.py                 # G0–G7 + 阈值常量
    compiler.py              # Context Compiler
    packs.py                 # 5 种 Pack 的 Pydantic 模型
    registry.py              # Stage → task_type → agent → artifacts
    tokens.py                # 唯一的 token 估算
    manifest.py              # ContextManifest

  agents/                    # 已有：LLM 执行单元（薄）
    runtime.py               # 预算/记账/重试（不改）
    provider.py pricing.py   # 不改
    managing_editor.py       # ★ 新增（薄 Agent）
    planner.py expander.py … # 改造输入契约

  content/                   # 已有：证据与内容领域逻辑
    evidence.py              # → 重构为 EvidenceBundle
    factcheck/               # 机检（复用）

  context/                   # 收敛后只剩
    __init__.py              # 兼容期导出，M4 后删除整个目录

  services/                  # 已有：事务边界与用例
    editorial_service.py     # ★ 新增：run 的 CRUD + 推进
    context_service.py       # 包装层，M4 后删

  api/v1/
    editorial.py             # ★ 新增路由

evals/                       # ★ 新增（不进 src）
  golden/ rubrics/ promptfoo/

docs/
  adr/                       # ★ 新增
  architecture/
```

## 17.2 前端目标树

```text
desktop/src/
  views/
    StudioView.vue           # 容器（<200 行）
    LibraryView.vue          # 容器
  components/
    studio/                  # ★ StageRail / BriefPanel / EvidencePanel /
                             #   DraftEditor / ReviewPanel / RunSummary
    library/
    common/                  # 已有 BaseModal / ToastHost 等
  api/
    editorial.ts             # ★
    review.ts                # ★
    index.ts                 # 只保留 client 与类型，不再聚合业务
  dev/
    demo.ts                  # ★ 从 api/ 移入，仅 DEV
```

## 17.3 依赖方向（硬规则）

```text
api  ─────►  services / editorial  ─────►  agents / content / knowledge  ─────►  models / db / core
                     │                              │
                     └──────────► evals? ✗（evals 只能 import，不能被 import）
```

四条禁令：

1. `models/` 不得 import `services/`（模型不知道用例）；
2. `agents/` 不得 import `services/`（Agent 只依赖 runtime + 领域逻辑）；
3. `editorial/` 不得 import `agents/` 的具体实现（只通过 Registry 的字符串引用）；
4. 任何模块不得 import `evals/`。

## 17.4 命名约定

| 类型 | 约定 | 例 |
|---|---|---|
| 任务类型 | `动词_名词` 蛇形 | `write_content` `deepen_topic` |
| Tool key | `域.动作` | `content.evidence` `claims.verify` |
| Recipe key | `域.形态.版本` | `variant.post` `article.brief` |
| 表 | 复数蛇形 | `editorial_runs` `evidence_spans` |
| 迁移 | `00NN_描述` | `0060_editorial_runs` |
| 阶段 | 蛇形，与 Registry 一致 | `editorial_plan` `human_approval` |

## 17.5 ADR 目录

```text
docs/adr/
  0001-master-control-plane-not-master-agent.md
  0002-unified-editorial-context.md
  0003-evidence-three-layers.md
  0004-no-workflow-engine.md
  0005-promptfoo-for-evals.md
  0006-two-ledger-model.md
```

模板：`背景 / 选项 / 决策 / 后果 / 何时重新评估`。**每条 ADR 必须有"何时重新评估"**，否则会变成教条。

---

# 18. Git 与发布管理

## 18.1 分支模型

单人项目不搞 GitFlow。采用 **trunk-based + 短分支**：

| 分支 | 用途 | 生命周期 |
|---|---|---|
| `main` | 永远可发布 | 永久 |
| `codex/<slug>` | Agent 自动提交的工作分支 | ≤3 天 |
| `feat/<slug>` | 人工功能开发 | ≤1 周 |
| `refactor/<slug>` | 结构性重构（不改行为） | ≤1 周 |
| `fix/<slug>` | 缺陷修复 | ≤2 天 |

规则：

1. **重构与行为变更分 PR**。"先搬代码，再改逻辑"——两次提交，两个 PR。
2. 合并方式：`squash merge`（保持 `main` 线性，便于 `git bisect`）。
3. 分支合并前必须 rebase 到最新 `main`（避免"合并后才发现冲突"）。

## 18.2 提交规范（Conventional Commits）

```text
<type>(<scope>): <subject>

type:  feat | fix | refactor | perf | test | docs | chore | build | ci
scope: api | editorial | agents | evidence | db | web | evals | repo
```

示例：

```text
feat(editorial): add deterministic workflow router with 8 actions
fix(evidence): reject spans whose quote is not a substring of full_text
refactor(agents): move reviewer input to ReviewPack (no behavior change)
test(editorial): add stage contract tests for upstream artifact consumption
```

**为什么强制**：三个月后要回答"零锚点率是什么时候降下来的"，只能靠 `git log --grep`。

## 18.3 PR 模板

```markdown
## 变更
<!-- 一句话 -->

## 类型
- [ ] feat  - [ ] fix  - [ ] refactor  - [ ] test  - [ ] docs  - [ ] chore

## 影响面
- 迁移：无 / 0060（可回滚 ✅）
- API：无 / 新增 / 破坏性
- Flag：无 / editorial_enabled

## 验收
- [ ] pytest 全绿
- [ ] ruff / mypy 零错误
- [ ] alembic check 无 diff
- [ ] 迁移 upgrade→downgrade→upgrade 通过
- [ ] 指标：零锚点率 / 带宽 前后对比（如涉及写作链）
- [ ] 前端 vue-tsc 通过（如涉及）

## 回滚
<!-- 怎么撤 -->
```

## 18.4 CI 流水线

```yaml
# .github/workflows/ci.yml（示意）
jobs:
  backend:
    steps:
      - ruff check src tests
      - ruff format --check src tests
      - mypy src/xing/editorial src/xing/agents     # 新包 strict，旧包渐进
      - lint-imports                                 # import-linter
      - pytest -q --maxfail=1
      - alembic check
      - alembic upgrade head && alembic downgrade -1 && alembic upgrade head

  frontend:
    steps:
      - npm ci --prefix desktop
      - npm run build --prefix desktop               # 含 vue-tsc --noEmit

  evals:
    if: contains(github.event.pull_request.changed_files, 'prompts/')
    steps:
      - npx promptfoo eval -c evals/promptfoo/gates.yaml
      - npx promptfoo eval -c evals/promptfoo/writer.yaml
```

**关键设计**：`evals` job 只在改 prompt 时跑。既省钱，又保证"改 prompt 必跑评测"这条纪律可执行。

## 18.5 CODEOWNERS（单人也要写）

```text
# .github/CODEOWNERS
/src/xing/editorial/     @Theoool
/src/xing/agents/        @Theoool
/alembic/versions/       @Theoool
/evals/                  @Theoool
/docs/architecture/      @Theoool
```

作用不是"审批"，是**变更通知与责任映射**：看到 PR 改了 `alembic/`，就知道要额外检查迁移。

## 18.6 版本与发布

| 项 | 规则 |
|---|---|
| 版本号 | `MAJOR.MINOR.PATCH`；v2.0.0 = 本文全部 P0–P2 完成 |
| 预发布 | `v2.0.0-alpha.1` … `-alpha.N`，每完成一个 Phase 打一个 |
| Tag 内容 | 附迁移 head 与 `as-built` 快照 |
| 发布物 | 后端镜像 + 桌面安装包（NSIS/dmg/AppImage） |
| 发布说明 | 只写"用户可感知的变化" + "迁移注意" |

```powershell
git tag -a v2.0.0-alpha.1 -m "P0: evidence stopgap + revise loop; alembic head 0063"
git push origin v2.0.0-alpha.1
```

## 18.7 大文件与密钥

| 风险 | 措施 |
|---|---|
| 截图/PDF 入库 | `.gitattributes` + `.gitignore`（§16.2） |
| `.env` 泄漏 | 已在 `.gitignore`；CI 加 `gitleaks`（或 `trufflehog`）扫描 |
| 数据库转储 | 禁止入库；备份走 MinIO 独立 bucket |
| 模型 key | 只在环境变量；日志脱敏（`structlog` processor 过滤 `key/token/secret`） |

## 18.8 备份与灾难恢复

| 对象 | 频率 | 保留 | 验证 |
|---|---|---|---|
| PostgreSQL | 每日 `pg_dump` | 30 天 | 每月一次恢复演练 |
| MinIO | 每日增量 | 30 天 | 每季度抽样下载 |
| 迁移回滚脚本 | 每次新增迁移 | 永久 | CI 自动跑 |

**恢复演练必须真做一次**：没有演练过的备份等于没有备份。

---

# 19. 技术选型与开源框架评估

## 19.1 五条判断准则

任何框架必须先过这五条，缺一条就不引入：

1. **不引入第二套状态**。若它自己维护 checkpoint/记忆/队列，就要回答"和 `tasks` / `agent_runs` / `editorial_runs` 谁是真相"。答不清 → 否。
2. **不绕过预算与审计**。所有 LLM 调用必须经过 `runtime`（`llm_calls` 记账）。框架自带的 provider 层 = 绕过 = 否。
3. **可单测、可复现**。若核心行为由 LLM 自由编排，无法在 CI 里断言 → 只做实验，不进主线。
4. **退出成本可接受**。数据结构不能只有它能读（例如图数据库 schema、专有 trace 格式）。
5. **维护活跃且许可清晰**。许可有附加条款、或项目已转向商业产品 → 降级为"参考实现"。

## 19.2 编排类

| 项目 | 能解决什么 | 结论 | 理由（对照准则） |
|---|---|---|---|
| **Temporal** | 持久化定时器、无限重试、版本化工作流、跨服务 saga | **否** | 要替换 `worker`；现有队列有 `lease_generation` 围栏 + DAG + 预算预留，换过去是净损失（准则 1、4）。运维多一套集群（Cassandra/PG + 前端） |
| **LangGraph** | 图状态机、checkpoint、human-in-loop、Studio 可视化 | **否（核心）/ 参考** | ① 状态与 `tasks.depends_on` + `editorial_runs` 形成三套真相；② 图在编译期固定，而本项目需要运行期判断分支；③ checkpoint 落 PG 又是一套表（准则 1）。**但它的"节点=纯函数、边=条件"思想与本文 Router 一致**，作为设计参照 |
| **Hatchet / pgqueuer / procrastinate** | Postgres 队列 | **否** | 队列层已实现且更强（DAG、dedup、retry 审计、租约围栏） |
| **Dify / n8n**（工作流编排形态） | 可视化编排、内置节点 | **否** | 它们是"应用平台"，会把业务逻辑搬进它们的 DSL；且 Dify 的许可带附加条件（见 §19.7） |
| **自建 Control Plane** | 8 种动作 + 7 个门禁 | **是** | 约 800–1200 行纯 Python，可 100% 单测 |

**反直觉的结论**：本项目的"编排"不是难题（23 类任务的 DAG 已经能跑），难的是"判断"。而判断恰恰不能交给编排框架。

## 19.3 Agent 框架

| 项目 | 能解决什么 | 结论 | 理由 |
|---|---|---|---|
| **PydanticAI** | 类型化工具、依赖注入、结构化输出 | **否（借模式）** | 自带 provider 层会绕过 `_reserve_cost` / `llm_calls` / replay；现有 `call_structured` 已解决 JSON 修复与引文兜底。**借它的"依赖注入 + 结果类型"写法** |
| **OpenAI Agents SDK** | handoffs、guardrails、tracing | **否** | tracing 与 `traces`/`tool_calls` 重叠；handoffs 是"多专家对话"范式，本项目是"单控制面 + 专职阶段" |
| **Microsoft Agent Framework** | 多 Agent 编排、A2A、工作流 | **否** | 与 LangGraph 同类问题；生态仍在快速变化，绑定成本高 |
| **CrewAI / AutoGen** | 角色扮演式多 Agent 协作 | **否** | 输出不可判定；与"机检闸门把模型裁量压到最小"的设计哲学相反 |
| **DSPy / GEPA** | prompt 自动优化 | **否（主线）** | `scripts/eval/gepa_voice.py` 已实验；编译期缓存导致行为不可复现（准则 3）。保留为离线实验，产物（好 prompt）人工 review 后合入 |
| **自建 `agents/runtime.py`** | 预算、记账、结构化修复、stub | **是（已存在）** | 不改 |

## 19.4 RAG 框架

| 项目 | 能解决什么 | 结论 | 理由 |
|---|---|---|---|
| **LlamaIndex** | 数据连接器、索引抽象、查询引擎 | **否（运行时）/ 实验** | 它的抽象层会遮蔽现有 hybrid+RRF 的调参点；且项目重心已转向托管解析服务，开源部分的演进节奏不适合作为地基（准则 4、5）。**可用它做"分块/检索参数"的离线对照实验** |
| **Haystack** | pipeline 抽象、组件化检索 | **否** | 抽象收益 < 迁移成本；现有 `retrieval/` 已是纯函数 + 可单测 |
| **RAGFlow** | 深度文档解析（版面/表格/OCR）、可视化 | **否（运行时）/ 参考** | 部署重（ES/Infinity + 模型服务）；解析能力可作为"PDF 复杂版面"的备选方案，通过独立服务调用，不嵌入主库 |
| **GraphRAG** | 社区摘要、多跳 | **否** | 成本高（构建期多次 LLM 调用）；当前需求是"单篇取证"，不是"全库问答" |
| **自建 `retrieval/`** | 向量 + 全文 + RRF | **是（已存在）** | 不改，只加 §9.5 的三件事 |

## 19.5 评测与可观测

| 项目 | 结论 | 说明 |
|---|---|---|
| **promptfoo** | **采用（dev-only）** | MIT；已核实其仓库主页标注 MIT 且已并入 OpenAI。纯 YAML，不碰运行时代码；支持 JS/Python 断言与 LLM rubric 混合 |
| **Ragas** | **暂缓** | 指标（faithfulness/context precision）依赖 judge 模型，与自有 `factcheck` 重叠且更贵；等有 50+ 真实问答对再评估 |
| **DeepEval** | **暂缓** | 与 Ragas 同类；pytest 风格有吸引力，但会与现有 55 个测试文件混在一起，边界不清 |
| **Langfuse** | **暂缓（导出目标）** | 若将来需要 trace UI / prompt 版本管理，以 **OTel 导出**方式接入，不作为真相源（准则 1） |
| **OpenTelemetry** | **建议（P2）** | 给 `agent_runs`/`llm_calls` 加 trace_id，便于将来任何后端对接；本身不是框架，零锁定 |

## 19.6 记忆

| 项目 | 结论 | 理由 |
|---|---|---|
| **Mem0** | 否 | 第二个存储 + 自动抽取（与"未经确认不固化"冲突） |
| **Graphiti / Zep** | 否（P3 spike） | 时序知识图谱适合"观点演化"，但需图数据库；先用 SQL 验证需求（§11.5） |
| **Letta（MemGPT）** | 否 | 面向"长期对话 Agent"，本项目是"阶段化流水线"；它的自管理记忆会与 `editorial_runs` 冲突 |
| **自建 `memory_items` + `editorial_memories`** | 是 | 复用 RLS 与现有检索 |

## 19.7 许可与事实核验

> 本节区分"本次已核验"与"需接入前复核"。**任何采用决定以仓库 `LICENSE` 原文为准**，不以本文或博客为准。

| 项目 | 许可（公开信息） | 核验状态 |
|---|---|---|
| promptfoo | MIT | ✅ **本次已核验**：仓库主页明示 "Promptfoo is now part of OpenAI. Promptfoo remains open source and MIT licensed." |
| Dify | Apache-2.0 **+ 附加条件** | ✅ **本次已核验**：`LICENSE` 原文含两条附加条件——①未经书面授权不得用于多租户环境（一个 workspace = 一个租户）；②不得移除前端 LOGO/版权信息 |
| Haystack | Apache-2.0 | ⚠️ 未取到 `LICENSE` 原文（主页只写 "open-source"）；**接入前复核** |
| LlamaIndex | MIT | ⚠️ 未取到 `LICENSE` 原文；**接入前复核** |
| LangGraph | MIT | ⚠️ 未取到 `LICENSE` 原文；**接入前复核** |
| Temporal | MIT（服务端） | ⚠️ 未取到 `LICENSE` 原文；**接入前复核** |
| Graphiti | Apache-2.0 | ⚠️ 未取到 `LICENSE` 原文；**接入前复核** |
| Ragas | Apache-2.0 | ⚠️ 未取到 `LICENSE` 原文；**接入前复核** |
| Langfuse | MIT（核心）+ 企业功能单独许可 | ⚠️ 未取到 `LICENSE` 原文；需确认所用功能是否落在 MIT 范围 |

**方法论说明**：本次会话中通用搜索引擎多次返回空结果，仅能对 GitHub 仓库页做有限抓取。因此上表把"已核验"与"待复核"分开标注，避免把记忆中的事实写成已验证事实。

## 19.8 最终引入清单

| 依赖 | 类型 | 用途 | 风险 |
|---|---|---|---|
| `promptfoo` | dev（npx，不入 runtime） | 评测 | 低（不碰运行时） |
| `import-linter` | dev（pip） | 模块边界 | 低 |
| `gitleaks` | CI | 密钥扫描 | 低 |
| `OpenTelemetry SDK`（可选） | runtime（轻） | trace 关联 | 低（标准） |

**只有这四项。** 其余全部自建或在现有代码上扩展。这不是保守，是因为本项目的核心资产（证据链、声音、编辑记忆）恰好都在"框架不覆盖"的地方。

---

# 20. 分期落地

## 20.1 总览

```text
P0 止血（1 周）──────────► P1 统一上下文与门禁（2 周）──► P2 主控层（2–3 周）
   │                              │                              │
   └ 当天可上线                    └ 不动 schema 的部分先上         └ 引入 editorial_runs
                                                                  │
                                                    P3 原文与断言层（2–3 周）
                                                                  │
                                                    P4 评测驱动自治（持续）
```

依赖关系：P1 的 Compiler 依赖 P0 的 EvidenceBundle；P2 的 Router 依赖 P1 的门禁；P3 的 claim 机检依赖 P2 的 stage 产物；P4 依赖前三者的数据。

## 20.2 P0：止血（1 周）

| 项 | 内容 | 工作量 |
|---|---|---|
| P0-1 | 创意链补证据：采纳创意时建/关联 `topic`（`creative_sessions.topic_id` 已有）→ 把 `idea.evidence_refs` 写成带 `quote` 的 `topic_events` → 会话继承 `topic_id` → `load_citable_evidence` 自动生效（迁移 `0060` 放宽 `source_type` 约束以容纳 `ASSET`） | 1 天 |
| P0-2 | 零锚点告警：`writer` 落库时 `anchors=0` → `grounding.degraded=true` + activity HIGH | 0.5 天 |
| P0-3 | `prompt_hash` 落 `llm_calls.request.meta` | 0.5 天 |
| P0-4 | 驳回 → 自动修订一次（§12.4，无 editorial_run 时也生效，用 content 维度去重） | 1 天 |
| P0-5 | `.gitignore` + 停止跟踪 48 个临时文件（§16.2） | 0.5 天 |
| P0-6 | 重跑 `audit_semantic_fidelity.py`，把基线写进本文附录 | 0.5 天 |

**验收**：创意链零锚点 9 → 0；`git status` 干净；`content_versions.metadata.grounding` 覆盖率 100%（新稿）。
**回滚**：新增字段/分支 + 一个可降级迁移 `0060`（降级时 ASSET 行折回 MANUAL，不删数据）。

## 20.3 P1：统一上下文与门禁（2 周）

| 项 | 内容 | 工作量 |
|---|---|---|
| P1-1 | `editorial/packs.py` + `compiler.py` + `tokens.py`（新链路使用） | 3 天 |
| P1-2 | `deepener._plan_prompt` 改吃 ResearchPack（含立场池 + missing_camps） | 1 天 |
| P1-3 | `reviewer` 改吃 ReviewPack（含 thesis/counterpoints/gaps） | 2 天 |
| P1-4 | G6 机检（citation_range / bandwidth / anchor_density / unsupported_ratio） | 2 天 |
| P1-5 | 阶段契约测试（§6.3） | 1 天 |
| P1-6 | `context_service.compile` 与 `builder.build` 改薄包装（M2/M3） | 1 天 |

**验收**：12 篇样本带宽中位 ≥25%；reviewer 的 prompt 含 counterpoints（契约测试断言）；阶段契约测试全绿。
**回滚**：flag `editorial_enabled=false`。

> **落地记录（2026-12-10）**：P1-1 至 P1-5 已完成，P1-6 部分完成，三处与计划的差异：
> 1. `unsupported_ratio` 需要额外一次 embedding 调用，挂在 `settings.grounding_attribution`，**默认关**——阈值没在真实稿上校准之前，开着它只会让成本先涨。
> 2. P1-6 只做了「统一 token 估算 + 意图规则生效（删掉 `del intent`）+ builder 排除 ASSET 背景」。`ContextBundle → Pack` 的整体替换留到 P2：现在替换等于造一个兼容层，而 P2 之后 Pack 是唯一消费者。
> 3. deepener 的 `_plan_prompt` 变成异步：`missing_camps` / `source_mix` 通过 `topics.seed_task_id` 反查展开任务的 output，不复制进 topics 表（两个真相迟早对不上）。
>
> 测试：新增 `tests/test_editorial_packs.py`（7 个纯函数用例）与 `tests/test_stage_contracts.py`（2 个「下游必须消费上游产物」用例）；全量 508 passed。
> 同时把 `tests/test_deepen.py::_drain` 的上限从 12 提到 40：队列全租户共享，外来 READY 任务会把本轮预算吃光，表现为 `KeyError: 'review_content'` 的假故障（见 §21.2 同类问题）。

## 20.4 P2：主控层（2–3 周）

| 项 | 内容 | 工作量 |
|---|---|---|
| P2-1 | 迁移 `0060_editorial_runs` | 0.5 天 |
| P2-2 | `editorial/state.py` + `control.py` + `registry.py` | 3 天 |
| P2-3 | `editorial_service` + `api/v1/production/editorial.py`（4 个端点） | 2 天 |
| P2-4 | `deepener` 拆三阶段产物（plan/evidence/argument） | 2 天 |
| P2-5 | `briefer` 输出 claim 绑定（`claim_ids` / `no_evidence_reason`） | 2 天 |
| P2-6 | 修订闭环（review → revise → re-review，≤2 轮） | 2 天 |
| P2-7 | Managing Editor（3 类触发，非法动作落 ask_human） | 1 天 |
| P2-8 | 前端 `StageRail` + `RunSummary` | 2 天 |

**验收**：`GET /editorial/runs/{id}` 能回答"卡在哪、为什么、下一步建议"；单篇成本 ≤6 元；修订轮次中位 ≤2。
**回滚**：停用 `editorial` 端点，恢复旧 `planner` 链路（旧代码保留到 P2 验收后两周）。

> **落地记录（2026-12-10）**：P2-1 / P2-2 / P2-3 完成，P2-6 的修订闭环已接入（评审 FAIL → revise → 复审）。四处差异：
> 1. **run 是投影 + 对账层，不是第二个编排器**。执行仍走 `tasks`；`editorial_runs.state.task_ids` 记录本 run 建过的任务，阶段由「任务状态 + 产出物」推导。`deepener` 在 `input.editorial_run_id` 存在时不再自建「写 + 审」链（`_maybe_enqueue_generation`），否则同一篇稿子会有两条 dedup_key 不同的生产线。
> 2. **P2-4 合并为「一个任务、三个逻辑门禁」**：research 阶段由 `deepen_topic` 一次产出，G3（证据/反例）与 G4（论点/提纲）在同一任务成功后评估，不额外多两次 LLM 调用。
> 3. **P2-5 顺延到 P3**：`claim_ids` 需要 `claims` 表，而它在 P3。P2 只校验「有证据 / 有反例 / 有提纲 / 有论点」。
> 4. **P2-7 与 P2-8 未做**：Managing Editor 的三个触发条件目前都无法从机检可靠判定（接入等于让模型替门禁背书），接口与评测留到 P3；前端等端点稳定后再拆 `StudioView`。
>
> 端点：`POST /editorial/runs`、`GET /editorial/runs`、`GET /editorial/runs/{id}`、`POST /editorial/runs/{id}/advance`。
> 测试：`test_editorial_control.py`（8 个纯函数用例）+ `test_editorial_api.py`（4 个端点/门禁用例，含「run 驱动时 deepen 不自己排产」）。
>
> **P2-8 已完成（2026-12-10）**：`desktop/src/views/EditorialView.vue` + `StageRail` / `RunSummary` 两个组件 + 侧栏「流程」入口；`npm run build`（vue-tsc + vite）通过。

## 20.5 P3：原文与断言层（2–3 周）

| 项 | 内容 | 工作量 |
|---|---|---|
| P3-1 | 迁移 `0061` + 抓取器 + 回填脚本 | 3 天 |
| P3-2 | 迁移 `0063_evidence_spans` + 偏移校验 | 2 天 |
| P3-3 | 迁移 `0062_claims` + claim 生成（deepener digest） | 3 天 |
| P3-4 | claim 机检（数字/日期/专名 ⊆ 窗口） | 1 天 |
| P3-5 | 按节证据分配（WritingPack 的 per-section 窗口） | 2 天 |
| P3-6 | 段落归因 + grounding 指标落库 | 2 天 |

**验收**：全文覆盖 ≥60%；带宽中位 ≥30%；零锚点 = 0；每篇有 `grounding`。
**回滚**：G3 用 flag 关；`claims` 表保留但不消费。

> **落地记录（2026-12-10）**：P3-1 至 P3-6 完成，四处与计划的差异：
> 1. **全文抓取按需、且不在关键路径上**：deepen 只对「已进入证据链且非 stub」的 URL 投 `fetch_event_text` 任务；历史数据用 `scripts/db/backfill_event_full_text.py` 回填（默认近 90 天、200 条）。
> 2. **claims 不额外调模型**：deepener 的 digest 本来就要求每条证据给一句 `claim`，直接拿它生成断言；`kind` 按「含数字/金额 → FACT，其余 → INFERENCE」保守判定，`support` 由 span 来源决定（FULLTEXT → FULL，SNIPPET → PARTIAL）。
> 3. **span 会升级**：抓全文成功后，`_relocate_spans` 把已有 quote 重新钉到全文，`origin` 从 SNIPPET 变 FULLTEXT —— 这是「引文准确」从摘要级变原文级的那一步。
> 4. **按节证据**：brief 的 `evidence_refs` 现在渲染成「按节证据」块（编号不变，只分组）；`unsupported_ratio` 仍默认关闭，阈值待真实稿校准。
>
> 测试：`tests/test_provenance.py`（6 个：定位/空白容忍/窗口/claim 分类/摘要降级/全文升级与重定位）。
> 注意：新建表必须同时给 `xing_worker` 授权（已在 0061/0063/0064 的迁移里用带角色判断的 DO 块写入，避免重现「迁移后 worker 无权限」）。

## 20.6 P4：评测驱动自治（持续）

| 项 | 内容 |
|---|---|
| P4-1 | `evals/` 金标集 12 篇 + rubric |
| P4-2 | promptfoo 三个配置进 CI |
| P4-3 | 每两周人工盲评一轮，记录分数 |
| P4-4 | 当"机检全过 + 盲评 ≥4 分"连续 3 轮 → 放开自动修订 2 轮 |
| P4-5 | 当"Managing Editor 动作正确率 ≥90%" → 允许它处理 G3 边缘情况 |

**自治的准入不是时间，是数据。** 没有连续三轮回测，不放开。

## 20.7 总工时

| 阶段 | 工时 | 累计 |
|---|---|---|
| P0 | 4 天 | 4 天 |
| P1 | 10 天 | 14 天 |
| P2 | 14 天 | 28 天 |
| P3 | 13 天 | 41 天 |
| P4 | 持续（每周 0.5 天） | — |

按单人全职计，**P0–P2 约 6 周**，P3 再 3 周。这与 `TODO.md` 里"S2 六周"的估计一致，但交付物不同：不是"更多功能"，而是"同一条链的可信度"。

---

# 21. 测试计划

## 21.1 分层

| 层 | 范围 | 文件 | 数量目标 |
|---|---|---|---|
| 单元 | gates / compiler / router / tokens | `tests/test_editorial_*.py` | 60+ |
| 契约 | 阶段消费上游产物、schema 兼容 | `tests/test_stage_contracts.py` | 20+ |
| 集成 | 一条完整 run（stub provider） | `tests/test_editorial_flow.py` | 8 |
| 迁移 | upgrade/downgrade/RLS | `tests/test_migrations.py` | 每个迁移 1 |
| 端到端 | 真实 provider 冒烟（手动/夜间） | `scripts/dev/smoke_flow.py` | 4 段 |

## 21.2 关键用例（必须写）

```python
# 1) 缺 brief 不允许写稿
async def test_writer_requires_brief():
    with pytest.raises(ContractViolation):
        await compile_pack(run=run_without_brief(), spec=STAGES["draft"])

# 2) 缺反例 → G3 不通过
async def test_gate_evidence_requires_counter():
    result = await gates.check_evidence(dossier_without_counter())
    assert result.blocking and "COUNTER" in result.summary

# 3) 断言 support=NONE 不能进 thesis
def test_thesis_rejects_unsupported_claim():
    with pytest.raises(ValidationError):
        BriefDoc(..., thesis_claims=["c_inference_only"])

# 4) 引用越界 → 直接失败
def test_citation_range_fails():
    assert gate_draft("... [12] ...", valid={1,2,3}).blocking

# 5) 修订只改命中段落
async def test_revise_touches_only_targets():
    out = await rewriter.run(pack_with_issue(target="p3"))
    assert diff_ratio(out, original, outside=["p3"]) == 0

# 6) 修订轮次用尽 → WAITING_HUMAN
async def test_max_rounds_escalates():
    state = state_at(attempt=2, max_rounds=2)
    assert decide(state, gate_revise()).action == "ask_human"

# 7) 非法动作 → ask_human
async def test_invalid_editor_action_escalates():
    assert decide(state, gate_edge(), editor_says="rewrite_everything").action == "ask_human"

# 8) 跨租户不可见（每个新表）
async def test_editorial_runs_rls(app_session):
    assert await count_as_other_tenant("editorial_runs") == 0
```

## 21.3 手动检查清单（每次发版）

- [ ] 新建一个选题，走完 S0–S9，能通过
- [ ] 故意让检索返回空，确认 G3 拦截而不是硬写
- [ ] 驳回一次，确认自动修订发生且只改命中段落
- [ ] 连续驳回两次，确认进入 `WAITING_HUMAN`
- [ ] 查看 manifest，确认 drop 理由可读
- [ ] 桌面端：断网 → 恢复，任务状态不错乱
- [ ] 成本：单篇 ≤6 元；日报可对账

---

# 22. 风险与非目标

## 22.1 风险登记

| 风险 | 触发条件 | 影响 | 处置 |
|---|---|---|---|
| 门禁误杀 | 阈值过严（如 bandwidth ≥0.3） | 用户觉得"写不出来" | 阈值进配置表，按工作区覆盖；先灰度 1 个工作区 |
| 全文抓取被拒 | 目标站反爬 | G3 覆盖率上不去 | `BLOCKED` 标记 + 允许"摘要级证据"但降级为 PARTIAL |
| 修订循环烧钱 | 模型反复改不好 | 成本失控 | `max_rounds=2` + 单篇 6 元硬上限 + `WAITING_HUMAN` |
| Compiler 成为新瓶颈 | 每次编译查 10+ 表 | P95 变慢 | 单次 compile 目标 <300ms；超了就加 `editorial_runs.state` 投影缓存 |
| 状态机与 tasks 不一致 | handler 崩溃在"写产物后、推进前" | run 卡住 | `advance` 做成幂等；加 reaper 扫描 `RUNNING` 超 30 分钟的 run |
| 契约测试误报 | 断言字符串出现在无关位置 | 假红 | 断言用"字段名 + 值"组合，不用裸字段名 |
| 单人维护断裂 | 文档与代码再次漂移 | 半年后无法接手 | 规模表脚本生成；ADR 必写"何时重估" |
| 前端拆分引入回归 | 83 KB → 6 组件 | 编辑体验坏 | 逐组件抽，每步截图对比；不一次重写 |

## 22.2 非目标（本期）

1. 多用户协作、评论、@提醒
2. 自动发布到公众号/小红书
3. 视频/播客生成（只做转录回流）
4. 跨语言创作（中英之外）
5. 移动端
6. 本地模型部署
7. 多租户 SaaS 计费

## 22.3 明确不做的十件事

| # | 不做 | 原因 |
|---|---|---|
| 1 | 全能主 Agent | 第二套状态、绕过预算与 RLS、不可复现（§0.1） |
| 2 | 多 Agent 自由对话（角色扮演） | 输出不可判定 |
| 3 | 向量数据库（Milvus/Qdrant/Weaviate） | pgvector 够用；多一个运维对象 |
| 4 | 图数据库记忆 | 需求未验证（§11.5） |
| 5 | 微服务拆分 | 65 表同库；分布式事务成本 > 收益 |
| 6 | 把 `query_records` 当记忆 | 它记查询，不记结论（TODO §6） |
| 7 | `contents.status` 加回 `REVIEW` | 待审是 approvals 的事 |
| 8 | LLM judge 做全量事实核查 | 每篇多一次调用、不可复现、本身会漂 |
| 9 | 自动发布 | 平台风控与账号安全 |
| 10 | 为"爆款率"优化 | 会把系统推回模板化 |

---

# 23. ADR 清单与开放问题

## 23.1 需要落地的 ADR

| ADR | 主题 | 本文对应 |
|---|---|---|
| 0001 | 主控层而非主控 Agent | §0.1、§4 |
| 0002 | 统一 EditorialContext | §7 |
| 0003 | 证据三层（原文/断言/引用） | §9 |
| 0004 | 不引入工作流引擎 | §19.2 |
| 0005 | promptfoo 作为评测入口 | §13.4、§19.5 |
| 0006 | 双层账本（tasks + editorial_runs） | §5.2 |

## 23.2 开放问题（需要拍板，不宜由实现方默认）

| # | 问题 | 选项 | 建议 |
|---|---|---|---|
| Q1 | 全文抓取的合规边界 | 只存片段 / 存全文 90 天 / 不存 | 存全文 90 天 + 只引用片段；上线前确认目标站条款 |
| Q2 | 单篇成本上限 | 3 / 6 / 10 元 | **6 元**（约 12–18 次调用）；低于 3 元无法完成 claim + 双评审 |
| Q3 | 自动修订轮次 | 0 / 1 / 2 | **2**，但首月默认 1（观察成本与质量） |
| Q4 | 是否允许"摘要级证据"通过 G3 | 不允许 / 允许但标 PARTIAL | 允许但**不得作为 thesis 唯一支撑** |
| Q5 | Managing Editor 用哪个模型 | 与 writer 同 / 更小更快 | 更小（它只做分类），省成本且降低"过度思考" |
| Q6 | 历史 1,026 条内容版本是否回填 grounding | 不回填 / 抽样回填 | **不回填**；只统计新稿，避免用今天标准改写历史 |

## 23.3 验收总表（v2.0）

| # | 验收项 | 阈值 | 取证 |
|---|---|---|---|
| A1 | 零锚点成稿率 | 0% | `audit_semantic_fidelity.py` |
| A2 | 证据带宽（中位） | ≥30% | 同上 |
| A3 | 断言可归属率 | ≥90% | `grounding.unsupported_ratio` |
| A4 | 修订轮次（中位） | ≤2 | `editorial_runs.attempt` |
| A5 | 单篇成本 | ≤6 元 | `llm_calls` 汇总 |
| A6 | 阶段契约测试 | 100% | CI |
| A7 | 金标机检通过率 | ≥85% | promptfoo |
| A8 | 人工盲评（8 维均分） | ≥4.0 | 评测表 |
| A9 | 仓库临时文件 | 0 | `git ls-files` |
| A10 | 迁移双向可回滚 | 100% | CI |

---

# 附录 A：阶段 / 产物 / 门禁速查

| Stage | task_type | 产物 | Gate | 失败动作 | 上限 |
|---|---|---|---|---|---|
| intake | —（同步） | EditorialBrief | G0 | 422 | — |
| topic_judgment | `score_topics` | TopicDecision | G1 | 回候选池 | — |
| research_plan | `deepen_topic` | ResearchPlan | G2 | 重规划 | 1 |
| evidence | `deepen_topic` | EvidenceDossier | G3 | research_more → ask_human | 2 |
| argument | `deepen_topic` | ArgumentMemo | G4 | replan | 1 |
| editorial_plan | `generate_brief` | OutlineDoc | G5 | 重写 | 1 |
| draft | `write_content` | Draft | G6 | revise | 2 |
| review | `review_content` | ReviewReport | G7 | revise / ask_human | 2 |
| revise | `rewrite_content` | Draft vN | G6+G7 | 回 review | 2 |
| human_approval | —（同步） | Approval | — | 驳回 → revise | — |
| memory_update | `derive_voice` | VoiceUpdate | — | 忽略 | — |

# 附录 B：Writer / Reviewer prompt 骨架

```text
① ROLE
你是 XING 的写作阶段执行者。你只负责把已确定的论点与证据写成正文。
你不决定写什么论点，不新增未经编号证据支持的事实。

② TASK
按 outline 的 N 节写作，总字数 2000–2600。完成判据：
每一节要么引用 [n] 支撑其断言，要么明确写"本节为过渡"。

③ INPUT（按可信级别标注）
[L0 规则] …（固定）
[L4 简报] thesis / 读者状态 / 每节 purpose / 每节 claim
[L3 证据] 本节相关窗口（编号 [1]–[k]）
[L3 反例] 必须回应的 2 条
[L1 声音] 规则 + 3 条 exemplar 片段

④ METHOD
1) 先写每节的"一句话断言"，与 brief 的 claim 对齐；
2) 为每条断言选证据；没有证据的断言降级为推论并明示；
3) 对每条反例，选择"回应"或"承认局限"；
4) 检查每个数字/专名是否出现在所引窗口内。

⑤ OUTPUT
<schema: sections[{heading, body, citations[]}]>
反例（会被拒绝）：含"据统计"但无 [n] 的句子。

⑥ QUALITY
- 锚点密度 ≥2/千字
- 每个 [n] 在 [1]–[k] 内
- 不出现 brief 之外的专名
```

# 附录 C：指标复跑命令

```powershell
# 语义保真基线
.venv\Scripts\python.exe scripts\audit_semantic_fidelity.py --days 120

# 意图路由准确率
.venv\Scripts\python.exe scripts\eval_intent_router.py

# 端到端冒烟
.venv\Scripts\python.exe scripts\smoke_flow.py

# 全量测试
.venv\Scripts\python.exe -m pytest -q

# 静态检查
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\mypy.exe src/xing/editorial src/xing/agents
.venv\Scripts\lint-imports.exe

# 迁移一致性
.venv\Scripts\alembic.exe check
```

---

# 附录 D：为什么不用 LangGraph 编排（追问记录 2026-12-09）

> 这是被问到最多的一条决策，单独记下来，避免每次重新论证。

## D.1 先拆开：LangGraph 实际卖四样东西

| 能力 | 具体是什么 | XING 现状 |
|---|---|---|
| ① 拓扑 DSL | `StateGraph` + 条件边，把"先做 A 再做 B"写成显式图 | 散落在三个 service 的 `create_task(...)` 里（隐式） |
| ② 执行引擎 | Pregel 超步调度，节点在进程内跑 | `tasks` 表 + worker 拉取（已有，且更强） |
| ③ 检查点 | `checkpointer` + `thread_id`，支持断点续跑、时间旅行、`interrupt()` 人工介入 | `tasks` 租约 + `content_versions` 不可变版本（粒度更粗） |
| ④ 观测/Studio | 图可视化、逐节点 trace | `agent_runs` / `llm_calls` / `tool_calls` / `activity_feed` |

**关键判断：XING 缺的是 ①，不是 ②③④。** 而 LangGraph 把四样打包卖，②③④ 在本项目里全是净负担。

## D.2 逐项对照

| 维度 | LangGraph | XING 现有 | 换过去的后果 |
|---|---|---|---|
| 执行模型 | 图在进程内跑完，超步调度 | 任务被 worker 领走、执行、ack | 进程内长跑与"短任务 + 租约"模型冲突；崩溃恢复语义要重写 |
| 持久化 | 自有 checkpoint 表（thread/checkpoint/writes/blob） | `tasks` + `agent_runs` + `content_versions` | 第二套状态；"这篇稿子到哪了"有两个答案 |
| 重试 | 节点级重试 + 从 checkpoint 重放 | `retry_count/max_retries` + `task_retries` 审计 + 租约围栏 | 重放会重跑已付费的节点 → 需给每次调用加幂等键，否则**重复计费** |
| 人工介入 | `interrupt()` 挂起线程，恢复时重放 | `approvals(PENDING)` + 前端轮询 | 审批要跨两个系统；`approvals` 的部分唯一索引失去意义 |
| 多租户 | `thread_id` 由调用方给，无 RLS 概念 | 租户表启用 RLS；API 与带 actor 的 worker 任务走 `NOBYPASSRLS`，队列/无 actor 系统任务仍为 `BYPASSRLS` | checkpoint 表不在 RLS 覆盖内 → 要么绕过隔离，要么 fork 官方 checkpointer |
| 依赖体积 | `langchain-core` 整棵树 | 只有 `langchain-text-splitters` | 供应链面积与升级噪音显著增加 |
| 调试 | Studio（好看） | `agent_runs` 已有结构化 trace | 两套 trace 格式，审计故事分裂 |

## D.3 三个会在本项目**立刻**发生的问题

**① 重复计费。** `agents/runtime.py` 是"先占后花"：`_reserve_cost` 先写 `reserved_cost`，调用完再结算。LangGraph 从 checkpoint 重放节点时，同一个节点可能执行两次；除非每次执行都带幂等键（`llm_calls.replay_key` 目前是可空、未强制），否则第二次会再扣一次预算。这不是理论风险——租约丢失重跑在本项目已经发生过（`planner.py` 的注释里专门留了 40% 预算给重试）。

**② RLS 破口。** 本项目的隔离是靠"每张表都有 `workspace_id` + 策略"实现的，并且 `xing_app` 是 `NOBYPASSRLS`。LangGraph 的 checkpoint 表以 `thread_id` 为键，没有 `workspace_id`。要接进来只有两条路：给官方 checkpointer 打补丁，或者让 worker 用 BYPASSRLS 跑图——后者等于把"跨租户不可见"这条测试（`test_rls_context.py`）作废。

**③ 执行模型错配。** 本项目的 worker 是"领一个任务 → 跑完 → ack"。LangGraph 的图是"一个进程把整张图跑完"。前者天然支持水平扩展与故障接管（租约围栏），后者要求进程长活。要做对，就得引入 LangGraph Platform 或自建它的 server（自带 Redis 队列）——那是**又一套**队列，与 `tasks` 并存。

## D.4 公平地说：它确实比现在强的地方

不能只说缺点，否则这个决策站不住。LangGraph 在这三件事上确实更好：

1. **断点续跑的粒度**。现在的最小恢复单位是一个 task；如果某个 task 内部（比如 12 次分段写作）跑到第 7 段崩了，只能整段重来。LangGraph 能精确到节点。
2. **"从第 4 步换一个角度重来"**。`content_versions` 能回到旧版本，但不能"带着旧状态重新执行后半程"。这对创作工具是真实需求（用户会说"论点保留，结构重排"）。
3. **拓扑的可视化与可评审**。把流程图给用户看，比给他一条任务列表更可信。

但这三点都不是"必须换引擎"才能解决：①可以用"分段任务 + 每段幂等"做到；②可以用 `editorial_runs` 的 `stage` 回退 + 新 `attempt` 做到；③可以由前端把 `editorial_runs` 渲染成图（只读投影）。

## D.5 判断：要的是拓扑 DSL，不是执行引擎

一句话：**LangGraph 是"运行时 + 拓扑 DSL"的捆绑销售；XING 只需要后者。**

而后者在本文里的实现是 `editorial/registry.py`——约 40 行声明式 Python：

```python
STAGES = {"draft": StageSpec(task_type="write_content", produces=("Draft",), gate="G6", next="review"), ...}
```

它给出同样的东西：单一拓扑定义、可 diff、可测试、可渲染成图。代价是零新依赖、零新状态、零新进程。

## D.6 什么情况下我会改口（可量化）

| 触发条件 | 为什么它能推翻结论 |
|---|---|
| 阶段数 > 40 且分支/并行扇出复杂到 `registry` 读不懂 | 手写拓扑的维护成本超过引入框架的成本 |
| 需要节点级断点续跑（单个 stage > 30 分钟且频繁中断） | 现在的 task 粒度恢复代价太高 |
| 团队 ≥3 人且需要共享同一份可执行流程心智模型 | 图的可视化对协作的收益开始超过复杂度成本 |
| 要对外提供"可编排的工作流"（用户自定义流程） | 那时拓扑由用户定义，必须有 DSL 与沙箱 |
| 迁移到需要跨服务 saga 的长流程（>1 天） | 但那时正确答案是 **Temporal**，不是 LangGraph |

**注意最后一条**：LangGraph 不是持久化工作流引擎。如果需求真的是"跑三天、跨多个服务、失败自动补偿"，选 Temporal；如果是"LLM 决定下一步"的对话式 Agent，LangGraph 合适；XING 两者都不是——它是"固定阶段 + 阶段内 LLM"。

## D.7 如果现在就要用，三种不侵入的方式

不必二选一。以下三种用法都不改变运行时：

1. **离线实验**：在 `evals/` 里用 LangGraph 搭一版流程，和现有链路跑同一批金标，比分数。赢了再谈移植。
2. **只读可视化**：把 `editorial_runs` + `stages` 投影成图，用 LangGraph 的渲染或 React Flow 画出来给用户看。执行仍在 `tasks`。
3. **单点能力借用**：只借它的 `interrupt` 语义设计（"挂起 → 人改 → 恢复"），在自己的 `approvals` 上实现，不引入依赖。

## D.8 一句话回答"为什么不用"

> 因为它解决的是"怎么把 Agent 串起来"，而 XING 现在的病是"串起来之后每一跳都在丢证据"。换引擎不会让 reviewer 看见反例，也不会让 creative 链长出证据。**先把门禁建起来，再谈引擎。**

---

## 结尾：这份文档要防止的三件事

1. **防止"再优化一下 prompt"**。提示词已经写到 10 条硬约束，瓶颈在输入与校验。
2. **防止"再加一个 Agent"**。Agent 数量不是质量；阶段之间的门禁才是。
3. **防止"等有了框架再重构"**。框架解决的是编排，不解决证据、断言、编辑判断——这三样只能自己建。

> 一句话总结：**XING 缺的不是更强的 writer，是一份所有阶段都认的"这篇文章现在是什么、还差什么"。**




















