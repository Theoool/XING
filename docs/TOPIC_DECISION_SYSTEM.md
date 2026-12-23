# 选题决策系统（Topic Decision System）v1

> 范围：把「热点 → 派生选题」这条单一入口，扩成 **需求侧 × 资产侧 × 触发侧** 三路进、
> 同一本决策账本出 的选题系统。
>
> 本文先给「为什么这样做」（现状审计 + 方案比较），再给 **v1 落地的数据模型、算法、
> 状态机与评测**。分段：**v1 = 受众问题 + 选题卡账本**（本次已落地）；v2 = 议题归并
> （Issue）与触发匹配；v3 = 叙事决策层；v4 = IP 叙事卡与探索。
>
> 配套阅读：`TOPIC_PIPELINE.md`（选题七环）、`CREATOR_VOICE_ENGINE.md`（文风）、
> `architecture/as-built.md`（现状架构）。

---

## 0. 一句话

**选题不是从热点「派生」出来的，是三条独立供给线在同一个决策账本里汇合出来的。**

```
需求侧（受众在问什么）  ─┐  audience_questions
资产侧（我真懂什么）    ─┼─→  TopicCard（判断 / 为什么是我 / 为什么现在 / 何时过期）
触发侧（现在发生了什么）─┘  StoryGroup（读时归并，不落表）
                                   ↓ 人：选 / 否 / 改
                          NarrativePlan（v3）→ 取证 → 起草 → 审核
```

三条线里只有「触发侧」今天存在（热点 → 线索 → 选题管线）。需求侧、资产侧都缺一个
**可以累计、可以检索、可以回答**的实体。v1 先把这两块补上，并给出一张**唯一的决策对象**。

---

## 1. 现状审计：仓库里已经有什么

| 能力 | 代码位置 | 解决了什么 | 它的边界 |
|---|---|---|---|
| 事件与故事 | `external_events`（`embedding`、`cluster_id`、`source_kind`）；`lead_service.build_groups` | 读时把同一故事的多条事件合进 `StoryGroup`（标题二元组 + 来源计数），**不落表** | 只认标题「几乎一样」；没有「议题」这一层 |
| 线索判定 | `workspace_briefs` → `lead_verdicts` | 把战略/画像编译成判据，判 `tier=topic\|material\|none`，给 `pillar_id / angle / headline / evidence`（原文子串机检） | 键是 `event_id`，装不下「没有事件的问题」；无过期 |
| 排序 | `recommendation_service` | 三路候选投影到 `fit / momentum / confidence` 统一分 → 跨来源去重 → MMR 多样性重排 | 只在一次请求内排序，不是持久决策 |
| 反馈 | `feedback_prior`、`recommendation_events`、`ranking_eval` | Beta(6) 栏目级先验 0.85–1.15；曝光/点击埋点；用真实去向做标签的 P@k / nDCG / MRR | 只到栏目维度；没有探索机制 |
| 选题七环 | `topics` + `opinion_stances` / `topic_stances` + `topics.brief` | 检索 → 立场 → 候选 → 舆论检测 → 打分 → 选定 → 深入 → 写作 → 审核 | 入口只有 seed（`seed_type=direction\|event`）；`brief` 是唯一载体 |
| 资产信号 | `creative_signals`（THEME / POSITION / TENSION / GAP / EVOLUTION / AUDIENCE_PAIN / QUESTION）；`creative_ideas`；`creative_feedback` | 从自己的文章里挖出「自己的矛盾与留白」 | 挂在 `session_id` 上，会话完了就散了；不可跨会话累计 |
| 文风 | `creator_voice_versions`（30 项指纹）+ `style_exemplars` + `style_feedback_events` | 管「怎么说」 | 不管「怎么看」 |

**结论**：事件 → 故事 → 线索 → 候选 → 选题 → 写作 → 审核的主干是通的，质量闸门（立场机检、
原文子串、舆论检测）也都在。缺的是**「选题之前」的那一层**：问题从哪来、池子怎么管、
判断在哪一刻做。

---

## 2. 八处断层（都有代码证据）

