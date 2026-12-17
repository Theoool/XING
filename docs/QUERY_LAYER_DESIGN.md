# 查询层设计：把"问过什么"变成可复用的资产

> **版本**：v0.1（设计稿，未实现）
> **日期**：2026-12-03
> **状态**：待评审 / 先验证后开发
> **约束**：本文只做设计与验证，**不改任何代码**。所有"待改位置"均为清单，不是补丁。
> **上位文档**：`docs/PRD.md` §7.7（F7 查询资产化）

---

## 0. 结论与边界

**一句话**：这个项目需要的不是记忆系统，是一套**带查询日志的文件系统**。文件系统的存储层已经建好了（对象存储 + 元数据 + 分块 + 版本），缺的是"查询"这一层没有被记录成数据 —— 所以每次问同一件事，系统都从零开始。

**能直接复用的部分**：`retrieval_traces` 的字段设计已经是"查询轨迹"的正解（`query` / `target` / `options` / `docs` / `drop_reason`），只差把它从"某个任务的内部诊断"提升为"跨入口的一等记录"。

**必须补的三处**（详见 §5）：

| # | 缺口 | 性质 |
|---|---|---|
| 1 | `retrieval_traces.task_id` NOT NULL，绑死老写作管线 | 硬阻断，ASK 与搜索接口一条都记不进去 |
| 2 | 只有"原话"，没有"意图" | 短路的前提缺失 |
| 3 | 没有快照水位，不敢复用 | 正确性问题，不是性能问题 |

**明确不做**：

- 不做"记忆"：不存结论、不做摘要、不做衰减、不做冲突消解。查询记录是**证据**，不是理解。
- 不做向量库替换：现有 pgvector + 单条 SQL RRF 足够，不引入外部检索引擎。
- 不做跨用户共享的"知识沉淀"：查询记录是租户私有的，共享会同时破坏隔离与语义。
- 不在本阶段做 L3 增量（见 §8），先证明有收益再动。

---

## 1. 概念界定：文件系统 vs 记忆系统

这两个东西容易混，混了就会做出一堆没人维护的中间层。区别在**要不要"理解"**：

| 维度 | 记忆系统 | 本方案（查询日志） |
|---|---|---|
| 存什么 | 结论、偏好、事实、关系 | 意图、计划、参数、结果、快照 |
| 写入 | 抽取、归并、覆盖 | 只增不改，append-only |
| 读取 | 语义召回 + 重排 + 注入 prompt | 精确/近似的**同一次查询**查找 |
| 出错 | 记错了会污染后续所有回答 | 记错了只是少一次复用机会 |
| 维护 | 需要衰减、冲突消解、定期重建 | 只需归档，不需要"整理" |
| 失败模式 | 悄悄变笨，难以归因 | 不复用，退回现状 |

判断标准很简单：**如果一条记录删掉之后，系统仍然"知道"这件事，那就是记忆；如果删掉之后就只是少了一次复用，那就是日志。** 本方案只要后者。

所以表名不叫 `memory`、不叫 `semantic_cache`，叫 `query_records`。

---

## 2. 现状核查

### 2.1 四层结构：三层已建好

| 层 | 实现 | 关键字段 | 结论 |
|---|---|---|---|
| 字节层 | `knowledge_assets`（`src/xing/models/knowledge.py:53`） | `sha256`、`storage_key`、`mime`、`size_bytes`、`PENDING→PARSING→READY` | 已有 inode 语义，含去重唯一键 |
| 块层 | `content_chunks`（`src/xing/models/asset.py:41`） | `version_number`、`seq`、`embedding vector(1024)`、`tsv` 生成列 | HNSW + GIN 双索引齐备 |
| 版本层 | `contents` / `content_versions` | `current_version_number`、`lock_version` | 不可变版本已落地 |
| **查询层** | `retrieval_traces`（`src/xing/models/trace.py:30`） | 见下 | **只服务一个调用方** |

`retrieval_traces` 的字段几乎就是本方案要的东西：

- `:52-55`：`layer` / `query` / `target`（检索意图）
- `:57-60`：`options` —— 注释写明"真正下发的参数，不是调用方以为的参数"
- `:62-66`：`status` / `latency_ms` / `result_count` / `new_count`
- `:69-71`：`docs` —— 每条结果的 `rank` / `title` / `url` / `kept` / `drop_reason`

但它只被一处写入：`src/xing/agents/expander.py:701`。也就是说，**用户真正在用的检索路径（`GET /knowledge/search` 与 ASK）一条轨迹都不留**。

