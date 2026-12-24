# evals

金标数据集与评分规则。真实跑分不是 CI 测试：会调模型、检索并花钱；CI 默认只跑零费用的离线契约/评分器门禁。

## 结构

```
evals/
├── golden/<slug>/
│   ├── topic.json        # 输入：选题、角度、受众、必答点、来源提示
│   └── expected.json     # 期望：必答问题、最少引用数、禁止论点、字数上限
├── rubrics/
│   ├── editorial.md      # 人工评分口径
│   └── scores.csv        # 评分记录（run_ts, slug, 各维度得分）
└── .runs/                # 跑分产物，已 gitignore
```

## 金标来源与扩充（2026-12-24）

- **原始 12 条**：人工选题（AI / 商业 / 跨境），全部 `ARTICLE`。
- **2026-12-24 扩充 11 条**：来自 dev 库 `topics.brief` 的真实选题（angle / thesis / audience），
  主题覆盖 AI ×4、睡眠 ×2、文娱 / 内容工业 ×3、体育 ×2；`content_type` 覆盖
  `ARTICLE` / `POST` / `VIDEO_SCRIPT`。每条目录下 `notes.md` 记了来源 topic id 与标注日期。
- 新条目的 `expected.json`（`must_answer` / `forbidden_claims`）**是草案**，需人工复核后才作门禁依据。
- `evals/gate.json` 的 `golden_count_min` 随之为 **23**：报告样本数 < 23 不算通过。
- 人工评分模板：`evals/rubrics/scores.csv`（表头固定：`run_ts, slug, 8 维, 备注`），目前仍是 0 条。

---

## 跑分

```bash
# 全部金标
python scripts/eval/eval_run.py

# 先跑两个验脚本
python scripts/eval/eval_run.py --limit 2

# 只跑一个
python scripts/eval/eval_run.py --only ai-pilot-to-production
```

产物在 `evals/.runs/<ts>/`：`index.json` + 每个 `slug/summary.json`。
两次结果对比：

```bash
python scripts/eval/eval_report.py evals/.runs/<before> evals/.runs/<after>
```

`llm_provider` 或 `search_provider` 是 stub 时脚本会拒绝运行——假模型跑出来的指标没有校准价值。

## 推荐排序评测

`scripts/eval/eval_recommendations.py` 不调模型，直接用用户对线索的真实去向当标签：
`TOPIC=3 / RESEARCHING=2 / SAVED=1 / IGNORED=0 / NEW=0`，对发现页当前推荐顺序算
precision@k、recall@k、nDCG@k、MRR，以及线索处置漏斗（采纳率 / 忽略率 / 未处理积压）。

```bash
# 指定工作区；不指定时选窗口内判定数最多的工作区
python scripts/eval/eval_recommendations.py --workspace <uuid> --hours 168 --limit 20

# 只打印并写到指定文件
python scripts/eval/eval_recommendations.py --hours 72 --out evals/.runs/rec-latest.json
```

输出：`evals/.runs/rec-<ts>/report.json`（含指标、漏斗、推荐位逐条去向等级）。
口径实现在 `src/xing/services/ranking_eval.py`，纯函数，对应单测 `tests/test_ranking_eval.py`。
`feedback_prior` 的栏目历史采纳系数也在同一套去向标签上计算，改权重前先用这个脚本留一份基线。

推荐位曝光/点击埋点存在 `recommendation_events`（`GET /recommendations` 记曝光、`POST /recommendations/click` 记点击，按自然日去重），
质量看板据此算 `recommendation_ctr`。历史事件可用 `python scripts/db/backfill_event_embeddings.py` 回填语义向量后再跑评测。

## AI 腔体检（零费用）

`scripts/eval/eval_ai_tone.py` 读一个工作区当前版本的 ARTICLE / POST / NOTE（或一个文本
目录），算语料级基线：`slop.scan` 的分数分布与高频模式、句子 / 段落节律、篇与篇的结构
相似度（`xing.style.shape`：小标题 / 段落节律 / 首尾功能）。不调模型 —— 换提示词、换模型
前后各跑一次，比较基线。

```bash
# 工作区当前正文（不指定 --workspace 时选正文最多的那个）
python scripts/eval/eval_ai_tone.py --workspace <uuid> --limit 200

# 读一个文本目录（*.md / *.txt），对比候选稿
python scripts/eval/eval_ai_tone.py --dir outputs/texts --json

# 与上一份基线对比（verdict: IMPROVED / REGRESSED / MIXED / UNCHANGED）
python scripts/eval/eval_ai_tone.py --compare evals/.runs/ai-tone-<before>/report.json
```

只统计**未归档**的当前正文（ARCHIVED 不算「现在的产出」）。输出写到
`evals/.runs/ai-tone-<ts>/report.json`。纯函数实现（`xing.style.quality.corpus_report`
/ `compare_reports`）有单测 `tests/test_quality_report.py`。

## 什么时候打开 DSPy / GEPA 优化回路

优化回路（候选 prompt → 生成 → 打分 → 反思 → 变异）会调真实模型、花钱，并且需要
**人工标注集**才有校准意义。打开前先满足：

1. `evals/rubrics/scores.csv` 有 ≥ 30 条人工评分（目前只有表头）；
2. 有一份 `ai-tone` 基线报告可作对照；
3. 显式设置 `XING_ALLOW_PAID_EVALS=1`。

在此之前已离线就位：`xing.style.gepa`（反馈挖掘 + Pareto）、
`xing.style.quality.compare_reports`（优化前后对比）、`scripts/eval/eval_ai_tone.py`（基线）。

