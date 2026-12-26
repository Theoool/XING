# XING 工程体检报告（2026-12-25）

> **体检对象**：`D:\2026\XING`，分支 `chore/repo-tidy-20261225`（基于 `main@fd1d4ec`）
> **体检时间**：2026-12-25 ~ 2026-12-26
> **工作区状态**：`git status` 有 35 项他人未提交改动（desktop、prompts v4、`docs/API.md` 等）。本次体检与整理**没有回滚、stash 或覆盖**这些改动；下文门禁结论一律区分「HEAD 原本就红」与「工作区 WIP 引起」。
> **方法**：静态扫描（AST / import 图 / 行数 / 链接 / 引用 grep）+ 实跑门禁（ruff、mypy、pytest、alembic check、contract-check、architecture-check、desktop check/build）+ 实测 dev 库与 `docs/API.md`。

---

## 0. 结论先说

**代码本体是健康的**：`mypy` 全绿（559 个文件）、架构边界门禁与文件体量 ratchet 有 CI 强制、1321 条后端用例 + 68 条桌面端用例在跑、分层方向整体成立。

**主要问题不在「代码写错」，而在三件事**：

1. **文档追不上代码**：同一个规模数字在三份文档里三个样（23 / 46 / 53 张表），实际已经是 **114 张表**；`as-built.md`、`TODO.md`、`PROJECT_MAP.md`、`PRD.md`、根 `README.md` 都还写着已删除的 `agents/`、`web/`。
2. **少数门禁长期带病**：文件体量 ratchet 在 HEAD 就是红的（10 个文件超预算），ruff 在 HEAD 也是红的（1 处 E501）；`test_rss_batch` 在 HEAD 单跑也失败。工作区 WIP 另外让 ruff 多红 14 处、`test_prompts` 红 1 条、`apidoc-check` 红。
3. **架构债只冻结没还**：`architecture_baseline.json` 记了 **165 条**越层 / 裸事务违规（75 个文件），集中在「api 直连 models/db」与「纯领域包直接写 SQL」。

### 0.1 体检结论速览

| # | 结论 | 严重度 | 证据位置 |
|---|---|---|---|
| 1 | 规模数字三份文档三个样且全部过期（实测 114 表 / 329 路径 / 408 操作 / 21 视图） | 高 | §6 |
| 2 | 文件体量 ratchet 在 HEAD 就是红的（10 个文件超预算） | 高 | §7.1 |
| 3 | ruff 在 HEAD 就红 1 处；工作区 WIP 再红 14 处 | 中 | §7.1 |
| 4 | 165 条架构基线违规，集中 api→models/db 与 domain→SQLAlchemy | 中 | §1 |
| 5 | 重复代码：两套 fetcher 的 SSRF 防护、recipes handler 公共段、`schemas/rss.py` 重复 validator | 中 | §3 |
| 6 | 死代码少量但确实存在（`api/pagination.py` 兼容壳 0 引用、2 个死函数、5 条过期 ratchet 条目） | 低 | §4 |
| 7 | 配置漂移：`.env.example` 缺 63 个 settings 字段；24 个桌面端 QA 脚本无入口 | 低 | §8 |
| 8 | 测试无覆盖率度量；53 个模块没有直接单测命中（多数可能经 API 流程间接覆盖） | 中 | §7.2 |

### 0.2 本轮整理做了什么（每批一个 commit，明细见 §9）

- **文档归档**：`spec-1.0.md`、`gap-audit.md`、`TODO.md`（改名 `TODO-2026-12-03.md`）、`docs/analysis/*`（4 篇）、`desktop/docs/{DESIGN,DESIGN_SYSTEM,FRONTEND_PLAN}.md` 移入各自的 `archive/`，同步更新索引与引用。
- **死文件 / 死函数**：删除 `src/xing/api/pagination.py`（0 引用兼容壳）、`brief_service.workspace_exists`、`creative/ideas._count_by`，清掉 `tests/file_size_baseline.json` 里 5 条 `src/xing/agents/*` 过期条目。
- **唯一真相源**：`docs/README.md` 增加「唯一真相源」表；`TDD-v2.0.md`、`knowledge-os-v1/v2.md` 头部加注「现状以 as-built 为准 / 结构以 layers-v3 为准」；修正 `PROJECT_MAP.md`、根 `README.md` 目录树里不存在的 `agents/` 等条目。
- **只列不删**：见 §10「待拍板」。

---

## 1. 规模基线（实测）