| # | 断层 | 证据 | 后果 |
|---|---|---|---|
| F1 | **没有「池」**，只有「一次请求」 | `topics.seed_task_id` 是必填语义，只能由 `expand_topics` 写；`recommend` 每次现算 | 先攒、排序、过期、配比都无从谈起 |
| F2 | **线索是事件的函数** | `lead_verdicts` 唯一键 `(workspace_id, event_id, brief_version, clue_index)` | 表达不了「没有热点时我该写什么」 |
| F3 | **需求侧没有实体** | `AUDIENCE_PAIN` / `QUESTION` 只是 `creative_signals.signal_type` 的一个取值（挂 `session_id`）；`opinion_stances.audience` 是自由文本 | 「受众在问什么」不能累计、不能回答、不能引用 |
| F4 | **没有过期** | `topics` 有 `EXPIRED` 状态，但没有任何代码把过期的候选置过去；`lead_verdicts.status` 五态里也没有过期 | 旧线索一直占着池子，「现在说不说」无法回答 |
| F5 | **判据里没有「判断」** | `GroundedCandidate`（`schemas/expander.py`）有 thesis / angle / audience / why_now / stance_indexes，**没有 counter / boundary / stakes** | schema 不要求评价，模型默认写描述；`reviewer` 也没有「判断句 vs 描述句」这一维 |
| F6 | **叙事没有候选** | `BriefDoc.outline`（`schemas/brief.py`）是单份、由 deepen 产出，写死 `goal / outline / story_beats` | 没有 2–3 个骨架可以挑，多样性无从谈起 |
| F7 | **IP 只有身份和文风** | `ip_profiles`（positioning / differentiation / target_audience / audience_pain）+ `creator_voice_versions` | 没有「立场 / 母题 / 评价姿态」这张叙事卡 |
| F8 | **反馈只到栏目** | `feedback_prior` 只按 `pillar_id` 的采纳率给 0.85–1.15 | 来源类型（demand / asset / trigger）、角度、问题维度都没有回流；也没有探索配额 |

---

## 3. 设计约束（从证据反推）

- **C1 不造第二份真值**：`external_events` 仍是事件的唯一真值。仓库里回退掉
  `event_clusters` 表就是这条原则——簇表会漂移、要合并分裂、要过期清理。
- **C2 可解释**：每个数都能回到字段。说不清来源的分数不写库。
- **C3 可离线评测**：沿用 `ranking_eval`「用真实去向当标签」的口径，不另造金标。
- **C4 长在现有表上**：复用 `topics` / `lead_verdicts` / `workspace_briefs` / `creative_signals`，
  不新建平行系统。
- **C5 增量迁移**：只做加法（CREATE TABLE），滚动升级安全。
- **C6 成本**：LLM 只花在必要处；账本层的计算全部确定性。
- **C7 反固化**：多样性与探索是产品要求，不是加分项。
- **C8 人做最终决定**：系统只出候选和理由，选定是人。

---

## 4. 业界与文献对照（每条都落到一个决定）

| 传统做法 | 一句话 | 本文怎么用 |
|---|---|---|
| TDT / First Story Detection / Story Threading | 单遍增量 + 阈值，把同事件的报道串成一条线 | `Story` 读时归并（已有 `StoryGroup`），**不落簇表**；升级时只把标题二元组换成混合归并（embedding + 实体 + 时间窗） |
| Voice of Customer / Question Mining | 从评论、搜索词、问答里抽「问题句」 | `audience_questions` 独立成表：高频问题浮上来，可被回答 |
| Topic Cluster / Content Gap / Editorial Calendar | 支柱 + 簇；缺口；排期 | 「配比」不做硬配额，做**组合平衡体检**（`/topic-ledger/health`） |
| MMR（Carbonell & Goldstein 1998）、DPP、Thompson Sampling | 召回之后重排多样性；少量探索 | 已在 `recommendation_service` 用 MMR；探索配额放 v4 |
| Pairwise 偏好 vs 绝对打分；LLM-as-judge 要人工校准 | 不打「7.2 分」 | v1 不产生模型分；`score` 列先留空，v2 用离线评测过了再填 |
| Plan-then-Write / story grammar | 先写提纲再写正文，结构更多样 | 叙事决策层（v3）作为独立步骤，`NarrativePlan` 写回 `topics.brief.narrative` |
| Authorship attribution（句长分布、功能词） | 作者身份的可测量特征 | 已有 `creator_voice_versions`（30 项指纹），不用再造 |
| LLM 输出多样性坍缩 | 对齐后的模型倾向于「安全平均」 | 多样性配额写进 schema（v3），不靠 prompt 自觉 |

---

## 5. 方案空间：五个候选

| 方案 | 一句话 | 解决需求侧？ | 新表 | 复杂度 | 主要问题 | 结论 |
|---|---|---|---|---|---|---|
| A 簇表 + 池表 | 先聚类落 `topic_clusters`，再落 `topic_pool` | 部分 | 3–4 | 中 | 簇会漂移、合并、分裂；和 `external_events` 形成两份真值；**最容易做成第二个热点列表** | ✘ 不采用 |
| **B 读时归并 + 决策账本** | 簇不落表；只持久化「决策」：`audience_questions` + `topic_cards` | ✔ | 2 | 中 | 需要纪律：什么时候写卡、什么时候过期，要有规则 | ✔ **采用** |
| C 只扩 `lead_verdicts` | 给 `lead_verdicts` 补字段和状态，当池子用 | ✘ | 0 | 低 | 唯一键锁死在 `event_id` 上，装不下「受众问题」 | 保留为触发侧，不改造 |
| D 知识图谱 | `issue / question / event / pillar` 边表 | 部分 | 多 | 高 | 维护成本 > 当前收益 | 放 v2 的 Issue 层局部吸收 |
| E learning-to-rank / bandit | 用反馈学排序 | ✘ | 1 | 中 | 冷启动没样本；样本不够时学的是噪声 | 放 v4，只做「探索配额」 |

