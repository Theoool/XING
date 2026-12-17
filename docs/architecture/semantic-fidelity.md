# 语义保真：选题 → 取证 → 成稿，偏离发生在哪一跳

> 实测时间 2026-12-09，样本为 dev 库近 120 天真实任务（`xing_worker` 只读统计）。
> 复跑：`.venv/Scripts/python.exe scripts/eval/audit_semantic_fidelity.py --days 120`

---

## 0. 结论

**偏离不是模型写坏了，是链路里「原文」这一层不存在。**

写作时有证据的稿子，引用机制是生效的（锚点 2.2 个/千字，零锚点 0 篇）；没有证据的稿子，锚点必然为 0（9/9）。也就是说：`[n]` 契约本身没坏，坏的是**证据在到达 writer 之前就已经消失**，剩下的部分又只有原文的 8.5%。

四个数字连起来看：

| 指标 | 实测 | 含义 |
|---|---|---|
| 原文留存率 | **0 / 13276（0.0%）** | `external_events` 从不存全文，只有平均 536 字的摘要 |
| 单条证据长度 | 均 81 字，最长 155 | 「引文」是一句话，不是一段论证 |
| 证据带宽（证据字数/正文字数） | 中位 **8.5%**（3.7%–51.2%） | 2200 字正文里约 190 字有出处 |
| 零锚点成稿 | 43%（9/21），集中在对话/创意链 | 这条链 9 篇全部零锚点 |

---

## 1. 实测：三条入口，只有一条带证据

写作任务有三条来路，差别不在命名，而在**证据从哪来**。

| 入口 | 任务 | 写作时有证据 | 成稿 | 零锚点 | 锚点/千字 |
|---|---|---|---|---|---|
| 选题链（expand → score → deepen → write） | 15 | **15** | 12 | 0 | 2.20 |
| 对话 / 创意链（brief → draft） | 13 | **0** | 9 | **9** | 0.00 |
| 无选题（plan_content 链） | 0 | 0 | 0 | 0 | — |

两件事同时成立，且互为因果：

1. **选题链的证据是有效的**。12 篇长稿全部有锚点，最多 11 个，说明 prompt 里的「只能引用这些编号」是管用的。
2. **但带宽不够**。这 12 篇的证据总量只有 124–529 字，中位 `190 / 2222 = 8.5%`；一篇 2200 字的文章，只有一条 82 字的引文作为事实基础（见 `evidence=1` 的三篇，带宽 3.7%）。

而对话/创意链是**零证据**：`conversations.topic_id` 为空 → `load_citable_evidence` 直接返回 `[]` → writer 的 prompt 里没有「事实与证据」块 → 模型只能凭 brief 的一句话和自身知识写满 2000 字。这不是「引用没做好」，是**根本没有可引用的东西**。

---

## 2. 五个断点

### B1 原文从未入库：所有下游只能「对摘要忠实」

`external_events` 存 `title` + `summary`（536 字）+ `raw_payload`，**不存正文**。`deepen_topic` 的引文是从搜索结果 `doc.snippet`（≤600 字）里截的，机检也只校验「quote ⊂ snippet」——所以「引文准确」只保证它出现在一段 600 字的摘要里，不保证它出现在原文里，更不保证它周围的限定条件没有被截掉。

一段被截断的引文，配上模型补全的上下文，读起来通顺、机检通过、事实错误。这是最隐蔽的一类偏离。

### B2 证据带宽不足，且按「权重」而非「章节需要」分配

`load_citable_evidence` 取 `topic_events` 按 `weight` 排序的前 8 条，一次性全给 writer。问题不在上限 8，而在：

- 8 条 × 81 字 = 648 字，只够支撑 3–4 段，而文章有 8–12 段；
- 分配是全局的，brief 的每一节需要哪几条证据，writer 要自己猜。猜的结果是「有证据的节反复引用，没证据的节靠常识补」。

`topic_events` 全库 40 条、引文均长 81 字——即使把 8 条全用上，也不足正文的 30%。

