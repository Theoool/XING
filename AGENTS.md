# AGENTS.md

AIXING（XING 星）内容 intelligence 平台。后端 FastAPI + SQLAlchemy(async) + PostgreSQL(pgvector, RLS) + Redis + MinIO；
桌面端 Electron + Vue 3 + Vite + Naive UI（`desktop/`）；浏览器采集 / 发布 worker 在 `browser-worker/`。

动手前先读：[docs/README.md](docs/README.md)（文档索引）、[docs/PROJECT_LAYOUT.md](docs/PROJECT_LAYOUT.md)（目录与分层红线）、
[docs/PROJECT_MAP.md](docs/PROJECT_MAP.md)（代码地图）、[docs/architecture/as-built.md](docs/architecture/as-built.md)（现状）。桌面端视觉规范见根目录 `design.md`（v5 Signal Print）与 `design-preview.html`。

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
- 改桌面端界面：遵守 `design.md`（v5 Signal Print）与 `design-preview.html`；落地记录见 `desktop/docs/V3_1_SIGNAL_PRINT.md`；视觉/交互改动按 `desktop/.shots/v3/` 的截图口径验证。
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

- 架构 / Agent：`docs/architecture/as-built.md`、`docs/archive/AGENT_DESIGN.md`、`docs/MEMORY_AGENT_ARCHITECTURE.md`、`docs/QUERY_LAYER_DESIGN.md`、`docs/architecture/SOURCE_ADAPTER.md`、`docs/architecture/LANGGRAPH_AGENT_SPEC.md`、`docs/architecture/LANGGRAPH_REFACTOR_PLAN.md`
- 安全 / 权限：`docs/SECURITY_MODEL.md`、`docs/AUTH_DESIGN.md`、`docs/INSIGHTS_ACL_ANALYTICS.md`
- 产品 / 待办：`docs/PRD.md`、`docs/TODO.md`、`docs/BACKLOG.md`
- 桌面端：`design.md`（现行规范）、`design-preview.html`（原型）、`desktop/docs/V3_1_SIGNAL_PRINT.md`（本轮落地）、`desktop/AGENTS.md`
- 归档（不再维护）：`docs/archive/`、`desktop/docs/archive/`