**选 B**：以「决策账本」为主脊，触发侧继续走既有的 `lead_verdicts`（方案 C 的现成能力），
「议题」只在 v2 作为 `question × 争点` 的轻量视图出现（方案 D 的最小可用版本）。

---

## 6. 选定架构

### 6.1 对象

| 对象 | 是否落表 | 说明 |
|---|---|---|
| Signal 信号 | 已有表 | `external_events` / `creative_signals` / `audience_questions` |
| Story 故事线 | **不落表** | 读时由 `lead_service.build_groups` 归并（v2 升级为混合归并） |
| Issue 议题 | v2 | 「问题 × 争点 × 立场分布」。v1 用 `topic_cards.question_id` 指向问题，等价于**轻度 Issue** |
| **TopicCard 选题卡** | **落表（v1）** | **唯一持久化的决策对象**：判断 + 为什么是我 + 为什么现在 + 何时过期 |
| NarrativePlan 叙事骨架 | v3 | 落 `topics.brief.narrative` |
| IP 叙事卡 | v4 | `ip_narrative_versions`（照抄 `ip_profile_versions` 的不可变版本模式） |

### 6.2 三路供给（v1 都进 `topic_cards`）

1. **需求侧 DEMAND**：`audience_questions` → 卡。常青，`expires_at = NULL`。
2. **资产侧 ASSET**：`creative_signals` / `ip_content_pillars` → 卡。常青，`expires_at = NULL`。
3. **触发侧 TRIGGER**：`lead_verdicts`（tier=topic）→ 卡。有时效，默认 `created_at + 72h`。

三路产出的卡**同一个 schema**，靠 `origin` + `origin_ref` 还原来源；`dedupe_key` 唯一索引保证
「同一个问题/同一条判定」不会长出两张卡（重试、重复点击都幂等）。

### 6.3 状态机

```
SUGGESTED ──→ SHORTLISTED ──→ SELECTED   （只经 promote：建 expand_topics 任务，写 expand_task_id）
    │              │   ↑
    ├──────────────┴───┘（SHORTLISTED 可退回 SUGGESTED）
    ├──→ SPIKED        （放弃，必须给原因）
    └──→ EXPIRED       （过期自动沉底；可复活为 SUGGESTED）
```

- `ACTIVE = {SUGGESTED, SHORTLISTED}`：可以被选择，也会被过期扫描。
- `SELECTED` / `SPIKED` 是终态：一旦定了，不再被自动流程改动。
- `SPIKED` 必须带 `spike_reason`（进决策账本，未来做偏好先验的负样本）。
- `EXPIRED` 不删除，只是沉底——**过期本身就是「时机不对」的负样本**。

### 6.4 过期

| origin | 默认 `expires_at` | 理由 |
|---|---|---|
| TRIGGER | 创建 + 72h | 热点 72 小时后大概率已经过时；仍想写就手动复活 |
| DEMAND | NULL | 常青：受众问题不会过期 |
| ASSET | NULL | 母题/立场不会过期 |

读路径（列表/详情/健康度）先做一次 `expire_due`：`ACTIVE` 且 `expires_at <= now()` → `EXPIRED`。
扫描按 `(workspace_id, expires_at)` 索引走。

### 6.5 健康度（组合平衡，替代硬配额）

窗口 = 最近 30 天创建的卡：

```
total              窗口内卡数
hot_dependency     TRIGGER / total
evergreen_share    (DEMAND + ASSET) / total
pending            ACTIVE 数
oldest_pending_days
overdue            ACTIVE 且已过 expires_at 的数
spike_rate         SPIKED / (SELECTED + SPIKED)
```

告警（可解释、可断言）：

| 代码 | 触发条件 | 人话 |
|---|---|---|
| `HOT_DEPENDENCY` | total ≥ 5 且 hot_dependency ≥ 0.7 | 最近太依赖热点了 |
| `NO_EVERGREEN` | total ≥ 5 且 evergreen_share = 0 | 一条常青卡都没有 |
| `BACKLOG` | pending ≥ 20 或 oldest_pending_days ≥ 14 | 池子堆住了 |
| `EXPIRY_OVERDUE` | overdue > 0 | 有过期未清 |