### B3 模型摘要被标成「可引用的事实」

`agents/writer.py::_build_prompt`：

```python
material = f"\n调研结论（可引用的事实）：\n{summary}\n"
```

`summary` 来自 `agents/researcher.py`——它接收一段文字 brief，**不做任何检索**，直接让模型写 3–6 句「事实摘要」，存成 `external_events(source_type=OTHER)`。

于是：模型凭知识编的摘要 → 被标为「可引用的事实」→ 进入写作 prompt → 正文据此写出具体结论。整条链上没有任何一环校验这些「事实」来自哪里，因为**它本来就没有来源**。这是当前最该先修的一处，改一个字符串标签就能止损。

### B4 三条入口只有一条携带证据

| 入口 | `topic_id` | 证据 | 原因 |
|---|---|---|---|
| 选题链 | 有 | `topic_events` | `deepen` 写证据、`_enqueue_generation` 传 `topic_id` |
| 对话/创意链 | **无** | **0** | `conversation.topic_id` 为空；创意会话的 3 条引文没有转成证据行 |
| `plan_content` 链 | 无 | 0 | goal → plan → research（无检索）→ write，全程没有选题 |

同一个 `write_content` handler，三种输入，产出看起来一样。**偏离是在入口处决定的，不是在写作时决定的。**

### B5 校验只到字面，且事实上没跑

- `factcheck/checker.py` 开头就写明：「Semantic equivalence and whether the source itself is true are explicitly left unchecked.」它比对数字、日期、专名——只能抓「编了个数」，抓不到「用真数字推错结论」。
- `content_versions` 里带 `factcheck` 元数据的：**0 / 1026**。该检查只在 `factcheck:run` 工具被显式调用时执行，写作链从不调它。
- brief 的 `evidence_refs`（`[3]` 这种）没有存在性校验：编号越界、指向无关证据，都不会报错。
- 零锚点没有任何告警：一篇 2500 字、零引用的稿子，状态仍然是 `DRAFT`，看起来和一篇有 11 个锚点的一样。

---

## 3. 目标值

| 指标 | 现状 | 目标 | 判定方式 |
|---|---|---|---|
| 原文留存率 | 0% | ≥ 90% | `external_events.full_text` 非空占比 |
| 证据带宽 | 8.5% | ≥ 35% | `sum(len(quote)) / len(body)`，按篇 |
| 零锚点成稿 | 43% | 0 | 正文 > 800 字且无 `[n]` → 拒绝或标 `UNGROUNDED` |
| 可归属段落率 | 未测 | ≥ 90% | 段落 embedding 与 claim/证据的最近邻相似度 ≥ 阈值 |
| 引用编号有效率 | 未测 | 100% | `[n]` 必须指向本次注入的证据，越界即失败 |
| 校验覆盖 | 0% | 100% | 每篇 `metadata.grounding` 必存在 |

「≥35%」不是拍脑袋：按 brief 每节 3 条、平均 5 节 = 15 条 × 81 字 ≈ 1200 字，对 2200 字正文约 55%，扣掉重复引用与节间共用，落在 35–40%。

---

## 4. 修复设计

### F1 原文留存与引文偏移（治 B1）

```sql
-- 0051_evidence_provenance
ALTER TABLE external_events
  ADD COLUMN full_text text,
  ADD COLUMN full_text_sha text,
  ADD COLUMN fetched_at timestamptz;

ALTER TABLE topic_events
  ADD COLUMN quote_start integer,      -- 在 full_text 中的字符偏移
  ADD COLUMN quote_end integer,
  ADD COLUMN origin text NOT NULL DEFAULT 'SNIPPET';  -- FULL_TEXT / SNIPPET / SUMMARY
```

