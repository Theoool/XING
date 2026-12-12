# 跨源同题聚合与社媒热榜接入方案

> 日期：2026-12-11  
> 目标：把现有 RSS 的“多源报道”变成热度信号，并接入知乎热榜、微博热搜作为社媒热度输入。  
> 原则：先聚合、后接社媒；先规则可解释、再上 embedding；不绕过登录墙，不抓全文。

---

## 1. 目标与现状

### 1.1 当前状态

`external_events` 是统一线索表。当前数据：

| source_type | 数量 | 说明 |
|---|---:|---|
| RSS | 14,727 | 主要线索来源 |
| SEARCH | 441 | 研究证据，不是线索 |
| MANUAL | 4 | 通用接口/人工写入 |
| NEWS | 2 | 通用事件接口 |

RSS 源：214 个 ACTIVE，145 个 PAUSED。

当前问题：

1. 热度只按“新鲜度 + 资产交集”算，无法判断同一事件是否被多家报道。
2. 同一事件会以多条 `external_events` 出现，发现页重复。
3. 没有社媒热榜信号；知乎/微博只能通过 RSS 源间接进入。
4. `SEARCH` 研究材料曾可能混入线索池，已在 `LEAD_SOURCE_TYPES` 中排除。

### 1.2 目标

```text
多源 RSS + 知乎热榜 + 微博热搜
  → 统一事件
  → 同题聚合
  → 跨源覆盖 + 社媒热度 + 时效 + 资产匹配
  → 一条“热点线索”
```

不追求“全网热搜”，只做**与你相关、可写、可追溯**的热点。

---

## 2. 总体架构

```text
采集层
  RSS Adapter
  Zhihu Hot Adapter（RSSHub）
  Weibo Hot Adapter（RSSHub）
  Generic Ingest API
        ↓
external_events
  source_type / source_platform / heat_rank / heat_value
        ↓
聚合层
  URL 规范化 + 标题指纹 + 实体/关键词 + 可选 embedding
        ↓
event_clusters
  representative_event / source_count / platforms / hot_score
        ↓
发现页
  热点线索 = 聚类结果
  匹配线索 = 聚类 × 战略/资产匹配
```

---

## 3. 数据模型

### 3.1 `external_events` 增列

```sql
ALTER TABLE external_events
  ADD COLUMN cluster_id uuid,
  ADD COLUMN source_platform text,
  ADD COLUMN feed_kind text,
  ADD COLUMN heat_rank integer,
  ADD COLUMN heat_value numeric(14, 2),
  ADD COLUMN engagement jsonb NOT NULL DEFAULT '{}'::jsonb;
```

字段语义：

| 字段 | 示例 | 说明 |
|---|---|---|
| `source_platform` | `RSS` / `ZHIHU` / `WEIBO` | 平台维度，不是接入方式 |
| `feed_kind` | `ARTICLE` / `HOT_LIST` | 普通文章 / 热榜条目 |
| `heat_rank` | `3` | 热榜排名 |
| `heat_value` | `1280000` | 平台热度值，原始值 |
| `engagement` | `{"comments":12}` | 可选互动数据 |

`source_type` 继续表示“怎么进来的”：

```text
RSS / SEARCH / SOCIAL / NEWS / API / MANUAL / OTHER
```

知乎/微博通过 RSSHub 进来时：`source_type=RSS`，`source_platform=ZHIHU/WEIBO`。

### 3.2 `event_clusters`

```sql
CREATE TABLE event_clusters (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  representative_event_id uuid REFERENCES external_events(id) ON DELETE SET NULL,
  title text NOT NULL,
  summary text,
  first_seen_at timestamptz NOT NULL,
  last_seen_at timestamptz NOT NULL,
  event_count integer NOT NULL DEFAULT 0,
  source_count integer NOT NULL DEFAULT 0,
  platform_count integer NOT NULL DEFAULT 0,
  source_names jsonb NOT NULL DEFAULT '[]'::jsonb,
  platforms jsonb NOT NULL DEFAULT '[]'::jsonb,
  coverage_score numeric(6,4) NOT NULL DEFAULT 0,
  social_score numeric(6,4) NOT NULL DEFAULT 0,
  velocity_score numeric(6,4) NOT NULL DEFAULT 0,
  asset_match_score numeric(6,4) NOT NULL DEFAULT 0,
  hot_score numeric(6,4) NOT NULL DEFAULT 0,
  status text NOT NULL DEFAULT 'ACTIVE', -- ACTIVE / COOLING / ARCHIVED
  cluster_version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
```

