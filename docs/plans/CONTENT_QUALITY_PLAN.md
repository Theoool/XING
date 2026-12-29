# XING 内容质量提升规划

> 日期：2026-12-25 ｜ 面向：项目 owner ｜ 状态：待拍板（§5 三个决策点）
> 依据：`evals/.runs/ai-tone-20261225T152704Z/report.json`、`evals/.runs/20261223T183000Z/`、
> `evals/rubrics/scores.csv`、`evals/gate.json`、`src/xing/prompts/reviewer.py`、`src/xing/style/quality.py`、
> `src/xing/editorial/gates.py`、dev 库 50 篇正文抽检（`01a2a474` / `01a2a580`）

---

## 1. 一句话诊断

**内容质量差，不是因为生成模型不行，是因为「质量」在系统里根本不是一道门。**
四层问题混在一起当成一件事在治：

| 层次 | 现状证据 | 判断 |
|---|---|---|
| **A. 事实 / 合规层**（有门，且能用） | `evals/gate.json` 已设 `min_cite_ok_rate 0.9`、`max_mean_unsupported_ratio 0.25`；`src/xing/editorial/gates.py::check_grounding` 在 `worker/graph_writer_review.py:130`、`worker/graph_rewrite_support.py:226` 真实调用 | ✅ **这层基本合规**，不是主因 |
| **B. 读起来像 AI 层**（无门，无度量进链路） | 离线体检：slop mean 13.26 / median 8.0 / p90 32.0；`quality.py` 阈值 `SLOP_MEDIUM=12 / SLOP_HIGH=30` → **42% 中/高、14% 高**；`shape.mean_similarity=0.388`（p90 0.677，worst 0.9）→ **篇与篇同模**；top hits：机械对比/递进 78 次、首先/其次/最后 69 次、金句式判断 17 次 | ❌ **主因之一**：度量已经有了（`style/quality.py`），但**从没接进生成链路，也没进 CI** |
| **C. 自评把 B 洗白了** | reviewer 只审 4 维（事实准确性/合规/一致性/标题承诺），`prompts/reviewer.py` 明写「**评审口径从宽：风格和措辞偏好只记建议，不因此判 FAIL**」，`graphs/reviewer.py` `MAX_OUTPUT_TOKENS=1000`；实测自评 **PASS / 92 分 / 95 分**，与 owner 体感「非常差」正面冲突 | ❌ **主因之二**：系统的唯一质量信号是「自己给自己打分」，且提示词主动放行了 B |
| **D. 选题本身不值得写** | `01a2a474` POST《三明治法温和拒绝》——通用建议、无证据、结尾升华；`01a2a580`《账单变小了，表演没停》——明显更好，但仍有金句式小标题 | ❌ **主因之三**：C 层的问题再修，D 层选题进入生成就注定平庸 |

**结论：不要先换模型、不要先大改生成链路。**优先做的是——**把 B 变成可测量的门，把 C 从自评换成校准过的打分**。否则 prompt v4 的改动（见 §2.1）只是又一次没有证据的猜测。

**另有一条统计卫生问题**：`scripts/eval/eval_ai_tone.py` 只按 `MIN_CHARS=200` 过滤，**不区分来源**（`source_type` = `GENERATED` / `UPLOAD` / `PASTE`），也不排除 `IP测试卡·语感参照·*` 这类 50 字测试卡以外的非流水线产出。所以「42%」这个数既可能高估也可能低估——**先让指标口径干净，再拿它当门禁用**。

---

## 2. 短期止血（1 周内，不依赖拍板，立刻并行开工）

### 2.1 把未提交的 prompt v4 收口，并让它可归因