- 检索 provider 返回全文时写 `full_text`；RSS 导入的资产已有解析正文，按 `external_events.imported_content_id` 回填。
- `quote` 落库时若 `origin='FULL_TEXT'`，机检从「quote ⊂ snippet」升级为 `full_text[quote_start:quote_end] == quote`；不一致直接丢弃（现有 `rejected_quotes` 计数照旧）。
- 写作时按 `quote_start/quote_end` 取 ±300 字窗口，替代现在的「一句 81 字」。
- `origin='SUMMARY'` 的证据允许使用，但正文里必须写成「据摘要」而不是事实句——由 F5 的 `support` 字段约束。

### F2 证据按节分配（治 B2，见效最快）

```python
# src/xing/content/evidence.py
async def load_citable_evidence(
    *, workspace_id, topic_id,
    sections: Sequence[SectionNeed] | None = None,   # 新增
    per_section: int = 3,
    total_limit: int = 18,
) -> list[EvidenceLine]: ...
```

- `SectionNeed = (heading, purpose, key_points)`；`sections` 为空时退回现有「按 weight 取 8 条」行为（保证向后兼容，`tests/test_deepen.py` 不动）。
- 分配：先用 brief 里已有的 `evidence_refs` 锁定；缺的节按 `purpose` 与证据的余弦相似度补足；同一证据可被多节共用，但 `[n]` 编号必须全局一致（现有的 `index` 已经是全局递增，保持不变）。
- 预期把带宽从 8.5% 拉到 30% 以上，且不改任何 schema。

### F3 命题（claim）成为一等对象（治 B3、B4）

现在的链路是**正向**的：标题 → 模型发明 thesis → 正文为 thesis 找证据。正确的方向是**反向**的：证据 → 命题 → thesis。

```sql
-- 0052_claims
CREATE TABLE claims (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    topic_id      uuid REFERENCES topics(id) ON DELETE CASCADE,
    text          text NOT NULL,                       -- 一句可判真假的断言
    kind          text NOT NULL,                       -- FACT / INFERENCE / OPINION
    support       text NOT NULL,                       -- EXPLICIT / PARTIAL / NONE
    evidence_ids  uuid[] NOT NULL DEFAULT '{}',
    run_id        uuid REFERENCES agent_runs(id) ON DELETE SET NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT claims_kind_check    CHECK (kind IN ('FACT','INFERENCE','OPINION')),
    CONSTRAINT claims_support_check CHECK (support IN ('EXPLICIT','PARTIAL','NONE'))
);
```

- 生成：`deepen_topic` 的第二跳（现在输出 `thesis/outline/evidence`）增加 `claims`，每条必须带 `evidence_index`。
- 机检（复用 `factcheck.extract_facts`）：claim 中的数字/日期/专名必须出现在其证据窗口里；不命中 → `kind='INFERENCE'`, `support='NONE'`，且禁止进入 brief 的 `thesis`、禁止在正文写成事实句。
- `BriefDoc` 增加 `thesis_claims: list[str]` 与 `outline[].claim_ids`；服务端校验：
  1. `thesis` 中的数字/专名 ⊆ 所选 claims 的证据；
  2. 每节要么有 `claim_ids`，要么显式写 `no_evidence_reason`（新增字段，不填即拒）。
- 写作 prompt 按节给「该节 claims 的完整表述 + 证据原文窗口」，不再给全局 8 条材料让模型自己分配。

这一条把「模型自由裁量」从「决定说什么」压到「决定怎么说」，与创意链已有的设计哲学一致（信号权重、机检闸门）。

### F4 三条入口归一到「证据包」（治 B4）

```python
@dataclass(frozen=True)
class EvidenceBundle:
    source: str                     # TOPIC / ASSET / NONE
    lines: list[EvidenceLine]
    claims: list[ClaimRef]
```