### 2.2 只读实测（本地开发库，2026-12-03）

以下数字用只读 SQL 取得，未修改任何数据，探针见 §13。

| 项 | 实测值 | 含义 |
|---|---|---|
| `contents` | 23 | 资产总量 |
| `content_chunks` | 3，仅 1 篇有分块 | **资产索引几乎是空的**，检索路径样本不足 |
| `knowledge_chunks` | 3 | 同上 |
| `retrieval_traces` | 72 行 / 57 个不同 query | 完全重复率 **20.8%** |
| 重复分布 | 5 条 query 各执行 4 次，同日 | 不是"隔天再问"，是**同一天重跑 4 次** |
| `conversations` | `ASK` 1 / `DRAFT` 10 / `REVISE` 4 | ASK 样本量 1，无法测问答侧重复率 |
| `conversation_messages` | user 29 条 | 同上 |
| 数据库体积 | 34 MB | 容量估算基线 |
| 扩展 | `vector 0.8.7`、`pg_trgm 1.6` | 都可用，`pg_trgm` 让第一版不必上 vector |

两条能改变决策的发现：

**发现一：20.8% 的重复是"重跑"，不是"重问"。** 5 条 query 在同一天各跑 4 次，说明浪费发生在**同一次任务的重试链**里，而不是用户隔几天又问了一遍。这类重复的解法不是"缓存查询结果"，而是"同一次请求内别重复算"——正好对应发现二。

**发现二：一次 ASK 会把同一句话 embedding 两次。**

`src/xing/services/ask_service.py:184-190` 在 workspace 范围下同时调用：

```python
knowledge_hits = await retrieval.search(...)          # 内部 embed_query
content_hits = await content_retrieval.search_content(...)  # 内部再次 embed_query
```

两个函数各自调用 `embed_query(query)`（`src/xing/retrieval/service.py:170`、`src/xing/retrieval/content.py:104`），而 `search_by_vector` / `search_content_by_vector` **本来就已经支持传入向量**（`src/xing/retrieval/service.py:182`、`src/xing/retrieval/content.py:115`）。也就是说，这条链上有一个**零风险、零 schema 改动的优化**：把 query 向量化一次，传两次。

这是本方案最便宜的收益，也验证了方向：先消掉"同一次请求内的重复"，再谈"跨请求复用"。

### 2.3 一个跨源缺陷（复用前必须先知道）

`src/xing/services/ask_service.py:192-194` 合并两个来源：

```python
merged.append((1.0 / (60 + rank + 1), "KNOWLEDGE", hit))
merged.append((1.0 / (60 + rank + 1), "CONTENT", hit))
```

两路同名的分块得分完全相同，只有名次参与排序。跨源结果**没有可比性**，两类内容按名次交替插入。这意味着：

- 记录下来的"结果"本身是被这种偏移污染过的榜单；
- 如果直接复用，会把偏移一起复用。

结论：**短路只复用 `hits`，不复用"排序结论"**。复用后仍按当前分数重排，或者至少标记 `cross_source_fusion: "rank_only"` 让上层知道这份榜单的性质。长期来看跨源分数归一化是独立议题，不塞进本期。

---

## 3. 目标与非目标

### 3.1 目标

| # | 目标 | 可验收 |
|---|---|---|
| G1 | 每次查询都留痕：意图、计划、结果、结局 | 任一 ASK 消息可反查到它用了哪些检索、哪些分块 |
| G2 | 相同意图 + 资产未变 → 可短路 | 复用后答案与重新检索一致（或明确标注复用） |
| G3 | 资产变了 → 一定不复用 | 改稿后立刻重问，不返回旧片段 |
| G4 | 写入不影响现有返回结构与延迟 | 现有 API 响应字段不变；写入增量 p95 <10ms |
| G5 | 查询记录随资产一起可导出、可交接 | 整库导出含 `queries.jsonl` |

### 3.2 非目标

- 不把查询记录变成"用户画像"来源（那是 F5 的活，且需要用户授权）
- 不做跨工作区共享
- 不做"AI 自动决定要不要复用"（复用规则必须可解释、可关闭）
- 不改动 `retrieval_traces` 的既有语义（它继续做任务级诊断）

---

## 4. 数据模型

### 4.1 `query_records`