- **做什么**：`src/xing/prompts/articles.py`（+65/-49）、`deepener.py`、`rewriter.py` 的 v4 改动**先 commit**。注意 `articles.py` 目前**没有 `PROMPT_VERSION` 常量**（只导出 `ARTICLE_SYSTEM` / `REVISE_SYSTEM`，被 `prompts/compose.py:34` 引用），deepener/rewriter 停在 `v2`——**版本号不涨，评测结果就无法归因**，所以补上 `PROMPT_VERSION = "v4"` 并同步 `deepener` / `rewriter` 的版本号。改动前跑一份基线，改动后跑一份对比。
- **改哪些文件**：`src/xing/prompts/articles.py`（补 `PROMPT_VERSION`）、`src/xing/prompts/deepener.py`、`src/xing/prompts/rewriter.py`（已有改动 + 版本号）、`tests/test_prompts.py`（对齐版本断言）。
- **验收**：`git log` 有 v4 commit；`PROMPT_VERSION` 在 prompt 与 eval 产物里能对上；**同一批输入下 `quality.compare_reports(before, after)` 的 verdict 为 improved**（`src/xing/style/quality.py:124` 已实现该对比）。
- **一个证据**：现有跑分产物 `evals/.runs/20261223T183000Z/index.json` 的顶层只有 `started_at / workspace_id / llm_provider / search_provider / count / summaries`，**没有 prompt 版本、没有模型版本、没有任何文风指标**（每条 summary 里是 `verdict / score / chars / anchors / bandwidth / unsupported_ratio / claims`）。也就是说**目前为止任何一次跑分都无法回答「换了 prompt 到底变好还是变差」**——这正是 2.1 要补的最基本的东西，不是可选项。

### 2.2 让 AI 腔体检的口径变干净

- **做什么**：给 `scripts/eval/eval_ai_tone.py` 加「只看流水线产出」的取样开关（默认只取 `source_type='GENERATED'`，另加 `--include-all` 保留旧口径），并排除标题命中 `IP测试卡`/`语感参照` 的样本。
- **改哪些文件**：`scripts/eval/eval_ai_tone.py`（`_load_workspace_texts` 的 where 条件，~L53-71）。
- **验收**：重跑一次，报告 JSON 里出现样本口径字段（如 `sample.source = "GENERATED"` 与 `excluded` 计数）；新旧口径两份报告都归档在 `evals/.runs/ai-tone-<ts>/`，`docs/reports/` 里记一行「口径差异导致 slop 均值变化 ±X」。
- **为什么先做这个**：§3 的 CI 阈值必须建立在干净口径上，否则门禁会被测试卡和导入稿拉偏。

### 2.3 建立「好/坏」对照金标（golden 现在只有输入，没有好样例）

- **做什么**：`evals/golden/<slug>/` 目前只有 `topic.json`（输入）与 `expected.json`（期望项，且 2026-12-24 扩的 11 条还是草案）。**缺 M 侧：一篇人写的、可作为「这才是好稿」的范本**。先为 3 条金标（建议 `ai-layoff-middle-managers`、`platform-commission-long-term`、`sleep-aid-business-diagnosis`）各放一份 `reference.md`（作者自己写过的最好的一篇同类题），并在 `expected.json` 里加 `style_ref: "reference.md"`。
- **改哪些文件**：`evals/golden/<slug>/reference.md`（新增 ×3）、`evals/golden/<slug>/expected.json`、`evals/README.md`（补字段说明）、`src/xing/core/eval_gate.py::check_golden`（允许并校验 `style_ref`）。
- **验收**：`uv run python scripts/eval/eval_gate.py` 离线门禁通过；`evals/README.md` 里写明 reference 的选取标准（同一题材、人写、作者认可）。

### 2.4 用 20 篇把「体感」变成数字（这是所有后续校准的锚）

