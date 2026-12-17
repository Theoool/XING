# XING Creator Voice Engine 技术设计（Phase 1）

> 本文是把《XING 创作者风格系统：最佳技术方案评估》映射到当前分支（迁移 head
> `0057_query_record_agent_origin`）之后的设计。原文档自述"不是对当前分支逐文件完成的
> 代码审计"，本文补上了这一步，并据此调整了范围与顺序。
>
> 结论：方向采纳；数据模型从 9 张表压到 4 张；实施顺序改为"先接线、再建库"，
> 因为采集与装配都不依赖新表，而它们决定后面有没有东西可学。
>
> **实现状态文档已归档（2026-12-14 清理），如需追溯见 git 历史中的 `docs/CREATOR_VOICE_ENGINE_STATUS.md`**：
> 四条主线已打通，剩余项均标注了原因与时机。

---

## 1. 与现有代码的映射

| 方案中的模块 | 现状（已核实） | 决定 |
|---|---|---|
| `creator_voice_profiles`（作者身份） | `ip_profiles`：`display_name/headline/bio/domain/positioning/differentiation/target_audience/audience_pain/business_goal`，一工作区一行 | **复用**。身份归 `ip_profiles`，风格归新表，两者独立演进 |
| `style_profile_versions` | `ip_profile_versions`：不可变快照 + `version_number` + `evidence`，指针由 service 在行锁内推进 | **照抄这套模式**到 `creator_voice_versions`，不发明第二套版本机制 |
| `style_fingerprints` | `measure_style`（`recipes/tool_handlers.py`）算 9 个统计量写进 `ip_profiles.voice`，`confidence = min(1, n/5)` | **替换**为 30 项指纹，落在版本快照里，不单表 |
| `style_rules` | `ip.profile` recipe 由 LLM 反推 `tone/rhythm/preferred/banned` | **保留该 recipe**，产出改为写进 voice 版本，`banned` 升为硬约束 |
| `style_variants` | 无。`content_type` 已在 writer / titles 里透传，但没有按类型分档的风格 | **新建**，但设样本门槛（见 §2.2） |
| `style_exemplars` | 无。`prompts` 目录下 `示例/范文/exemplar/few-shot` 零命中 | **新建**（唯一的"必建表"） |
| `style_feedback_events` | 无。`rewriter` 产出新 `ContentVersion`，前后差异不落库 | **新建**，且在 Phase 1 第一步就建（数据有滞后） |
| `style_evaluations` | `reviewer` 四维（事实 / 合规 / 一致性 / 标题承诺），无风格维度 | **Phase 2 才建表**。先用任务 `output` 承载，等度量稳定再落库 |
| `title_style_profiles` | **已有** `agents/titles.py`：5 类标题 + `promise/risk` + `summary` + `cover_copy` + `recommended_index`；`reviewer` 检查承诺兑现；`GET /contents/{id}/titles`、`POST /contents/{id}/titles/select` | **不新建子系统**。标题档案降级为 `creator_voices.kind='TITLE'` 的一份规则，只影响生成偏好 |

结论：9 张表里有 4 张是重复建设或可延后，真实缺口是 4 张。

---

## 2. 数据模型

### 2.1 四张表

```
creator_voices            主行：workspace × content_type（变体），指针 + 锁计数
creator_voice_versions    不可变快照：fingerprint / rules / confidence / 样本统计
style_exemplars           范文切片：绑 version_id，带 role 与出处，单独向量索引
style_feedback_events     append-only 反馈：改写 diff、显式偏好、否定信号
```

复用：`ip_profiles`（身份）、`ip_content_pillars`（领域）、`contents`（出处）、
`ip_insight_snapshots`（度量时间序列）。

### 2.2 变体（Variant）的样本门槛

一个创作者有多种语气是对的，但**早期分裂会毁掉置信度**：5 个变体各 2 篇，
按 `min(1, n/5)` 全部落在 0.4 以下，等于没有档案。

规则：

- 初期只允许 `content_type` 里已有的取值作为变体（当前是长文为主），默认一个 `GENERAL`。
- 新建变体要求该 `content_type` 的历史正文 ≥ **8 篇**，否则请求被拒（409
  `VOICE_VARIANT_TOO_FEW_SAMPLES`），并提示"先按 GENERAL 学，够 8 篇再分裂"。
- 变体之间**不共享** fingerprint，但共享 `identity`（来自 `ip_profiles`）。
- 平台格式（公众号段距、知乎论证、小红书短句）不进 fingerprint，留在
  `prompts/blocks.py` 的 `PLATFORM_RULES`。理由：那是载体约束，不是作者习惯；
  混进来会让"换个平台就不像自己"。