索引：

```sql
CREATE INDEX idx_event_clusters_hot
  ON event_clusters (workspace_id, status, hot_score DESC, last_seen_at DESC);
CREATE INDEX idx_event_clusters_time
  ON event_clusters (workspace_id, first_seen_at DESC);
CREATE INDEX idx_external_events_cluster
  ON external_events (cluster_id)
  WHERE cluster_id IS NOT NULL;
```

### 3.3 为什么不用只在 `external_events` 上存 `cluster_key`

聚类需要：

- 代表事件
- 成员数量
- 跨源数量
- 平台分布
- 热度分与冷却状态

把这些重复存到每条事件上会产生第二份真相。单独 cluster 表更稳。

---

## 4. 采集源接入

### 4.1 知乎热榜

RSSHub 路线：

```text
https://rsshub.app/zhihu/hotlist
```

建议配置：

```json
{
  "name": "知乎热榜",
  "url": "https://rsshub.app/zhihu/hotlist",
  "category": "热榜",
  "status": "ACTIVE",
  "fetch_interval_minutes": 10,
  "include_keywords": [],
  "exclude_keywords": []
}
```

写入时：

```text
source_type = RSS
source_platform = ZHIHU
feed_kind = HOT_LIST
heat_rank = 从 RSS 条目顺序读取
heat_value = 若 RSS 提供则解析，否则 NULL
external_id = 知乎问题 id / URL 规范化值
```

### 4.2 微博热搜

RSSHub 路线：

```text
https://rsshub.app/weibo/search/hot
```

注意：微博路由可能需要实例 cookie，部署时通过 RSSHub 环境变量配置，不在 XING 内保存用户 cookie。

写入时：

```text
source_type = RSS
source_platform = WEIBO
feed_kind = HOT_LIST
heat_rank = 条目顺序
heat_value = 热搜热度值（若提供）
```

### 4.3 RSSHub 可用性

- 使用可配置的实例列表，不只写死 `rsshub.app`。
- 每个热榜源设置 10–15 分钟抓取间隔。
- 失败连续 3 次自动暂停，并保留 `last_error`。
- 抓取只存标题、摘要、链接、排名、热度；不抓全文。

### 4.4 合规

- 只读取公开热榜，不绕过登录墙。
- 不保存用户隐私数据。
- 不把平台全文长期入库。
- 热榜只作为“信号”，最终写作证据仍走 `deepen_topic` 的检索与引用。

---

## 5. 同题聚合算法

### 5.1 规范化

对每个事件生成：

```text
canonical_url
title_tokens
title_fingerprint
entities
published_at
```

`canonical_url`：

- 去掉 `utm_*`、`spm`、`from` 等追踪参数
- 统一 http/https
- 去掉末尾 `/`
- 微博/知乎使用条目 id，而不是跳转 URL

`title_tokens`：

- jieba 分词
- 去掉停用词、媒体后缀（“｜36氪”“- IT之家”）
- 保留数字、机构、人名、产品名

### 5.2 候选生成

只和最近 72 小时的 cluster 比较；按日期分桶，避免全表 O(N²)。

### 5.3 判定规则

满足任一条件即合并：

| 条件 | 阈值 |
|---|---|
| canonical URL 完全相同 | 直接合并 |
| 标题 Jaccard | ≥ 0.72 |
| 标题 SimHash 汉明距离 | ≤ 6 |
| 共享命名实体 + 标题相似度 | 实体 ≥1 且 Jaccard ≥0.55 |
| embedding cosine（二期） | ≥ 0.86 |

中文标题建议先规则后 embedding：规则可解释、成本低。

### 5.4 增量与重建

- 新事件入库后：找最近 72h 的 cluster，取最高分，超过阈值则加入。
- 每 10 分钟：重算 cluster 统计与 hot_score。
- 每天凌晨：对最近 7 天做一次全量重建，修正误合并。
- cluster 只归档，不物理删除；`status=ARCHIVED` 保留可追溯性。