```sql
CREATE TABLE query_records (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id    uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,

    -- 谁发起的：ASK 会话 / 搜索接口 / 写作 / 创意
    origin_type     text NOT NULL,          -- ASK / SEARCH / DRAFT / CREATIVE
    origin_id       uuid,                   -- conversation_id / content_id / session_id
    actor_id        uuid REFERENCES users(id) ON DELETE SET NULL,

    -- 意图：原话 + 归一化 + 哈希
    intent_kind     text NOT NULL,          -- LOOKUP / SYNTHESIZE / COMPARE / VERIFY / DRAFT_INPUT
    intent_text     text NOT NULL,
    intent_norm     text NOT NULL,
    intent_hash     text NOT NULL,          -- sha256(intent_norm)，L1 等值匹配

    -- 查询范围与执行计划
    scope           jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {type: WORKSPACE|COLLECTION|ASSET, ids: []}
    plan            jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {arms: [VEC,FTS], k, min_score, kinds, cross_source_fusion}

    -- 结果
    hits            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{chunk_id, source_type, source_id, score, hit_path, rank}]
    hit_count       smallint NOT NULL DEFAULT 0,

    -- 失效依据：这份结果在什么数据状态下成立
    snapshot        jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {max_updated_at, chunk_count, archived_count}

    -- 结局与复用
    outcome         text NOT NULL,          -- HIT / EMPTY / REUSED / SAVED_AS_ASSET / ABANDONED
    reuse_of        uuid REFERENCES query_records(id) ON DELETE SET NULL,

    -- 成本
    latency_ms      integer NOT NULL DEFAULT 0,
    embed_ms        integer,
    cost_usd        numeric(8,6),

    created_at      timestamptz NOT NULL DEFAULT now()
);
```

约束：

```sql
ALTER TABLE query_records ADD CONSTRAINT query_records_intent_kind_check
  CHECK (intent_kind IN ('LOOKUP','SYNTHESIZE','COMPARE','VERIFY','DRAFT_INPUT'));
ALTER TABLE query_records ADD CONSTRAINT query_records_outcome_check
  CHECK (outcome IN ('HIT','EMPTY','REUSED','SAVED_AS_ASSET','ABANDONED'));
ALTER TABLE query_records ADD CONSTRAINT query_records_origin_type_check
  CHECK (origin_type IN ('ASK','SEARCH','DRAFT','CREATIVE'));
ALTER TABLE query_records ADD CONSTRAINT query_records_reuse_check
  CHECK (reuse_of IS NULL OR outcome = 'REUSED');
ALTER TABLE query_records ADD CONSTRAINT query_records_hits_array_check
  CHECK (jsonb_typeof(hits) = 'array');
```

索引：

```sql
CREATE INDEX idx_query_records_ws_created  ON query_records (workspace_id, created_at DESC);
CREATE INDEX idx_query_records_ws_hash     ON query_records (workspace_id, intent_hash, created_at DESC);
CREATE INDEX idx_query_records_ws_kind     ON query_records (workspace_id, intent_kind, created_at DESC);
-- 近似意图匹配（第一版用它，不上向量）
CREATE INDEX idx_query_records_ws_trgm     ON query_records USING gin (intent_norm gin_trgm_ops);
```

RLS（与存量表同一套函数，见 `alembic/sql/v01_schema.sql:1138`）：

```sql
ALTER TABLE query_records ENABLE ROW LEVEL SECURITY;
CREATE POLICY query_records_workspace_policy
ON query_records FOR ALL
USING (workspace_id = app.current_workspace_id() AND app.is_workspace_member(workspace_id))
WITH CHECK (workspace_id = app.current_workspace_id() AND app.is_workspace_member(workspace_id));
```

### 4.2 三个设计取舍

**取舍一：第一版不加 `intent_embedding`。**

`pg_trgm 1.6` 已装，中文按字符三元组切分可用。理由：

- 加一列 1024 维 + HNSW，等于给每次写入加一次 embedding 调用，成本比要省的那次还高；
- 先证明"规则 + trigram"召回不够（V2），再加列，加列本身是可升降的迁移；
- 少一个向量索引，少一份调参负担。

**取舍二：`hits` 用 JSONB，不建 `query_hits` 子表。**

判断依据是**要不要 join**：本期只需要"按次取回结果"，不需要"某资产被引用过多少次"。后者的正确做法是离线物化一张统计表，而不是在热路径上维护明细表。JSONB 在这里更省：一行写一次，读永远整取。

**取舍三：不与 `retrieval_traces` 合并，也不双写。**

| | `retrieval_traces` | `query_records` |
|---|---|---|
| 粒度 | 一次**检索执行**（可重试、可多轮） | 一次**用户意图**的完整闭环 |
| 绑定 | `task_id`（老写作管线） | `origin_type/id`（任意入口） |
| 用途 | 诊断"为什么没搜到" | 判断"能不能复用" |
| 关系 | 1 个意图 → N 次执行 | 父记录 |

