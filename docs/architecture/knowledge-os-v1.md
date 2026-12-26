# 知识库重设计：从证据仓库到创作操作系统（v1）

> **本文是什么**：对现有知识库与其上下游（定位、组织、质量、流程、工具五层）的一次完整审计结论，
> 以及一份按迁移可落地的目标结构。
>
> **本文不是什么**：不是 as-built 的替代品（那仍以 `as-built.md` 为准），也不是 PRD。
> 它只回答一个问题——**要让这套库从"存得住、查得到"变成"调得动、可复盘"，结构上要改什么。**
>
> **结构唯一真相源（2026-12-25 加注）**：分层结构以 [`layers-v3.md`](layers-v3.md) 为准；本文作为审计证据附录保留。
>
> 配套阅读：`docs/architecture/as-built.md`（现状全貌）、`design.md`（桌面端界面规范）、
> `docs/TOPIC_PIPELINE.md`（七环）、`docs/QUERY_LAYER_DESIGN.md`（检索）。

---

## 0. 结论

**现状是"证据型仓库 + 检索服务"，不是"创作操作系统"。**

它有三件事做得比同类系统好，值得在重设计中**保留不动**：

1. **原子钉版本**：`knowledge_items.source_version_number` 让引文永远可机检；改稿不会让旧结论变成悬空引用。
2. **引文机检**：`extractor.py` 要求 `quote` 去空白后必须是当前版本正文的子串，不满足就丢弃，不做修正。
3. **混合检索**：一条 SQL 内两臂 RRF（k=60），`ef_search=100` + `iterative_scan` 防 post-filter 塌陷。

它有五个 P0 缺口，全部集中在"**连接**"与"**闭环**"：

| # | 缺口 | 后果 |
|---|---|---|
| P0-1 | 知识条目与选题 / 栏目无任何关联 | 素材挂不到选题上；定位层管不到素材 |
| P0-2 | 导入资料不抽原子，一个文件 = 一条 item（`handler.py:122`，`kind` 写死 KNOWLEDGE） | 素材只能"整篇被引用"，不能"某一句被引用" |
| P0-3 | 检索是纯读，不记账 | 调用率、复用率算不出来——而这两个正是判断好坏的标准 |
| P0-4 | 定稿后没有下游（全仓库无 `Publication(` 写入） | 复盘层表全、管线空，回流不存在 |
| P0-5 | 知识库不可导出，且 Markdown 上传即被拍平（`parser.py:115`） | 声明"不锁死平台"，但唯一带不走的就是知识库 |

**目标形态一句话**：把知识库从"按内容类型分池的平面"，改成"**按输出组织、带连接和记账的三层结构**"，
并把复盘作为一条回流边接回加工层。

```
        ┌──────────────── 定位层（已有，接线即可）────────────────┐
        │  ip_profiles · strategies → workspace_briefs → 判据     │
        └───────────────────────┬────────────────────────────────┘
                                │ pillar_id（新）
 捕获 ──→ 加工 ──→ 连接 ──→ 输出 ──→ 登记 ──→ 采集 ──→ 复盘
  ↑        ↑        ↑        ↑                          │
  └────────┴────────┴────────┴──────────────────────────┘
                 复盘回流的候选原子
```

---

## 1. 审计结论

### 1.1 六层评分

| 层 | 现状 | 关键证据 | 评级 |
|---|---|---|---|
| 定位层 | 版本化配置，可编译成可核验判据；只服务选题与写作 | `services/brief_service.py`、`context/builder.py` | **B+** |
| 结构层 | 三表（assets / items / chunks）职责清晰；六库缺两库 | `models/knowledge.py` | **C** |
| 组织层 | 原子化只覆盖自写内容；标签不挂知识条目；零连接；列表无分页 | `knowledge/handler.py:122`、`taxonomy.py:198`、`api/v1/knowledge/knowledge.py:189` | **D** |
| 质量层 | 可溯源强；无来源分级、无版权、无反方证据接入 | `knowledge/extractor.py`、`knowledge.py` 字段表 | **B** |
| 流程层 | 捕获/加工/输出生产级；连接断；复盘空转 | 无 `Publication(` 写入；`builder.build()` 无 `topic_id` | **C+** |
| 工具层 | 内部 AI 友好；导出只覆盖稿件；无备份、无 MCP | `services/export_service.py`、`Makefile` | **C** |

### 1.2 完整问题清单

**P0（不做则形态不成立）**

1. 无连接层：`knowledge_items` 无标签、无 `topic_id`、无 `pillar_id`。
2. 导入资料不原子化：整份文档一条 item，`kind` 恒为 `KNOWLEDGE`。
3. 调用不可度量：`retrieval/service.py` 的 SQL 不写任何计数；`memory_items` 有 `use_count`，知识库没有。
4. 复盘无管线：`publications` / `performance_snapshots` / `feedback` 三表零写入。
5. 出口缺失：导出只查 `Content`；`_load_export_assets` 无 knowledge 分支；导出上限 200 篇。

