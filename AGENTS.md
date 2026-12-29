# AGENTS.md

XING（星）内容 intelligence 平台：后端 FastAPI + SQLAlchemy(async) + PostgreSQL 18(pgvector, RLS) + Redis + MinIO + LangGraph，
桌面端 Electron 33 + Vue 3.5 + Vite 6 + TypeScript（`desktop/`），浏览器采集 / 发布 worker 在 `browser-worker/`（Node ≥20 + Playwright）。

先读三份文档：[代码地图](docs/PROJECT_MAP.md)（系统怎么跑、改哪里）、[目录规范](docs/PROJECT_LAYOUT.md)（分层红线、新文件放哪）、[文档索引](docs/README.md)。
桌面端视觉规范见根目录 `design.md`（v5 Signal Print）与 `desktop/docs/design-preview.html`；桌面端差异规则见 `desktop/AGENTS.md`（继承本文件）。

## 命令（先看这里）

后端，宿主机 `.venv`（uv）：
```bash
uv run ruff check src tests scripts/eval/eval_gate.py    # lint，line-length 100
uv run mypy src/xing                                     # 类型检查
uv run pytest -q                                         # 全量回归，依赖容器 db/redis/minio（先 make up）
uv run alembic check                                     # 改模型/迁移后：空 diff 才算过
uv run python scripts/eval/eval_gate.py                  # 改提示词/LLM/评测后：离线门禁，不调真实模型
```
容器环境（标准测试入口，每次重建独立库 `xing_test`）：`./dev.sh test` / `./dev.sh test tests/test_api_knowledge.py -q`；宿主机直跑 `./dev.sh test-local`。
**测试只连 `xing_test`**（`tests/conftest.py` 硬门禁），开发库 `xing` 不受影响；不要绕过入口直接 `docker compose exec api pytest`（会连开发库被拦）。

契约门禁（改过 API 或前端调用必跑，**必须在宿主机跑**，`api` 容器没挂 `docs/`）：
```bash
make contract-check          # = apidoc-check + frontend-api-check + migration-check
make architecture-check      # 分层依赖 / 裸 commit 门禁（CI 同步执行）
make apidoc                  # 重新生成 docs/API.md（不要手改）
```
Windows Git Bash 没有 `make` 时，用 `./dev.sh` 等价命令：`apidoc` / `apidoc-check` / `frontend-api-check` / `contract-check`；
`architecture-check`、`migration-check`、`eval-gate` 直接 `uv run python scripts/dev/check_architecture.py`、`uv run python scripts/dev/check_migration_safety.py`、`uv run python scripts/eval/eval_gate.py`。

桌面端（`desktop/`）：
```bash
npm run check     # = eslint + vitest + vue-tsc，一次过
npm run build     # typecheck + vite build
npm run test:unit # 单测（Vitest + jsdom + @vue/test-utils）
npm run dev       # Vite :5174，/api 代理到 :8000
```

完整清单以 `.github/workflows/ci.yml` 为准。**禁止通过放宽 lint 规则、跳过测试或改 CI 来让门禁变绿。**

## 改代码前：先查 graphify 图

仓库根 `graphify-out/graph.json` 是后端 `src/xing` 的 AST 调用 / 依赖图（当前约 7700 节点 · 2.8 万条边 · 235 社区；87% EXTRACTED，13% INFERRED）。
它**只覆盖 `src/xing`**，不包含 `desktop/`、`browser-worker/`、`tests/`；`graphify-out/` 在 `.gitignore` 里（本地自己建，不提交）。

定位代码时**先用图、再看文件**，不要一上来就全仓 grep：