---

## 6. 热度评分

### 6.1 归一化

不要把微博原始热度值和 RSS 条数直接相加。

```text
zhi_score = 1 - (zhihu_rank - 1) / 50   # 热榜前 50
wei_score = 1 - (weibo_rank - 1) / 50
social_score = max(zhi_score, wei_score)
```

没有热榜排名时 `social_score=0`。

### 6.2 覆盖度

```text
coverage_score = min(1, Σ source_weight / 5)
```

来源权重：

```text
权威媒体 1.0
行业媒体 0.9
社区/论坛 0.75
个人博客 0.5
未知 0.4
```

同一来源多篇只算一次。

权重来源：`rss_sources.authority`（`numeric(3,2)`，可为空）。为空时由
`cluster_service._source_weight` 推断，顺序是「热榜→社区档，播客→博客档，
公众号→行业档，域名命中媒体表→对应档，命中博客托管后缀→博客档，
其余→未知档」。填了显式值就以显式值为准，不需要改代码。

> 实现修正：这一段曾长期未实现，代码里是 `source_count / 5`，导致个人博客
> 转发与权威媒体独立报道等权。这是「转载通稿霸占热榜」的机制之一。

### 6.3 速度

```text
velocity_score = min(1, 过去 2 小时新增独立来源数 / 3)
```

### 6.4 时效

```text
freshness_score = exp(-cluster_age_hours / 24)
```

### 6.5 资产匹配

沿用 `hot_topic_service` 的 token 交集：

```text
asset_match_score = 与资产标题/摘要/标签的最大 token 交集比例
```

### 6.6 综合分

```text
hot_score =
  0.30 × coverage_score
+ 0.25 × social_score
+ 0.20 × velocity_score
+ 0.15 × freshness_score
+ 0.10 × asset_match_score
```

解释：

- 多源报道：这是“真的在发生”
- 社媒热榜：这是“有人正在讨论”
- 速度：这是“正在升温”
- 时效：这是“还值得写”
- 资产匹配：这是“你能写”

### 6.7 统一公式

相关性、热度、综合分各只有一个实现，在 `lead_cluster_service` 里：

```text
compose_relevance(fit, strategy, profile) = 0.5*fit + 0.3*strategy + 0.2*profile
compose_hot(coverage, social, velocity, freshness, asset)  # 见 6.6
compose_rank(hot, relevance) = 0.4*hot + 0.6*relevance
```

聚类重建（写入）与列表/详情（读取）都调这三个函数，不允许各写一份。
`match_score` 与 `rank_score` 现在相等 —— 同一条线索不该有两个综合分。

> 实现修正：曾有两套公式。写入是 `0.4*hot + 0.6*(0.3*strategy + 0.2*profile)`
> （不含资产，上限只有 0.5），读取是 `0.5*fit + 0.3*strategy + 0.2*profile`。
> SQL 按写入分预筛 300 条、页面按读取分排序，好线索在预筛阶段就被丢掉了。
> 另外 `asset_match_score` 在写入时是写死的 `Decimal("0")`，所以 hot 里
> 一直没有「你能写」这一维。

---

## 7. API 设计

### 7.1 热点线索列表

```http
GET /api/v1/workspaces/{ws}/lead-clusters
  ?window=24h
  &sort=hot
  &limit=20
```

响应：

```json
{
  "items": [
    {
      "id": "cluster_...",
      "title": "多家公司开始给 AI 生成内容加可撤销与来源标注",
      "summary": "...",
      "representative_event_id": "event_...",
      "event_count": 7,
      "source_count": 5,
      "platforms": ["RSS", "ZHIHU", "WEIBO"],
      "source_names": ["36氪", "IT之家", "知乎热榜", "微博热搜"],
      "hot_score": 0.86,
      "coverage_score": 0.8,
      "social_score": 0.92,
      "velocity_score": 0.67,
      "asset_match_score": 0.91,
      "heat_rank": {"zhihu": 3, "weibo": 7},
      "first_seen_at": "...",
      "last_seen_at": "...",
      "already_researched": false,
      "topic_ids": []
    }
  ]
}
```

### 7.2 热点详情

