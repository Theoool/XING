# PRD 评审记录：XING 内容资产工作台 v0.1

| 项 | 内容 |
|---|---|
| 评审对象 | `PRD v0.1`（XING Content Asset Workspace，2026-12-02 提交） |
| 评审范围 | 产品定义、范围、数据模型、与现有代码的可行性 |
| 评审基准 | 代码事实来自 `D:\2026\XING` 当前分支，行号可逐条核对 |
| 评审结论 | **方向成立，范围不成立，地基未验证** |
| 处理建议 | 不直接进入开发；先降范围至 4 项、补假设验证、修正 4 处与代码的偏差 |

**标注约定**

- 【事实】可在代码/迁移中直接核对，附 `文件:行号`
- 【判定】评审人的判断，有理由，但非客观事实
- 【待验证】需要真实用户或数据才能确认

---

## 0. 结论摘要

这份 PRD 有三个真正的优点和一个结构性缺陷。

优点是：**北极星指标选对了**（资产复用而非生成量）、**"对话即生产、生成即资产"是真实差异点**、**非目标写得足够狠**。
结构缺陷是：**它把三层未经验证的假设，排版成了"目标用户的描述"**，并在此基础上排出了 4–6 周的 P0。

更麻烦的是另一类问题：PRD 有四处对现状的描述与代码不符。不是笔误——前三处会导致**重复建设**（检索层、内容原子、会话语义），而重复建设恰好在最贵的地方；第四处（审批降级）同时高估和低估了工作量：以为要先拆守卫，其实不用；但删状态时会连带两条触发器失效，这一层它没看到。

---

## 1. 该买帐的部分

### 1.1 北极星指标的方向【判定：正确】

从"生成文章数"改成"资产被引用/复用数"，这是一次正确的换轴。生成量是供给侧指标，会奖励"多产废话"；复用率是需求侧指标，只有资产真的有用才会涨。

而且这个方向与现有代码的设计意图一致：`knowledge_items.confirmed_by_user` 的注释写着"只有人能把它升成事实，worker 里没有任何一行代码会置 true"（`src/xing/models/knowledge.py:135`）。你们早就在做"资产要被人认过才算数"这件事，PRD 只是把它提升为产品主线。

### 1.2 "对话即生产、生成即资产"是唯一真差异点【判定：正确】

做 RAG 知识库的产品不做生成，做内容生成的产品不沉淀资产。这条闭环（对话产出可一键落为资产，且自动带上引用来源）市面上的确有空白。

它还有一个隐性好处：**解决了"生成的内容是消耗品"这个问题**。现有系统里 `contents` 与 `conversations` 是弱关联（`conversation.content_id` 可为空，`src/xing/models/conversation.py:73`），对话过程本身不产生可复用物。把对话结果资产化，等于把"思考过程"也变成库存。

### 1.3 非目标的写法值得保留【判定：正确】

§2.2 明确砍掉发布、运营、绩效、计费、外部平台集成。评审会上最容易失守的就是这一节，它守住了。特别是不做"通用 Agent 平台"这一条——这是克制。

### 1.4 §8.5 那句"不把引用存在说成事实正确"【判定：水平高】

大多数 RAG 产品死在这句话上：给了引用就等于给了可信度背书，而引用只证明"这句话在原文里出现过"，不证明"这句话是对的"。PRD 主动区分了这两件事，这比多数同类文档清醒。

---

## 2. 阻断级问题

三条。任何一条不解决，不建议进入开发。

### B-01｜整份 PRD 押在三个未验证的假设上，却写成了事实

**位置**：§3.1 目标用户、§3.2 核心场景

§3.1 写"第一优先：有 50+ 篇存量内容的知识型创作者"，§3.2 把九个场景写成了既成事实。但这实际上是三层假设叠加：

| 层 | 内容 | 状态 | 说明 |
|---|---|---|---|
| L1 | 目标用户有 50+ 篇存量内容 | 【待验证】 | 可能成立，但对"顾问/分析师"要确认存量是否在自己手上（很多在客户那里，不能导入） |
| L2 | 他们**愿意**把这些内容导进来 | 【待验证·最脆弱】 | 见下方冷启动死结 |
| L3 | 导完之后会来问"我以前对 X 怎么看" | 【待验证·可能极低频】 | 见下方场景入口错配 |

**L2 的冷启动死结**【判定】：

导入 50 篇公众号文章（有反爬，需手动复制粘贴）实测量级是 2–4 小时的脏活。而这项投入的**回报在导入完成前完全不可见**——价值在墙后面，付费在墙前面。