| 想知道 | 命令（在仓库根跑） |
|---|---|
| 某个符号定义在哪 | `graphify def NAME` |
| 谁调用了它 / 它调用了谁 | `graphify callers NAME`（加 `--depth 3` 看多跳）/ `graphify callees NAME` |
| 两个符号之间的调用链 | `graphify chain FROM TO` |
| 谁 import 了这个文件 | `graphify importers src/xing/services/x.py` |
| 哪个测试覆盖它 | `graphify tests NAME` |
| 一个文件的符号和行号 | `graphify outline src/xing/.../x.py` |
| 「这个功能跨哪些文件」 | `graphify query "<问题>"`（宽问题，默认会给截断提示，必要时 `--budget 4000`） |
| 两个概念怎么连起来 / 某节点邻居 | `graphify path "A" "B"` / `graphify explain NAME` |

- 同名符号被多个文件命中时，按输出用 `FILE::NAME` 消歧（如 `services/editorial_service.py::create_run`）。
- `callers` 会尝试 rg 交叉核对；本机没装 ripgrep 时会提示 skipped，此时可再手 grep 兜底。
- 只有图上给不到细节时（改具体实现、读报错栈、调试）才打开源码，并按图给出的 `file:line` 精确读。
- `GRAPH_REPORT.md` 只在做整体架构 review 时才看；`.graphify_labels.json` 是社区名。

**改完代码后刷新图**（纯 AST、不花钱、约 15–30 秒；增量只重算变更文件）：
```bash
GRAPHIFY_OUT="$(pwd)/graphify-out" graphify update src
```
- `GRAPHIFY_OUT` 必须带上：不带时 `update src` 会把产物写进 `src/graphify-out/` 而不是仓库根；`graphify update .` 会把全仓（含 docs/desktop）都扫进去，也不要用。
- 重构删代码后若提示拒绝缩小 graph（节点数变少），加 `--force`：`GRAPHIFY_OUT="$(pwd)/graphify-out" graphify update src --force`。
- 新克隆的机器没有 `graphify-out/`：`graphify` CLI 未安装时跳过即可（不影响门禁）；要建图装 `pip install graphifyy`（或 `uv tool install graphifyy`）后跑上面同一条命令。
- 别手改 `graphify-out/` 里的文件，它完全由 CLI 生成。

## 技术栈与项目结构

- 后端：Python 3.12 + uv（`uv.lock` 锁定）；FastAPI、SQLAlchemy 2.x async + asyncpg、Pydantic v2、Alembic、structlog；LangGraph 1.3.5 + langchain-core + langsmith；PG 18 + pgvector、Redis 7.4（缓存/限流/SSE，不是任务队列）、MinIO。
- 分层（依赖只能向下）：`api → services → models / db`；`<domain>/` 是纯逻辑，不碰 DB、不 import `services` / `api`；`services/` 是唯一能混用「事务 + ORM + 领域包」的层；`api/` 只做校验、鉴权、调 service、序列化。
- `api/v1/` 按 6 个业务域分包：`identity` `discovery` `creation` `production` `knowledge` `platform`（另有 `browser_agent`），每包一个 `router.py` 聚合、域内平铺 `<resource>.py`。
- `graphs/`：LangGraph 图，一图一模块（`<agent>.py`）+ `tools/`；不打数据库会话，要读写数据回调 `services/`；`services/` ↔ `graphs/` 允许双向编排。`agents/` 已清空，不要再建。
- `worker/`：`runner.py` 消费协程 → `handlers.py` 按 `task_type` 分发 → `<domain>/handler.py`。改过 `src/` 后 worker 不热重载，要 `./dev.sh workerrestart`。
- `models/` 一域一文件；`schemas/` 与 models 同名对齐；`llm/` 模型网关（`ChatOpenAI(` 只允许在 `src/xing/llm/` 里实例化）；`prompts/` 纯模板，不碰 IO。
- 桌面端 `desktop/src/`：`views` 页面、`components` 组件（`article/` `publication/` `viral/` 子目录）、`composables`、`stores`、`api`（所有后端调用走这里封装）、`lib`、`router.ts`、`styles`。UI 组件来自 reka-ui + 自研 Base 组件，（naive-ui shim 已移除），动效用 motion-v，数据请求用 TanStack Query。
- 仓库根不放 `.py`（`pyproject.toml` 除外）；临时脚本放 `.workbuddy/tmp/`（已 gitignore），验证完合并进 `scripts/{db,eval,dev}/` 或删除。

