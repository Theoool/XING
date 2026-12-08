# XING Creator Voice Engine 实施状态（Phase 1 收口）

> 对照文档：`docs/CREATOR_VOICE_ENGINE.md`
> 基线：迁移 head `0058_creator_voice`，代码状态 2026-12-08
> 结论：**Phase 1 收口时留的六项已全部落地。** 档案、标题、评测、审核反馈、
> 范文向量与 GEPA 离线种子都已接上；剩下的只有需要真实数据量的「完整 GEPA
> 生成-评测回路」与「Reviewer 风格维度的校准」，不是代码缺口。

---

## 1. 总览

| 文档要求 | 状态 | 落地位置 | 验收 |
|---|---|---|---|
| 反馈事件表 | ✅ | `style_feedback_events`（迁移 0058） | 迁移 upgrade/downgrade 双向通过 |
| 改写 diff 采集 | ✅ | `content_service.add_version` 钩子 + `rewriter` 两个 handler | 改写/人工保存都会排 `capture_style_feedback` |
| 显式反馈入口 | ✅ | `POST /workspaces/{id}/voice/feedback` | 返回 `edit_type` / `signal` / `confidence` |
| 写作上下文接线（`topic_id`） | ✅ | `agents/writer.py::_load_context` | 选题台链路也加载 profile/style |
| 三段式 Style Context | ✅ | `style/context.py` + `context/builder.py::_style_section` | preview 同时出现习惯 / 硬约束 / 范文 |
| 中文风格指纹 | ✅ | `style/measure.py`（32 项数值指标 + 词表/结构枚举，`fp.v1`） | 纯函数、可复现、空文本不污染聚合 |
| 档案版本 | ✅ | `creator_voices` / `creator_voice_versions` | 首次重算从 **v1** 开始，指针在行锁内推进 |
| 范文切片 | ✅ | `style_exemplars` | ≤400 字、带 `content_id` 出处 |
| 自包络评测 | ✅ | `style/evaluate.py` | 输出分位数 + issues，不出总分 |
| voice API | ✅ | `api/v1/voice.py` | see §3 |
| 导入/定稿自动学习 | ✅ | ingest / asset ready / content approve | 不再依赖用户手点「重新学习」 |
| 变体门槛（≥8 篇） | ✅ | `voice_service.ensure_voice` | 不足返回 409 `VOICE_VARIANT_TOO_FEW_SAMPLES` |
| 范文向量 + HNSW | ✅ | 迁移 0059、`style_exemplars.embedding` | 重算后补向量，失败留 NULL |
| TITLE 档案 | ✅ | `style/title.py` + `voice_service.title_section` | 标题 Agent 读到真实偏好 |
| Reviewer 第五维 | ✅ | `reviewer._style_gate` | 只做建议，不改 verdict/score |
| PENDING 审核 UI | ✅ | `/voice/feedback` + `VoiceView.vue` | 确认学习 / 忽略 |
| GEPA 离线种子 | ✅ | `style/gepa.py` + `scripts/gepa_voice.py` | 200 条门槛 + Pareto |
| 四字格密度 | ✅ | jieba `i/l` 词表 | 不再把任意四字当成语 |

---

## 2. 本轮补齐的关键缺口

### 2.1 改写 diff 采集覆盖到「所有人工修改」

原来的钩子只在「上一版带 `agent` 标记」时采集，这会漏掉最常见的一类作者：

- 导入自己的旧稿（v1，无 `agent`）→ 自己改（v2）→ 零事件；
- 人工稿反复迭代 → 零事件。

现在改为：**只要新版本不是机器写的，就排一次差异分析**。分类器仍然会把
补事实、调格式、增删段落挡在风格学习之外（`FACT` / `PLATFORM` / `CONTENT`）。

同时补上 `rewriter` 的采集：模型按用户要求改出的版本以
`origin=SELECTION` 入库；`/assets/{id}/versions`（导入稿的编辑路径）也走同一套
`voice_service.enqueue_capture`，不再只覆盖内容台。它是弱信号，**不进入自动重算**；`derive_voice`
只消费 `USER_REVISION` / `EXPLICIT`，避免模型把自己的口吻学回档案。