PRD 没有设计任何"先给一点甜头"的路径。例如：导入 3 篇就能回答一个只有这 3 篇才知道答案的问题，让用户在 5 分钟内看见价值，再决定要不要导剩下的 47 篇。这是产品设计问题，不是工程问题，但它是决定 L2 成立与否的关键。

**L3 的场景入口错配**【判定】：

"我以前对 X 怎么看"这个问法，现实中有个更便宜的替代品：人对自己的东西记忆很好；真要找，公众号后台搜标题、微信搜一搜就够。

【判定】真实高频的痛点更可能是：**"写新东西的时候，找不齐该引用的旧材料"**。

这两个场景的入口完全不同：

| 场景 | 自然入口 | PRD 给的入口 |
|---|---|---|
| 事后找旧内容 | 独立搜索框 | §4.1 一级导航"对话" |
| 写新内容时找材料 | 写作台侧栏 | 无（写作台未出现在 8 个导航里） |

**如果 L3 的真实形态是后者，那"对话"作为一级导航就是错的，而且会连带错一整层信息架构。** 这是一个可以用一周时间验证、却会决定三个月工作量的分歧点。PRD 全篇没有提。

**处理建议**：新增一节《待验证假设》，把 L1/L2/L3 显式降级为假设，各给一条验证方式。最小验证成本：找 3 位真实创作者，让每人导入 5 篇，观察他导入完成后问的第一句话是什么。不改一行代码。

### B-02｜四处"待建"其实已建成，会造成重复建设

这是本文档最需要被看到的一节。PRD 作者显然读过代码（"35 张表"这个数是对的，实测 `grep __tablename__` 去重后为 35），但下面四处描述的现状与代码不符。

#### B-02-1｜统一检索层已经是成品，不是待建项

**PRD 位置**：§13.3（新增 `content_chunks`）、§13.4（建统一检索层，支持"向量 + 全文 + 元数据过滤 + RRF 融合"）

**代码事实**【事实】：

- `src/xing/retrieval/service.py:58` 起是一条 SQL，`vec_cand`（`:60`）与 `fts_cand`（`:75`）两个 CTE，在 SQL 内部完成 RRF 融合（`:93`、`:98` 两处 `1.0 / (:rrf_k + row_number() ...)`），最后 `JOIN knowledge_chunks`（`:114`）回表。
- `POOL = 40`（`:50`）、`EF_SEARCH = 100`（`:53`）、`DEFAULT_K = 8`（`:56`）三个参数已调过。
- `:258` 起显式 `SET LOCAL hnsw.ef_search`，`:259` 探测并通过 `:261` 设 `hnsw.iterative_scan = 'relaxed_order'`——这是为了解决"带租户过滤后 HNSW 走 post-filter，返回条数塌陷"的问题，处理得很仔细。
- `src/xing/retrieval/fusion.py:47` 有 Python 版 `RRF_K = 60` 与 `fuse()`（`:71`），用途是与 SQL 对拍（`:22-23` 注释说明拦的是"SQL 里 k 写成 60 但 Python 改了 100"这类错误）。

**结论**【判定】：PRD §13.4 描述的"统一检索层"**已经建成，且做得比 PRD 描述的要求更细**。真正缺的只有一件事：`contents` 没有分块表，所以检索只能命中 `knowledge_chunks`。

**处理建议**：把 §13.4 从"新建"改为"扩展现有 retrieval 支持 contents 入湖"。这不是措辞问题——按"新建"排期会重写一遍已经调好 HNSW 参数的检索层，而 HNSW 与租户过滤的那些坑（`service.py:1-33` 整段模块注释都在讲这个）会再踩一次。

#### B-02-2｜"内容原子"已经是 `knowledge_items`

**PRD 位置**：§9.4 内容原子、§6.1 的 `SNIPPET` 资产类型、§12.1 的 `extract_atoms` tool

**代码事实**【事实】：

- `src/xing/models/knowledge.py:106` `KnowledgeItem`，`kind` 取值为 `EXPERIENCE / KNOWLEDGE / OPINION / CASE / PRODUCT / BRAND`（`:120`、`:125`）——这六个值正是 PRD §9.4 列出的"观点 / 证据 / 案例 / 框架"。
- 它带 `confidence`（`:131`）、`confirmed_by_user`（`:135`）、`valid_from` / `valid_to`（`:142`）、`visibility`。
- 模块注释 `:8` 明确写着：`confirmed_by_user` 是"人认过"，与 `confidence`（模型自述的把握）是两件事，不能合并。