### 2.3 建表 SQL（迁移 `0058_creator_voice.py`）

```sql
CREATE TABLE creator_voices (
    id                     uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id           uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    kind                   text NOT NULL DEFAULT 'BODY',
    content_type           text NOT NULL DEFAULT 'GENERAL',
    status                 text NOT NULL DEFAULT 'ACTIVE',
    sample_count           integer NOT NULL DEFAULT 0,
    current_version_number integer NOT NULL DEFAULT 1,
    locked_fields          jsonb NOT NULL DEFAULT '[]'::jsonb,
    lock_version           bigint NOT NULL DEFAULT 0,
    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT creator_voices_kind_check CHECK (kind IN ('BODY','TITLE')),
    CONSTRAINT creator_voices_status_check CHECK (status IN ('ACTIVE','ARCHIVED')),
    CONSTRAINT creator_voices_scope_key UNIQUE (workspace_id, kind, content_type)
);
```

```sql
CREATE TABLE creator_voice_versions (
    id                uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id      uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    voice_id          uuid NOT NULL REFERENCES creator_voices(id) ON DELETE CASCADE,
    version_number    integer NOT NULL,
    fingerprint       jsonb NOT NULL DEFAULT '{}'::jsonb,
    rules             jsonb NOT NULL DEFAULT '{}'::jsonb,
    confidence        numeric(3,2) NOT NULL DEFAULT 0.00,
    sample_count      integer NOT NULL DEFAULT 0,
    derived_from      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT creator_voice_versions_no UNIQUE (voice_id, version_number),
    CONSTRAINT creator_voice_versions_conf_check CHECK (confidence >= 0 AND confidence <= 1)
);
```

```sql
CREATE TABLE style_exemplars (
    id           uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    version_id   uuid NOT NULL REFERENCES creator_voice_versions(id) ON DELETE CASCADE,
    content_id   uuid REFERENCES contents(id) ON DELETE SET NULL,
    role         text NOT NULL,
    text         text NOT NULL,
    char_count   integer NOT NULL,
    embedding    vector(1024),
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT style_exemplars_role_check
        CHECK (role IN ('OPENING','TRANSITION','CLOSING','TITLE_SET')),
    CONSTRAINT style_exemplars_len_check CHECK (char_count BETWEEN 40 AND 400)
);
CREATE INDEX style_exemplars_version ON style_exemplars (version_id, role);
CREATE INDEX style_exemplars_vec ON style_exemplars
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)
    WHERE embedding IS NOT NULL;
```

```sql
CREATE TABLE style_feedback_events (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    voice_id      uuid REFERENCES creator_voices(id) ON DELETE CASCADE,
    content_id    uuid REFERENCES contents(id) ON DELETE SET NULL,
    origin        text NOT NULL,
    edit_type     text NOT NULL,
    scope         text NOT NULL,
    signal        text NOT NULL,
    before_text   text,
    after_text    text,
    confidence    numeric(3,2) NOT NULL DEFAULT 0.50,
    status        text NOT NULL DEFAULT 'PENDING',
    consumed_at   timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT style_feedback_origin_check
        CHECK (origin IN ('USER_REVISION','EXPLICIT','REJECTED_DRAFT','SELECTION')),
    CONSTRAINT style_feedback_type_check
        CHECK (edit_type IN ('VOICE','TONE','STRUCTURE','FACT','CONTENT','PLATFORM','UNKNOWN')),
    CONSTRAINT style_feedback_status_check
        CHECK (status IN ('PENDING','CONSUMED','REJECTED'))
);
CREATE INDEX style_feedback_pending
    ON style_feedback_events (workspace_id, status, created_at DESC);
```

四张表全部 `ENABLE ROW LEVEL SECURITY` + `app.current_workspace_id()` 策略，
与 `0054_memory_items.py` 一致；`downgrade` 逆序 `DROP TABLE`。
`style_exemplars.text` 上限 400 字是版权纪律：只存切片 + `content_id` 出处，
不复制全文。

---

## 3. 指纹（Style Fingerprint）

### 3.1 确定性契约（先立规矩，再谈指标）

同一个 `(text, normalizer_version, segmenter_version, dict_hash)` 必须产出同一结果。
`fingerprint._meta` 里写死三者，否则历史档案不可比，"风格漂移"就变成了度量漂移。