两者是 1:N，不是重复。第一期不建立外键（`retrieval_traces` 的 `task_id` 仍 NOT NULL，动它是另一次迁移），用 `origin_id` 软关联。第二期再给 `retrieval_traces` 加可空 `query_record_id`。

### 4.3 容量与保留

单条估算：8 条 hit × 约 250 字节 + 文本 ≈ 4 KB；JSONB 会 TOAST 压缩，实际约 2–3 KB。

| 规模 | 行数 | 体积 |
|---|---|---|
| 100 活跃用户 × 20 次/周 × 52 周 | 10.4 万 | ≈ 300 MB |
| 1000 用户同口径 | 104 万 | ≈ 3 GB |

相对 34 MB 的现状，这个量级在单实例 PG 上不是问题，但它会成为**增长最快的表**。保留策略：

- 默认永久保留（它是复用依据，也是"可交接"的一部分）；
- 仅允许归档 `outcome='EMPTY'` 且超过 180 天的记录，且归档前先物化统计；
- 永不物理删除 `outcome IN ('HIT','SAVED_AS_ASSET')` 的记录 —— 那是"这段字从哪来"的证据。

---

## 5. 写入点

原则：**在调用边界写，不在检索函数内部写。** `search_by_vector` 被测试直接调用、也可能被批量任务复用，在里面写记录会污染测试、并在批量场景下写爆。

| # | 位置 | 记录什么 | 说明 |
|---|---|---|---|
| W1 | `src/xing/services/ask_service.py:164` `_retrieve` | 意图、scope、plan、hits、snapshot、outcome | 一处改动同时覆盖 ASK 的两个分支（ASSET / WORKSPACE） |
| W2 | `src/xing/api/v1/knowledge/knowledge.py:118` `search_knowledge` | 同上，`origin_type='SEARCH'` | 检索接口是"查询"的最纯粹形态，必须留痕 |
| W3 | `src/xing/services/ask_service.py:240` `send_message` | 回填 `outcome`（`SAVED_AS_ASSET` / `EMPTY`） | 结局只有在这一层才知道 |

写入方式：与业务同一事务，`session.add()` 后随主流程提交。**不要**用 `asyncio.create_task` 或后台线程 —— 那会让"记录失败"变成静默丢数据，而且测试里不可断言。

预期增量成本：一次 INSERT，单行约 3 KB，无额外往返。这也是 V5 要测的。

### 5.1 不变式

> **记录的 `hits` 必须等于实际喂给模型的那批分块。**

这不是"最好满足"，是硬约束。如果记录的和实际用的不一致，复用就会把用户带到一段从未被验证过的上下文上，而这种错误**不会报错，只会悄悄答错**。测试清单 TC-QUERY-03 专门校验这条。

---

## 6. 意图层

### 6.1 为什么必须有

没有归一化，"定价怎么写才不像广告"和"定价内容怎么避免像广告"是两个不相干的字符串，每次都要重新 embedding、重新检索。短路的前提是把它们认成同一件事。

### 6.2 `intent_kind`：先用规则，别先上模型

| 值 | 判定规则（命中即止） | 例 |
|---|---|---|
| `COMPARE` | 含"对比/区别/差异/vs/相比" | "A 和 B 的区别" |
| `SYNTHESIZE` | 含"总结/归纳/提炼/梳理/概括" | "把我写过的定价观点总结一下" |
| `VERIFY` | 含"有没有/是否/真的/属实/依据" | "我有没有写过反对这个的" |
| `DRAFT_INPUT` | 含"写/起草/生成/改成" | "写一段开头" |
| `LOOKUP` | 其余（默认） | "上次那个案例叫什么" |

规则判错的成本很低（只是分类不准，影响统计不影响正确性），所以**第一版不引入分类模型**。

### 6.3 `intent_norm`：六步规则

按顺序执行，幂等：

1. **全角转半角**，统一引号（`“”‘’` → `""`），去首尾空白
2. **去礼貌前缀**：`帮我`、`请`、`麻烦`、`能不能`、`我想知道`
3. **去句末语气词**：`吗`、`呢`、`吧`、`啊`、`？`、`。`
4. **动词折叠**（小表，20 条以内）：`怎么写`→`如何写`、`咋`→`怎么`、`总结一下`→`总结`、`看一下`→`看`
5. **空白归一**：连续空白压成一个，去掉标点两侧空格
6. **不排序、不删词** —— 中文语序承载语义，排序会制造错误合并