- **做什么**：从 §2.2 干净口径的样本里取 20 篇（覆盖 ARTICLE / POST / VIDEO_SCRIPT），owner 只做一件事：**三档排序**——`不可发 / 能发但平庸 / 好到会转发`，填进 `evals/rubrics/scores.csv` 新增的一列（`human_grade`）。**不要 8 维 1–5 分**，那要 40 分钟起，`scores.csv` 已经证明了没人填（表头以外 0 条记录）。
- **改哪些文件**：`evals/rubrics/scores.csv`（加 `human_grade` 列，现在只有表头）、`evals/rubrics/editorial.md`（把 8 维 1–5 分标注为「仅用于深度复盘，不作门禁」）。
- **验收**：`scores.csv` ≥ 20 行；这 20 篇的 `slop` 分数与三档**单调对应**（好档的 slop 中位数明显低于不可发档）。若不对应，说明 slop 指标需要改，而不是拿它做门禁——这个结论同样有价值。
- **依赖**：需要 owner 出 30 分钟（**这是唯一一处必须 owner 亲自做的事**）。

**立刻并行：2.1 / 2.2 / 2.3 不依赖任何拍板，今天就能开工。2.4 需要 owner 30 分钟。**

---

## 3. 中期机制（2–4 周）

### 3.1 AI 腔阈值进 CI（用 baseline 回归，不用绝对阈值）

- **做什么**：把 §2.4 确认过的口径与阈值写进 `evals/gate.json` 新增 `style` 段（`max_slop_medium_or_high_share`、`max_slop_high_share`、`max_shape_mean_similarity`），并把一份基线报告 commit 到 `evals/baseline/ai-tone-baseline.json`；`scripts/eval/eval_ai_tone.py` 加 `--check-baseline` 子行为（零费用，纯离线），`evals/gate.json` 校验逻辑同步扩展。
- **改哪些文件**：`evals/gate.json`、`src/xing/core/eval_gate.py`（`check_config` 校验新段 + 新增 baseline 比对项）、`scripts/eval/eval_ai_tone.py`、`.github/workflows/ci.yml`（`Offline AI quality gate` 那步之后加一步，或并入同一步）。
- **验收**（第一版阈值，基于 2026-12-25 基线 0.42 / 0.14 / 0.388 设滞后期目标）：
  - 硬性：`slop_medium_or_high_share ≤ 0.42`、`shape_mean_similarity ≤ 0.40` 必须立刻成立（即「不得变差」）；
  - 目标：两周内把阈值收到 `≤ 0.25 / ≤ 0.08 / ≤ 0.30`；
  - CI 里该步失败能出现在 PR 上（用一次故意回退的 PR 验证过）。
- **注意**：这套指标是「editorial hint, not an authorship detector」（`style/slop.py` 文档字符串原话），**只做回归门禁，不做单篇判决**。

### 3.2 reviewer 拆两件事：硬拦截不变，另加一个校准过的编辑打分

- **做什么**：
  1. `src/xing/prompts/reviewer.py` 的 4 维硬拦截（事实/合规/一致性/标题承诺）**保持不变**，它守 A 层有效；
  2. 新增一个**独立**的编辑打分节点（不改 reviewer 现有语义，避免把两件事混成一次 LLM 调用），只打 4 维、每维 1–5：**信息增量**（有没有 reader 不知道的东西）、**原创性**（有没有自己的拆解）、**结构**（删一节会不会掉信息）、**文风**（是否命中 `style/slop.py` 的已知模式）。`MAX_OUTPUT_TOKENS` **必须 > 1000**（`graphs/reviewer.py:24` 现在是 1000，装不下打分理由）。
  3. **先校准，再接入**：拿 §2.4 的 20 篇做校准集，算 LLM 打分与 `human_grade` 的一致性。**一致性不达标就只记录、不拦截。**
- **改哪些文件**：`src/xing/prompts/editor_grade.py`（新增）、`src/xing/graphs/editor_grade.py`（新增）、`src/xing/schemas/review.py`（新增 `EditorGrade` 模型）、`scripts/eval/eval_rubric_agreement.py`（新增，算一致性）、`src/xing/worker/graph_writer_review.py`（挂载点）。
- **验收**：20 篇校准集上，LLM 四维均分与 `human_grade` 的 **Spearman ≥ 0.6，或 mean absolute error ≤ 1.0**（择一达标即可）；写进 `docs/reports/`；不达标则如实记「LLM 自评不可用于门禁」，回到 2.4 的人工路径。
- **这条是本规划最重要的一条**：现在 92/95 与体感脱节，不是因为 LLM 打分不准，是因为**没人验证过它准不准就拿来用了**。