```json
{
  "schema": "fp.v1",
  "confidence": 0.80,
  "sample": {"docs": 4, "chars": 18320},
  "sentence": {"mean": 22.4, "median": 20.0, "sd": 9.1, "short_share": 0.38, "long_share": 0.16, "run_max": 5},
  "paragraph": {"mean_chars": 96.3, "sd": 41.2, "sentences_per_para": 4.1, "one_line_share": 0.09},
  "lexicon": {"top": [{"w": "定价", "n": 12}], "ttr": 0.41, "hapax": 0.62, "idiom_rate": 0.011},
  "person": {"first": 0.31, "second": 0.04},
  "rhetoric": {"question": 0.06, "rhetorical": 0.03, "contrast": 0.14, "hedge": 0.05, "absolute": 0.02},
  "punct": {"comma_per_sentence": 1.8, "colon": 0.04, "dash": 0.02, "quote": 0.06},
  "structure": {"opening": "SCENE", "subheads": 3, "closing": "CLOSURE"},
  "rhythm": {"alternation": 0.62, "para_open_len": 18.0},
  "_meta": {"normalizer": "v1", "segmenter": "jieba-0.42.1", "dict_hash": "…"}
}
```

### 3.2 指标清单（Phase 1 只做这 30 项）

| 维度 | 指标 |
|---|---|
| 句子 | 平均长度、中位数、标准差、短句占比（≤12 字）、长句占比（≥35 字）、同长连击最大值 |
| 段落 | 平均段字数、段字数标准差、每段句数、单句成段占比 |
| 词汇 | 高频实词 top20、TTR、hapax 比例、四字格密度、领域术语密度（用工作区自定义词典） |
| 表达 | 第一人称率、第二人称率、判断句率、模糊限制语率（可能/大概/或许）、绝对化表达率 |
| 句式 | 问句率、反问率、转折密度、递进密度、对比结构密度（"不是 A 而是 B"） |
| 标点 | 逗号/句号比、冒号率、破折号率、引号率 |
| 结构 | 开头类型（场景/数据/判断/提问）、小标题层数、结尾类型 |
| 节奏 | 长短句交替系数、段首句平均长度 |

刻意不做的：`pystylometry` 的 Delta / Zeta 直接接入。它的功能词表与分词假设是
英文语料产物，中文侧没有等价的功能词集；在建立中文对照集之前接进来，只会得到一个
数值稳定但含义不明的分数。**接口按它的形状设计，实现先用自己的**：

```python
class StyleMeasurement(Protocol):
    def analyze(self, text: str) -> dict: ...
    def compare(self, source: dict, target: dict) -> dict: ...
    def drift(self, series: list[dict]) -> dict: ...
```

将来换成 Delta 或风格嵌入，只换实现，不动调用方。

---

## 4. 采集（Acquisition）

三路来源，价值从高到低：

1. **用户改写 diff**（最高）——精确指出"哪里不像他"。
2. **导入的历史正文**——量大，但混入了非本平台、非本时期的表达。
3. **显式反馈**——"这句太 AI 了"，信噪比最高但频率最低。

### 4.1 采集点

| 来源 | 落点 | 现状 |
|---|---|---|
| 导入 / 上传 | `ingest_service.import_text`、`asset_service` 四处 `ContentVersion(` 写入 | 已存在，需加"版本写入后触发指纹重算" |
| 改写 | `agents/rewriter.py` 的 `rewrite_segment` / `rewrite_content`：新旧版本都在手上，但 diff 未计算 | **缺口**，这是 Phase 1 第一件事 |
| 显式 | 还没有入口 | 新增 `POST /voice/feedback` |

### 4.2 改写 diff 的分类（不做分类就不要采集）

用户的修改有一半不是风格：改错别字、补事实、调平台格式。直接学就是污染。

| edit_type | 判据 | 是否进风格学习 |
|---|---|---|
| `VOICE` | 句内措辞/句序变化，语义等价（embedding 相似度 ≥0.92） | 是 |
| `TONE` | 增删语气词、人称、程度副词，句长变化 >30% | 是 |
| `STRUCTURE` | 句子跨段移动、分段变化 | 有条件（需累计 ≥3 次同向） |
| `FACT` | 出现新实体/新数字，或与原句矛盾 | 否 → 写 `decision_traces` 或知识纠错 |
| `CONTENT` | 整段新增/删除 | 有条件（只学新增段的写法，不学删） |
| `PLATFORM` | 只动标点、空行、标题层级 | 否 → 归 `PLATFORM_RULES` |
| `UNKNOWN` | 分类器置信 <0.6 | 进 `PENDING`，等人工确认 |