## 代码风格

**Python**（ruff line-length 100，规则 `E,F,I,UP,B,SIM`；`ruff format`）：

```python
# src/xing/api/v1/production/editorial.py —— api 层只做校验、鉴权、调 service、序列化
@router.get("/runs/{run_id}", response_model=EditorialRunOut, summary="流程详情")
async def get_run(
    workspace_id: UUID,
    run_id: UUID,
    session: WorkspaceDb,
    _: ContentWrite,
) -> EditorialRunOut:
    run = await editorial_service.get_run(session, workspace_id=workspace_id, run_id=run_id)
    return await editorial_projection.run_out(session, run)
```

- 新文件开头写 `from __future__ import annotations`；类型写全（`X | None`，mypy 要过）。
- service 入口用 keyword-only 参数（`*, workspace_id: UUID, ...`）；写库只 `flush()`，不裸 `commit()`（事务由 `async with SessionLocal()` / `WorkerSession()` 边界提交；确实要提前结束事务用 `commit_phase()` 白名单）。
- 业务 `WorkerSession` 必须在 `bind_worker_tenant` / `set_worker_tenant` 上下文里；只有队列领取、调度等跨租户运维才用 `privileged_worker_session()`。
- 数据库访问走既定角色（`xing_app` / `xing_worker`），不绕过 RLS；新表必须带 RLS 策略与 `tests/sql/` 校验。
- 注释 / docstring 用中文，写「为什么」；纯逻辑放 `<domain>/` 可 100% 单测。

**TypeScript / Vue**（`<script setup lang="ts">` + Composition API）：

```ts
// desktop/src/api/editorial.ts —— 所有请求走 client.ts 封装，组件不直接 fetch
import { http } from './client'
import { ws } from './index'

export function fetchRun(workspaceId: string, runId: string) {
  return http.get<EditorialRun>(`${ws(workspaceId)}/editorial/runs/${runId}`)
}
```

- 视觉 / 交互以 `design.md`（v5 Signal Print）为唯一基线，改动按 `desktop/.shots/v3/` 的截图口径验证；样式走 `src/styles/signal.css` / `tokens.css` 的令牌与既有类名，不写行内魔法值。
- 单测与组件同目录：`Foo.test.ts`；`scripts/*.cjs` 多为一次性 QA/截图脚本，不是产品代码。

## 常见任务路径

- 改数据模型：`src/xing/models/` → `make revision m="..."` → 人工检查迁移 diff 只含本次改动 → 升级 → `uv run alembic check`。
- 加/改 HTTP 接口：`schemas/` → `services/` → `api/v1/<业务域>/<resource>.py` → `make apidoc` 重新生成 `docs/API.md`（不要手改）→ `make frontend-api-check`。
- 改前端调用：先对 `docs/API.md` / 后端 OpenAPI，再跑 `make frontend-api-check`。
- 写迁移：必须兼容滚动升级（`make migration-check` 会查），不允许无过渡的破坏性 DDL。
- 改提示词 / LLM / 评测：`uv run python scripts/eval/eval_gate.py` 离线门禁必须过；跑真实模型评测会花钱（`make eval-live` 需 `XING_ALLOW_PAID_EVALS=1`），**不要擅自执行**。
- 改桌面端界面：遵守 `design.md` 与 `desktop/docs/design-preview.html`，落地记录 `desktop/docs/V3_1_SIGNAL_PRINT.md`。
- 新增后台任务：`worker/handlers.py` 注册 → `<domain>/handler.py` → `services/`。

## 边界（禁止）