| 维度 | 实测值 | 证据 |
|---|---|---|
| 数据表 | **114**（`information_schema.tables`, schema=public） | `docker compose exec db psql -U xing -d xing -tAc "select count(*) ..."` |
| 迁移 | 118 个版本文件，head `0117_topic_series` | `alembic/versions/`；`select version_num from alembic_version` |
| API | **329 路径 / 408 操作 / 405 Schema / 17 业务域 / 6 废弃操作** | `docs/API.md` 头部（生成于 2026-12-25 22:16） |
| 后端模块 | `services/` 101 个、`models/` 42 个、`api/` 59 个、`schemas/` 65 个（均不含 `__init__.py`） | `src/xing/**` 文件计数 |
| 领域包 | 25 个（`PURE_DOMAINS`：content / creative / editorial / knowledge / llm / graphs 等） | `scripts/dev/check_architecture.py` |
| 桌面端 | 21 个 `.vue` 视图（`desktop/src/views/**`）、22 个单测文件 / 68 条用例 | `desktop/src`；`npm run test:unit` |
| 后端测试 | 183 个 `test_*.py`；本次收集 1321 条：1316 passed / 3 failed / 2 skipped（201.8s） | `pytest -q` |
| SQL 回归 | `tests/sql/` 4 个脚本（smoke / p0 / agent / rls） | `tests/sql/` |

---

## 2. 分层违规（`architecture_baseline.json` = 165 条，75 个文件）

`make architecture-check` 通过，但只是「不再新增」；**存量 165 条全部是已登记债务**，没有任何一条被还掉（近期无 resolved 输出）。

| 违规类型 | 条数 | 说明 |
|---|---:|---|
| 纯领域包 → `sqlalchemy` / `sqlalchemy.ext.asyncio` | 52 | 领域包直接写 SQL 查询/会话 |
| 纯领域包 → `xing.db.worker` / `xing.services.*`（`xing.db` 26 + `xing.services` 13） | 39 | 领域包内混入 worker 会话与 service 调用 |
| api → `xing.models/db/domain/llm` | 36 | api 层直接读模型 / 领域包 |
| services 内 `session.rollback()`（裸回滚） | 14 | 违反「service 不 rollback 调用方事务」 |
| api → `sqlalchemy` | 12 | api 直接写查询 |
| services → `xing.graphs` | 11 | `agent_service` / `ask_service` / `conversation_service` / `lead_service` |
| core → `xing.services` | 1 | `core/eval_gate.py` → `services.ranking_eval` |

**最集中的文件**（`scripts/dev/architecture_baseline.json`）：`api/v1/production/works.py`(8)、`api/deps.py`(5)、`api/v1/identity/members.py`(5)、`services/agent_service.py`(5)、`api/v1/identity/auth.py`(4)、`api/v1/production/editorial.py`(4)、`hotlist/service.py`(4)、`api/v1/creation/authors.py`(3)、`api/v1/discovery/events.py`(3)、`api/v1/platform/dev.py`(3)、`context/builder.py`(3)、`editorial/compiler.py`(3)、`imports/handler.py`(3)、`insights/handler.py`(3)、`knowledge/handler.py`(3)。

**领域包越层的问题域**（按包聚合）：`hotlist/service.py`、`editorial/compiler.py`、`retrieval/service.py`、`retrieval/content.py`、`knowledge/extractor.py`、`knowledge/handler.py`、`knowledge/reindex.py`、`knowledge/usage.py`、`rss/collector.py`、`rss/feed_store.py`、`rss/handler.py`、`rss/hot_sources.py`、`rss/maintenance.py`、`recipes/runtime.py`、`recipes/tool_gateway.py`、`recipes/tool_handlers.py`、`llm/*`（factory/ledger/model_resolver/embedding/direct）、`creative/{handoff,ideas,signals}.py`、`content/evidence.py`、`context/builder.py` —— 这些「领域包」实际上是 **worker handler + SQL 的混合体**，与 `PROJECT_LAYOUT.md` §3「`x/` 无 IO 纯逻辑」的承诺不一致。

---

## 3. 重复模块 / 重复代码

| 重复对 | 证据 | 备注 |
|---|---|---|
| `src/xing/rss/fetcher.py` ↔ `src/xing/viral/fetcher.py` | 5 个 SSRF 防护函数逐字相同：`_is_public_ip`(42/219)、`_resolve_public_address_sync`(60/237)、`_resolve_public_address`(92/260)、`_validate_target`(97/264)、`_pinned_target`(117/282)；两文件去重后 52 行完全相同（占 rss/fetcher 的 50%） | 建议抽 `xing/<shared>/url_guard.py` |
| `src/xing/schemas/rss.py` | `_validate_url` 在 `RssSourceCreate`(55) 与 `RssSourceUpdate`(93) 各写一遍，函数体完全相同（6 条语句） | 可提到模块级函数复用 |
| `src/xing/recipes/{draft,variant,brief}_handler.py` | 行级重合：draft↔variant 46 行、brief↔variant 30 行、brief↔draft 30 行 | 共用收尾/落库段可抽公共 helper |
| `src/xing/services/author_service.py` ↔ `comment_service.py` | 60 行重合 | 同上 |
| `src/xing/services/ask_service.py` ↔ `conversation_service.py` | 57 行重合 | 同上 |
| `src/xing/llm/factory.py` ↔ `model_resolver.py` | 34 行重合 | 供应商解析段 |
| `src/xing/services/asset_service.py` ↔ `ingest_service.py` / `trash_service.py` | 34 / 32 行重合 | 资产生命周期公共段 |

