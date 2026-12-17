# evals

金标数据集与评分规则。**不是 CI 测试**：跑一次会真的调模型、真的检索、真的花钱。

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