**不做硬配额**（「热点 20–30%」那种）：硬配额会逼着池子填垃圾。只体检、只提示。

### 6.6 排序

v1 不做模型分：`score` 列留空，`score_reason` 留空。默认顺序 = 状态权重
（`SUGGESTED` → `SHORTLISTED` → 其余）→ `expires_at` 有值且最快到期在前（NULL 最后）→ `created_at DESC`。
v2 再往 `score / score_reason` 里写打分，且必须先过离线评测。

### 6.7 与 IP 卡、叙事层的接口（后续）

- **v3 叙事骨架**：`topics.brief.narrative = { skeletons: [...], chosen_id }`；
  骨架字段：`opening_type / sections[{function, evidence_ids}] / perspective / closing /
  ip_fit / novelty`。多样性配额写进 schema：1 常规 + 1 跨结构 + 1 探索。
- **v4 IP 叙事卡**：`ip_narrative_versions`，每字段带 `confidence + evidence_refs`，
  双卡（现状 + 目标）。它是 `topic_cards` 的判据之一、叙事骨架的硬约束。
- **组合**：`card.question_id → audience_question` 是「我回答谁的什么问题」；
  `card.pillar_id → workspace_briefs.pillars[].id` 是「这属于我哪个栏目」。

---

## 7. 数据模型（v1 DDL，迁移 `0111_topic_ledger`）

```sql
CREATE TABLE audience_questions (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    question        text NOT NULL,
    question_key    text NOT NULL,          -- 归一化后的去重键
    audience        text,                    -- 谁在问（可选）
    source          text NOT NULL DEFAULT 'MANUAL', -- MANUAL/COMMENT/DM/SEARCH/SIGNAL/DISCUSSION/OTHER
    source_ref      jsonb NOT NULL DEFAULT '{}'::jsonb,
    frequency       integer NOT NULL DEFAULT 1,     -- 被问次数
    status          text NOT NULL DEFAULT 'OPEN',   -- OPEN/ANSWERED/ARCHIVED
    first_asked_at  timestamptz NOT NULL DEFAULT now(),
    last_asked_at   timestamptz NOT NULL DEFAULT now(),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT audience_questions_frequency_check CHECK (frequency >= 1)
);
CREATE UNIQUE INDEX audience_questions_key ON audience_questions (workspace_id, question_key);
CREATE INDEX idx_audience_questions_status ON audience_questions (workspace_id, status, last_asked_at DESC);

CREATE TABLE topic_cards (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    origin          text NOT NULL,           -- DEMAND / ASSET / TRIGGER
    dedupe_key      text NOT NULL,           -- 同一来源对象的幂等键
    origin_ref      jsonb NOT NULL DEFAULT '{}'::jsonb,
    question_id     uuid REFERENCES audience_questions(id) ON DELETE SET NULL,
    pillar_id       text,
    title           text NOT NULL,
    judgment        text NOT NULL,           -- 一句可被反驳的判断（不是「XX 事件分析」）
    counter         text,                    -- 反方 / 最常见误读
    boundary        text,                    -- 什么条件下不成立
    stakes          text,                    -- 对读者意味着什么
    audience        text,
    why_me          text,
    why_now         text,
    evidence_need   jsonb NOT NULL DEFAULT '[]'::jsonb,
    status          text NOT NULL DEFAULT 'SUGGESTED',
    spike_reason    text,
    expires_at      timestamptz,
    score           numeric(6,4),
    score_reason    jsonb NOT NULL DEFAULT '{}'::jsonb,
    expand_task_id  uuid,                    -- promote 时创建的 expand_topics 任务
    decided_at      timestamptz,
    created_by      uuid,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT topic_cards_origin_check  CHECK (origin IN ('DEMAND','ASSET','TRIGGER')),
    CONSTRAINT topic_cards_status_check  CHECK (status IN ('SUGGESTED','SHORTLISTED','SELECTED','SPIKED','EXPIRED','ARCHIVED')),
    CONSTRAINT topic_cards_dedupe_key UNIQUE (workspace_id, dedupe_key)
);
CREATE INDEX idx_topic_cards_status     ON topic_cards (workspace_id, status);
CREATE INDEX idx_topic_cards_origin     ON topic_cards (workspace_id, origin);
CREATE INDEX idx_topic_cards_expires_at ON topic_cards (workspace_id, expires_at) WHERE expires_at IS NOT NULL;
CREATE INDEX idx_topic_cards_question   ON topic_cards (workspace_id, question_id) WHERE question_id IS NOT NULL;
```

**RLS**（每张表四条，和全库一致）：`*_workspace_policy`（成员可见可写）、
`*_worker_scoped_access`（`xing_worker_scoped` + 当前租户）、`*_write_guard`（RESTRICTIVE，
`app.can_write(workspace_id)`）、`*_delete_guard`（RESTRICTIVE FOR DELETE）。另给
`xing_app / xing_worker / xing_worker_scoped` 授 S/I/U/D。