**P1（影响正确性与规模）**

6. 标签体系（六受控维度）只挂 `contents`，不挂知识条目与知识资产。
7. 栏目两处定义：`ip_content_pillars` 表 与 `strategy_config.pillars` 数组，无同步机制。
8. 写作证据错位：`build()` 无 `topic_id`，evidence 段按 `discovered_at` 取最近事件，不是本选题的证据。
9. `knowledge_items.kind` 注释写 6 类（含 PRODUCT/BRAND），`extractor` 只产 4 类。
10. `visibility` 建了但检索不按它过滤，默认 `PRIVATE` 形同虚设。
11. 列表无游标：`limit ≤ 200` + `created_at DESC`，超过 200 条在 UI 上翻不到。
12. `docs/API.md` 停在 v0.1（39 端点），无知识库章节。

**P2（体验与健壮性）**

13. 无统一收件箱、无轻量捕获（存一句话要走完整上传）。
14. 无结构模板实体（只有 `contents.asset_type='TEMPLATE'` 这个枚举值）。
15. 备份无自动化：Makefile 无 dump/restore，`backups/` 是人工杂物间。
16. 写作入口四条（七环 / `plan_content` / recipes `article_*` / creative brief→draft），边界靠文档。

---

## 2. 目标形态

### 2.1 三个决定

**决定一：六库不建六个物理库。**
选题库就是 `topics`，成品复盘库就是 `contents` + `publications` + `performance_snapshots`，
事实核查库就是 `claims` + `claim_evidence` + `evidence_spans`。再建一层"库"只会有第二个真相。
知识侧只需要一个**分区维度** `library`，把条目归到观点 / 素材 / 事实 / 收件箱。

**决定二：观点库分两处，职责不同，不合并。**

| | `memory_items` | `knowledge_items(library='OPINION')` |
|---|---|---|
| 是什么 | 我现在的看法（可被自己推翻） | 我可以引用的一段判断（有原文、有版本） |
| 时态 | 双时态，`superseded_by` 关旧开新 | 不可变，随来源版本重抽 |
| 可见性 | `scope = USER` 私人 | 工作区可检索 |
| 调用计数 | 已有 `use_count` | 本次新增 |

合并会让"改主意"变成"删证据"，这是两类完全不同的生命周期。

**决定三：连接用关联表，不用 JSONB 数组。**
`topic_knowledge` 是行，不是 `topics.brief` 里的一个 id 列表——因为要按 item 反查"它支撑了哪些选题"，
JSONB 反查要全表扫。

### 2.2 六库落点

| 你的六库 | 落在哪 | 现状 |
|---|---|---|
| 1 选题库 | `topics` + `topic_events` + `external_events` + `creative_ideas` | ✅ 有 |
| 2 观点库 | `memory_items`（私人）+ `knowledge_items(library='OPINION')`（可引用） | ⚠️ 有，但未分区 |
| 3 素材库 | `knowledge_items(library='MATERIAL')` + `knowledge_assets` | ⚠️ 有，未原子化 |
| 4 事实核查库 | `claims` / `claim_evidence` / `evidence_spans` + `knowledge_items(library='FACT')` | ⚠️ 有，未接线 |
| 5 结构模板库 | **新建** `knowledge_templates` | ❌ 无 |
| 6 成品与复盘库 | `contents` / `publications` / `performance_snapshots` / `feedback` | ⚠️ 有，零写入 |

### 2.3 五条设计原则

1. **一条原子一个判断**；拆不开的整篇素材必须显式标成 `granularity='DOCUMENT'`，不能伪装成原子。
2. **连接是一等公民**：一条原子必须能回答"支撑谁、被谁用"。
3. **只加能过滤的字段**：新增一个列，必须同时有一个查询在用；否则是注释不是结构。
4. **读也要记账**：调用率是这套系统的核心指标，检索必须留下痕迹。
5. **能进必须能出**：任何进入知识库的东西，都要有一条带元数据的导出通路。

---

## 3. 数据模型

### 3.1 不动的东西

`knowledge_assets` / `knowledge_chunks` 的结构不改：

- `knowledge_chunks.embedding` 保持 `Vector(1024)`。改维度是一次全量重算，必须是独立迁移。
- `tsv` 保持 `Computed` + `to_tsvector('simple', coalesce(content_tokens, content))`。
- 分块参数 512 / 64 不变。

唯一要动的是**解析行为**（见 §7.2），那会改变 `content` 的文本内容，需要一次 reindex。