**不是重复、不要删的**（已核实为动态注册 / 兼容壳）：
- `src/xing/prompts/recipes/*.py`：由 `prompts/recipes/__init__.py::_BUILDERS` 用字符串名 `import_module` 动态加载（import 图为 0 入边）；
- `src/xing/recipes/tool_handlers.py` 的 9 个 handler：由 `@tool_handler("xing.tools.*")` 装饰器注册到 `_HANDLERS`；
- `src/xing/worker/handlers.py::echo_handler`：`@handler("echo")` 注册的测试用 handler；
- `src/xing/services/{workflow_service,creative_service}.py`：兼容 facade（头部已写明），仍有调用方。

---

## 4. 死代码 / 过期配置条目

| 对象 | 证据 | 本轮处理 |
|---|---|---|
| `src/xing/api/pagination.py`（5 行兼容 re-export） | 全仓 grep `api.pagination` 0 引用；唯一 import 方只有它自己（`from xing.core.pagination import ...`）；`services/event_service.py`、`rss_service.py` 已直接 import `xing.core.pagination` | **已删除** |
| `src/xing/services/brief_service.py:511 workspace_exists()` | 全仓仅定义处出现 1 次，无任何调用方 | **已删除** |
| `src/xing/creative/ideas.py:850 _count_by()` | 全仓仅定义处出现 1 次 | **已删除** |
| `tests/file_size_baseline.json` 中 `src/xing/agents/{deepener,expander,illustrator,runtime,writer}.py` 5 条 | `src/xing/agents/` 目录已不存在（`PROJECT_LAYOUT.md`：「agents/ 已清空，不要再建」） | **已删除过期条目** |
| `scripts/dev/lazy_fetch_spike.py:5` docstring 写 `python scripts/lazy_fetch_spike.py` | 实际文件在 `scripts/dev/`，应为 `python scripts/dev/lazy_fetch_spike.py` | 已随 analysis 归档改路径 |
| `_legacy_topic_snapshot` / `_legacy_failed_step` | 仍在 `services/workflow/actions.py:396,416` 被调用（向后兼容「无 step 的旧任务」） | 不是死代码，留待拍板 |

---

## 5. 超大文件 Top 20（`src/xing/**/*.py`，按行数）

| # | 行数（splitlines） | 文件 | ratchet 预算（`tests/file_size_baseline.json`） |
|---:|---:|---|---|
| 1 | 1359 | `src/xing/services/rss_service.py` | 1366（余 7 行） |
| 2 | 1154 | `src/xing/services/import_service.py` | 1154（贴线） |
| 3 | 1152 | `src/xing/services/lead_service.py` | 1230 |
| 4 | 1020 | `src/xing/services/conversation_service.py` | 1020（贴线） |
| 5 | 1005 | `src/xing/services/content_service.py` | 1005（贴线） |
| 6 | 987 | `src/xing/services/voice_service.py` | 985 → **超 2 行** |
| 7 | 965 | `src/xing/services/knowledge_service.py` | 897 → **超 68 行** |
| 8 | 930 | `src/xing/services/author_service.py` | 800（无条目，默认）→ **超 130 行** |
| 9 | 924 | `src/xing/services/editorial_service.py` | 906 → **超 18 行** |
| 10 | 855 | `src/xing/creative/ideas.py` | 1065 |
| 11 | 799 | `src/xing/services/publish_job_service.py` | 800（贴线） |
| 12 | 763 | `src/xing/services/asset_service.py` | 800 |
| 13 | 756 | `src/xing/worker/graph_illustrator_support.py` | 800 |
| 14 | 718 | `src/xing/viral/handler.py` | 800 |
| 15 | 716 | `src/xing/viral/fetcher.py` | 800 |
| 16 | 713 | `src/xing/services/ask_service.py` | 800 |
| 17 | 712 | `src/xing/services/workflow/works.py` | 800 |
| 18 | 708 | `src/xing/services/analytics_service.py` | 800 |
| 19 | 702 | `src/xing/services/agent_service.py` | 800 |
| 20 | 694 | `src/xing/graphs/orchestrator.py` | 800 |

> 行数按 `tests/test_architecture_boundaries.py` 同款 `splitlines()` 口径统计；超预算判定以 §7.1 的实测清单为准。

**巨型函数 Top 10**（≥ 120 行，`ast` 统计）：