---

## 8. API（`/api/v1/workspaces/{workspace_id}/topic-ledger`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/questions` | 受众问题列表（按频率、最近被问） |
| POST | `/questions` | 录一个问题：同 `question_key` 已存在 → `frequency + 1` |
| PATCH | `/questions/{id}` | OPEN → ANSWERED / ARCHIVED |
| GET | `/cards` | 选题卡列表（status / origin 过滤；先做过期扫描） |
| POST | `/cards` | 建卡（DEMAND / ASSET / TRIGGER；按 `dedupe_key` 幂等） |
| GET | `/cards/{id}` | 卡详情 |
| PATCH | `/cards/{id}` | 状态流转（SHORTLISTED / SPIKED / SUGGESTED / EXPIRED） |
| POST | `/cards/{id}/promote` | 选定并举进七环：建 `expand_topics` 任务（`dedup_key=topic-card:{id}`），回写 `expand_task_id` |
| GET | `/health` | 组合平衡体检 |

写权限沿用 `TopicWrite`（`topic:write`），读用 `WorkspaceDb` 的成员校验。

**桌面端**：`/topics/ledger`（`desktop/src/views/TopicLedgerView.vue`）—— 三个标签
「选题卡 / 受众问题 / 内容缺口」+ 顶部组合体检条；选题台右上角的「选题账本」按钮进入。
作者详情页（`/authors/:id`）底部是「评论采集」面板（采集评论 / 从评论抽受众问题 /
「我的号」开关）。

---

## 9. 评测

| 指标 | 定义 | 来自 |
|---|---|---|
| 采纳率 | (SELECTED + SPIKED) 之外的流转中，SELECTED 占比 | `topic_cards.status` |
| 热点依赖度 | TRIGGER / 窗口内总卡数 | 同上 |
| 常青占比 | (DEMAND + ASSET) / 窗口内总卡数 | 同上 |
| 周转时长 | `decided_at - created_at` 的中位数 | 同上 |
| 过期率 | EXPIRED / 窗口内总卡数 | 同上 |
| 一次采纳率 | 选定后不经改写直接发布的占比 | `topics` → `contents`（既有口径） |

**离线**：沿用 `ranking_eval` 的「真实去向当标签」口径（TOPIC=3 / RESEARCHING=2 / SAVED=1 /
IGNORED=0），v1 把口径从 `lead_verdicts.status` 扩到 `topic_cards.status`。
**反固化**（v3 起）：开场类型熵、骨架复用率、母题重复率、探索配额占比。

---

## 10. 分阶段

| 阶段 | 内容 | 状态 |
|---|---|---|
| **v1** | `audience_questions` + `topic_cards` 两表；模型、service、API；状态机 / 过期 / 健康度；迁移与 RLS；单测与 API 流程测试 | **本次落地** |
| v1.1 | 触发侧 feeder：`lead_verdicts(tier=topic, status=NEW)` → `topic_cards(origin=TRIGGER)`；资产侧 feeder：`creative_signals` → `topic_cards(origin=ASSET)` | 待做 |
| v2 | Issue（问题 × 争点 × 立场分布）；Story 混合归并（embedding + 实体 + 时间窗）；`score` 与 `score_reason`；`ranking_eval` 扩到账本 | 待做 |
| **v3** | 叙事决策层：`topics.brief.narrative` 的 2–3 个叙事骨架（opening_type / sections / perspective / closing）+ opening_type 去重 + 写稿前必读；`/topics/{id}/narrative` GET/plan/choose | **已落地（2026-12-24）** |
| **v4** | `ip_narrative_versions`（迁移 0116，版本化 IP 叙事卡：母题 / 立场 / 评价姿态 / 冲突 / 证据偏好 / 禁用）+ `/ip-narrative` GET/POST；叙事规划自动带上当前卡 | **已落地（2026-12-24）** |
| v4 余项 | 探索配额（Thompson）、固化体检、`GroundedCandidate` 的 `counter / boundary / stakes` 进 schema | 待做 |
| **v5** | 系列（`topic_series`）+ 排期（`scheduled_for` / `/calendar`）+ 反馈回流（`/feedback`：已发布卡 → 系列 / 来源 / 栏目的有界系数） | **已落地（2026-12-24）** |

---

## 11. 风险与反模式

