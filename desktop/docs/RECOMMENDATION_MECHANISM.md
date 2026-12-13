# XING 线索推荐机制 v2

> 日期：2026-12-12  
> 适用范围：发现页、选题池候选、资产派生候选  
> 目标：让高命中候选回到主流程，同时保留外部热点发现能力

---

## 1. 先定三条供给线

不要把两类东西混成一个列表比较。

| 供给线 | 来源 | 用户感知 | 命中率 | 主要作用 |
|---|---|---|---|---|
| **A. 资产派生候选** | 原子 → 信号 → 创意 | “这是我想过的” | 高 | 立项、系列、旧题重写 |
| **B. 外部匹配线索** | RSS / 新闻 / 社媒事件 + IP/战略/brief | “这和我有关” | 中 | 新角度、外部触发 |
| **C. 热点线索** | 覆盖度、时效、社媒热度 | “外面在发生” | 低到中 | 发现、观察、借势 |

现有问题不是 B 线不够好，而是：

```text
A 线没接回来
B 线只保留 topic，material 全丢
C 线把 none 也展示出来
三条线用不同口径放在一起比较
```

---

## 2. 统一候选对象

所有候选统一成 `RecommendationCandidate`：

```json
{
  "id": "...",
  "source": "ASSET | EXTERNAL | HOT",
  "source_id": "...",
  "title": "...",
  "summary": "...",
  "pillar_id": "p1",
  "pillar_name": "日常现场",
  "tier": "READY | RESEARCH | MATERIAL | OBSERVE",
  "scores": {
    "profile_fit": 0.82,
    "strategy_fit": 0.71,
    "brief_fit": 0.66,
    "asset_fit": 0.58,
    "freshness": 0.9,
    "coverage": 0.4,
    "social": 0.2,
    "novelty": 0.7
  },
  "reasons": [
    "命中内容支柱：日常现场",
    "命中资产《体检报告上的箭头》",
    "命中 IP 题材：地铁、通勤"
  ],
  "action": "PROMOTE | RESEARCH | JUDGE | OBSERVE",
  "estimated_cost": 0.0
}
```

关键：`tier` 不只是“能不能写”，还要说明下一步动作。

---

## 3. A 线：资产派生候选

### 3.1 数据流

```text
资产
→ 原子 knowledge_items
→ 信号 creative_signals
→ 创意 creative_ideas
→ 候选 recommendation_candidate
```

### 3.2 评分

```text
asset_score =
  0.30 × signal_strength
+ 0.25 × evidence_density
+ 0.20 × novelty
+ 0.15 × pillar_share
+ 0.10 × recency
```

| 分项 | 计算 |
|---|---|
| `signal_strength` | 信号置信度 × 类型权重 |
| `evidence_density` | `min(1, 引文数 / 3)` |
| `novelty` | 1 − 与最近 90 天已写选题的最大相似度 |
| `pillar_share` | 该候选所属栏目份额 |
| `recency` | `exp(-资产年龄天数 / 180)` |

信号类型权重：

```text
TENSION     1.00
GAP         0.95
EVOLUTION   0.90
POSITION    0.80
AUDIENCE_PAIN 0.80
THEME       0.65
QUESTION    0.60
```

### 3.3 硬门槛

只有满足以下条件才进入候选：

- 至少 1 条可核验引文；
- `signal_strength >= 0.35`；
- 与最近 90 天已写内容相似度 < 0.85；
- 不属于 `voice.banned_expressions`。

### 3.4 展示

资产派生候选默认是 `READY` 或 `PROMOTE`：

```text
这条不是新闻，是你自己反复讲过的判断。
[提升为选题] [看证据] [忽略]
```

---

## 4. B 线：外部匹配线索

### 4.1 数据流

```text
外部事件
→ 词面预筛（brief content_terms + profile + strategy）
→ LLM brief 判定
→ topic / material / none
→ 只保留 topic 与 material
```