| 行数 | 函数 | 位置 |
|---:|---|---|
| 484 | `_quality_metrics` | `src/xing/services/analytics_service.py:70` |
| 401 | `_collect_one` | `src/xing/rss/handler.py:53` |
| 324 | `_work_snapshot` | `src/xing/services/workflow/works.py:186` |
| 269 | `write_variant` | `src/xing/recipes/variant_handler.py:173` |
| 265 | `_sample` | `src/xing/evals/datasets.py:70` |
| 233 | `ledger_feedback` | `src/xing/services/topic_feedback_service.py:84` |
| 226 | `perform_action` | `src/xing/services/workflow/actions.py:258` |
| 215 | `stream_message` | `src/xing/services/ask_service.py:430` |
| 205 | `_discovery_snapshot` | `src/xing/services/workflow/discovery.py:201` |
| 194 | `write_article_draft` | `src/xing/recipes/draft_handler.py:30` |

**桌面端超大文件**：`desktop/src/styles/signal.css`(1721)、`WorkflowView.vue`(1334)、`SettingsView.vue`(1320)、`useLibraryController.ts`(1223)、`wechat/render.ts`(1081)、`SocialStudioModal.vue`(1050)、`api/demo.ts`(963)、`InsightView.vue`(955)、`DiscoverView.vue`(884)、`lib/cardRenderer.ts`(832)、`IllustrationPanel.vue`(829)、`ConversationDrawer.vue`(817)。

---

## 6. 文档与实现不一致

> 下表记录的是体检时（整理前）的原始路径；其中已归档的文档现位于 `docs/archive/` 或 `desktop/docs/archive/`（见 §9）。

| 文档 | 文档里写的 | 实际（2026-12-25 实测） | 证据 |
|---|---|---|---|
| `docs/architecture/as-built.md`（基线 12-05，`main@e8efb99`） | 53 表 / 126 路径 / 156 操作 / 19 任务类型 / 16 视图 / 28 service 模块 / 21 model 模块 / 38 迁移（head `0036b_variant_evidence`）；前端写 `web/src` | 114 表 / 329 路径 / 408 操作 / 101 service 文件 / 42 model 文件 / 118 迁移（head `0117_topic_series`）/ 21 视图（`desktop/src`） | 该文件 §0 表（第 12–20 行）、第 224 行 |
| `docs/TODO.md`（生成 2026-12-03） | 「46 表 / 148 端点 / 382 passed」；「S2 洞察接资产（6 周）」 | 以上数字已被 `as-built` 自己标注为「阶段快照」；内容停留在 12-03 的 S2 计划 | 第 14、81 行；`as-built.md:244` |
| `docs/PROJECT_MAP.md` | 「services 索引（**63 个**）」；目录表含 `agents/` | 实际 101 个 service 文件，**38 个未列入**（`narrative_service` `author_body_service` `comment_service` `comment_question_service` `publish_job_service` `publish_collection_service` `topic_ledger_service` `topic_series_service` `topic_feedback_service` `topic_gap_service` `today_service` `ip_narrative_service` `agent_router` `editorial_recovery` `lead_listing` `viral_service` `voice_samples` 等）；`src/xing/agents/` 不存在 | `docs/PROJECT_MAP.md` §2/§3；`Test-Path src/xing/agents` = false |
| 根 `README.md` 目录树 | 列了 `agents/`、`api/pagination.py`；缺 `graphs/`、`llm/`、`cache/` 等 | `agents/` 已删；`api/pagination.py` 本轮删除；`graphs/`（39 文件）、`llm/`（12 文件）未在树里 | README 第 60–100 行 |
| `docs/PRD.md`（v2.2，2026-12-03，待评审） | 「当前开发边界：只做后端，不修改 `web/`」 | `web/` 已不存在；前端是 `desktop/`；PRD 未覆盖 ledger v5 / narrative v4 等 12-12 之后的版本 | PRD 第 7 行、第 694/778 行仍引 `docs/TODO.md` |
| `docs/architecture/spec-1.0.md`（11-29） | 「8 周工程规格」，基线 23 表 / 32 端点 | 已被 as-built / layers-v3 / TDD 取代 | 该文件第 4 行；`as-built.md:5` |
| `docs/architecture/gap-audit.md`（11-28） | 架构差距审计，引用 `web/src` | 同上 | 该文件第 3 行 |
| `docs/architecture/TDD-v2.0.md`（2791 行，12-09） | 状态「待评审」；自述「凡本文与旧文档冲突，以本文实测值为准」 | 与 `as-built.md`（现状）/ `layers-v3.md`（「结构主文档」）争「权威」；基线 `main@c6248a2` 已过 16 天 | 该文件第 3–5 行；`layers-v3.md` 第 3–7 行 |
| `docs/README.md` | 列 `design.md`（根）等链接 | 当前工作区 `D design.md`（他人未提交删除），链接检查 7 处 broken 都指向 `design.md`；本轮未动 | `git status`；链接检查脚本 |
| `desktop/README.md` | 「views/ 今天 / 资产库 / 创作台 / 洞察 / 设置 / 登录」 | 现为 21 个 `.vue` 视图、导航 8 项（今天/资产库/选题/创作台/问答/洞察/运营/设置） | `desktop/src/views/**` |
| `.env.example` | 107 个 key | `core/config.py` 有 160 个 settings 字段，其中 **63 个**未在 example 出现（`hotlist_*` 7 个、`lead_*` 4 个、`viral_asr_*` 6 个、`vision_*` 5 个、`image_*` 6 个、`db_pool_*`/`s3_*`/`agent_max_*` …）；`.env` 另有 7 个 key 不在 example（`DATABASE_ADMIN_URL` `RUN_MIGRATIONS` `LLM_ENABLE_THINKING` `OPENAI_MODEL` `RSSHUB_BASE` `MEDIA_LOCAL_ONLY` `VIRAL_ASR_HF_ENDPOINT`） | `src/xing/core/config.py` vs `.env.example` / `.env` |
| `docs/PROJECT_LAYOUT.md` §4 | 「`scripts/` 根目录只放 `*.sql` 角色脚本与 `README.md`」 | `scripts/backup.sh` 也在根目录 | `ls scripts` |