| 风险 | 处理 |
|---|---|
| 池子变成第二个收件箱 | 只有 ACTIVE 能留在前面；过期自动沉底；体检报 backlog |
| 卡片是「空泛的正确废话」 | `judgment` 必填且要求可被反驳；`counter / boundary` 在 v3 进 schema |
| 需求侧冷启动没数据 | 三条入口：手填（最常见）、资产信号（已有 `AUDIENCE_PAIN/QUESTION`）、评论/私信导入 |
| 过期把人真正想写的卡弄丢 | EXPIRED 可复活为 SUGGESTED，不删除 |
| 又造一套平行事件表 | 不建簇表；`Story` 仍读时归并；`external_events` 仍是唯一真值 |
| 模型分虚高 | v1 不写 `score`；v2 打分必须先过离线评测，且写 `score_reason` 可解释 |

---

## 附录 A：v2 的 Story 归并算法（把标题二元组升级成混合归并）

现状 `lead_service.build_groups` 只用标题 bigram 的 Jaccard，代价是「同一件事换了措辞」
判不出来。v2 的候选信号与合并规则（**读时做、不落表**，仍是 `StoryGroup`）：

| 信号 | 定义 | 量纲 |
|---|---|---|
| `S` 语义相似度 | `external_events.embedding` 的余弦（已 1024 维 / HNSW，0086） | 0–1 |
| `J` 标题相似度 | 去停用词后的字符 bigram Jaccard（现有实现） | 0–1 |
| `E` 实体重叠 | 标题里的书名号 / 引号词 / 大写词 / jieba 词性为 nr·nt·nz 的词集合交集大小 | 0–n |
| `Δt` 时间差 | `min(|published_at|)` 的差 | 小时 |
| `U` URL 同一 | 归一化 canonical URL（去 utm/分享参数）相同 | bool |

```
merge    = 0.45*S + 0.30*J + 0.25*min(E, 3)/3
same     = U  OR  merge >= 0.62  OR  (S >= 0.82)  OR  (J >= 0.35 AND S >= 0.65)
window   = 热点线 48h；长尾线 7d（与 lead_service.resolve_window_hours 同源）
```

* **单遍、有界**：按 `published_at` 排序扫描，新事件只跟「活跃 story 的中心向量」比（每窗口
  最多 200 个中心）；中心向量 = 成员 embedding 的均值。
* **权重不是拍的**：阈值用 `ranking_eval` 的口径（用户去向作标签）在人工标的 200 对
  「同事件 / 不同事件」上扫一遍，取 F1 最高点；本文给的是起点不是圣旨。
* **合并理由外显**：每次 merge 记 `reason ∈ {URL, SEMANTIC, TITLE, ENTITY}` 和数值，
  与 `lead_service` 的 `evidence` 子串机检同一原则——结论要能回到证据。
* **不落簇表**：Story 仍只在 ID 层面被引用（保存/选定时把成员 event_id 快照进卡）。

## 附录 B：v3 叙事骨架的 schema（写进 `topics.brief.narrative`）

```jsonc
{
  "skeletons": [
    {
      "id": "s1",
      "opening_type": "SCENE",             // SCENE | JUDGMENT | QUESTION | DATA | STORY | CONTRAST
      "sections": [
        {"function": "HOOK",     "purpose": "…", "evidence_ids": []},
        {"function": "CLAIM",    "purpose": "…", "evidence_ids": ["e1"]},
        {"function": "COUNTER",  "purpose": "…", "evidence_ids": ["e2"]},
        {"function": "BOUNDARY", "purpose": "…", "evidence_ids": []},
        {"function": "CLOSING",  "purpose": "…", "evidence_ids": []}
      ],
      "perspective": "I",                  // I | WE | YOU | THIRD
      "ip_fit": 0.81,                      // 由 IP 叙事卡字段规则算出（v4）
      "novelty": 0.74,                     // 1 - 与最近 20 篇骨架的最大相似度
      "score": 0.78
    }
  ],
  "chosen_id": "s1"
}
```

* **多样性配额（写死在 schema 校验里）**：3 个骨架 = 1 常规 + 1 跨结构 + 1 探索；
  `opening_type` 不得与最近 3 篇成稿相同。
* **可度量**：`style/shape.py` 已能判首段功能（QUESTION / DATA / SCENE / JUDGMENT / OTHER），
  直接拿它算「开场类型熵 / 骨架复用率」，不需要新埋点。
* **先不加表**：写 `topics.brief.narrative`（JSONB），稳定后再谈独立表。

## 附录 C：v4 的 IP 叙事卡字段（`ip_narrative_versions`）

| 字段 | 取值 | 层 |
|---|---|---|
| `motifs[]` | 稳定母题（3–5 个） | STABLE |
| `positions[]` | 反常识立场 / 价值观 | STABLE |
| `evaluation_posture` | 裁判 / 同行 / 教练 / 观察者 | STABLE |
| `conflict_types[]` | 行业误区 vs 真相 / 踩坑复盘 / 案例 vs 方法 … | STABLE |
| `evidence_pref[]` | 亲历 / 数据 / 对话 / 失败复盘 | STABLE |
| `opening_pref[]` / `structure_pref[]` / `rhythm_pref` | 开场 / 结构 / 节奏 | VARIABLE |
| `forbidden[]` | 不装专家 / 不贩卖焦虑 / 不编案例 | FORBIDDEN |