### 3.2 `knowledge_items` 扩列

```sql
ALTER TABLE knowledge_items
  ADD COLUMN library       text NOT NULL DEFAULT 'MATERIAL',
  ADD COLUMN granularity   text NOT NULL DEFAULT 'DOCUMENT',
  ADD COLUMN pillar_id     uuid,
  ADD COLUMN source_grade  text,
  ADD COLUMN rights        text NOT NULL DEFAULT 'UNKNOWN',
  ADD COLUMN event_at      date,
  ADD COLUMN source_url    text,
  ADD COLUMN summary       text,
  ADD COLUMN created_by    uuid,
  ADD COLUMN origin        text NOT NULL DEFAULT 'UPLOAD';
```

语义与约束：

| 列 | 取值 | 为什么需要 |
|---|---|---|
| `library` | `INBOX` / `OPINION` / `MATERIAL` / `FACT` | 六库在知识侧的分区；也是过滤与 facet 的第一维 |
| `granularity` | `ATOM` / `DOCUMENT` | 诚实表达"这条是判断还是整篇"；检索可据此降权整篇 |
| `pillar_id` | → `ip_content_pillars(id)` | 让"知识库围绕输出组织"成立 |
| `source_grade` | `PRIMARY` / `AUTHORITY` / `MEDIA` / `EXPERIENCE` / `RUMOR` | 你说的五级可信度；`confidence` 是模型自述，不是来源分级 |
| `rights` | `UNKNOWN` / `OWN` / `LICENSED` / `QUOTE_ONLY` / `FORBIDDEN` | 素材库不是搬运库 |
| `event_at` | date | 事件发生时间，与 `created_at`（入库）、`valid_from`（时效）三者不同 |
| `source_url` | text | 现在只有 asset 文件名；网页素材需要原始链接 |
| `summary` | text | 一行为摘要，避免列表每次截 160 字 |
| `created_by` | → `users(id)` | `visibility='PRIVATE'` 没有归属人就没法实现 |
| `origin` | `UPLOAD` / `CONTENT` / `API` / `MANUAL` / `RETRO` | 复盘回流的原子要能与人工录入区分 |

约束：

```sql
ALTER TABLE knowledge_items
  ADD CONSTRAINT knowledge_items_library_check
    CHECK (library IN ('INBOX','OPINION','MATERIAL','FACT')),
  ADD CONSTRAINT knowledge_items_granularity_check
    CHECK (granularity IN ('ATOM','DOCUMENT')),
  ADD CONSTRAINT knowledge_items_source_grade_check
    CHECK (source_grade IS NULL OR source_grade IN
           ('PRIMARY','AUTHORITY','MEDIA','EXPERIENCE','RUMOR')),
  ADD CONSTRAINT knowledge_items_rights_check
    CHECK (rights IN ('UNKNOWN','OWN','LICENSED','QUOTE_ONLY','FORBIDDEN')),
  ADD CONSTRAINT knowledge_items_pillar_id_fkey
    FOREIGN KEY (pillar_id) REFERENCES ip_content_pillars (id) ON DELETE SET NULL,
  ADD CONSTRAINT knowledge_items_created_by_fkey
    FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE SET NULL;
```

回填（同一迁移，顺序不能反）：

```sql
-- 从稿件抽出的原子是 ATOM；导入资料是 DOCUMENT（这正是要在 P1 修的事）
UPDATE knowledge_items
   SET granularity = CASE WHEN source_asset_id IS NOT NULL THEN 'ATOM' ELSE 'DOCUMENT' END;

-- 现有 OPINION 归观点，CASE/EXPERIENCE 归素材，其余导入资料归素材
UPDATE knowledge_items
   SET library = CASE kind
                   WHEN 'OPINION' THEN 'OPINION'
                   WHEN 'FACT' THEN 'FACT'
                   ELSE 'MATERIAL'
                 END;
```

> **注意**：`kind` 的注释必须同步改成 4 类。模型注释里那 6 类
> （PRODUCT/BRAND）从来没有被写入过，前端若按注释做了筛选器，那两个值永远筛不出东西。

索引：

```sql
CREATE INDEX idx_knowledge_items_ws_library ON knowledge_items (workspace_id, library, kind);
CREATE INDEX idx_knowledge_items_ws_pillar  ON knowledge_items (workspace_id, pillar_id)
  WHERE pillar_id IS NOT NULL;
```

### 3.3 新表：`knowledge_item_tags`

复用现有受控词表（`content_tags` 六维度），不新建第二套标签。