### 4.2 评分

```text
match_score =
  0.35 × profile_fit
+ 0.25 × strategy_fit
+ 0.20 × brief_fit
+ 0.10 × asset_fit
+ 0.05 × freshness
+ 0.05 × source_quality
```

其中：

- `profile_fit`：IP 定位、差异化、受众、痛点；
- `strategy_fit`：当前 ACTIVE 战略的方向字段；
- `brief_fit`：当前 `workspace_brief` 的栏目 `content_terms`；
- `asset_fit`：与自有资产标题/标签的交集；
- `source_quality`：NEWS 1.0 / RSS 0.92 / API 0.82 / SOCIAL 0.55。

### 4.3 展示

- `topic`：显示为“可立项”，按钮“调研成选题”。
- `material`：单独 tab 或标签“可当素材”，不要丢掉。
- `none`：不进入发现页默认列表。

---

## 5. C 线：热点线索

热点线不再伪装成“匹配”：

```text
hot_score =
  0.35 × coverage
+ 0.25 × freshness
+ 0.15 × social
+ 0.25 × relevance_gate
```

`relevance_gate = max(profile_fit, strategy_fit, brief_fit)`。

硬规则：

- 如果 `relevance_gate < 0.15`，只能进入“纯热点”tab，不能进入“为你推荐”。
- 社媒最多占热点列表 50%。
- 同一 RSS 源最多 2 条进入前 10。
- `none` 不进入默认列表。

---

## 6. 统一排序：配额头，不是单一分数

三条线的分数不可直接相加。先做**分线内百分位归一化**，再按配额混合。

### 默认配额

| 线 | 前 10 条配额 |
|---|---:|
| 资产派生 | 4 |
| 外部匹配 | 4 |
| 热点 | 2 |

如果某条线不足，配额顺延给下一条线，顺序：

```text
资产派生 → 外部匹配 → 热点
```

### 多样性

- 前 10 条最多 2 条同一栏目；
- 前 10 条最多 2 条同一 RSS 源；
- 前 10 条至少覆盖 3 个栏目；
- 使用 MMR：

```text
final_rank = 0.70 × normalized_score + 0.30 × diversity_gain
```

### 展示层

发现页顶部：

```text
为你推荐（混合 10 条）
├─ 来自你的资产 4
├─ 外部匹配 4
└─ 热点观察 2
```

下面保留三个 tab：

```text
资产派生 / 外部匹配 / 热点
```

---

## 7. 判定与预算

### 规则层

全量运行，不花钱：

- 时间窗口过滤；
- 来源过滤；
- 去重 / 同故事归并；
- brief content_terms 预筛；
- 资产/信号/创意打分。

### 模型层

只对少量候选调用：

```text
外部匹配：每轮最多 40 条
资产派生：不调用模型，直接用信号/创意数据
热点：不调用模型，只带已有 verdict
```

缓存键：

```text
brief_version + event_id
```

同一版本判据下不重复付费。

---

## 8. 反馈闭环

记录四类事件：

```text
impression   曝光
open         点开
research     发起调研
select       进入选题
reject       拒绝
```

反馈权重：

```text
select    +5
research  +3
open      +1
impression 0
reject    -3
dismiss   -2
```

按以下维度更新：

- 来源线权重；
- 栏目权重；
- 关键词权重；
- RSS 源质量；
- 社媒源权重。

每周离线更新一次，不做实时在线学习，避免被单次点击带偏。

---

## 9. 冷启动与缺失

| 情况 | 行为 |
|---|---|
| 没有 IP 画像 | 只开资产线；显示“先补画像” |
| 没有 ACTIVE 战略 | 只开资产线 + 纯热点；显示“先建战略” |
| 没有 brief | 先用画像/战略规则版，标记“判据未编译” |
| 资产线为空 | 显示“从 52 条原子生成候选”按钮 |
| 信号为空 | 显示“先挖一次信号” |
| 外部匹配不足 | 不用热点补齐；显示“本期匹配不足” |