**结论**【判定】：PRD 要造的 `SNIPPET` 资产类型 + `extract_atoms` tool，与 `knowledge_items` 是**同一概念的第二套建模**。

后果是可预期的：同一段"观点"会在 `knowledge_items` 存一行、在 `contents(asset_type=SNIPPET)` 再存一行。检索时两条都召回，去重逻辑要对两套表写；两边的 `confidence` 与 `confirmed` 会不同步；`valid_from/to` 会有一边没维护。

**处理建议**：删掉 `SNIPPET` 与 `extract_atoms`，改为"原子从资产中抽出，写入 `knowledge_items`，并记录来源 `asset_id`"。**原子不是资产，原子是资产被读出来的东西**——现有模型的注释已经把这件事讲清楚了，PRD 把它讲回去了。

#### B-02-3｜审批降级不是"移除一个触发器"，是改一条 DB 约束 + 两个触发器

**PRD 位置**：§13.5"移除 `contents.status` 必须由 `approvals` 驱动的触发器"、"新增 `ready_at` / `ready_by`"、"历史 APPROVED 映射为 READY"

**代码事实**【事实】：

- `contents.status` 上有**数据库级 CHECK 约束**，限定 7 个值，定义在 `alembic/sql/v01_schema.sql:437-445`（同一段里 `content_type` 的 CHECK 在 `:426-432`）。这是列内联约束，PG 自动命名为 `contents_status_check`。
- 相关触发器有**两个**，不是一个：
  - `alembic/versions/0003_p0_fixes.py:150` `trg_approvals_sync_content_status`（函数 `:112` `app.sync_content_status_from_approval()`）。它只处理 `stage='CONTENT'`（`:119`）；映射规则是 `APPROVED→APPROVED`、`REJECTED/CANCELLED→**REVIEW**`（`:120-128`）；并且 UPDATE 的 WHERE 限定 `status IN ('DRAFT','REVIEW','APPROVED')`（`:135-141`），**故意不碰** `PRODUCING/READY/PUBLISHED`。
  - `alembic/versions/0003_p0_fixes.py:197` `trg_contents_approval_guard`（函数 `:162`）。它**只锁 `APPROVED`**：`IF NEW.status <> 'APPROVED' THEN RETURN NEW`（`:167-169`），否则要求存在 `stage='CONTENT' AND status='APPROVED'` 的审批记录，缺失则 `RAISE EXCEPTION`（`:183`）。
- `approvals` 有 **3 个阶段**：`CONTENT / PRODUCTION / PUBLICATION`（`src/xing/models/content.py:229-232`）。
- `PRODUCING` 与 `PUBLISHED` 在应用层**没有任何写入方**：全仓搜索这两个字面量，只命中 `src/xing/models/content.py:215`/`:217` 的常量定义、`src/xing/models/production.py:159`（属于另一张 `publications` 表）、以及 SQL 里的 CHECK 本身。没有服务层代码把 `contents.status` 写成这两个值。

**结论**【判定】：这一处 PRD 同时**高估**和**低估**了工作量。

**高估的部分**：它以为要"拆掉守卫才能标记 READY"。实际不用——守卫只拦 `APPROVED`，`status='READY'` 现在就能直接写。所以"轻审批"在数据层比 PRD 设想的容易得多。

**低估的部分**（三处连带失效，前两处会在实现时才炸）：

1. **CHECK 约束必须一起改**。收成 3 值要 `ALTER TABLE contents DROP CONSTRAINT contents_status_check` 再加新的。改之前先跑一句 `SELECT status, count(*) FROM contents GROUP BY 1` 确认没有 `PRODUCING` / `PUBLISHED` 行——按上文事实这两类没有写入方，应当为空；但收紧约束前必须有这一步，否则 ALTER 会失败。

2. **触发器会在驳回时写进一个被删掉的状态**。`sync_content_status_from_approval()` 在 `REJECTED` / `CANCELLED` 时写入 `REVIEW`（`0003:120-128`）。若新状态机删掉 `REVIEW` 而不改这个函数，**下一次审批被驳回时，触发器会把 `contents.status` 写成 `REVIEW`，随即被 CHECK 约束拒绝，整个事务失败**。