```sql
CREATE TABLE knowledge_item_tags (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    item_id     uuid NOT NULL,
    tag_id      uuid NOT NULL,
    confidence  numeric(4,3) NOT NULL DEFAULT 1.0,
    source      text NOT NULL DEFAULT 'HUMAN',   -- AI / HUMAN
    created_at  timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT knowledge_item_tags_workspace_id_fkey
        FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_item_tags_item_id_fkey
        FOREIGN KEY (item_id) REFERENCES knowledge_items (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_item_tags_tag_id_fkey
        FOREIGN KEY (tag_id) REFERENCES content_tags (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_item_tags_item_tag_key UNIQUE (item_id, tag_id),
    CONSTRAINT knowledge_item_tags_source_check CHECK (source IN ('AI','HUMAN')),
    CONSTRAINT knowledge_item_tags_confidence_check CHECK (confidence >= 0 AND confidence <= 1)
);

CREATE INDEX idx_knowledge_item_tags_tag ON knowledge_item_tags (workspace_id, tag_id);
```

为什么复用而不是新建维度：改一处词表要同时改两个地方，这是 §1.2 第 7 条的同一个病。
`content_tags` 的 `TOPIC/AUDIENCE/FUNNEL/GENRE/CHANNEL/SENSITIVITY` 本身就是
"领域 + 类型 + 场景"三色标签，够用。

### 3.4 新表：`topic_knowledge`

```sql
CREATE TABLE topic_knowledge (
    workspace_id uuid NOT NULL,
    topic_id     uuid NOT NULL,
    item_id      uuid NOT NULL,
    relation     text NOT NULL DEFAULT 'SUPPORTS',
    weight       numeric(4,3) NOT NULL DEFAULT 1.0,
    note         text,
    created_by   uuid,
    created_at   timestamptz NOT NULL DEFAULT now(),

    PRIMARY KEY (topic_id, item_id, relation),
    CONSTRAINT topic_knowledge_workspace_id_fkey
        FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
    CONSTRAINT topic_knowledge_topic_id_fkey
        FOREIGN KEY (topic_id) REFERENCES topics (id) ON DELETE CASCADE,
    CONSTRAINT topic_knowledge_item_id_fkey
        FOREIGN KEY (item_id) REFERENCES knowledge_items (id) ON DELETE CASCADE,
    CONSTRAINT topic_knowledge_relation_check
        CHECK (relation IN ('SUPPORTS','ILLUSTRATES','CONTRASTS','SOURCE')),
    CONSTRAINT topic_knowledge_weight_check CHECK (weight >= 0 AND weight <= 1)
);

CREATE INDEX idx_topic_knowledge_item ON topic_knowledge (workspace_id, item_id);
```

`relation` 里的 `CONTRASTS` 就是"反方证据"的落点——这一列让 §4 里的
"记录反方观点"从一个倡议变成一次外键。

### 3.5 新表：`knowledge_usage_daily`

**为什么不是只加 `use_count` 计数列**：计数只能回答"有没有被用过"，回答不了
"最近 30 天的调用率"。而调用率是带时间窗的指标，必须按天落库。

```sql
CREATE TABLE knowledge_usage_daily (
    workspace_id uuid NOT NULL,
    item_id      uuid NOT NULL,
    day          date NOT NULL,
    hits         integer NOT NULL DEFAULT 0,
    last_hit_at  timestamptz NOT NULL DEFAULT now(),

    PRIMARY KEY (item_id, day),
    CONSTRAINT knowledge_usage_daily_workspace_id_fkey
        FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_usage_daily_item_id_fkey
        FOREIGN KEY (item_id) REFERENCES knowledge_items (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_usage_daily_hits_check CHECK (hits > 0)
);

CREATE INDEX idx_knowledge_usage_ws_day ON knowledge_usage_daily (workspace_id, day);
```

一次检索只写**一条语句**：

```sql
INSERT INTO knowledge_usage_daily (workspace_id, item_id, day, hits, last_hit_at)
SELECT :ws, item_id, CURRENT_DATE, 1, now() FROM unnest(:item_ids::uuid[]) AS item_id
ON CONFLICT (item_id, day)
DO UPDATE SET hits = knowledge_usage_daily.hits + 1, last_hit_at = now();
```

同时在 `knowledge_items` 保留两个冗余列，供排序与"最近用过"展示：

```sql
ALTER TABLE knowledge_items
  ADD COLUMN use_count    integer NOT NULL DEFAULT 0,
  ADD COLUMN last_used_at timestamptz;
```

这两列是**派生缓存**，权威值是 `knowledge_usage_daily` 的按天聚合。允许它们短暂落后，
但任何"重算"脚本必须先清后写，不能累加（否则重跑一次计数翻倍）。

### 3.6 新表：`knowledge_item_refs`（P1，可延后）