---

## 7. 测试盲区与门禁基线

### 7.1 门禁实跑结果（2026-12-25/26）

> **整理后复跑（4 个整理 commit 之后，2026-12-26）**：ruff 仍 15 错（同上，均为 WIP + 既有）；mypy 绿（558 files，少 1 个是因为删了 `api/pagination.py`）；architecture-check `165 known / 0 new`；eval gate 通过；alembic check 无 diff；frontend-api-check / migration-check 通过；desktop `check` + `build` 通过；pytest **3 failed / 1316 passed / 2 skipped**（与基线逐条一致，无新增失败）。

| 门禁 | 工作区（含他人 WIP） | HEAD（干净 `git archive` 副本） | 归因 |
|---|---|---|---|
| `ruff check src tests scripts/eval/eval_gate.py` | ❌ **15 errors**（`prompts/deepener.py` 14 处 E501 + `prompts/recipes/style_humanize.py:36` 1 处） | ❌ 1 error（`style_humanize.py:36` E501 101>100） | **原本就红**；另 14 处是 WIP（`deepener.py` 是未提交修改） |
| `mypy src/xing` | ✅ `Success: no issues found in 559 source files` | — | 绿 |
| `pytest -q` | ❌ 3 failed / 1316 passed / 2 skipped（201.8s） | ❌ 2 个既有失败（见下） | 见下 |
| ├ `tests/test_architecture_boundaries.py::test_file_sizes_ratchet_cannot_grow` | ❌ 10 个文件超预算 | ❌ 同样 10 个 | **原本就红** |
| ├ `tests/test_rss_batch.py::test_rss_state_filter_and_batch_actions` | ❌ | ❌（HEAD 单跑也失败） | **原本就红** |
| └ `tests/test_prompts.py::test_content_type_adds_format_rules_to_writer_prompt` | ❌ | ✅ 通过 | WIP 引起（`prompts/articles.py` + `test_prompts.py` 未提交改动） |
| `alembic check` | ✅ `No new upgrade operations detected` | — | 绿（附 2 条既有 SAWarning，非失败） |
| `scripts/eval/eval_gate.py`（离线） | ✅ passed | — | 绿 |
| `scripts/dev/check_architecture.py` | ✅ `165 known violations, 0 new` | — | 绿（存量冻结） |
| `apidoc-check`（contract-check 第 1 步） | ❌ `docs/API.md is out of date`（差 `content_type` 字段） | — | WIP 引起（`schemas/workflow.py` 新增字段未重新生成） |
| `frontend-api-check` | ✅ `Frontend API contract OK` | — | 绿 |
| `migration-check --base origin/main` | ✅ `no changed migration files` | — | 绿 |
| `desktop: npm run check` | ✅ lint + 22 文件 / 68 测试 + vue-tsc 全过 | — | 绿 |
| `desktop: npm run build` | ✅ built in 6.11s | — | 绿 |

**HEAD 本来就红的 10 个超预算文件**（`tests/file_size_baseline.json` 预算 → 实际 `splitlines` 行数）：

| 文件 | 预算 | HEAD 实际 | 工作区实际 |
|---|---:|---:|---:|
| `src/xing/services/author_service.py` | 800 | 930 | 930 |
| `src/xing/services/editorial_service.py` | 906 | 924 | 924 |
| `src/xing/services/knowledge_service.py` | 897 | 965 | 965 |
| `src/xing/services/voice_service.py` | 985 | 987 | 987 |
| `desktop/src/components/ConversationDrawer.vue` | 600 | 816 | 816 |
| `desktop/src/views/DiscoverView.vue` | 600 | 883 | 883 |
| `desktop/src/views/LibraryView.vue` | 550 | 675 | 675 |
| `desktop/src/views/WorkflowView.vue` | 1236 | 1299 | 1333（WIP +34） |
| `desktop/src/views/library/LibraryModals.vue` | 600 | 768 | 768 |
| `desktop/src/views/library/useLibraryController.ts` | 1192 | 1222 | 1222 |