```http
GET /api/v1/workspaces/{ws}/lead-clusters/{cluster_id}
```

返回成员事件、来源、时间线、分数拆解。

### 7.3 从聚类发起调研

```http
POST /api/v1/workspaces/{ws}/lead-clusters/{cluster_id}/research
```

行为：

1. 取 `representative_event_id`
2. 创建 `expand_topics` 任务
3. 返回 `task_id`
4. 完成后候选进入选题池

### 7.4 匹配线索

```http
GET /api/v1/workspaces/{ws}/lead-clusters?sort=match
```

`match_score` 可由：

```text
match_score =
  0.45 × hot_score
+ 0.30 × strategy_match
+ 0.25 × asset_match
```

`strategy_match` 来自当前生效战略关键词；后续再加 IP 画像/风格。

---

## 8. 任务与调度

新增 worker task：

| task_type | 频率 | 作用 |
|---|---|---|
| `cluster_events` | 每次 ingest 后 / 10 分钟 | 增量聚类 |
| `score_clusters` | 10 分钟 | 重算覆盖/速度/热度 |
| `rebuild_clusters` | 每日 | 重建最近 7 天 |
| `collect_rss` | 已有 | RSS 采集 |

幂等键：

```text
cluster_events:{workspace_id}:{event_id}
score_clusters:{workspace_id}:{10分钟桶}
rebuild_clusters:{workspace_id}:{date}
```

---

## 9. 前端改造

发现页“热点线索”改为 cluster 卡片：

```text
93  多家公司开始给 AI 生成内容加可撤销与来源标注
    5 家报道 · 知乎 #3 · 微博 #7 · 2 小时前开始升温
    资产匹配 91 · 社媒热度 92 · 覆盖 80
    [调研这条线索] [查看 7 条来源]
```

详情抽屉：

- 代表标题与摘要
- 成员来源列表：媒体 / 知乎 / 微博
- 时间线：首次出现 → 多源扩散 → 热榜位置
- 分数拆解
- “调研这条线索”

匹配线索仍保留现有“战略/资产匹配”卡片，但复用 cluster 的代表事件。

---

## 10. 实施阶段

### Phase 1（3–5 天）

- 增加 `source_platform/feed_kind/heat_rank/heat_value` 字段
- 接入知乎热榜、微博热搜 RSSHub 源
- 实现 canonical URL + 标题 Jaccard 聚类
- `event_clusters` + `cluster_events` 任务
- `GET /lead-clusters`

验收：同一事件多源报道能合成一条。

### Phase 2（3–4 天）

- coverage / velocity / social_score
- `hot_score` 排序
- 发现页 cluster 卡片与详情抽屉
- 从 cluster 发起调研

验收：热点列表重复率显著下降；能看到“多少家报道、知乎第几、微博第几”。

### Phase 3（可选）

- embedding 聚类
- 实体识别（公司/人物/产品）
- 匹配线索加入 IP 画像与风格档案
- 来源权威度配置

---

## 11. 验收指标

| 指标 | 目标 |
|---|---|
| 同题重复率 | 从当前重复卡片降到 <10% |
| 聚类准确率 | 人工抽检 100 条，precision ≥85% |
| 热榜刷新延迟 | ≤15 分钟 |
| 线索列表 p95 | <300ms |
| 聚类任务耗时 | 1,000 条新增 <30s |
| SEARCH/ASSET 混入 | 0 条 |

---

## 12. 风险

| 风险 | 处理 |
|---|---|
| RSSHub 实例不可用 | 配置多实例与失败回退 |
| 微博路由需要 cookie | 在 RSSHub 侧配置，不在 XING 存用户 cookie |
| 误合并 | 阈值保守；提供人工拆分/合并入口（后续） |
| 热榜刷榜/噪声 | 来源权重 + 跨源覆盖 + 资产匹配共同决定，不只看排名 |
| 聚类成本 | 先规则 + 时间窗；embedding 后置 |
| 版权与合规 | 只存标题/摘要/链接/排名，不抓全文 |

---

## 13. 一句话

**先用“多源报道 + 知乎/微博热榜”把热度从‘时间新’升级为‘正在扩散’，再用同一套 cluster 同时服务热点线索和匹配线索。**