```sql
CREATE TABLE knowledge_item_refs (
    workspace_id  uuid NOT NULL,
    from_item_id  uuid NOT NULL,
    to_item_id    uuid NOT NULL,
    relation      text NOT NULL,          -- SUPPORTS / CONTRADICTS / EXTENDS
    created_by    uuid,
    created_at    timestamptz NOT NULL DEFAULT now(),

    PRIMARY KEY (from_item_id, to_item_id, relation),
    CONSTRAINT knowledge_item_refs_from_item_id_fkey
        FOREIGN KEY (from_item_id) REFERENCES knowledge_items (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_item_refs_to_item_id_fkey
        FOREIGN KEY (to_item_id) REFERENCES knowledge_items (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_item_refs_relation_check
        CHECK (relation IN ('SUPPORTS','CONTRADICTS','EXTENDS')),
    CONSTRAINT knowledge_item_refs_no_self CHECK (from_item_id <> to_item_id)
);
```

### 3.7 新表：`knowledge_templates`

```sql
CREATE TABLE knowledge_templates (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id  uuid NOT NULL,
    name          text NOT NULL,
    template_kind text NOT NULL,          -- OPENING / ARGUMENT / LIST / STORY / CONTRAST / RETRO
    skeleton      text NOT NULL,          -- 带占位符的骨架，如「现象：{scene}\n反常识：{claim}」
    variables     jsonb NOT NULL DEFAULT '[]'::jsonb,
    example_content_id uuid,
    use_count     integer NOT NULL DEFAULT 0,
    status        text NOT NULL DEFAULT 'ACTIVE',
    created_by    uuid,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT knowledge_templates_workspace_id_fkey
        FOREIGN KEY (workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE,
    CONSTRAINT knowledge_templates_example_content_id_fkey
        FOREIGN KEY (example_content_id) REFERENCES contents (id) ON DELETE SET NULL,
    CONSTRAINT knowledge_templates_workspace_name_key UNIQUE (workspace_id, name),
    CONSTRAINT knowledge_templates_kind_check
        CHECK (template_kind IN ('OPENING','ARGUMENT','LIST','STORY','CONTRAST','RETRO')),
    CONSTRAINT knowledge_templates_status_check CHECK (status IN ('ACTIVE','ARCHIVED'))
);
```

`contents.asset_type='TEMPLATE'` 保留不动：它表示"这篇稿子是一份模板"，是内容；
`knowledge_templates` 表示"这套结构可以被套用"，是工具。两者不重复。

### 3.8 RLS 与授权（所有新表都必须做）

```sql
ALTER TABLE knowledge_item_tags    ENABLE ROW LEVEL SECURITY;
ALTER TABLE topic_knowledge        ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge_usage_daily  ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge_item_refs    ENABLE ROW LEVEL SECURITY;
ALTER TABLE knowledge_templates    ENABLE ROW LEVEL SECURITY;

-- 每张表一条 policy，写法与 0014 一致
CREATE POLICY knowledge_item_tags_workspace_policy ON knowledge_item_tags
FOR ALL USING (workspace_id = app.current_workspace_id() AND app.is_workspace_member(workspace_id))
    WITH CHECK (workspace_id = app.current_workspace_id() AND app.is_workspace_member(workspace_id));
```

> **这一条是上线事故的高发点**：RLS 一旦开启而没有 policy，应用侧读到的是**零行**，
> 不报错。表现是"上线后知识库空了"。迁移里建表、建 policy、授权三段必须在同一个 revision 内。
>
> `xing_app` 需要 `SELECT/INSERT/UPDATE/DELETE`；`xing_worker` 只需要
> `SELECT/INSERT/UPDATE`（worker 不该删用户条目），并同步更新 `scripts/worker_role.sql`。

---

## 4. 检索与记账

### 4.1 过滤面（在 SQL 内完成，不搬进 Python）

`retrieval/service.py` 的两臂各加同一组谓词：

```sql
AND (:libraries_csv = '' OR i.library = ANY(string_to_array(:libraries_csv, ',')))
AND (:pillars_csv   = '' OR i.pillar_id = ANY(string_to_array(:pillars_csv, ',')::uuid[]))
AND (:tag_ids_csv   = '' OR i.id IN (
        SELECT it.item_id FROM knowledge_item_tags it
         WHERE it.tag_id = ANY(string_to_array(:tag_ids_csv, ',')::uuid[])))
AND (c.id IS NULL OR i.visibility <> 'PRIVATE' OR i.created_by = :viewer)
AND (:min_grade IS NULL OR i.source_grade IS NOT NULL AND i.source_grade <= :min_grade)
```

最后一条 `visibility` 是修 §1.2 第 10 条：要么让它生效，要么删掉这个字段。
建议生效——`PRIVATE` 表示"只有创建者能召回"，`WORKSPACE` 表示工作区可召回。

### 4.2 为什么不给 `pillar` 加权