分类器用一次廉价 LLM 调用（句级 diff 通常 <300 字），输出
`{edit_type, scope, signal, confidence}`。**不进入风格档案，只进事件表**：
事件累积成批次，由 `derive_voice` 一次性消费，避免一次误改污染模型。

### 4.3 事件形状

```json
{
  "origin": "USER_REVISION",
  "edit_type": "VOICE",
  "scope": "sentence",
  "signal": "prefer_concrete_expression",
  "before_text": "AI 正在深刻改变内容行业。",
  "after_text": "AI 已经开始改变我们生产内容的方式，而且比很多人想得更快。",
  "confidence": 0.91,
  "status": "PENDING"
}
```

---

## 5. 装配（Generation）

### 5.1 现在的断点

`writer._load_context` 的准入条件是"有 `brief_doc` 或 `use_context`"：

- `brief_doc` 只有对话成稿链路（`conversation_service`）会生产；
- `use_context` 全仓没有任何生产者；
- 选题正式链路（`deepen` → `write_content`）的入参是
  `{topic_id, actor_id, content_type, title, brief}`。

**结论：从选题台走完全流程的正文，作者档案、voice、pillars、私有材料一样都不进 prompt。**
这是风格系统当前最大的漏洞，且修复不需要新表。

第二个断点在 `context/builder._voice_line`：它对 dict 值直接 `f"{key}={value}"`，
模型看到的是

```
语气：tone=克制；metrics={'char_count': 5200, 'avg_sentence_chars': 22.4}
```

这是背景噪音，不是约束。

### 5.2 Style Context 三段式

替换 `_voice_line` 为 `_style_section`，输出三段，总计 ≤900 token：

```
【你的表达习惯】（来自 12 篇历史正文，置信度 0.86）
句子偏短，平均 20 字，长句少；第一人称约三成，习惯直接下判断；
段落短，常有一句话独立成段；少用破折号，不用感叹号。
常用词：定价、复购、履约。

【硬约束】
禁用：赋能、抓手、闭环、颗粒度。
不要用「不是 A 而是 B」的翻案句式超过一次。
不要用「首先/其次/最后」串段落。

【语感参照】（照这个语感写，不要照抄内容）
〈开篇〉……（≤200 字，标出处）
〈推进〉……
〈收尾〉……
```

置信度低于 0.4 时**只输出第三段**（范文），不输出统计结论：用两篇文章总结出来的
"平均 22 字"会误导模型，而两段范文不会。

### 5.3 范文怎么选

不用内容相似度。`context.knowledge` 召回的段落说的是同一件事，未必是语气最像的那段。
`style_exemplars.embedding` 单独建索引，检索时按"当前任务类型 + role 覆盖"取：

1. 按 `content_type` 过滤变体；
2. `role` 至少各取一个（OPENING / TRANSITION / CLOSING）；
3. 同类里按 `created_at` 取最近、且长度落在 120–260 字（太长挤占预算，太短学不到节奏）。

Phase 1 不做风格向量模型（StyleDistance 是 Phase 2 的对照实验）；`embedding` 先用
现有 `text-embedding-v3`（1024 维）只为去重与聚类，不做"风格相似度"的解释。

### 5.4 标题

`titles` 环节已存在且质量不差，**不重做**。只加一条输入：`TITLE` 变体的
`rules`（字数分布、是否偏好问句、实体密度、标点偏好、禁用极限词），拼在
`SYSTEM_PROMPT` 的第 2 条之后。历史表现（打开率）不进风格，进独立的效果模块。

---

## 6. 评测（Evaluation）

### 6.1 不设固定阈值

`Δ < 0.65 通过 / > 1.20 失败` 这类数字在别的语料上成立，不代表在这里成立：
同一作者写长文和写短评，距离本来就不同。

改用**自包络（self-envelope）**：

1. 把该变体所有范文按段切分，两两算加权 L1 距离（指标先 z-score 归一）；
2. 取自身分布的 `p50 / p90` 作为"正常范围"；
3. 新稿算距离后报**分位数**，不报绝对分数。

输出：

```json
{
  "style": {"percentile": 0.62, "verdict": "IN_ENVELOPE"},
  "deltas": [
    {"metric": "sentence.mean", "mine": 26.1, "author_p50": 20.0, "z": 1.4},
    {"metric": "rhetoric.contrast", "mine": 0.31, "author_p50": 0.14, "z": 2.1}
  ],
  "issues": [
    {"type": "sentence_rhythm", "severity": "medium",
     "description": "连续 4 段句长集中在 24–28 字，你自己的分布里很少这样"},
    {"type": "contrast_pattern", "severity": "low",
     "description": "「不是 A 而是 B」出现 3 次，你平均 0.8 次/篇"}
  ]
}
```

