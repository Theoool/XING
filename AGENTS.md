# AGENTS.md

AIXING（XING 星）内容 intelligence 平台。后端 FastAPI + SQLAlchemy(async) + PostgreSQL(pgvector, RLS) + Redis + MinIO；
桌面端 Electron + Vue 3 + Vite + Naive UI（`desktop/`）；浏览器采集 / 发布 worker 在 `browser-worker/`。

动手前先读：[docs/README.md](docs/README.md)（文档索引）、[docs/PROJECT_LAYOUT.md](docs/PROJECT_LAYOUT.md)（目录与分层红线）、
[docs/PROJECT_MAP.md](docs/PROJECT_MAP.md)（代码地图）、[docs/architecture/as-built.md](docs/architecture/as-built.md)（现状）。桌面端视觉规范见根目录 `design.md`（v5 Signal Print）与 `desktop/docs/design-preview.html`。

## 硬门禁（未通过不算完成）

后端（宿主机 / `.venv`，uv）：
- `uv run ruff check src tests scripts/eval/eval_gate.py`
- `uv run mypy src/xing`
- `uv run pytest -q`（依赖容器里的 db / redis / minio：`make up`，或 `./dev.sh test-local`）
- 改过模型/迁移：`uv run alembic check`（空 diff 才算过）
- 改过提示词/LLM/评测：`uv run python scripts/eval/eval_gate.py`（离线，不调真实模型）
契约门禁（改过 API 或前端调用必跑，必须在宿主机跑，不能在 api 容器里跑）：
- `make contract-check` = `apidoc-check` + `frontend-api-check` + `migration-check`
- `make architecture-check`（分层依赖 / 裸 commit 门禁；CI 同步执行）

桌面端（`desktop/`）：
- `npm run check`（= `lint` + `test:unit` + `typecheck`）
- `npm run build`（`typecheck` + `vite build`）

完整清单以 `.github/workflows/ci.yml` 为准。禁止通过放宽 lint 规则、跳过测试或改 CI 来让门禁变绿。

## 目录红线（全文见 docs/PROJECT_LAYOUT.md）

- 依赖只能向下：`api → services → models / db`；`<domain>/` 是纯逻辑，不碰 DB、不 import `services` / `api`。
- `services/` 是唯一可以「事务 + ORM + 领域包」混用的层；`api/` 只做校验、鉴权、调 service、序列化。
- 仓库根目录不放 `.py`；临时脚本放 `.workbuddy/tmp/`（已 gitignore），验证完合并进 `scripts/{db,eval,dev}/` 或删除。
- 文档：设计/架构/决策记录放 `docs/`；过期文档移入 `docs/archive/` 或 `desktop/docs/archive/` 并登记到各自的 `README.md`，不要直接堆在活跃目录。

## 常见任务路径

- 改数据模型：`src/xing/models/` → `make revision m="..."` → 人工检查 diff 只含本次改动 → 升级 → `uv run alembic check`。
- 加/改 HTTP 接口：`schemas/` → `services/` → `api/v1/<context>/<resource>.py` → `make apidoc` 重新生成 `docs/API.md`（不要手改）→ `make frontend-api-check`。
- 改前端调用：先对 `docs/API.md` / 后端 OpenAPI，跑 `make frontend-api-check`。
- 改桌面端界面：遵守 `design.md`（v5 Signal Print）与 `desktop/docs/design-preview.html`；落地记录见 `desktop/docs/V3_1_SIGNAL_PRINT.md`；视觉/交互改动按 `desktop/.shots/v3/` 的截图口径验证。
- 写迁移：必须兼容滚动升级（`make migration-check` 会查）；不允许无过渡的破坏性 DDL。
- 跑真实模型评测会花钱（`make eval-live` 需 `XING_ALLOW_PAID_EVALS=1`），不要擅自执行。
- 前端自动化脚本：`desktop/scripts/` 下大量 `*.cjs` 是一次性 QA/截图脚本（依赖正在运行的 `npm run dev` 或后端），不是产品代码。

## 禁止

- 提交 `.env`、真实密钥、`backups/`、`.shots/`、`desktop/.shots/`、`.workbuddy/`、`evals/` 的本地产物；改依赖后必须同步 `uv.lock` / `desktop/package-lock.json`。
- 手改自动生成文件：`docs/API.md`（改 `scripts/dev/generate_api_doc.py` 或 `make apidoc`）、`desktop/dist/`、`browser-worker/dist/`、`desktop/release/`。
- 绕过 RLS：数据库访问走既定角色（`xing_app` / `xing_worker`），新表必须带 RLS 策略与对应 `tests/sql/` 校验。
- 修改或回滚与本任务无关的未提交改动（本仓库常见大规模并行改动，先 `git status` 再动手）。
- 新增重复文档：已有专题文档优先更新，不要把 `PROJECT_LAYOUT.md` 的内容抄进别处。

## 文档地图（总索引：docs/README.md）

- 架构 / Agent：`docs/architecture/as-built.md`、`docs/archive/AGENT_DESIGN.md`、`docs/MEMORY_AGENT_ARCHITECTURE.md`、`docs/QUERY_LAYER_DESIGN.md`、`docs/architecture/SOURCE_ADAPTER.md`、`docs/architecture/LANGGRAPH_AGENT_SPEC.md`、`docs/archive/LANGGRAPH_REFACTOR_PLAN.md`
- 安全 / 权限：`docs/SECURITY_MODEL.md`、`docs/AUTH_DESIGN.md`、`docs/INSIGHTS_ACL_ANALYTICS.md`
- 产品 / 待办：`docs/PRD.md`、`docs/BACKLOG.md`（旧待办快照见 `docs/archive/TODO-2026-12-03.md`）
- 桌面端：`design.md`（现行规范）、`desktop/docs/design-preview.html`（原型）、`desktop/docs/V3_1_SIGNAL_PRINT.md`（本轮落地）、`desktop/AGENTS.md`
- 归档（不再维护）：`docs/archive/`、`desktop/docs/archive/`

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