RRF 的全部价值在于"只用名次"，两个榜单的名次是同一种东西，所以没有可以调错的权重。
引入"同栏目 ×1.15"就是重新发明一个编出来的系数——换一份语料就得重调。
需要"优先本栏目"时，用**过滤**（`pillars_csv`），不用加权。

同理，`granularity='DOCUMENT'` 的整篇素材不做降权，而是通过
**切片粒度**自然竞争：整篇切成 512 token 的块，本来就不会因为"长"而占优。

### 4.3 记一笔的代价

同步写：一次搜索多一次 `INSERT ... ON CONFLICT`，与检索同事务。
**接受这个代价**，理由是——批量异步会丢"用户看到了但搜索后立刻关页"的那一批，
而调用率这个指标最怕的正是系统性漏记。

代价上限可估：默认 `k=8`，一天 200 次搜索 ≈ 1600 次 upsert，落在
`(item_id, day)` 主键上，是纯内存操作。

### 4.4 facets 与游标

```http
GET /workspaces/{ws}/knowledge/facets
→ { "library": {"MATERIAL": 120, "OPINION": 34},
    "kind": {"CASE": 40, "EXPERIENCE": 22},
    "source_grade": {"PRIMARY": 12},
    "pillar": [{"id": "...", "name": "AI 落地", "count": 31}] }
```

列表改游标（keyset），不再用 `limit`：

```http
GET /workspaces/{ws}/knowledge/items?cursor=<base64(created_at,id)>&limit=50
```

`created_at DESC, id DESC` 上建索引即可；`limit` 上限保留 200，但不再是唯一入口。

---

## 5. 定位层接线

**目标：栏目只有一个事实源。**

现状：`brief_service` 读 `strategy_config.pillars`（数组），`context/builder._pillar_section`
读 `ip_content_pillars`（表）。两处同名不同寿命。

处理步骤：

1. 数据迁移脚本（幂等，按 `name` 去重）：把每个工作区 `strategy_config.pillars[].name`
   导入 `ip_content_pillars`，`weight` 取 `share`，已存在则跳过。
2. `brief_service` 编译时 `pillar_id` 由表解析，不再依赖数组下标；配置里只剩 `pillar_id` + `rule`。
3. `build()` 增加 `topic_id`：

```python
async def build(session, *, workspace_id, query="", purpose="draft",
                budget_tokens=DEFAULT_BUDGET, kinds=None, content_type="GENERAL",
                topic_id: UUID | None = None) -> WritingContext:
```

有 `topic_id` 时：

- `evidence` 段先放该 topic 的 `topic_events` + `claims`（按 `weight` 降序），
  再按 `discovered_at` 补最近事件。**这就是修 §1.2 第 8 条**——现在深入阶段采的证据
  和成稿时喂给模型的证据不是同一批。
- `knowledge` 检索的 `pillars` 取该 topic 的 `fit pillar`，`query` = `title + angle + audience`。

---

## 6. 流程层补齐

### 6.1 捕获：统一入口

新增一个端点，落 `library='INBOX'`、`granularity='ATOM'`、`origin='API'`：

```http
POST /workspaces/{ws}/knowledge/capture
{ "text": "...", "url": null, "kind": null }
```

`INBOX` 不是第七个库，是**未分类状态**：配一个"收件箱"视图（`library='INBOX'`）
与一条每周清空提醒。这解决 §1.2 第 13 条，也让"随手记"不必走完整上传。

### 6.2 加工：导入资料也抽原子

两条路径，按文档长度分派：

- `char_count <= 4000`：整篇当一条 `DOCUMENT` 素材，不调模型。
- 更长：入队 `extract_atoms`，`source` 指向 `asset_id`（新分支），产出多条
  `granularity='ATOM'`；`source_version_number` 为空，因为资产没有版本号。
  原文保留为一条 `DOCUMENT`（`kind` 取解析类型），供"整篇引用"用。

`extractor.py` 的三条防线全部复用：`quote` 去空白子串校验、不修正、先调模型后开短事务。
新增的只是 `source = asset` 这个分支，不改校验。

### 6.3 连接：topic ↔ item

三个动作，都要落 `topic_knowledge`：

| 动作 | 谁做 | 写入 |
|---|---|---|
| `deepen_topic` 采到证据后，顺手把同主题的已有素材挂上 | worker | `relation='SUPPORTS'`，`weight` 由模型给、可空 |
| 写作前检索，命中且 `fit` 高的自动挂 | worker | `relation='ILLUSTRATES'`，`note='auto'` |
| 人手动挂 / 取消 | 人 | 全字段 |

反方：`relation='CONTRASTS'`。一条素材可以被挂成"支持"和"反方"两次——
这不是矛盾，是两个不同选题用同一份材料的不同侧面。