> 备注：`tests/test_architecture_boundaries.py` 的 ratchet 超预算清单与 `tests/file_size_baseline.json` 的更新显然脱节（基线里还有 5 条已删除的 `agents/*`），说明「ratchet 只减不增」在执行上靠的是人工自觉。

### 7.2 测试盲区

- **无覆盖率度量**：`pyproject.toml` dev 组只有 `pytest / pytest-asyncio / ruff / mypy / fpdf2`，没有 `pytest-cov`；CI（`.github/workflows/ci.yml`）也没有 coverage 步骤或阈值 → 「测试覆盖多少」目前不可回答。
- **无直接单测命中的模块 53 个**（按 `tests/**/*.py` 文本中是否出现模块名/导入名统计；很多会经 API 流程测试间接覆盖，此处只作补测候选）：`services/conversation_service.py`(1021)、`content_service.py`(1006)、`publish_job_service.py`(800)、`asset_service.py`(764)、`analytics_service.py`(709)、`export_service.py`(668)、`graphs/tools/read_tools.py`(656)、`memory_service.py`(583)、`publish_collection_service.py`(570)、`comment_service.py`(544)、`topic_ledger_service.py`(511)、`recipes/tool_handlers.py`(494)、`media_service.py`(394)、`rss/collector.py`(380)、`member_service.py`(368)、`digest_service.py`(343)、`retro_service.py`(335)、`acl_service.py`(331)、`topic_series_service.py`(328)、`topic_feedback_service.py`(319) 等。
- **桌面端**：22 个测试文件 / 68 条用例，集中在 lib/api/composables；`views/` 下的 15 个页面级 `.vue` 没有组件测试（`WorkflowView` 1334 行、`SettingsView` 1320 行没有测试文件）。
- **SQL 层**：`tests/sql/` 4 个脚本只在 CI / `make dbsmoke` 跑，本地 `pytest` 不覆盖。
- **既有红灯**：见 §7.1（ratchet 10 个文件、`test_rss_batch`）。

---

## 8. 配置与依赖卫生

| 项 | 发现 | 证据 |
|---|---|---|
| `.env.example` 覆盖 | 160 个 settings 字段中 63 个未出现在 example（有默认值所以不致命，但新人无法发现可调项） | 对比 `src/xing/core/config.py` 与 `.env.example` |
| `.env` 漂移 | 本地 `.env` 有 7 个 key 不在 example（见 §6） | 同上 |
| 依赖锁 | `uv.lock` + `desktop/package-lock.json` 都在库；包管理器版本固定 | 仓库根 |
| 未使用依赖 | 未发现（`fpdf2` 仅测试用，已在 dev 组；`asyncpg`/`alembic` 运行期用） | import 扫描 |
| `pyproject.toml` | `[[tool.uv.index]]` 把腾讯云镜像写成 **default** 源（可移植性差：海外/CI 机器被强制走镜像） | `pyproject.toml` 第 54–57 行 |
| 桌面端一次性脚本 | `desktop/scripts/` 33 个 `.cjs`，仅 9 个在 `desktop/package.json` 有入口（`test:proxy`/`test:oauth`/`shot`/`qa:*` 等）；其余 24 个无任何入口（`dbg.cjs`、`crop.cjs`、`topic-session-debug.cjs`、`shot-v3*.cjs`、`*-check.cjs` 等） | `desktop/package.json` vs `desktop/scripts/` |
| ratchet 基线文件 | `tests/file_size_baseline.json` 5 条已删除 `agents/*` 条目 + 多个预算与实际脱节 | §7.1 |
| `.beads/` | `bd init` 后 `.beads/issues.jsonl` 处于 untracked（本分支未提交它） | `git status` |
| 忽略规则 | `.env`、`backups/`、`.workbuddy/`、`.shots/`、`desktop/dist` 等均已 gitignore；无构建产物入库 | `.gitignore`；`git ls-files` 核对 |

---

## 9. 无用 / 过期文档与文件清单（本轮处理结果）

### 9.1 已归档（移入 archive，未删除）