### 3.3 把「接地球门」从内容层提前到 brief 层（治 D 层：选题不值得写）

- **做什么**：`check_grounding` 现在只在成稿之后跑（`graph_writer_review.py:130`），酒已经酿完了。在 `graphs/briefer.py` 之后加一道 **brief 准入检查**：这个选题有没有 ≥3 条编号证据、有没有 1 条反方或代价、有没有回答一个真实的 `audience_questions` 条目。不达标 → 不进 writer，在有据可查的现有门/状态上加一条 `BRIEF_INSUFFICIENT` 记录（沿用 `editorial` 的门禁形态，不新造神秘状态），而不是硬写。
- **改哪些文件**：`src/xing/editorial/gates.py`（新增 `check_brief`）、`src/xing/graphs/briefer.py`、`src/xing/worker/graph_writer_support.py`、对应 tests。
- **验收**：《三明治法温和拒绝》这一类 POST（无证据、通用建议、结尾升华）在 brief 阶段被拦；连续跑 10 个真实选题，拦截率 > 0 且**没有拦掉 `01a2a580` 这类有数据有场景的稿**（人工复核 10 篇判定，误拦 ≤ 1）。

### 3.4 reviewer 自评分数在 UI 上降权

- **做什么**：`score: 92` 这种数字出现在写作台上，会直接塑造 owner 的判断。在 3.2 校准完成之前，把 `ReviewVerdict.score` 从桌面端主视图隐藏（保留在数据里），只展示 verdict + issues。
- **改哪些文件**：`desktop/src/views/`（写作台相关视图）、`desktop/src/api/editorial.ts`（读字段）——只读层改展示，不动后端 schema。
- **验收**：写作台不再出现"92 分"这类自评数字；`GET` 接口返回字段不变（不破坏兼容）。

**并行关系**：3.1 / 3.4 不依赖拍板；3.2 依赖 §2.4 的 20 篇人工三档；3.3 独立。

---

## 4. 长期（1–2 月）：让质量反馈回到选题与生成

### 4.1 好样本进 golden，坏样本进反例库

- **做什么**：把人工三档里 `好到会转发` 的稿子回填进 `evals/golden/<slug>/reference.md`；把 `不可发` 的稿子剪成 5–8 段「AI 腔片段对照片段」，放进 `src/xing/prompts/anti_examples.py`（v4 提示词里的正反例现在是手写示例，两周后应该由**真实失败样本**供给）。同时给 `evals/golden/` 扩到 40 条左右（现在 23）。
- **改哪些文件**：`evals/golden/<slug>/`、`src/xing/prompts/articles.py`（引用反例库）、`src/xing/prompts/anti_examples.py`（新增）、`evals/README.md`。
- **验收**：反例库里 ≥20 条来自本项目真实产出的片段（每条带来源 content id 与它命中的 slop pattern）；换上新反例后重跑，`slop_medium_or_high_share` 相对上一版下降或持平（不退化）。
- **不做的事**：不做自动 fine-tune，不引入外部 AI 检测器（不可解释、不可复核）。

### 4.2 生成侧的 `shape` 去同模

- **做什么**：`shape.mean_similarity=0.388` / worst 0.9 说明至少有一对稿子几乎是同一个骨架。在 `graphs/planner.py` / `prompts/planner.py`（叙事骨架选择，`services/narrative_service.py::choose_skeleton` 已有骨架概念）里加入**最近 N 篇已用骨架的排斥**，并在 `prompts/articles.py` 的 `_CRAFT` 段里注入「最近 3 篇的开头方式」作为**反面约束**。
- **改哪些文件**：`src/xing/services/narrative_service.py::choose_skeleton`、`src/xing/graphs/planner.py`、`src/xing/prompts/articles.py`。
- **验收**：同工作区连续 20 篇的 `shape.mean_similarity ≤ 0.28`，`worst_pair ≤ 0.7`（基线 0.388 / 0.9）；连续 20 篇里没有两篇同骨架。