### 6.4 输出：登记发布（补 P0-4）

`publications` 表已经够用，只缺写入：

```http
POST /workspaces/{ws}/contents/{id}/publish
{ "platform": "wechat", "publish_url": "...", "published_at": "..." }
```

服务端做三件事：写 `productions`（若无）→ 写 `publications(status='PUBLISHED')`
→ 记 `activity_events`。**不需要新表，只需要一个端点。**

### 6.5 复盘：采集与周复盘

**指标采集先手工**，不等平台 API：

```http
POST /workspaces/{ws}/publications/{id}/metrics
{ "age_bucket": "24H", "views": 3200, "likes": 88, "comments": 12,
  "shares": 6, "saves": 20, "completion_rate": 0.41 }
```

UPSERT 到 `performance_snapshots`（唯一键 `(publication_id, age_bucket)` 已存在）。

**周复盘任务** `weekly_review`，产出四段（复用 `daily_digests` 表，加 `period` 列 `DAY|WEEK`）：

1. 本周发布与表现：按 `pillar` / `template_kind` / 开场类型分组的中位完读率。
2. 未闭环清单：`INBOX` 未清、`confirmed_by_user=false` 的原子、未挂选题的素材。
3. 可复用段：完读率前 10% 的发布，其正文中段落 → 候选原子（`origin='RETRO'`，
   `confirmed_by_user=false`，等人确认）。
4. 一个建议：本周表现最好与最差的栏目差额，指向 `strategies` 的下一步调整。

第 3 条是"复盘回流"的唯一实现路径——**没有它，复盘只是看报表**。

---

## 7. 工具层

### 7.1 导出知识库

复用 `export_service` 的格式约定，新增：

```
xing-export-<stamp>.zip
├── assets/           # 稿件，现状不变
├── atoms/            # 新增：knowledge_items → *.md
│   └── <title>-<id8>.md   # front matter: library/kind/pillar/tags/source_grade/quote/version
├── knowledge/        # 新增：上传原件 + meta.json（assets 的字节与 sha256）
├── manifest.json
└── relations.json    # 新增 atom→topic、atom→atom 两类关系
```

格式版本升到 `xing.export.v2`，`v1` 的读取方按缺字段处理即可，不破坏兼容。

`MAX_SYNC_EXPORT_ASSETS=200` 保持不变，但**知识导出按分页打包**：10 个批次，
避免"写了三年的号整库导不出来"。

### 7.2 Markdown 解析保结构

`parser.parse_document` 现在把 `MARKDOWN` 和 `TEXT` 送进同一条
`_normalize(_decode_text(data))`，标题层级、列表、代码块在入库时就没了。

改法：`kind == 'MARKDOWN'` 时只做 `_decode_text` + 换行归一，**不过 `_normalize`**。
代价是一次全量 reindex（`content` 变了，`content_tokens`、`embedding`、`tsv` 都要重算），
必须和解析改动同一个发布窗口，否则新旧文本混在一个索引里。

### 7.3 MCP 薄壳

不做完整 SDK。把三个已有能力暴露成 MCP 工具：

| 工具 | 背后 |
|---|---|
| `knowledge.search` | `retrieval.service.search` |
| `knowledge.ask` | `ask_service.send_message` |
| `knowledge.capture` | §6.1 的端点 |

写工具只开 `capture`。`create_task` 之类不暴露——外部模型不该能触发整条流水线。

### 7.4 备份

```makefile
backup:            ## pg_dump + 对象存储同步，落到 backups/<date>/
	pg_dump "$(DATABASE_URL)" -Fc -f backups/$(shell date +%F)/db.dump
	aws s3 sync s3://$(BUCKET) backups/$(shell date +%F)/objects/
```

加一条 cron（每日）与一条 `restore` 目标。这不是格式问题，是"数据有没有第二条命"的问题。

---

## 8. 迁移计划

当前 head = `0073_slot_search_brief`。新增三个 revision，每个都可独立上线、可回滚。

### 0074_knowledge_organization（P0，1 周）

- `knowledge_items` 扩列 + 回填 + 索引（§3.2）
- `knowledge_item_tags`（§3.3）
- `knowledge_usage_daily` + 两个冗余列（§3.5）
- 五个新表的 RLS + 授权
- **应用侧**：检索过滤面（§4.1）、记账（§4.3）、facets、游标分页
- **回滚**：`downgrade` 删表删列；应用侧开关 `KNOWLEDGE_ORG_FILTERS=off`

### 0075_knowledge_connections（P0，1 周）

- `topic_knowledge`（§3.4）+ `knowledge_item_refs`（§3.6）
- **应用侧**：`build(topic_id)`、证据优先、`deepen_topic` 自动挂载
- **数据脚本**：`strategy_config.pillars` → `ip_content_pillars`（§5.1）
- **回滚**：删两表；`build()` 的 `topic_id` 有默认值 `None`，旧调用不受影响