`percentile` 是相对量，`issues` 是可执行的。**不输出 "82 分"**：没有校准集的分数
是假精度，而且会诱导优化分数而不是优化文本。

### 6.2 什么时候进 `reviewer`

Phase 2 末。先把评测跑在离线集上，确认"人判断不像"与"机器判断 IN_ENVELOPE=false"
的吻合率，再加第五维。否则审核会开始为度量服务，而不是为读者服务。

---

## 7. 实施顺序

原方案的 P0 是"先建四张表"。调整理由：建表可以等，数据不能等——改写 diff 今天不采集，
三个月后 GEPA 依然没有训练信号；而接线（`use_context` + 三段式装配）不依赖任何新表，
却直接决定正文像不像。

### 步骤 1：反馈事件表 + 改写 diff 采集（1 张表，可独立上线）

- 迁移 `0058_style_feedback_events.py`（仅这张表）
- 新增 `src/xing/services/style_feedback_service.py`：`record_revision_diff()`
- `agents/rewriter.py`：两个 handler 在写完新版本后调一次 diff 分类，落 `PENDING`
- 新增 `POST /workspaces/{id}/voice/feedback`（显式反馈）
- 验收：改写一段 → `style_feedback_events` 出现 1 条，`edit_type` 正确；
  数据从这一天开始积累

### 步骤 2：接线（不动库）

- `agents/writer.py`：`_load_context` 的准入放宽——有 `topic_id` 也加载
  （`deepener` 已经传 `topic_id`，不必改调用方）
- `context/builder.py`：`_voice_line` → `_style_section`（三段式；范文缺省时降级为两段）
- `prompts/compose.py`：`article_user` 接纳 style 段
- 验收：从选题台走完 → 深入 → 写作，prompt 里出现"你的表达习惯"；
  对比同一选题改前/改后的正文，句长与第一人称率向档案靠拢

### 步骤 3：指纹与档案版本（3 张表 + 一次重算）

- 迁移 `0059_creator_voices.py`（`creator_voices`、`creator_voice_versions`、`style_exemplars`）
- 新增 `src/xing/style/measure.py`（30 项指标，纯函数，带 `_meta`）
- 新增 `src/xing/services/voice_service.py`：`rebuild_voice()`（取样本 → 算指纹 →
  LLM 归纳 rules → 新版本 + 范文切片）
- 任务 `derive_voice`（`agents/voice.py`），由导入完成与 `POST /voice/rebuild` 触发
- 新增 `GET /workspaces/{id}/voice`、`POST /workspaces/{id}/voice/rebuild`、
  `GET /workspaces/{id}/voice/preview`（渲染后的 Style Context，让人看见"AI 会怎么学你"）
- 验收：导入 10 篇 → 生成 v1 档案，`preview` 三段齐备，置信度 ≥0.8

### 步骤 4：评测

- 新增 `src/xing/style/evaluate.py`（自包络 + issues）
- `reviewer` 暂不接，先离线跑 20 篇看吻合率

### 不做

- `pystylometry` 直接替换（先做中文对照集）
- `TinyStyler`（800M 模型换掉 Writer 是另一个项目）
- GEPA（等 `style_feedback_events` 里 `CONSUMED` 累计 ≥200 条再谈；优化一个测不准的目标只会更快地测不准）
- `Creator Thinking Profile` 独立建库：它的第一信源已在手边——
  `decision_traces`（选定与拒绝的理由）+ `atoms` + `creative_signals`。
  先把这三样的读取接起来，比新建一套"思想模型"表更快见效。

---

## 8. 风险

| 风险 | 处理 |
|---|---|
| 用户改写里混着事实修正，学错 | 分类器 + `PENDING` 人工确认；只学 `VOICE`/`TONE` |
| 变体分裂导致每档样本不足 | 强制 ≥8 篇才允许新建变体 |
| 指纹随依赖升级不可比 | `_meta` 锁 normalizer / segmenter / dict_hash，跨版本不比较 |
| 范文版权 | 只存 ≤400 字切片 + `content_id`，不落全文 |
| 风格约束压过内容 | `rules` 只做"负面约束 + 节奏提示"，不规定观点；事实纪律仍在 `FACT_RULES` |
| 评测分数变成新 KPI | 只出分位数与 issues，不出总分 |