- 提交 `.env`、真实密钥、`backups/`、`.shots/`、`desktop/.shots/`、`.workbuddy/`、`evals/` 本地产物、`graphify-out/`。
- 手改自动生成文件：`docs/API.md`（改 `scripts/dev/generate_api_doc.py` 或 `make apidoc`）、`desktop/dist/`、`browser-worker/dist/`、`desktop/release/`。
- 修改或回滚与本任务无关的未提交改动：本仓库长期有大规模并行改动，动手前先 `git status`，只碰自己任务的文件。
- 新增重复文档：已有专题文档优先更新，不把 `PROJECT_LAYOUT.md` 的内容抄进别处；过期文档移入 `docs/archive/`（或 `desktop/docs/archive/`）并在索引登记，不堆在活跃目录。
- 改依赖后不同步 `uv.lock` / `desktop/package-lock.json`。
- 把旧代码复制到 `agents/`（已清空）或新建 `agents/` 模块。

## Git 工作流

- 提交信息用 Conventional Commits + 中文摘要：`fix(editorial): 修 advance 重复入队`、`refactor(arch): api/... 越层收口到 services/...`、`docs: ...`、`test(rss): ...`、`chore(dev): ...`。scope 用模块 / 目录名（`arch`、`desktop`、`voice`、`llm` …）。
- 默认**不主动 commit / push**：除非用户明确要求。交付时说清改了哪些文件、跑了哪些门禁。
- 一个提交只做一件事；重构（搬文件、拆函数）和改行为分开提交。
- 当前工作树可能有别人 / 别的会话留下的未提交改动（`git status --short` 可见），不要 stash、reset 或回滚它们。

## 文档地图（总索引：[docs/README.md](docs/README.md)）

- 架构 / Agent：`docs/architecture/as-built.md`（现状）、`docs/architecture/layers-v3.md`（分层结构）、`docs/architecture/MVP_BOUNDARIES.md`、`docs/architecture/LANGGRAPH_AGENT_SPEC.md`、`docs/MEMORY_AGENT_ARCHITECTURE.md`、`docs/QUERY_LAYER_DESIGN.md`、`docs/architecture/SOURCE_ADAPTER.md`
- 安全 / 权限：`docs/SECURITY_MODEL.md`、`docs/AUTH_DESIGN.md`、`docs/INSIGHTS_ACL_ANALYTICS.md`
- 产品 / 待办：`docs/PRD.md`、`docs/BACKLOG.md`、`docs/plans/`（有日期的计划稿，读前先看结论）
- 桌面端：`design.md`（现行规范）、`desktop/docs/design-preview.html`（原型）、`desktop/docs/V3_1_SIGNAL_PRINT.md`、`desktop/AGENTS.md`
- 归档（不再维护）：`docs/archive/`、`desktop/docs/archive/`，登记见 `docs/README.md`


<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:6ffdf896 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for durable project facts — not per-tool memory files, which fragment across accounts; keep per-operator preferences in your harness's own memory

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   bd dolt push
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->

<!-- BEGIN BEADS CODEX SETUP: generated by bd setup codex -->
## Beads Issue Tracker

Use Beads (`bd`) for durable task tracking in repositories that include it. Use the `beads` skill at `.agents/skills/beads/SKILL.md` (project install) or `~/.agents/skills/beads/SKILL.md` (global install) for Beads workflow guidance, then use the `bd` CLI for issue operations.

### Quick Reference

```bash
bd ready                # Find available work
bd show <id>            # View issue details
bd update <id> --claim  # Claim work
bd close <id>           # Complete work
bd prime                # Refresh Beads context
```

### Rules

- Use `bd` for all task tracking; do not create markdown TODO lists.
- Run `bd prime` when Beads context is missing or stale. Codex 0.129.0+ can load Beads context automatically through native hooks; use `/hooks` to inspect or toggle them.
- Keep durable project facts in Beads via `bd remember` rather than in per-tool memory files, which fragment across accounts; per-operator preferences belong in your harness's own memory.

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.
<!-- END BEADS CODEX SETUP -->