3. **服务层还有两处硬编码写 `REVIEW`，比触发器更高频**。`src/xing/services/content_service.py:326-327`——`add_version` 在"修改一篇已批准的内容"时主动把状态退回 `REVIEW`；`:398-399`——已批准内容再次提交审批时抛 `CONTENT_ALREADY_APPROVED`。前者是**日常操作**（改了已批准的稿子就触发），删掉 `REVIEW` 却不改这两处，用户第一次编辑已批准内容就会 500。

**关于守卫的去留**：`trg_contents_approval_guard` 只拦"把状态写成 `APPROVED`"。新状态机删掉 `APPROVED` 后，它等于只防一个不再存在的值——可以保留（无害，且能防未来误用），也可以最后清理。**它不是前置障碍**，不需要为了标记 `READY` 去拆它。但注意 `content_service.py:381` 仍在往 `approvals` 表写 `ApprovalStatus.APPROVED`——那是审批记录表，不受 `contents` 的 CHECK 约束，若保留"可选审批"这条线，它不该动。

**关于 `PRODUCING` / `PUBLISHED`**：PRD §13.5 没交代这两个值，评审时容易以为是遗漏。但按事实它们是**声明了却从未被写入的状态**，所以不需要写迁移规则——**直接删掉即可**。这一点应该写进 PRD，否则实现的人会花时间去设计一段没有数据可迁的映射。

**处理建议**：§13.5 补一张最小清单，而不是一张 7→3 的完整映射表：

| 动作 | 具体改动 |
|---|---|
| 改约束 | 先 `SELECT status, count(*) FROM contents GROUP BY 1` 确认无 `PRODUCING/PUBLISHED`；再 `DROP CONSTRAINT contents_status_check` → `ADD CONSTRAINT` 限 3 值（源头在 `v01_schema.sql:437-445`，迁移里同步） |
| 改 sync 函数 | 把 `REJECTED/CANCELLED` 的目标从 `REVIEW` 改为新状态机里的落点（建议 `DRAFT`），否则驳回必失败（`0003:120-128`） |
| 改服务层两处 | `content_service.py:326-327`（`add_version` 退回 `REVIEW`）与 `:398-399`（重复审批判断），否则编辑已批准内容会 500 |
| 守卫不需前置拆 | `trg_contents_approval_guard` 只拦 `APPROVED`，不挡 `READY`；可保留，最后再清理 |
| 删两个死值 | `PRODUCING` / `PUBLISHED` 无写入方，从约束与 `ContentStatus` 删除（`content.py:215`/`:217`） |

`PUBLISHED` 与"不做发布"之间的冲突属于产品层判断，见 **C-04**，不在本节重复。

#### B-02-4｜"与全部内容对话"在现有会话模型里没有归属

**PRD 位置**：§8.1 对话范围（"全部内容 / 某个集合 / 选中的几个资产"）

**代码事实**【事实】：

- `src/xing/models/conversation.py:54` 有 `CheckConstraint("kind IN ('DRAFT', 'REVISE')", name="conversations_kind_check")`。
- 表注释 `:60` 写明语义："One writing conversation. kind=DRAFT starts from nothing; kind=REVISE continues an existing content row."
- `content_id`（`:73`）与 `topic_id`（`:81`）都可空，但整张表的设计意图是"围绕一篇内容的写作会话"。

**结论**【判定】：PRD 需要的"与全部内容/集合对话"是一种**没有 content、没有 topic** 的会话。这与现有 `conversations` 的语义不同，需要：

1. check constraint 增加第三种 kind（例如 `ASK`）——这是改约束，不是加代码；
2. 重新定义"集合级会话"的归属字段（集合 ID？还是放进一个新的 scope 字段）；
3. 现有 `conversation_service` 的动作链路（`_act_or_chat`、`_plan_of`、`enqueue_brief` / `enqueue_draft` / `enqueue_segment_rewrite`，见 `src/xing/services/conversation_service.py:278`、`:324`、`:574`、`:660`、`:711`）全部假设"有一篇内容在写"。RAG 问答会话走不进这条链路。

**处理建议**：明确"会话"分裂为两类，而不是给一类加分支：

| 类型 | 归属 | 用途 |
|---|---|---|
| `WRITING` | content_id / topic_id | 现有：简报 → 初稿 → 分段改写 |
| `ASK` | scope（workspace / collection / asset_ids） | 新增：RAG 问答、可保存为资产 |

在 PRD 的 §13 里把这个分裂写清楚，否则实现时会把两类逻辑塞进同一个 `kind` 判断，两周后无法维护。

### B-03｜P0 不是 4–6 周

**位置**：§16.1

按当前代码底座估（估算，非承诺）：