### 2.2 自动重算与幂等键

- 导入完成 → `derive_voice`；
- 资产 `READY` → `derive_voice`；
- 内容审批通过（触发器置 READY）→ `derive_voice`；
- `POST /voice/rebuild` 手动触发。

修了一个会让档案永远停在 v1 的问题：原来的 `dedup_key` 是固定的
`voice:BODY:GENERAL`，第一次成功之后所有请求都会命中那条已完成任务。

现在分两条键：

- **手动重算**：`voice:BODY:GENERAL:v3`（带当前版本号）。同版本连点去重，
  版本推进后才是新任务；
- **自动重算**：`voice:auto:BODY:GENERAL:b<10分钟窗口>`。批量导入 50 篇不该
  产出 50 个只差一篇样本的版本，窗口内共享一个任务，窗口结束后再统一学一次。

失败/取消都走 `retry_aware_key` 换键重试。

### 2.3 版本与范文

- `creator_voices.current_version_number` 初值改为 **0**，第一次重算产出 v1；
- `rebuild()` 对主行加 `FOR UPDATE`，并发重算不会各写一个 v4；
- 范文写入时带 `content_id`，用户能从「语感参照」回到原文；
- `locked_fields` 优先保留上一版规则值，再退到旧 `ip_profiles.voice`，
  不会因为字段只在上一版存在就被静默丢弃。

### 2.4 自包络评测修正

- 新稿不再直接跟「聚合指纹（中位数拼出的平均人）」比，而是跟**每一篇样本**
  算距离取中位数，再放进样本两两距离的分布里报分位数；
- 分位数用中位秩：相等距离按 0.5 计。作者样本全部相同（零方差）时，
  一篇完全相同的稿子落在 50 分位，而不是被判成 100 分位漂移；
- 距离向量排除 `sentence.count` / `paragraph.count`：篇幅不是风格，
  短稿不应因为「句数少」被判成不像自己。

### 2.5 数据库权限与迁移一致性

- `scripts/worker_role.sql` 补上 4 张表的运行期权限（版本/范文只 INSERT）；
- `scripts/app_role.sql` 补上应用侧权限，并保留 append-only 语义（收回 DELETE）；
- ORM 模型补齐表注释，`alembic check` 从「4 张表注释漂移」变为
  **No new upgrade operations detected**；
- 0058 已实测 downgrade → upgrade 往返成功。

### 2.6 范文向量与 HNSW

- 迁移 `0059_style_exemplar_embedding.py` 给 `style_exemplars` 加可空
  `embedding vector(1024)` 与部分 HNSW 索引；
- `derive_voice` 在档案提交后启动一次 `voice_embedder` run，给当前版本范文补向量；
- 向量化失败只记日志，列保持 NULL，不影响档案可用；
- `worker_role.sql` 给 `style_exemplars` 加 UPDATE（只用于补向量）。

### 2.7 TITLE 档案

- `style/title.py` 定义 `title.v1`：长度分布、问句/数字/标点/极限词偏好；
- `_title_samples` 取 READY 或导入的 ARTICLE/POST/NOTE 标题，至少 5 个；
- 正文 `derive_voice` 成功后顺带刷新 TITLE 档案；标题不够时静默跳过；
- `titles.generate_titles` 读取 `title_section()`，把 `【标题偏好】` 拼进 prompt；
- `GET /voice/preview?kind=TITLE` 可直接看标题段。

### 2.8 Reviewer 第五维

- `review_content` 在标题/字数机检之后调用 `_style_gate`；
- 只有 `DRIFTED` 时追加一条「风格提示（建议，不影响结论）」；
- `task.output` 增加 `style` 报告；verdict 与 score 不变；
- 没档案时直接跳过，不拖慢新工作区审核。

### 2.9 PENDING 审核 UI