* 每字段带 `confidence + evidence_refs`（段落 id）；照抄 `ip_profile_versions` 的不可变版本模式。
* **双卡**：现状卡 + 目标卡；叙事层在两者之间插值（只把 STABLE 当硬约束）。
* 它同时是 `topic_cards` 的判据之一（`why_me` 的来源）与叙事骨架的排序偏好。

## 附录 D：v2 的选题卡打分公式（先写理由再写数）

```
score = fit * timing * evidence * novelty
fit      = 0.35*pillar_match + 0.25*question_match + 0.20*ip_motif_match + 0.20*audience_match
timing   = 常青卡 1.0；TRIGGER 卡 exp(-Δt / T)，T = 72h（半衰 ~50h）
evidence = 0.5*min(stance_count,3)/3 + 0.3*min(material_count,5)/5 + 0.2*quote_verified
novelty  = 1 - max_similarity(最近 20 篇已发标题)
```

* 四项全部落在 `score_reason`（每项一个 0–1 数与一句理由）——**不允许只写一个总分**。
* 任何权重改动先过 `ranking_eval`（P@k / nDCG / MRR，标签 = 用户真实去向），
  没有评测证据不许动权重。
* 探索：对「栏目 × 来源」这个臂做 ε 配额（如 5–10%），只影响重排、不写进 score。

---

## 11. v3 / v4 落地记录（2026-12-24）

### 11.1 叙事决策层（v3）—— 写稿前先定「怎么讲」

| 件 | 落点 |
|---|---|
| schema | `xing/schemas/narrative.py`：`PlannedSection` / `PlannedSkeleton` / `NarrativeDraft`（模型输出）/ `NarrativeSkeleton` / `NarrativePlan`（落库） |
| prompt | `xing/prompts/narrative.py`（`xing/narrative-plan` v1）：3 个 opening_type 各不相同的骨架（常规 / 跨结构 / 探索），只写结构不写正文 |
| service | `services/narrative_service.py`：`plan_narrative`（`direct.call_structured` → `normalize_plan`：opening_type 去重 + `s1..sN` 编号 + 默认选第一个）→ 写 `topics.brief["narrative"]`；`choose_skeleton`、`get_plan`、`ensure_plan`、`render_skeleton_text`、`build_prompt_text` |
| 写稿接线 | `worker/graph_writer_support._load_narrative`（带 `topic_id` 的写任务：读骨架，没有就现规划；失败降级空串）+ `_build_prompt(..., narrative=...)` 把「叙事骨架」段拼进 writer prompt |
| API | `GET /topics/{id}/narrative`、`POST /topics/{id}/narrative/plan`、`POST /topics/{id}/narrative/choose` |
| 测试 | `tests/test_narrative_plan.py`（6 条） |

### 11.2 IP 叙事卡（v4）—— 「我怎么看」的版本化快照

| 件 | 落点 |
|---|---|
| 迁移 `0116_ip_narrative` | `ip_narrative_versions`（`card` JSONB：motifs / positions / evaluation_posture / conflict_types / evidence_pref / opening_pref / structure_pref / rhythm_pref / forbidden；`version_number` 递增，最新一版 = 当前卡；RLS 四条） |
| 模型 / schema | `models/ip_narrative.py`、`schemas/ip_narrative.py`（`IpNarrativeCard` / `IpNarrativeVersionCreate` / `IpNarrativeVersionOut`） |
| service | `services/ip_narrative_service.py`：`get_current` / `add_version`（锁 workspace 行取 max+1）/ `to_out` |
| API | `GET /workspaces/{ws}/ip-narrative`、`POST /workspaces/{ws}/ip-narrative`（`ProfileWrite`） |
| 接线 | `narrative_service.plan_narrative` 自动取当前 IP 叙事卡 → `build_prompt_text(ip_card=...)`（母题 / 立场 / 评价姿态 / 冲突 / 禁用 进叙事规划 prompt） |
| 测试 | `tests/test_narrative_plan.py` 的 `test_ip_narrative_api_versions` 等 |


---

## 12. v5 落地记录：系列 + 排期 + 反馈回流（2026-12-24）

> 第三块：光有「一张卡 → 一篇稿」的决策还不够——个人 IP 要持续运营，需要
> 「一个栏目 → 一串稿 → 发出去之后怎么样」的回路。

### 12.1 系列（`topic_series`）—— 长期栏目