## 匹配算法可行性评测

`scripts/eval/eval_lead_matching.py` 不调用判决模型，复用当前工作区生效判据和已有
`lead_verdicts` 作为代理标签，验证匹配预筛是否：

- 在 7 天（168 小时）窗口、外部事件 + 公共热榜候选里控制住候选规模；
- 保留缓存中判成 `topic` 的线索，拒绝 `none`，并报告 `material` 的保留率；
- 在 4k 级候选上把预筛耗时控制在可接受范围；
- 比较新旧候选池（`match_pool_by_relevance` vs 旧 `match_pool`）。

```bash
python scripts/eval/eval_lead_matching.py --workspace <uuid> --hours 168 --limit 12
python scripts/eval/eval_lead_matching.py --hours 168 --skip-semantic
# 固定种子的 4000 条合成压力样本，只验证选择性与复杂度
python scripts/eval/eval_lead_matching.py --synthetic
```

结果写到 `evals/.runs/match-<ts>/report.json`。没有足够代理标签时，效果指标会保留为
`null`，不会把“无标签”伪装成“效果好”。


## 发布门禁

```bash

# 零费用，CI 必跑：校验金标结构、Rubric、阈值配置与指标纯函数
python scripts/eval/eval_gate.py

# 检查一次真实跑分报告是否达到 evals/gate.json 的阈值
python scripts/eval/eval_gate.py --report evals/.runs/<ts>/index.json

# 显式付费跑分并自动验收（必须明确同意花钱）
XING_ALLOW_PAID_EVALS=1 python scripts/eval/eval_gate.py --run-live
```

离线门禁守“评测资产没有腐化”；报告门禁守“发布结果达到阈值”。两者都不通过，不算 AI 产品质量达标。

## LangSmith Datasets 与 Experiment（LangGraph）

- 本地 dataset catalog 在 `src/xing/evals/datasets.py`：15 个 LangGraph agent 各有
  `xing/<agent>/golden@v1`（20 条），另有 4 个既有评测套件映射到同名 dataset；
  `evals/gate.json` 校验命名、数量与 experiment 阈值（`invalid_output_rate <= 0.02`、
  `schema_fallback_rate <= 0.05`、`pass_rate >= 0.8`）。
- 列出/同步 dataset（默认 dry-run；真正上传必须显式 `--apply` 并提供 LangSmith Key）：

```bash
python scripts/eval/sync_langsmith_datasets.py
python scripts/eval/sync_langsmith_datasets.py --only opinion,scorer
LANGSMITH_API_KEY=... python scripts/eval/sync_langsmith_datasets.py --apply
```

- 把评测结果行 JSONL 聚合成 experiment 报告并过门禁：

```bash
python scripts/eval/eval_experiment.py \
  --agent opinion --prompt-version v1 --rows evals/.runs/opinion/rows.jsonl --gate

# 已有 LangSmith 导出报告也可以直接检查
python scripts/eval/eval_gate.py --experiment evals/.runs/opinion/experiment.json
```

- Trace 默认只送元数据（`LANGSMITH_HIDE_INPUTS/OUTPUTS=true`）；线上用户拒绝/改判
  通过 `xing/llm/observability.py:send_feedback` 回写 LangSmith，未开启 tracing
  时是 no-op。
- 工作区质量看板新增 Agent 口径：无效输出率、结构化输出降级率、LLM P95 延迟与
  调用失败率（`analytics_service.quality_stats`）。


## IP 风格评测（`ip_cards`，2026-12-24）

`evals/ip_cards/*.json` 是「IP 风格成稿 / 脚本 / 文案」评测用的 **IP 测试卡**：一张卡 = 一个
人格（落 `ip_profiles`）+ 一份风格规格（落 `creator_voices` 的 rules 与语感参照）。卡里不摘
原文——`exemplars` 是按公开风格仿写的锚点（不是原句）。

| 卡 | 体裁 | 一句话 |
|---|---|---|
| `banfo.json` | `ARTICLE` | 半佛仙人：暴躁吐槽、讲账、掀桌 |
| `xiaolinshuo.json` | `VIDEO_SCRIPT` | 小Lin说：语速快、比喻多、像唠嗑 |
| `xushiyu.json` | `POST` | 深夜徐老师：闺蜜夜聊、先共情再给动作 |

```bash
# 零费用：校验卡片 + 打印会进写作提示词的风格段（默认 dry-run，不连库不调模型）
python scripts/eval/eval_ip_voice.py

# 真跑（花钱）：每张卡一个独立 workspace，每个 topic 走一遍 editorial
XING_ALLOW_PAID_EVALS=1 python scripts/eval/eval_ip_voice.py --run-live
```

产物在 `evals/.runs-ip/<ts>/<card>/<slug>/{summary.json, body.md}`。单个 topic 的读数：

- `verdict` / `score`：`review_content` 的机器评审结论（与 gate 的「通过」同口径）
- `chars` 与 `guide`：篇幅是否落在该体裁的档位里（ARTICLE 1400–2600 / VIDEO_SCRIPT 500–1000 / POST 200–500）
- `slop`：`xing.style.slop.scan` 的机械 AI 腔分
- `style_band`：与卡片 `metrics_target`（手估，未经原语料校准）逐项对比，**只观察，不做门禁**
- 人工 8 维见 `evals/rubrics/editorial.md`，记录填 `evals/rubrics/scores.csv`

门禁口径：`check_report` 的「通过」= `status == PASSED` **或** `verdict == PASS`
（评审 PASS 后停在人工终审 `WAITING_HUMAN` 也算通过——否则真实终态永远是 0 通过率）。
