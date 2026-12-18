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
