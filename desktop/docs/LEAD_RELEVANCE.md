# 线索相关性评分

> 日期：2026-12-12  
> 适用范围：`GET /leads?kind=hot|match`、`GET /hot-topics`、`POST /topics/recommend`

## 目标

所有线索排序都必须能回答：**这条线索与这个人的 IP、战略、资产有什么关系？**

社媒只能是热度来源，不能因为热度高就自动进入推荐。

## 统一输入

每次评分加载一次上下文：

| 来源 | 用途 |
|---|---|
| `ip_profiles` | 定位、差异化、目标读者、读者痛点、商业目标、领域、voice |
| `ip_content_pillars` | 内容支柱名称与描述 |
| `strategies`（ACTIVE） | 当前战略配置中的题材词 |
| `contents` + 标签 | 自有资产标题、摘要、标签 |
| `external_events` | 标题、摘要、来源类型、来源性质、时间、链接 |

## 四项匹配分

| 分项 | 含义 |
|---|---|
| `profile_match_score` | 命中 IP 定位、受众、痛点、内容支柱的程度 |
| `strategy_match_score` | 命中当前战略题材词的程度 |
| `asset_match_score` | 与自有资产标题/摘要/标签的交集 |
| `style_match_score` | 命中 voice 中 tone / preferred 的程度 |

`context_missing=true` 表示还没有画像或有效战略；此时只能按资产计分，界面必须明确提示。

## 两条线的排序

### 热点线

```text
hot_score = 0.55 × personal_fit + 0.30 × freshness + 0.15 × source_weight
```

`personal_fit` 是 IP / 战略 / 资产 / 风格的加权和。  
有画像或战略时，先过滤掉 `personal_fit` 不达标的线索，再按 `hot_score` 排序；没有画像/战略时才退回纯热度。

### 匹配线

```text
match_score = 0.45 × profile + 0.30 × strategy + 0.15 × asset + 0.10 × style
```

先做相关性预筛，再交给判据（brief）做 topic/material/none 定档。  
命中不足时**不再用最热补齐**——宁可比目标少，也不把无关社媒塞进匹配线。

## 社媒规则

- 社媒进入候选池，但 `source_weight` 低于 NEWS / RSS。
- `social` 只放大会被覆盖度撑起来的线索，不单独决定匹配。
- 与 IP/战略/资产无交集的社媒线索直接判为不适合，并显示原因。

## 对外字段

`LeadOut` / `HotTopicOut` / `TopicRecommendation` 增加：

- `profile_match_score`
- `strategy_match_score`
- `asset_match_score`
- `style_match_score`
- `match_reasons`
- `context_missing`

前端发现页必须展示这些分项与匹配理由，不能只显示一个“热度”。


## 一条事件的多条线索（0–3）

同一个事件可能能写不止一个角度，但也不能无限拆。当前口径：

- `lead_verdicts.clue_index` 取 `0..2`，`0` 是最推荐的一条。
- 唯一键为 `(workspace_id, event_id, brief_version, clue_index)`；不另建子表。
- 判定模型最多返回 3 条；每条独立校验 `evidence` 必须来自 `title / summary / full_text`。
- 发现页卡片只展示 `clue_index=0` 的主线索；阅览页展开时展示全部 0–3 条。
- 某一条证据校验不过只丢掉那一条，不丢掉整个事件。

## 阅览页源日配额

阅览页默认每个域名每天最多进 15 条（可切 10 / 15 / 20 / 不限额）。

- 配额只影响默认视图，不删除数据。
- 被折叠的条目显示为「另 N 条按源日配额折叠」，点「显示全部」可以完全展开。
- 目的：避免虎嗅、新华社这类高频源把 48 小时时间线刷满，同时保留“库里有什么”的完整性。

## 线索状态闭环

`lead_verdicts.status` 的五个状态：

| 状态 | 含义 | 发现页行为 |
|---|---|---|
| `NEW` | 新线索 | 正常展示 |
| `SAVED` | 用户明确保存 | 卡片显示「已保存」，排序时固定到最前 |
| `RESEARCHING` | 正在调研 | 卡片显示「调研中」 |
| `TOPIC` | 已展开成选题 | 卡片显示「已出题」并可直接跳选题 |
| `IGNORED` | 用户忽略 | 后端推荐与发现页列表默认过滤；阅览页仍可查看/恢复 |