| 原路径 | 新路径 | 理由 |
|---|---|---|
| `docs/architecture/spec-1.0.md` | `docs/archive/spec-1.0.md` | 11-28 的 8 周建设计划（23 表基线），已被 as-built / layers-v3 取代 |
| `docs/architecture/gap-audit.md` | `docs/archive/gap-audit.md` | 11-28 架构差距审计，引用已不存在的 `web/src` |
| `docs/TODO.md` | `docs/archive/TODO-2026-12-03.md` | 12-03 的待办快照（46 表/148 端点/382 passed），待办现行以 `BACKLOG.md` 为准 |
| `docs/analysis/lazy_fetch_spike.md`、`lazy_fetch_spike_200.md`、`lazy_fetch_spike_fallback.md` | `docs/archive/analysis/…` | 12-12 一次性 benchmark 输出（与 `scripts/dev/lazy_fetch_spike.py` 对应） |
| `docs/analysis/wechat-formatting-open-source.md` | `docs/archive/analysis/…` | 12-16 调研稿（无入链）；排版已落地为 `services/wechat_templates.py` |
| `desktop/docs/DESIGN.md` | `desktop/docs/archive/DESIGN.md` | 文档头自述「视觉/交互已过时（2026-12-20）…仅保留为功能与流程背景参考」 |
| `desktop/docs/DESIGN_SYSTEM.md` | `desktop/docs/archive/DESIGN_SYSTEM.md` | 文档头自述「已废止（2026-12-20）…仅作 v2『墨与纸』历史存档」 |
| `desktop/docs/FRONTEND_PLAN.md` | `desktop/docs/archive/FRONTEND_PLAN.md` | 12-05 第一版前端重构方案（v0.1），已被 V3_1_SIGNAL_PRINT / v5 取代 |

同步更新：`docs/README.md`、`docs/archive/README.md`、`desktop/docs/archive/README.md`、`desktop/README.md`、`desktop/AGENTS.md`、`docs/architecture/as-built.md`、`docs/architecture/TDD-v2.0.md`、`docs/PRD.md` 中的路径引用；`scripts/dev/lazy_fetch_spike.py` 的默认 `--out` 与 docstring。

### 9.2 已删除

| 对象 | 类型 | 理由 |
|---|---|---|
| `src/xing/api/pagination.py` | 死模块（兼容 re-export） | 0 引用（§4） |
| `src/xing/services/brief_service.py::workspace_exists` | 死函数 | 0 引用 |
| `src/xing/creative/ideas.py::_count_by` | 死函数 | 0 引用 |
| `tests/file_size_baseline.json` 的 5 条 `src/xing/agents/*` | 过期基线条目 | 目录已删 |

### 9.3 待拍板（没动）

| 对象 | 现状 | 建议 |
|---|---|---|
| `docs/architecture/LANGGRAPH_REFACTOR_PLAN.md`（268 行） | 头部「已批准」+ 结尾「唯一剩余 LangSmith dataset 上传」，实际已收口 | 可归档；但被 `as-built.md:267` 与 `docs/README.md` 引用，需 owner 确认 |
| `docs/architecture/AUTHOR_TRACKING_PLAN.md`（247 行） | 自述「T0.1–T1.9 已落地…保留为任务拆分与分工的原始记录」 | 可归档；被 3 篇活跃文档引用 |
| `docs/architecture/TDD-v2.0.md`（2791 行 / 154 KB） | 12-09 评审稿，覆盖产品→数据模型→治理；与 as-built/layers-v3 重叠 | 拆成现状/目标两份，或明确归档；本轮只在头部加「现状以 as-built 为准」 |
| `docs/architecture/knowledge-os-v1.md` / `v2.md`（719+707 行） | layers-v3 已说「作为附录引用」 | 保留为附录；本轮加注结构以 layers-v3 为准 |
| `docs/CREATOR_VOICE_ENGINE.md`（427 行） | Phase 1 设计；实现状态文档已归档 | 保留 |
| `docs/RESEARCH_DESIGN.md`（377 行，v0.1） | 与 LANGGRAPH_AGENT_SPEC §researcher 有分工 | 保留 |
| `docs/architecture/CHASE_VIRAL.md`（228 行） | 头部「状态：实验（分支 codex/chase-viral）」，代码已在 main | 确认是否升级为正式设计 or 归档 |
| `docs/reports/*.html`（2 个，12-12 lead 报告） | 一次性分析页（`docs/README` 已标注） | 保留或移 archive，owner 定 |
| `design-preview.html`（335 KB，根目录） | 被 `docs/README`、`desktop/README`、`desktop/AGENTS.md` 等引用为视觉原型 | 保留；考虑移入 `desktop/docs/` 减小根目录体积 |
| `docs/assets/trail-page.png`（390 KB）、`docs/strategy/caobianwangshi.json` | 被 `TOPIC_PIPELINE.md` / `docs/README` 引用 | 保留 |
| `desktop/scripts/` 24 个未挂入口的 `.cjs` | 一次性 QA / 截图 / debug 脚本（`dbg.cjs`、`crop.cjs`、`shot-v3*.cjs` 等） | 确认是否删除或挪到 `desktop/scripts/archive/` |
| `scripts/dev/lazy_fetch_spike.py` | 一次性 benchmark 脚本（`docs/archive/analysis` 的来源） | 确认是否保留 |
| `docs/plans/`（未跟踪） | owner 正在写的 `CONTENT_QUALITY_PLAN.md`、`PRODUCT_DIRECTION.md` | 不碰；待其提交后补进 `docs/README.md` 索引 |
| `design.md` 工作区 `D` | 他人未提交删除，`docs/README.md` 等 7 处链接暂时悬空 | 等 owner 的改动落地后再统一修链 |