- 新增 `GET /voice/feedback?status=...` 与 `POST /voice/feedback/{id}/resolve`；
- `CONSUME` 把 `SELECTION` 升级为 `USER_REVISION`，人确认过的模型改写才会被学习；
- 前端新增 `/w/:wsId/voice` 页面与侧栏「风格」入口：
  档案统计、三段式预览、指纹速览、范文切片、待确认改稿对照、评测框、标题档案；
- 非 `VOICE/TONE` 事件按钮显示「标记已看」，避免把补事实当成学语气。

### 2.10 GEPA 离线种子

- `style/gepa.py`：信号 → 规则、单/双/前三组合、覆盖率/冲突/紧凑度三目标；
- `scripts/gepa_voice.py`：读 `CONSUMED` 事件与样本，输出 Pareto 前沿；
- 默认 `CONSUMED >= 200` 才运行；低于门槛只报告 readiness；
- **不自动写档案**。完整 GEPA 的「生成 → 评测 → 变异」回路需要真实模型与校准集。

### 2.11 四字格密度

- `knowledge/tokenize.py` 首次使用时从 jieba 词典里取 `i`（成语）/`l`（习用语）词表，
  按长度分组后用定长滑窗匹配；重叠时优先长词、再从左到右；
- 12000 字约 10 毫秒，避免 `posseg.cut` 每篇 0.15 秒的开销；
- `measure._meta` 增加 `idiom_dict`，跨词典版本不比较。

---

## 3. API

| 方法 | 路径 | 作用 | 权限 |
|---|---|---|---|
| GET | `/api/v1/workspaces/{id}/voice` | 指纹 + 规则 + 范文 + 置信度 + 待消费反馈数 | `content:write` |
| GET | `/api/v1/workspaces/{id}/voice/preview` | 渲染后的三段式提示词（用户唯一能审的东西） | `content:write` |
| POST | `/api/v1/workspaces/{id}/voice/rebuild` | 异步重算（202 + task_id） | `profile:write` |
| POST | `/api/v1/workspaces/{id}/voice/feedback` | 显式反馈，同步落一条 PENDING 事件 | `content:write` |
| POST | `/api/v1/workspaces/{id}/voice/evaluate` | 自包络评测，返回 verdict / percentile / issues | `content:write` |

### 3.1 评测输入

二选一：

```json
{"text": "待评测正文", "content_type": "GENERAL"}
```

```json
{"content_id": "…", "version_number": 3, "content_type": "GENERAL"}
```

`version_number` 缺省取当前版本。两者都不给返回 `422 EVALUATE_INPUT_REQUIRED`。

### 3.2 评测输出

```json
{
  "verdict": "IN_ENVELOPE",
  "distance": 0.41,
  "percentile": 0.62,
  "envelope": {"p50": 0.38, "p90": 0.72, "docs": 12},
  "issues": [
    {"type": "sentence.mean", "severity": "medium",
     "description": "句子平均 26 字，你自己通常是 20 字。"}
  ],
  "version_number": 4,
  "reference_docs": 12
}
```

`verdict` 只有 `IN_ENVELOPE` / `DRIFTED` / `UNKNOWN`。
**没有总分** —— 没有校准集的「82 分」是假精度。

---

## 4. 任务与数据流

```
用户保存新版本 ──► content_service.add_version
                     ├─ 新版本无 agent 标记 ──► capture_style_feedback (USER_REVISION)
                     └─ 新版本带 agent 标记 ──► 不采集（模型自说自话）

模型改写完成 ─────► rewriter._capture_rewrite_style
                     └─ capture_style_feedback (SELECTION)  ※ 弱信号，不自动学习

用户显式反馈 ─────► POST /voice/feedback
                     └─ style_feedback_events (PENDING)

导入 / READY / 审批 ──► derive_voice
                          ├─ 取样本（READY 或导入的 ARTICLE/POST/NOTE）
                          ├─ style.measure.analyze × N → aggregate
                          ├─ 消费 USER_REVISION / EXPLICIT 的 VOICE / TONE
                          ├─ LLM 归纳 rules（失败降级为指纹规则）
                          └─ 新版本 + 范文切片 + 指针推进
```