---

## 10. 晚风与算法的当前参数如何进入

当前数据：

```text
原子 52
信号 1
创意 1
48 小时外部事件 3,751
RSS 源 1.7 万+
6 个内容支柱
```

第一期实际预期：

```text
资产派生候选：1–5 条（需要先补挖信号）
外部匹配：6–10 条
热点观察：10–20 条
```

所以第一屏不应该承诺“几十条都能写”，而应该：

```text
为你推荐 5–8 条
其中资产派生 2–3 条
外部匹配 3–4 条
热点观察 2 条
```

否则只能靠降低标准凑数。

---

## 11. 落地顺序

### Phase 1：统一候选接口

新增：

```text
GET /recommendations?surface=discover&limit=10
POST /recommendations/feedback
```

返回三条线的统一对象和配额结果。

### Phase 2：接回资产线

新增：

```text
POST /creative/ideas/{id}/promote-to-topic
GET /leads/asset-candidates
```

把原子/信号/创意接进候选池。

### Phase 3：改发现页

顶部“为你推荐”混合列表；下面保留三条线 tab。

### Phase 4：反馈与权重

记录 impression/open/research/select/reject，每周离线更新。

---

## 12. 验收指标

| 指标 | 目标 |
|---|---:|
| 前 10 条人工命中率 | ≥70% |
| 资产派生占比 | ≥30% |
| 外部匹配占比 | ≥30% |
| 热点占比 | ≤20% |
| 单一栏目占比 | ≤30% |
| 单一 RSS 源占比 | ≤20% |
| `none` 进入默认列表 | 0 |
| 同一候选 7 天内重复曝光 | 0，除非状态变化 |

---

## 一句话

**资产派生负责“像你”，外部匹配负责“与你有关”，热点负责“外面在发生”。三条线各自成立，再按配额混合，不要用一根总分把它们硬拉在一起。**


---

## 首屏性能约束（2026-12-13）

发现页首屏不允许等模型：

- `GET /recommendations` 只复用已存在的 `lead_verdicts`，不再在请求里现判一批。
- 未判过的事件留给用户点「再判一批」，把 O(事件) 的模型成本改成 O(点击)。
- 事件相关性评分从「每条新闻跑一次 jieba 分词」改成「目标短语在标题+摘要里做子串命中」；
  48 小时 3000 条事件的排序从约 4.6 秒降到约 0.2 秒。
- 实测同一工作区：
  - `GET /leads?kind=hot`：5.5s → 2.2s（热缓存后 1.0s）
  - `GET /recommendations`：11.4s → 2.5s


---

## 资产派生为什么之前只有 1 条（2026-12-13 修复）

实测工作区「晚风与算法」：

```text
31 篇资产（31 篇都有正文）
0 篇提取过原子
0 条资产信号
0 条资产创意
```

库里原来那 1 条信号和 1 条创意来自一次 **TOPIC 调研会话**，来源资产已删除；
旧的 `list_asset_candidates` 没有区分会话来源，把它也算成了「资产派生」。

修复：

- 资产派生候选只接受 `research_mode in ('ASSET','HYBRID')` 的会话；
- 来源资产全部删除的创意不再展示；
- 新增 `GET /creative/asset-pipeline`，显示资产 → 原子 → 信号 → 创意各层真实数量；
- 发现页资产 tab 新增「补原子并生成候选」一键链路，不再依赖已下线的 Studio。

修复后真实跑通：

```text
31 篇资产 → 31 篇有原子 → 161 条原子 → 6 条资产信号 → 4 条资产创意
```

另外修复了两个会让「再生成一批」看起来没反应的问题：

- `force=true` 的挖掘/出题任务过去会命中旧 dedup key，直接返回已成功任务；
- 模型重放缓存导致同样的输入反复得到同一批被机检拒绝的答案。