### 0076_templates_and_export（P1，3 天）

- `knowledge_templates`（§3.7）
- **应用侧**：模板 CRUD、导出 `atoms/`（§7.1）、Markdown 保结构（§7.2）+ reindex 脚本
- **回滚**：删表；导出保持 `v1`

### 无迁移的改动（P1/P2）

- `publications` 写入端点（§6.4）
- 指标手工录入（§6.5）
- `weekly_review` 任务
- MCP 薄壳、备份
- `docs/API.md` 补知识库章节

### 顺序上的一条硬约束

**0074 必须先于 0075。** 连接表的主键是 `item_id`，而"哪些 item 属于哪个 library"
是 0074 才定义的；先建连接表会让自动挂载不知道去哪找素材。

---

## 9. 度量与验收

三个指标的定义必须写进代码，不能只写在 PPT 里。

| 指标 | 定义 | 口径（SQL 骨架） | 上线后 3 个月目标 |
|---|---|---|---|
| **调用率** | 30 天内被检索命中过的条目 / 活跃条目 | `count(distinct item_id) / count(*)` where `library <> 'INBOX'` and `day > current_date - 30` | ≥ 40% |
| **复用率** | 被 ≥2 个选题引用的条目 / 被引用条目 | `topic_knowledge` 按 `item_id` 分组 `count(distinct topic_id) >= 2` | ≥ 25% |
| **覆盖度** | 有 `pillar_id` 的条目占比 | `count(pillar_id) / count(*)` | ≥ 80% |
| **产出效率** | 每篇定稿的 token 成本 | `llm_calls` 按 `content_id` 聚合（现成） | 环比下降 |
| **返工率** | 每篇定稿的审核驳回次数 | `approvals` 按 `content_id` 聚合（现成） | ≤ 0.5 |

调用率低于 20% 说明检索没被用起来（或素材与产出无关），高于 80% 反而要警惕——
那意味着反复只用少数几条，库没有在长。

---

## 10. 不做什么

明确写下，防止下一次评审再提：

1. **不建六个物理库 / 六个文件夹。** 六库是视图，不是六张表。
2. **不引入自由标签。** 六受控维度够用；自由标签 3 个月后必然变成 200 个近义词。
3. **不改 embedding 维度。** 1024 写死在列类型里，换维度是一次独立迁移，不和本设计混做。
4. **不给 RRF 加权重。** 见 §4.2。
5. **不合并 `memory_items` 与 `knowledge_items`。** 见 §2.1。
6. **不做平台自动采集（P2 之前）。** 先手工录三次数，验证指标有人看，再接 API。
7. **不把 `knowledge_chunks` 拆表。** 切片是检索单位，不是组织单位。

---

## 11. 风险

| 风险 | 触发条件 | 处置 |
|---|---|---|
| RLS 新表无 policy → 读到零行 | 迁移漏写 policy | 迁移模板里建表/建 policy/授权三段同 revision；测试用例断言"普通成员能读到刚写的行" |
| 记账写放大 | 高频搜索（>50 QPS） | 先同步；超过阈值改成"每请求一条批量 upsert"，不做异步 |
| 双源栏目迁移期不一致 | 脚本部分失败 | 脚本按 `name` 幂等；`brief_service` 在表里找不到时回退 config 数组并打 warning |
| 解析改动 + 旧索引混存 | 只改了 parser 没 reindex | 发布清单里 reindex 与 parser 同批；`content_tokens IS NULL` 的行数作为监控指标 |
| 导入资料抽原子成本失控 | 大 PDF 一次抽上千条 | `MAX_CHUNKS=4000` 已有；原子数再加一道上限（如 200 条/资产），超出只保留 DOCUMENT |
| 复盘无人看 | 周报没有消费方 | 周报必须带一个"本周建议"，且出现在首页而不是设置页 |

---

## 12. 一页总结

- **保留**：原子钉版本、引文机检、一条 SQL 两臂 RRF。
- **补齐**：连接（`topic_knowledge` + `pillar_id`）、记账（`knowledge_usage_daily`）、
  分区（`library` + `granularity`）、分级（`source_grade` / `rights`）。
- **接线**：定位层（栏目单一源、`build(topic_id)`）、复盘（发布登记 → 指标 → 周复盘回流）。
- **放开**：导出（`atoms/*.md`）、MCP、备份。
- **判断标准**：不看存了多少，看调用率、复用率、覆盖度能不能被这条流水线自己的表算出来。

> 一句话：**它不是书库，是厨房。** 这次改的不是书架，是备菜台、菜谱和出菜记录。