---

## 5. 验证记录

在本机 compose 环境（Postgres + worker 角色）实测：

| 项 | 结果 |
|---|---|
| `tests/test_style.py` | 21 passed（含成语密度、TITLE 指纹） |
| `tests/test_voice_api.py` | 6 passed（导入 5 篇 → v1；预览三段；人工改稿落事件；反馈列表/确认；SELECTION 升级；评测；空样本 422；TITLE 422；向量落库） |
| `tests/test_gepa.py` | 4 passed（权重、候选、冲突、Pareto） |
| 全量 `pytest` | **486 passed** |
| `web` | `npm run typecheck`、`npm run build` 均通过 |
| 顺带修复 | `creative_brief` 的 `updated_at` 改用数据库 `now()`：原先进程时钟比 DB 慢约 1 秒时，接口会出现「改完时间倒流」；该用例此前因此长期偶发失败 |
| `ruff check`（voice 相关文件） | 全部通过 |
| `mypy`（style + voice service/agent/api） | 无问题 |
| `alembic check` | No new upgrade operations detected |
| 迁移往返 | 0058 → 0059 downgrade/upgrade 成功 |

---

## 6. 仍未做

| 项 | 状态 | 原因 / 时机 |
|---|---|---|
| 完整 GEPA 生成-评测回路 | 只做了离线种子 | 需要真实模型按候选规则生成、再按自包络评分；当前离线脚本只做规则候选与 Pareto，不产生文本 |
| Reviewer 风格维度升级为硬门禁 | 只做建议 | 文档要求先校准「人判断不像」与 `DRIFTED` 的吻合率；在校准前它没有资格决定 PASS/FAIL |
| 范文聚类与去重 | 列/索引已就绪 | 当前用确定性规则选范文已够用；样本量上来后再按 embedding 聚类 |
| `TITLE` 的 content_type 变体 | 只有 GENERAL | 标题样本按内容类型分裂需要更多样本；现在先学一个统一标题风格 |
| `pystylometry` / `TinyStyler` | 不做 | 中文对照集与 800M 模型替换都是独立项目 |
| 评分/评测变成 KPI | 不做 | 只出分位数与 issues，不出总分 |

---

## 7. 运行手册

> 本地跑全量测试前先 `docker compose stop api worker`：常驻 API 的 RSS 调度器会往
> 共享队列塞 `collect_rss`，而部分用例的 `_drain()` 不带 workspace 过滤，会把它们
> 领走并因网络超时误报。

```bash
# 迁移（首次部署或升级）
docker compose exec api alembic upgrade head

# 角色权限（新表建好后必须执行一次）
./dev.sh workerrole
./dev.sh approle

# 重算某工作区档案
curl -X POST localhost:8000/api/v1/workspaces/$WS/voice/rebuild \
  -H 'Content-Type: application/json' -d '{"kind":"BODY","content_type":"GENERAL"}'

# 看 AI 会怎么学你
curl localhost:8000/api/v1/workspaces/$WS/voice/preview

# 评测一段稿子
curl -X POST localhost:8000/api/v1/workspaces/$WS/voice/evaluate \
  -H 'Content-Type: application/json' -d '{"text":"……"}'

# 待确认反馈
curl "localhost:8000/api/v1/workspaces/$WS/voice/feedback?status=PENDING"

# GEPA 离线种子（默认要求 CONSUMED >= 200）
python scripts/gepa_voice.py --workspace-id "$WS"
```

前端入口：`/w/:wsId/voice`（侧栏「风格」）；标题预览用
`GET /voice/preview?kind=TITLE`。

**上线检查项**：`alembic check` 为空、worker 能写 4 张新表、导入一篇后队列出现
`derive_voice`、`/voice` 的 `version_number` 为 1（不是 0 或 2）。