`intent_hash = sha256(intent_norm)`，用等值匹配做 L1，不做模糊。

近似匹配用 `similarity(intent_norm, $1) > 0.55`（pg_trgm）。阈值 0.55 不是拍的，是 V2 要标定的对象。

### 6.4 什么时候才允许上模型

只有 V2 的判据不达标时：

> 在 200 条人工标注的"应视为同一意图"对上，规则版 precision < 0.90 或 recall < 0.75。

即使达标也不上通用大模型，优先考虑：
1. 扩充折叠词表（成本最低）
2. 同义词表 + 领域词典
3. 最后才是小模型分类（要接受每次查询多一次调用）

---

## 7. 快照与失效

### 7.1 快照存什么

```json
{
  "max_updated_at": "2026-12-03T06:12:44.193Z",
  "chunk_count": 812,
  "archived_count": 3,
  "scope_hash": "sha256(scope)",
  "knowledge_max_updated_at": "2026-12-02T11:03:07.812Z",
  "knowledge_chunk_count": 51
}
```

采集成本：两条聚合查询（`max(updated_at)` + `count`），可合并成一条。必须在**检索的同一事务**里取，否则会出现"先检索、后取快照、期间资产被改"的窗口。

> **落地修正（0023）**：实现时多了两个 `knowledge_*` 键。原因：WORKSPACE 范围的 ASK 同时检索 `knowledge_chunks`，只盯 `contents` 会在知识库变化时给出**假命中** —— 返回一段数据状态已经变了的结果，而且不会报错。JSONB 加键不改表结构；在启用复用之前它只是两列多存的数字，启用之后它是正确性的前提。

### 7.2 失效判定

```python
def same_snapshot(a, b) -> bool:
    return (a["max_updated_at"] == b["max_updated_at"]
            and a["chunk_count"] == b["chunk_count"]
            and a["archived_count"] == b["archived_count"]
            and a["scope_hash"] == b["scope_hash"])
```

任一不等即失效。**故意选保守**：宁可多查一次，不可返回旧内容。`max_updated_at` 单独就足够捕获"改稿"；`chunk_count` 捕获"新增/删除"；`archived_count` 捕获"归档"，因为归档会改变检索可见集但不一定改 `updated_at`。

### 7.3 不失效的情况（要显式列出，避免过度保守）

- 改了**标签**：不影响分块内容，但仍会改 `contents.updated_at` → 会失效。这是可接受的误伤，不做精细区分。
- 改了**标题**：分块内容没变，但引用展示的标题会变 → 会失效，正确。
- **其它工作区**变化：`workspace_id` 已在 RLS 与聚合条件里，不互相影响。

---

## 8. 三级短路

| 级别 | 条件 | 省掉 | 不改什么 |
|---|---|---|---|
| **L1** | `intent_hash` 相同 + 快照相同 | embedding + 两条 SQL + 可选 LLM | 答案仍可直接返回（或按配置重跑） |
| **L2** | `similarity > 0.55` + 快照相同 | 只省检索，LLM 仍重跑 | 答案一定新鲜 |
| **L3** | 近似意图 + 快照部分变化 | 只重检索变更过的分块 | 需分块级版本比对（P3） |

### 8.1 判定顺序（伪码）

```python
def try_reuse(intent, scope, snapshot):
    rec = exact(intent.hash, scope) or similar(intent.norm, scope, 0.55)
    if rec is None:                       return None
    if not same_snapshot(rec.snapshot, snapshot):  return None   # 资产变了
    if rec.outcome == "EMPTY":            return None            # 空结果不复用
    if any_unavailable(rec.hits):         return None            # 命中项被删/归档
    return rec
```

### 8.2 三条硬规则

**规则一：空结果不复用。** 用户第一次问没找到，如果之后一直返回"没找到"，他永远不知道是自己没导入还是系统坏了。空结果必须每次重查，且每次重查都要能给出不同提示（"已归档 N 篇"这类）。

**规则二：复用的答案必须可见。** 响应里带 `reused_from` + `reused_at`，UI 上明说"复用了 12-03 的检索结果，源资产此后无变更"，并提供"重新检索"。**静默命中缓存是不允许的** —— 这个产品最贵的资产是"可追溯"，为省 800ms 破坏它不值。

**规则三：用户可以关。** 工作区级开关 `query_reuse_enabled`，默认关（灰度期）。用户说"再查一遍"时，走完整链路，并写一条 `reuse_of=NULL` 的新记录。