---

## 10. 建议但未执行的架构精简项（只列不删，待 owner 拍板）

| # | 建议 | 现状证据 | 预估工作量 |
|---:|---|---|---|
| 1 | **api 层收口**：api 里 48 条 `xing.*`/`sqlalchemy` 越层（`api/v1/production/works.py` 8 条、`api/deps.py` 5、`api/v1/identity/members.py` 5、`api/v1/identity/auth.py` 4、`api/v1/production/editorial.py` 4…）→ 全收回 services | `architecture_baseline.json`；§2 | 中-大 |
| 2 | **纯领域包去 IO**：`hotlist/service.py`、`editorial/compiler.py`、`retrieval/service.py`、`content/evidence.py`、`creative/*.py`、`knowledge/{extractor,handler,reindex,usage}.py`、`rss/*.py`、`recipes/{runtime,tool_gateway,tool_handlers}.py`、`llm/*` 共 91 条 domain 违规 → 纯逻辑留包内、SQL/handler 迁 `services/` 或 `<domain>/handler.py` | `architecture_baseline.json` | 大 |
| 3 | **services → graphs 定向**：11 条（`agent_service` 5、`ask_service` 2、`conversation_service` 2、`lead_service` 2）——要么把「services 可调 graphs」写进 `PROJECT_LAYOUT.md`/check 规则，要么在 services 与 graphs 间加 adapter | 同上 | 小（定规则） |
| 4 | **14 处 service 内 `session.rollback()`** → savepoint 或抛异常让 session 上下文回滚 | 同上（`raw_rollback` 14 条） | 中 |
| 5 | **拆 9-10 个超预算大文件**：`author_service`、`knowledge_service`、`editorial_service`、`voice_service`、`rss_service`、`import_service`、`lead_service`、`conversation_service`、`content_service` + 5 个桌面端超大组件（按 `MVP_BOUNDARIES.md`「包化拆分并保留兼容入口」） | §7.1 ratchet 清单 | 大 |
| 6 | **抽重复**：rss/viral fetcher 的 5 个 SSRF helper → 共享模块；`schemas/rss.py` 的 `_validate_url`；recipes handler 公共尾段；`author_service`↔`comment_service` 公共段 | §3 | 小-中 |
| 7 | **兼容壳收口**：`services/workflow_service.py` / `creative_service.py` 两个 facade 何时退役（当前仍在用） | 两文件头部 | 小 |
| 8 | **文档规模化**：`as-built.md` 的规模表改成脚本生成（TDD 已提过）；`PROJECT_MAP.md` 的 services 索引从源码自动列 | §6 | 小 |
| 9 | **worker legacy 双轨**：`worker/graph_*_support.py` 里的 `*legacy` 别名与 `_legacy_*` 路径收口 | `worker/graph_{creative,deepener,expander,illustrator,insights,recipe,rewrite,writer}.py` 的 `legacy` import | 中 |
| 10 | **ratchet 归零计划**：把 10 个超预算文件先调到预算内、删基线里过期条目（本轮已删 5 条 agents），再决定要不要把 `file_size_baseline.json` 改成「只允许下降」的自动校验 | §7.1 | 中 |
| 11 | **覆盖率**：加 `pytest-cov` + 至少报告不设卡的 CI 步骤，先把「盲区」量化 | §7.2 | 小 |
| 12 | **依赖源**：`pyproject.toml` 的腾讯云镜像不要做 default（改为可选 extra index 或用环境变量） | §8 | 小 |

---

## 11. 复现命令

```powershell
# 静态
.venv/Scripts/python.exe -m ruff check src tests scripts/eval/eval_gate.py
.venv/Scripts/python.exe -m mypy src/xing
.venv/Scripts/python.exe scripts/dev/check_architecture.py
.venv/Scripts/python.exe scripts/eval/eval_gate.py
.venv/Scripts/python.exe scripts/dev/generate_api_doc.py --check
.venv/Scripts/python.exe scripts/dev/check_frontend_api.py
.venv/Scripts/python.exe scripts/dev/check_migration_safety.py --base origin/main

# 数据库相关（dev 库已起）
$env:DATABASE_ADMIN_URL='postgresql+asyncpg://xing:xing_dev_pwd@localhost:5432/xing'
.venv/Scripts/python.exe -m alembic check

# 测试（独立库 xing_test：重建 → 迁移 → 角色 → pytest）
#   见 .workbuddy/tmp/run_tests.ps1（临时脚本，等价于 ./dev.sh test-local）
.venv/Scripts/python.exe -m pytest -q

# 桌面端
cd desktop; npm run check; npm run build
```

> 说明：本机 `bash dev.sh test-local` 因 WSL 未配置 + `.env` CRLF 无法直接用，故用等价的 PowerShell 步骤（重建 `xing_test` → `alembic upgrade head` → 角色 SQL → 覆盖 4 个连接串 → pytest）；未改动 `dev.sh`。