| P0 项 | 主要工作量 | 估时 |
|---|---|---|
| 资产模型 | `contents` 加 13 字段 + 10 张新表 + 迁移 + RLS + 权限 + 测试 | 1.5 周 |
| 导入 + 自动分类 | 文件/URL/粘贴三条链路；**URL 抓取与粘贴导入是全新链路**（现有 knowledge 只有文件上传）；自动分类需 prompt + 黄金集 | 1.5–2 周 |
| RAG 对话 + 引用 + 保存为资产 | 检索层可复用；引用校验与 scope 是新活；会话模型要改（见 B-02-4） | 1.5 周 |
| 标签 / 集合 / 多维筛选 | 两套关联表 + 筛选器 + 批量 | 1 周 |
| 变体 + 父子关系 | — | 0.5–1 周 |
| 状态迁移 + 双触发器改造 | 见 B-02-3 | 0.5 周 |
| Prompt / Tool / Skill Registry v0 | — | 1 周 |
| **小计** | | **7.5–9.5 周** |

这还不含 UI：P0 要出工作台、内容库、对话、采集、分类、集合**六个页面**。

**结论**【判定】：真实工期约 **2.5–3 个月**（单人满负荷），不是 4–6 周。

如果按 6 周硬压，第一个被牺牲的一定是"自动分类准确率"和"引用校验"——恰好是这份 PRD 最核心的两个承诺。**压工期的代价不会平均分摊，它会精准地砍在产品的立身之处。**

---

## 3. 内部矛盾

五条，都是 PRD 自己打自己，不需要外部信息即可判定。

### C-01｜标签数量：设计违反了自己的风险条款

- §7.3："每个维度最多 1–3 个主标签"
- §7.1：14 个分类维度
- 于是单资产最多 **42 个标签**
- §18 风险表："过度打标：每个资产 20 个标签" → 要避免

**判定**：上限设计是下限的两倍以上，风险条款形同虚设。建议的收法：**每个资产总标签数硬上限 6–8 个**，维度内 1–2 个，超出时必须替换而非追加。

### C-02｜8 个"分类维度"其实是字段，会造成双写

§7.1 的 14 个维度里，有 8 个在 §6.2 里已经有对应的**单一取值字段**：

| §7.1 维度 | §6.2 已有字段 | 说明 |
|---|---|---|
| `asset_type` | `asset_type` | 同名字段 |
| `format` | `format` | 同名字段 |
| `language` | `language` | 同名字段 |
| `quality` | `quality_score` | 单值评分 |
| `freshness` | `freshness_at` | 单值日期 |
| `author` | `created_by` | 单值用户 |
| `collection` | `collection_id` | 单值外键 |
| `source` | `asset_kind` | PRD 的"原创/导入/生成/派生"与 `SOURCE/DERIVED/COMPOSED` 同一轴 |

**判定**：这 8 个是**列**，不是标签。把它们同时列进"分类维度"，实现时会出现同一个值既在 `contents` 的列里、又在 `content_asset_tags` 表里。谁是真源、以谁为准、改了一边另一边怎么同步——PRD 未定义。

真正需要标签表的只有 6 个（`content_type` / `topic` / `audience` / `funnel_stage` / `channel` / `sensitivity`），因为它们才是多值、需要受控词表与合并治理的。

**建议**：§7.1 拆成两张表——「字段维度」（上一张表里的 8 个，靠列筛选）与「标签维度」（剩下的 6 个，靠词表 + 置信度 + 合并治理）。只有后者需要 `content_tags` 与 `content_asset_tags` 两张表。

### C-03｜四个重叠的类型列

`asset_type`（PRD §6.1，11 值）+ `asset_kind`（PRD §6.2，3 值）+ `content_type`（现有 `src/xing/models/content.py:221-226` `ContentType`，5 值：`VIDEO_SCRIPT/ARTICLE/POST/AUDIO/OTHER`）+ `format`（PRD §7.1，长文/短帖/口播/播客/图文）

**判定**：四个字段都在描述"这篇是什么形式"。其中 `format`（PRD）与 `content_type`（现有）几乎是同一集合，`asset_type` 的 `DRAFT/FINAL/VARIANT` 又与 `asset_kind` 的 `SOURCE/DERIVED/COMPOSED` 语义相邻。

**建议**：只保留两个正交轴，其余删除：

| 轴 | 字段 | 回答的问题 |
|---|---|---|
| 这是什么 | `asset_type`（11 值） | 文章 / 笔记 / 观点 / 摘要 / 变体… |
| 它从哪来 | `asset_kind`（3 值） | 原始 / 派生 / 合成 |