### 8.3 为什么 L3 放最后

L3 的价值取决于"单篇改动的影响面"。实测数据不足以判断（`content_chunks` 只有 3 行）。理论上：100 篇 × 平均 8 块 = 800 块，改 1 篇影响 8 块 = 1%。**1% 的重算量，配上一次全量 SQL 的固定开销，很可能不划算。**

所以在 V3 里给出判据，不达标就不做。这也是本项目一贯的纪律：先证明收益，再写代码。

---

## 9. 技术验证计划

先验证，后开发。每条假设都有判据和失败退路；**失败退路不是"再想想"，而是明确降级到什么形态**。

### V0｜现状量化（已完成，只读）

**方法**：对开发库跑只读聚合（§13）。

**已得结论**：

- 完全重复率 20.8%，但重复的形态是"同日重跑 4 次"，属请求内浪费；
- 一次 ASK 双次 embedding，且 `search_by_vector` 已支持传向量 → 零风险优化存在；
- ASK 样本仅 1 个会话，**问答侧重复率无法测**，必须先埋点；
- 资产索引几乎为空（23 篇仅 1 篇有分块），检索样本不足。

**这一步的产出直接决定**：P0 只写不读，是对的。

### V1｜重复查询率够不够高（阻塞性）

**假设**：埋点满 4 周后，`intent_hash` 完全重复率 ≥ 20%。

**方法**：P0 上线后只写不读，4 周后跑：

```sql
SELECT round(100.0 * (1 - count(DISTINCT intent_hash)::numeric / count(*)), 1) AS dup_pct
  FROM query_records WHERE created_at > now() - interval '28 days';
```

同时按 `(workspace_id, intent_hash)` 分组看分布 —— 全局 20% 可能由少数重度用户贡献，那说明 L1 对他们有效、对多数人无效。

**判据与退路**：

| 实测 | 决策 |
|---|---|
| ≥ 25% | L1 + L2 全做 |
| 10–25% | 只做 L2（近似意图，覆盖面更广） |
| < 10% | **放弃 L1/L2**，只做 L3 与"请求内去重" |

**失败退路**：这仍不亏 —— P0 的查询记录本身就有价值（可回溯、可交接、可分析），只是不做短路。

### V2｜规则归一化够不够用（阻塞 L2）

**假设**：规则版 `intent_norm` 在 200 条标注对上 precision ≥ 0.90、recall ≥ 0.75。

**方法**：

1. 从 `query_records` 抽 200 条真实 `intent_text`（V1 埋点后才有；没埋点前用 29 条 ASK 消息 + 手工构造 171 条）；
2. 两人独立标注"哪些应视为同一意图"，不一致的第三条裁决；
3. 离线跑归一化 + trigram 相似度，扫阈值 0.4→0.8，画 P-R 曲线；
4. 取满足 precision ≥ 0.90 的最大 recall 对应的阈值。

**判据**：`precision ≥ 0.90` 且 `recall ≥ 0.75`。

**失败退路**：按 §6.4 顺序降级（扩词表 → 同义词表 → 小模型），不直接上大模型。

### V3｜单篇改动的影响面

**假设**：改 1 篇资产，需要重算的分块 < 全库 5%。

**方法**：造 100 篇 × 8 块的夹具库（脚本造数据，不改产品代码），改 1 篇，统计 `content_chunks` 中 `version_number = current` 的行数变化。

**判据**：影响面 < 5% **且** 单次检索 p95 > 300ms 才做 L3。两个条件缺一不可 —— 检索本来就快，增量省下的时间抵不过复杂度。

### V4｜复用不破坏正确性（Gating，一票否决）

**假设**：在任何"资产已变"的场景下，复用判定都返回 `None`。

**方法**：30 个人工构造用例，覆盖：

| # | 场景 | 期望 |
|---|---|---|
| 1 | 改正文后立刻重问 | 不复用 |
| 2 | 改标题后重问 | 不复用 |
| 3 | 加标签后重问 | 不复用（保守误伤，接受） |
| 4 | 新增一篇后重问（scope=WORKSPACE） | 不复用 |
| 5 | 归档命中的那篇后重问 | 不复用 |
| 6 | 删除命中的那篇后重问 | 不复用 |
| 7 | 恢复归档后重问 | 不复用（保守，接受） |
| 8 | 首次空结果后再问同一句 | 不复用，且提示语有变化 |
| 9 | 换工作区问同一句 | 不复用 |
| 10 | scope 从 ASSET 改成 WORKSPACE | 不复用 |
| 11–30 | 同上组合 + 边界（同秒两次修改、并发写） | 全部不复用 |