- `write_content` 的 `input` 统一带 `evidence_bundle`（或由 `topic_id` / `asset_ids` 派生）。
- **创意链**：`conversation.topic_id` 为空时，用 idea 的 `evidence_refs`（创意卡里的 3 条引文 → atoms → 源资产 quote）构造 `source=ASSET` 的 bundle。改动点在 `conversation_service.enqueue_draft` 与 `creative` 的 brief 映射，不需要新表。
- **plan_content 链**：`research_topic` 要么接检索（复用 `expander` 的 `Searcher`，把命中的 docs 落 `external_events` 并把 `event_id` 带回），要么从链路里删掉，改为 `deepen_topic`。现在的「无检索摘要」不能保留。
- `source=NONE` 时不再静默生产：`write_content` 直接 `NonRetryableError(code=NO_EVIDENCE)`，或显式 `grounding=UNGROUNDED` 并在 UI 上标红。**默认拒绝**，因为「没有材料的 2000 字」比没有文章更贵。

### F5 成稿校验与指标（治 B5）

- 段落级归属：对每段取 embedding（`runtime.embed_texts` 已有），与本次注入的 claims/证据求最近邻；相似度 < 阈值 → `UNSUPPORTED`。
- 编号校验：`[n]` 的 `n` 必须 ∈ 本次注入的编号集合；越界 → 该篇 `FAILED(code=CITATION_RANGE)`。
- 落 `content_versions.metadata.grounding = {evidence_count, bandwidth, anchors, unsupported_paragraphs, unsupported_ratio}`。
- `analytics_service` 增 `fidelity_stats()`：把本文件 §1 的四个数进看板；零锚点且 > 800 字 → `activity` 记 HIGH。
- `writer` 落库前若 `bandwidth < 15%` 且 `anchor_density == 0`：不再静默成功，写入 `grounding.degraded=True`。

---

## 5. 落地顺序

| 阶段 | 内容 | 验收 |
|---|---|---|
| **P0 止血** | ① `writer` 把 research 摘要改标为「背景，不可引用」；② 创意链补 `ASSET` 证据包；③ 零锚点告警 | 对话/创意链零锚点 9 → 0；`research` 不再出现在「事实」标签下 |
| **P1 带宽** | F2 按节分配（无 schema 变更） | 带宽中位 8.5% → ≥30%，锚点/千字 ≥3 |
| **P2 原文** | F1 全文留存 + 偏移校验 + 窗口注入 | `full_text` 覆盖率 ≥90%；`origin` 分布可查 |
| **P3 命题** | F3 claims 表 + brief 约束 + 按节注入 | brief 无 `claim_ids` 的节 = 0；`support=NONE` 的 claim 不进正文事实句 |
| **P4 度量** | F5 grounding + `fidelity_stats` + 告警 | 每篇有 `grounding`；可归属段落率 ≥90% |

P0 与 P1 不动 schema、不动接口契约，可以当天上线；P2/P3 各一个迁移，按现有 RLS/授权模板走。

---

## 6. 不做什么

1. **不用 LLM judge 做全量校验**。每篇多一次调用、结果不可复现，且它本身也会漂。只在 claim 生成时用一次结构化模型，用机检兜底。
2. **不把全文塞进 prompt**。5000 字原文 × 8 条 = 4 万字，上下文和成本都不可接受；窗口 ±300 字足够判断一句话是否被支持。
3. **不引入向量数据库**。pgvector 已有，段落归属用它就够。
4. **不追求「零偏离」**。目标是「每句可回溯」，不是「每句都正确」——后者需要事实核查员，不是系统能保证的。
5. **不在 writer 里加更多「请勿虚构」**。prompt 里的禁令已经写到第 10 条，再加只会稀释；缺的是**输入**和**校验**，不是措辞。

---

## 附：本次实测的原始结论（可直接粘贴给评审）

```
选题链    15 任务 / 15 有证据 / 12 成稿 / 0 零锚点 / 2.20 锚点每千字
对话创意链 13 任务 /  0 有证据 /  9 成稿 / 9 零锚点 / 0.00 锚点每千字
证据带宽   中位 8.5%（3.7%–51.2%），n=12
原文留存   external_events 13276 条，含全文 0 条；摘要均长 536 字
引文长度   topic_events 40 条，均长 81 字，最长 155 字
校验覆盖   正文版本 1026，带 factcheck 0，带 grounding 0
```