现有 `content_type` 降级为 `asset_type` 的一个子分类或直接废弃（需迁移映射 5 个旧值）。

### C-04｜"不做发布"与 `FINAL` 类型、`channel` 维度冲突

§2.2 说不做发布、不做渠道分发。但 §6.1 有 `FINAL`（"可发布版本"），§7.1 有 `channel`（公众号 / 小红书 / 视频号 / Newsletter）。

更实质的问题在价值证明上【判定】：

**"一稿多变体"的价值，依赖发布之后的数据反馈**——这个变体在小红书到底行不行。砍掉发布，"变体"就从"提高分发效率"退化成"多产几个文本"，用户没法验证哪个变体好。

同时 `channel` 变成一个**不可验证的意图字段**：系统不知道最终发没发、发在哪。它只能记录"用户当时打算发小红书"。

**建议**：承认这个取舍，并在 §18 里显式写一条风险："不做发布导致变体质量无法用结果数据回流验证，只能靠人工判断"。不要让它以"非目标"的形式悄悄存在——评审时被问到会很难看。

### C-05｜原则 5"可组合，不堆功能"被文档自己违反

§1.3 原则 5 写："可组合，不堆功能——丰富度来自同一组资产可以组装成多种内容，不是来自更多按钮。"

但同一份文档里：17 个 Tool（§12.1）、12 个 Skill（§12.3）、11 种资产类型（§6.1）、14 个分类维度（§7.1）、9 种对话模式（§8.2）、8 个一级导航（§4.1）、14 种输出格式（§9.2）、12 种生产模式（§9.3）。

**判定**：原则写对了，执行全反了。这不是指责——大而全的清单在 PRD 阶段很自然；但它说明这份文档缺少一次"砍到只剩一条主线"的动作。

**建议**：给每个清单加一列「P0 / P1 / P2」。现在 8 个清单全部是"全量罗列"，读者无法判断哪个是主线。

### C-06（附）｜信息架构里三个入口是好东西放错了位置

§4.1 八个一级导航中：

| 项 | 问题 |
|---|---|
| 采集 | 这是**动作**，不是页面。它应该出现在内容库的"＋"里，以及空态里 |
| 分类 | 这是内容库的**筛选器 + 治理设置**。作为一级导航，用户会以为它是一个内容容器 |
| 集合 | 这是内容库的**视图**（按 collection 分组）。独立成页会导致"内容库"与"集合"两个地方都能看资产，用户要记两套交互 |

**判定**：8 个入口里有 3 个本该是内容库的内部状态。结果是用户每次找东西，要先猜"它在哪个入口"——这正是 PRD 自己在 §18 列为风险的"认知负担"。

---

## 4. 指标：北极星会被系统自己灌水

**位置**：§17.1

> 北极星指标：**每周被引用/复用/派生的资产数**

**问题**【判定】：RAG 回答会自动带 3–5 条引用。问 10 个问题就产生 30–50 次"引用"。指标线性上涨，但用户的资产一次都没被真正使用，只是被**检索命中**。

这把两件本质不同的事混成了一个数：

| 事件 | 谁做的 | 含义 | 应处位置 |
|---|---|---|---|
| 检索命中 | 系统 | 召回有效 | 分母（算召回率） |
| 引用被采纳进最终产出 | 人 | 资产真的被用了 | **分子（算价值）** |

**建议改法**：

1. 主指标改为 **采纳率 = 进入最终产出的引用 / 全部召回引用**。它直接惩罚"召回一堆没用的"，也直接惩罚"答了但用户不用"。
2. 配一个 **资产二次产出率**：30 天内被 ≥2 个**不同**产出引用过的资产占比。这才是"越用越准、越用越值钱"的真度量——它要求同一份资产在不同场景被反复取用，而不是被同一篇文章引用两次。
3. §17.4 已有的"引用准确率"保留，但要和采纳率分开：准确率测"引用是否支持结论"，采纳率测"用户是否接受这个结论"。前者可以靠更严格的引用校验刷高，后者刷不了。

---

## 5. 建议动作

按 ROI 排序。前三条不改代码。

### R-01｜加《待验证假设》一节（成本：半天）

把 §3.1 的三个假设（L1 有存量 / L2 愿导入 / L3 会来问）显式降级为假设，各给验证方式与判定阈值。最小验证：3 位真实创作者，各导入 5 篇，观察第一句话问什么。