**判据**：30/30 通过。**任何一条失败，短路整体关闭**，只保留 P0 记录。

这条不是"应该测"，是**唯一能决定上线与否的一条**。信任一旦破了，前面所有功能都白做。

### V5｜写入开销

**假设**：单次写入增量 p95 < 10ms，容量 < 5% 库容增长。

**方法**：本地压测 1000 次 ASK（样例数据），对比开/关记录；按 §4.3 估算 12 个月容量。

**判据**：延迟增量 < 10ms 且 12 个月容量 < 5 GB。

**失败退路**：改为异步批量写（每 100 条或每 5 秒 flush），但必须保留"记录失败可告警"，不能静默丢。

### V6｜隔离与导出

**方法**：

- 跨租户：A 的记录在 B 的会话里读不到、复用不了（RLS + 查询条件双保险）；
- 导出：整库导出包含 `queries.jsonl`，且不含其他人工作区的记录。

**判据**：跨租户用例全部 404；导出文件在无平台环境下可读。

**产品决策待定**：查询记录是否默认进导出包？**建议进**，否则"三个月后能查出这段字怎么来的"不成立；但提供 `--no-queries` 开关，因为用户原话可能含敏感信息。

---

## 10. 分阶段落地

| 阶段 | 内容 | 工期 | 前置 |
|---|---|---|---|
| **P-1** | 消掉 `_retrieve` 的双次 embedding（传向量） | 0.5 天 | 无 |
| **P0** | `0023_query_records` 迁移 + W1/W2/W3 写入 + RLS + 测试 | 2 天 | V4 用例先写好 |
| **P1** | 归一化 + 指标看板（仍不短路） | 1 天 | 攒满 4 周数据 |
| **P2** | L1 + L2 短路，默认关，灰度 | 3 天 | V1、V2、V4 通过 |
| **P3** | L3 增量复用 | 5 天 | V3 通过 |

**P-1 为什么单独列**：它不依赖任何 schema，改的是"把已经支持的向量参数用起来"，风险接近零，收益立刻可见（一次 ASK 少一次 embedding 调用）。**先做这个，能验证"减少重复计算"这件事本身值得做。**

**P0 与 PRD 的对应**：`docs/PRD.md` §13.1 的 S2 W1 增加一项，与状态收敛、原子改造并行。它不阻塞主线，但越早埋点越早攒数据。

**P2 的灰度**：按 workspace 白名单开启，先跑 2 周，对比"复用组 vs 对照组"的追问率。追问率上升 = 复用在害人，立刻回滚。

---

## 11. 测试清单

| ID | 类型 | 内容 | 判据 |
|---|---|---|---|
| TC-QUERY-01 | 单测 | 归一化六步：20 组输入输出 | 全部匹配 |
| TC-QUERY-02 | 单测 | `same_snapshot` 四个字段各变一次 | 四次都判失效 |
| TC-QUERY-03 | 集成 | 记录的 `hits` == 实际喂给模型的引用集 | 集合相等 |
| TC-QUERY-04 | 集成 | 一次 ASK 只产生 1 条 `query_records` | 计数 == 1 |
| TC-QUERY-05 | 集成 | 空结果写 `outcome='EMPTY'` 且不参与复用 | 第二次仍重查 |
| TC-QUERY-06 | 集成 | 改稿后同一问不复用 | `reused_from IS NULL` |
| TC-QUERY-07 | 集成 | 复用命中时 `outcome='REUSED'` 且 `reuse_of` 指向原记录 | 外键正确 |
| TC-QUERY-08 | 跨租户 | A 的记录对 B 不可见、不可复用 | 404 / 0 行 |
| TC-QUERY-09 | 回归 | 现有 `SearchHit` / `AskSendOut` 字段不变 | 快照对比 |
| TC-QUERY-10 | 迁移 | `upgrade` → `downgrade` → `upgrade`；`alembic check` 空 diff | 无残留 |
| TC-QUERY-11 | 压测 | 开/关记录的 p95 延迟差 | <10ms |
| TC-QUERY-12 | 导出 | `queries.jsonl` 完整性 + 可关闭 | 无平台可读 |

---

## 12. 反模式

写下来是因为这些做法都"看起来更聪明"，但会让系统变脆：