| 件 | 落点 |
|---|---|
| 迁移 `0117_topic_series` | `topic_series`（name / description / pillar_id / status / cadence_per_week；`(workspace_id, name)` 唯一；RLS 四条）+ `topic_cards.series_id`（FK SET NULL）+ `topic_cards.scheduled_for`（date）+ 两个部分索引 |
| 模型 / schema | `models/topic_ledger.py` 的 `TopicSeries`；`schemas/topic_series.py` |
| service | `services/topic_series_service.py`：`list_series` / `create_series` / `update_series` / `get_series`（带卡数统计：总 / 待处理 / 已排期 / 已选定） |
| API | `GET/POST /topic-ledger/series`、`GET/PATCH /topic-ledger/series/{id}`；`POST /topic-ledger/cards` 与 `GET /topic-ledger/cards?series_id=` 也接上了 series |

* **系列不是标签**：它声明「这一栏长期替谁解决什么问题、一周几篇」。`cadence_per_week = 0` = 不定量。
* **同名 409** `SERIES_NAME_TAKEN`；状态 `ACTIVE / PAUSED / ARCHIVED`（归档不删卡：卡还在，只是系列不再活跃）。
* **不挂问题**：`audience_questions` 仍是全局需求侧；「问题 → 系列」这件事发生在建卡时（卡上同时有 `question_id` 与 `series_id`）。

### 12.2 排期日历（`scheduled_for` + `/calendar`）

| 件 | 落点 |
|---|---|
| 纯规则 | `xing/topics/schedule.py`：`calendar_days`（≤62 天）/ `default_range`（今天起两周）/ `UNSCHEDULED_STATUSES` |
| service | `topic_series_service.set_card_plan`（`PUT /cards/{id}/plan` 全量替换 `series_id` + `scheduled_for`）、`calendar`（按天分组 + 待排期） |
| API | `PUT /topic-ledger/cards/{id}/plan`、`GET /topic-ledger/calendar?start=&end=` |

* 排期**不改状态**：入选 → 选定仍走账本状态机（`SELECTED` 只能 `promote`），排期只是给卡加一个日子。
* 日历里的「当天」= `scheduled_for`；`SPIKED / EXPIRED / ARCHIVED` 不出现在日历上（也不进待排期）。
* 待排期 = `SHORTLISTED / SELECTED` 且 `scheduled_for IS NULL`：已经决定要写、但还没定哪天发。
* 单次最多 62 天（`CALENDAR_RANGE_INVALID` 422），默认今天起两周。

### 12.3 反馈回流（`GET /topic-ledger/feedback`，不落表）

链路：`topic_cards.expand_task_id → topics.seed_task_id → contents.topic_id → productions.content_id → publications.production_id → performance_snapshots`。

| 件 | 落点 |
|---|---|
| 纯规则 | `xing/topics/feedback.py`：`bucket_rank`（7D → 30D → 24H → 6H → 1H）/ `performance_score`（互动率优先，完读率兜底）/ `percentile_ranks`（并列取平均秩，单样本 = 0.5）/ `shrunk_outcome`（Beta 先验 0.5、强度 6）/ `factor_for`（0.85–1.15） |
| service | `services/topic_feedback_service.py`：一次链路取数 → 每卡合并 → 分位 → 按系列 / 来源 / 栏目分组给系数 |
| API | `GET /topic-ledger/feedback?window_days=90` → 卡表现 + `by_series` / `by_origin` / `by_pillar` |
| 测试 | `tests/test_topic_series.py`（11 条）、`tests/test_topic_feedback.py`（9 条） |

* **每条发布只取一个桶**（最成熟的那个），不把 1H 和 7D 相加；同卡多篇发布先合并再比。
* **只跟自己的卡比**：表现分是分位而不是绝对播放量，账号大小不影响。
* **有界系数**：`factor = 0.85 + 0.30 × 收缩分位`——无样本 = 1.0，一篇爆款只能把系数推到 ~1.02。
  系数用于「同档候选之间的微调」，不是「下一张必火」的预测。
* **读时聚合、不落表**：样本量小；缓存只会让「刚发的稿没进反馈」变成新的困惑。

### 12.4 桌面端

* `desktop/src/api/topic-ledger.ts`：系列 / 排期 / 日历 / 反馈的类型与调用（全部带 demo 样例）。
* `TopicLedgerView.vue` 新增三个 tab：**排期**（`LedgerPlanTab.vue`：周视图 + 待排期 + 选日期排期 / 取消排期）、**系列**（`LedgerSeriesTab.vue`：建 / 暂停 / 恢复 / 归档 + 卡数统计）、**反馈回流**（`LedgerFeedbackTab.vue`：窗口切换 + 三组分位与系数 + 已发布卡列表）。
* `LedgerCardsTab.vue`：新建选题卡时可选「挂到系列」；行内显示所属系列。