**为什么先做这条**：它决定后面所有工作的方向。如果 L3 的真实形态是"写作时找材料"，那 §4.1 的 IA 要重排，"对话"从一级导航移进写作台。

### R-02｜修正 B-02 的四处现状描述（成本：半天）

- §13.4 从"新建统一检索层"改为"扩展现有 `retrieval` 支持 contents 分块"
- §9.4 删 `SNIPPET` 与 `extract_atoms`，改用 `knowledge_items`
- §13.5 改写为"改一条 CHECK + 两个函数 + 服务层两处"，并说明 `PRODUCING`/`PUBLISHED` 直接删除（无写入方）
- §8 补"会话分裂为 `WRITING` / `ASK` 两类"

**为什么先做这条**：前三处造成重复建设（检索层参数、双表写入、会话语义），第四处若按原样实现，会在"编辑已批准内容"和"审批驳回"两个日常路径上直接失败。

### R-03｜P0 砍到 4 项（成本：一次会议）

建议 P0 只保留：

1. 资产模型（只加**必要**字段：`asset_type` / `asset_kind` / `summary` / `source_type` / `parent_asset_id` / `visibility` / `collection_id`）
2. 导入 + 自动分类
3. RAG 对话 + 引用 + 保存为资产
4. 轻状态（含状态迁移）

**移到 P1**：标签治理、集合管理、变体生成、批量操作、Registry v0、图谱、对比/矛盾、原子提取。

理由：P0 的唯一任务是证明 **"导进来 → 问得出 → 用得上"** 这条链成立。链没成立之前，标签和变体都是在给一个未验证的核心加装饰。

注意 Registry v0 是本次砍得最"反直觉"的一项——但用户此刻只有你自己，manifest / eval / 版本化是给平台团队准备的东西，放在 P0 会吃掉 1 周，而这 1 周应该投在"导入解析成功率从 70% 做到 90%"上。

### R-04｜定义 `READY` 的语义（成本：一句话）

现在"一键标记 READY"没说**谁有权点**：

- 谁都能点 → READY 没有信息量（等于"我看过了"）
- 只有 Owner 能点 → 它就是单级审批，只是换了名字

建议定义：**READY = "我认为这篇可以对外了"，由此人署名，出问题找他。** 配套两个动作：`ready_by` 落人名、`ready_at` 落时间；撤销 READY 需原签字人或 Owner。

这一句话能同时解决 PRD 里两处悬空：§10.5 的"不做强制审批"与 §10.6 的"可选 Reviewer"。Reviewer 的权限就是"能签 READY 但不能改内容"。

### R-05｜改指标（成本：半天）

见 §4。主指标换成采纳率 + 资产二次产出率。

---

## 6. 评审会上必答的三个问题

按被问到的概率排序。目前三个都答不上来。

1. **"用户为什么不直接把 10 个文件丢给 ChatGPT，或者用 Notion AI？"**
   全篇没有一句竞争对手/替代方案分析。这是第一个问题。目前唯一能拿出的答案是"因为生成的东西会沉淀成资产"，但那需要先证明用户在意沉淀。

2. **"导入 50 篇要多久？导入完的第一分钟他能看到什么？"**
   冷启动死结（B-01）。目前没有答案。这是决定激活率的问题。

3. **"READY 和以前的审批，除了名字，有什么区别？"**
   现在只能答"更轻"。轻在哪、谁负责，需要 R-04 的那一句话。

---

## 附录 A：证据索引

所有【事实】标注的核对位置。