### 4.3 人工评分从「一次性校准」变成「轻量常态」

- **做什么**：**不引入完整 8 维评分流程**（`scores.csv` 已经用 0 条记录投票否决了重型流程）。改成：每批次发布前，owner 对 5 篇做三档排序，30 秒/篇；`scripts/eval/eval_rubric_agreement.py` 按月出一份「机器分数 vs 人工三档」的漂移报告。
- **改哪些文件**：`evals/rubrics/scores.csv`、`scripts/eval/eval_rubric_agreement.py`、`docs/reports/`。
- **验收**：每月一份漂移报告；若一致性掉出 §3.2 的阈值，自动降级（机器打分退回「只记录不拦截」）。
- **这条也可以砍掉**（见 §5 决策 3）。

---

## 5. 需要 owner 拍板的 3 个决策点

> 其余所有条目都可以不等拍板开工。以下 3 条会改变排期与产量，**推荐项已给出**。

### 决策 1：谁当「质量」的最终裁判？

- A. **owner 三档排序**（20 篇，30 分钟，之后每月 5 篇）← **推荐**
- B. owner 按 8 维 1–5 分逐项打分（`editorial.md` 现行口径）
- C. 完全交给 LLM 自评（维持现状）
- **推荐 A**：`scores.csv` 0 条记录已经证明重型量表没人用；三档排序足以校准 §3.2 的一致性，也足够当 golden 的筛选器。**这条定了，§3.2 才有锚。**
- **不拍板的影响**：§3.2 无法校准，reviewer 的自评分数继续失真，我们只能靠 slop 的机械指标盲调。

### 决策 2：门禁先「影子运行」还是直接拦？

- A. **影子 2 周**：新门禁只记录、不拦截，第 3 周起开拦 ← **推荐**
- B. 上线即拦截
- **推荐 A**：阈值是在 50 篇样本上定的，误拦成本（你自己觉得能发的稿被机检毙掉）比漏放成本高。影子期正好能测出误拦率。
- **代价**：整体见效时间 +2 周。

### 决策 3：宁可少发，还是宁可先发？

- A. **少发但好**：brief 准入不达标就不生成，接受产量下降（预估 30–50%）← **推荐**
- B. 照常生成，只在成稿后拦
- C. 照常生成，标签化提示但不拦
- **推荐 A**：《三明治法温和拒绝》这类稿子的根因在 brief 层，成稿后拦已经浪费了一次生成 + 一次评审。**这条直接决定生产量，必须你定。**
- **不拍板的影响**：§3.3 只能按 B 落，D 层问题不会解决。

---

## 6. 一页时间线

| 周 | 事项 | 依赖 |
|---|---|---|
| W1（下周） | 2.1 prompt v4 收口 + 版本号 · 2.2 体检口径净化 · 2.3 三条 reference.md · **2.4 owner 30 分钟三档排序** | 2.4 依赖决策 1 |
| W2 | 3.1 阈值进 `gate.json` + baseline 归档 + CI 步骤 · 3.4 隐藏自评分数 | 2.2、2.4 |
| W3–4 | 3.2 编辑打分节点 + 一致性校准 · 3.3 brief 准入门 | 2.4、决策 3 |
| W5–8 | 4.1 反例库/金标扩容 · 4.2 shape 去同模 · 4.3 月度漂移报告 | 3.1–3.3 |

**完成的定义（三个月后的样子）**：`slop_medium_or_high_share` 从 0.42 降到 ≤0.25；`shape_mean_similarity` 从 0.388 降到 ≤0.30；CI 里有一条会因为内容退回 AI 腔而红的检查；`scores.csv` 有 ≥60 行人工三档记录且与机器打分单调对应；《三明治法温和拒绝》这类 POST 不再进入生成。