| # | 反模式 | 后果 |
|---|---|---|
| 1 | 把结论/摘要也存进 `query_records` | 它就开始需要衰减与冲突消解，退化成记忆系统 |
| 2 | 命中缓存直接返回旧答案，不校验快照 | 用户改完稿拿到旧内容，信任一次性崩塌 |
| 3 | 复用空结果 | 用户永远"找不到"，还以为自己没导入 |
| 4 | 在 `search_by_vector` 内部写记录 | 测试被污染，批量任务写爆表 |
| 5 | 把"短路率"设成 KPI | 会诱导错误复用（多复用 = 好看），与正确性直接冲突 |
| 6 | 用 embedding 做主键去重 | 浮点不稳定，同一句话两次向量不完全相同 |
| 7 | 复用跨源混合榜单的排序 | 把 §2.3 的偏移一起复用 |
| 8 | 后台异步写且失败静默 | 记录缺了没人知道，复用决策基于残缺数据 |

**关于第 5 条的进一步说明**：短路率是**成本指标**，不是成功指标。它可以用来回答"这个优化值不值"，但不能进 OKR —— 一旦进 OKR，团队会开始优化"复用得多"，而不是"复用得对"。正确性指标应该是"复用后未被用户重问的比例"。

---

## 13. 附录：只读探针

以下 SQL 可直接对开发库执行，**只读，不修改任何数据**。

```sql
-- 1. 存量规模
SELECT 'contents' t, count(*) FROM contents
UNION ALL SELECT 'content_chunks', count(*) FROM content_chunks
UNION ALL SELECT 'knowledge_assets', count(*) FROM knowledge_assets
UNION ALL SELECT 'retrieval_traces', count(*) FROM retrieval_traces;

-- 2. 现有轨迹的完全重复率
SELECT round(100.0 * (1 - count(DISTINCT query)::numeric / count(*)), 1) AS dup_pct
  FROM retrieval_traces;

-- 3. 重复的具体形态（是否同日重跑）
SELECT query, count(*) n, min(created_at)::date first, max(created_at)::date last
  FROM retrieval_traces GROUP BY query HAVING count(*) > 1 ORDER BY n DESC LIMIT 10;

-- 4. 分块分布（判断 L3 影响面的基线）
SELECT count(*) AS contents_total,
       count(*) FILTER (WHERE EXISTS (
           SELECT 1 FROM content_chunks c WHERE c.content_id = x.id)) AS with_chunks
  FROM contents x;

SELECT round(avg(n), 1) AS avg_chunks_per_content
  FROM (SELECT content_id, count(*) n FROM content_chunks GROUP BY content_id) s;

-- 5. 问答侧样本量（判断能否离线测重复率）
SELECT kind, count(*) FROM conversations GROUP BY kind;
SELECT count(*) FROM conversation_messages WHERE role = 'user';

-- 6. 容量基线
SELECT pg_size_pretty(pg_database_size('xing')) AS db_size;
SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','pg_trgm');
```

**P0 上线后追加**（届时才有 `query_records`）：

```sql
-- 7. 意图重复率（V1 的主指标）
SELECT round(100.0 * (1 - count(DISTINCT intent_hash)::numeric / count(*)), 1) dup_pct
  FROM query_records WHERE created_at > now() - interval '28 days';

-- 8. 重复是否集中在少数用户
SELECT workspace_id, count(*) total, count(DISTINCT intent_hash) uniq,
       round(100.0 * (1 - count(DISTINCT intent_hash)::numeric / count(*)), 1) dup_pct
  FROM query_records GROUP BY workspace_id HAVING count(*) > 20 ORDER BY dup_pct DESC;

-- 9. 归一化后的近似重复（粗看规则是否有效）
SELECT a.intent_norm, b.intent_norm, round(similarity(a.intent_norm, b.intent_norm)::numeric, 2) sim
  FROM query_records a JOIN query_records b
    ON a.id < b.id AND a.workspace_id = b.workspace_id
 WHERE similarity(a.intent_norm, b.intent_norm) > 0.55
 ORDER BY sim DESC LIMIT 20;
```

---

## 14. 与 PRD 的对应

| 本文 | PRD |
|---|---|
| §0 结论 | §7.7 F7 |
| §1 概念界定 | §2.4 T6「可积累」 |
| §4 数据模型 | §10.2 `query_records`、§10.3 迁移 `0023` |
| §8 三级短路 | §7.7 F7-05~F7-08 |
| §9 验证计划 | §14.2 H6、§13.1 W1 |
| §12 反模式 | §14.1 RK-11、RK-12 |

---

**下一步**：本文不产生任何代码。评审通过后，先做 P-1（半天，零 schema）与 V4 的 30 个用例设计，再开 P0 迁移。