| 编号 | 结论 | 证据位置 |
|---|---|---|
| A-1 | 统一检索层已建成（向量+全文+RRF 一条 SQL） | `src/xing/retrieval/service.py:58`（`_SQL`）、`:60`（`vec_cand`）、`:75`（`fts_cand`）、`:93`/`:98`（RRF 打分）、`:114`（回表） |
| A-2 | 检索参数已调优（HNSW 与租户过滤塌陷） | `src/xing/retrieval/service.py:50`（`POOL=40`）、`:53`（`EF_SEARCH=100`）、`:56`（`DEFAULT_K=8`）、`:258`（`SET LOCAL hnsw.ef_search`）、`:259-261`（`iterative_scan` 探测与设置）、模块注释 `:1-33` |
| A-3 | RRF 有 Python 对拍实现 | `src/xing/retrieval/fusion.py:47`（`RRF_K=60`）、`:59`（`rrf_score`）、`:71`（`fuse`）、`:22-23`（对拍用途说明） |
| A-4 | 内容原子已存在（`knowledge_items`，6 种 kind） | `src/xing/models/knowledge.py:106`（类）、`:120`/`:125`（kind 取值）、`:135`（`confirmed_by_user`）、`:142`（`valid_from/to`） |
| A-5 | 分块表已有 1024 维向量 + HNSW + GIN 全文索引 | `src/xing/models/knowledge.py:163`（类）、`:198`（`Vector(1024)`）、`:216`（HNSW）、`:220`（tsv GIN） |
| A-6 | 审批→状态推导触发器存在，且驳回时写 `REVIEW` | `alembic/versions/0003_p0_fixes.py:112`（函数）、`:119`（只处理 `CONTENT` 阶段）、`:120-128`（`REJECTED/CANCELLED → REVIEW`）、`:135-141`（WHERE 限定只动 `DRAFT/REVIEW/APPROVED`）、`:150`（`trg_approvals_sync_content_status`，`AFTER INSERT OR UPDATE`） |
| A-7 | 状态守卫**只锁 `APPROVED`**，不挡 `READY` | `alembic/versions/0003_p0_fixes.py:162`（函数）、`:167-169`（`IF NEW.status <> 'APPROVED' THEN RETURN NEW`）、`:183`（`RAISE EXCEPTION` 与 HINT）、`:197`（`trg_contents_approval_guard`，`BEFORE INSERT OR UPDATE`） |
| A-7b | 服务层两处硬编码写 `REVIEW` / 判断 `APPROVED` | `src/xing/services/content_service.py:324-327`（`add_version` 把 `APPROVED` 退回 `REVIEW`，注释说明"审批是针对某一版做的"）、`:398-399`（`CONTENT_ALREADY_APPROVED` 409）、`:381`（写 `approvals` 表的 `ApprovalStatus.APPROVED`，不受 `contents` 约束） |
| A-8 | `contents.status` 有 DB 级 CHECK，限 7 值 | `alembic/sql/v01_schema.sql:437-445`（列内联 CHECK，PG 自动命名 `contents_status_check`）、`src/xing/models/content.py:211-218`（`ContentStatus` 常量）、`:65-66`（"由数据库触发器推导，服务层不直接写"） |
| A-9 | `PRODUCING` / `PUBLISHED` 无任何写入方 | 全仓字面量搜索结果只有 `src/xing/models/content.py:215`/`:217`（常量）、`src/xing/models/production.py:159`（属于 `publications` 表）、`alembic/sql/v01_schema.sql:439`/`:441`（CHECK 本身）；无服务层写入 |
| A-10 | `approvals` 现有 3 阶段 | `src/xing/models/content.py:229-232`（`ApprovalStage`：`CONTENT`/`PRODUCTION`/`PUBLICATION`） |
| A-11 | `content_type` 现有 5 值（与 PRD 的 `format` 重叠） | `src/xing/models/content.py:221-226`（`ContentType`）、`alembic/sql/v01_schema.sql:426-432`（CHECK） |
| A-12 | `conversations.kind` 只有 `DRAFT`/`REVISE` | `src/xing/models/conversation.py:54`（check constraint）、`:60`（表注释）、`:85`（字段） |
| A-13 | 对话服务动作链路绑定"有一篇内容在写" | `src/xing/services/conversation_service.py:278`（`_act_or_chat`）、`:324`（`_plan_of`）、`:574`（`enqueue_brief`）、`:660`（`enqueue_draft`）、`:711`（`enqueue_segment_rewrite`） |
| A-14 | 现有 35 张表（与 PRD "35 张表"一致） | `grep -ho '__tablename__ = "[a-z_]*"' src/xing/models/*.py \| sort -u \| wc -l` → 35 |
| A-15 | 现有日志/审计与运行时表可承接 skill_run 类记录 | `src/xing/models/runtime.py:59`（`AgentRun`）、`:150`（`LlmCall`） |

## 附录 B：本次评审未做的事

- **没有做竞品分析**。这是 PRD 缺失最大的一块，但需要真实调研（Notion AI / ChatGPT 文件上传 / Mem / Perplexity 的实际能力与定价），不是代码能回答的。
- **没有估算用户获取成本与付费意愿**。§17 全是产品内指标，没有一条与商业结果挂钩。若要做商业论证，需要另起一份文档。
- **没有改代码**。本文档只做判断，所有修改建议都以 R-01～R-05 编号提出，等确认后再落地。
- **P0 工期是估算，不是承诺**。上表基于当前代码底座的复杂度推断，实际取决于自动分类的黄金集构建速度（这一项最难估）。
