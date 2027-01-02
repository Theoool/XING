# AGENTS.md

XING is a content intelligence platform. Backend: FastAPI, SQLAlchemy 2 async, Pydantic v2, Alembic, LangGraph, PostgreSQL 18 + pgvector (RLS), Redis, MinIO, Python 3.12 + uv. Desktop: Electron 33 + Vue 3.5 + Vite 6 + TypeScript in `desktop/`. Browser worker in `browser-worker/` (Node 20+, Playwright).

Read first: `docs/PROJECT_MAP.md`, `docs/PROJECT_LAYOUT.md`, `docs/README.md`, `desktop/AGENTS.md`.

## Commands

Backend, from repo root on host (`.venv`, uv):
- `uv run ruff check src tests scripts/eval/eval_gate.py`
- `uv run mypy src/xing`
- `uv run pytest -q` — start containers first with `make up`
- `./dev.sh test [tests/test_x.py -q]` — rebuilds the isolated `xing_test` DB
- `uv run alembic check` — after model or migration changes
- `uv run python scripts/eval/eval_gate.py` — after prompt, LLM, or eval changes; offline

Contract gates, host only (the `api` container has no `docs/`):
- `make contract-check` — apidoc-check + frontend-api-check + migration-check
- `make architecture-check`, `make apidoc` — regenerates `docs/API.md`, never edit it by hand
- Without `make`: `./dev.sh apidoc`, `./dev.sh contract-check`, `uv run python scripts/dev/check_architecture.py`, `uv run python scripts/dev/check_migration_safety.py`

Desktop, in `desktop/`:
- `npm run check` — eslint + vitest + vue-tsc
- `npm run build`
- `npm run dev` — Vite :5174, `/api` proxied to :8000

CI in `.github/workflows/ci.yml` is the full list. Never loosen lint rules, skip tests, or edit CI to pass.

## graphify

`graphify-out/graph.json` is an AST call and dependency graph of `src/xing` only (about 7746 nodes, 27795 edges, 235 communities; 87% EXTRACTED, 13% INFERRED). It is gitignored and covers no desktop, worker, or test code.

Use the graph before grepping, then open only the lines it points to:
- `graphify def NAME` — definition with file:line
- `graphify callers NAME` / `graphify callees NAME` (`--depth 3` for multi-hop)
- `graphify chain FROM TO` — call path
- `graphify importers path/to/file.py`
- `graphify tests NAME`
- `graphify outline path/to/file.py` — symbols with line numbers
- `graphify query "<question>"` — broad feature question, add `--budget 4000` if truncated
- `graphify path "A" "B"`, `graphify explain NAME`
- Disambiguate with `FILE::NAME`. If `graphify` is missing, skip it; install with `uv tool install graphifyy`.

Refresh after code changes (AST only, free, ~20s):
`GRAPHIFY_OUT="$(pwd)/graphify-out" graphify update src`
Add `--force` after deleting code. `GRAPHIFY_OUT` is required, otherwise output lands in `src/graphify-out/`. Never run `graphify update .` (scans the whole repo). Never edit files in `graphify-out/`.

## Architecture

Dependencies point down only: `api → services → models / db`. `<domain>/` packages are pure logic with no DB and no `services` or `api` imports. `services/` is the only layer mixing transactions, ORM, and domain packages. `api/` validates, authorizes, calls a service, serializes. `services/` and `graphs/` may call each other; `graphs/` never opens a DB session. `agents/` is retired, do not recreate it.

`api/v1/` has six domains (`identity`, `discovery`, `creation`, `production`, `knowledge`, `platform`) plus `browser_agent`; each has one `router.py` and flat `<resource>.py` modules.

`worker/runner.py` dispatches through `worker/handlers.py` to `<domain>/handler.py`. After changing `src/`, run `./dev.sh workerrestart` (worker does not hot reload).

`models/` is one file per domain; `schemas/` mirrors it. `ChatOpenAI(` may only be instantiated under `src/xing/llm/`. Prompts live in `src/xing/prompts/` and do no IO.

Desktop `desktop/src/`: `views`, `components` (`article/`, `publication/`), `composables`, `stores`, `api`, `lib`, `router.ts`, `styles`. UI uses reka-ui plus local Base components, motion-v for motion, TanStack Query for data.

No `.py` at repo root (except `pyproject.toml`). Scratch scripts go in `.workbuddy/tmp/` and must be merged into `scripts/{db,eval,dev}/` or deleted.

## Conventions

- New files start with `from __future__ import annotations`; full type hints, mypy must pass.
- Service entry points use keyword-only arguments.
- Write with `flush()`, never bare `commit()`. Transactions commit at the `async with SessionLocal()` or `WorkerSession()` boundary; `commit_phase()` only where whitelisted.
- Business `WorkerSession` runs inside `bind_worker_tenant` or `set_worker_tenant`; `privileged_worker_session()` is for queue and ops only.
- DB access uses the `xing_app` and `xing_worker` roles. New tables need RLS policies and `tests/sql/` checks.
- Comments and docstrings are in Chinese and explain why.
- Frontend requests go through `desktop/src/api/` wrappers, never raw fetch in components.
- Visual work follows `design.md` (v5 Signal Print); tokens and classes from `styles/signal.css` and `tokens.css`, no inline magic values.
- Tests sit next to components as `Foo.test.ts`; `desktop/scripts/*.cjs` are one-off QA scripts.
- Conventional Commits with a Chinese summary and module scope: `fix(editorial): ...`, `refactor(arch): ...`.
- Do not commit or push unless asked. One concern per commit; keep refactors and behavior changes separate.
- The tree often carries unrelated uncommitted work. Check `git status` and never stash, reset, or revert it.

## Common tasks

- Model change: `models/` → `make revision m="..."` → review migration diff → upgrade → `uv run alembic check`.
- New endpoint: `schemas/` → `services/` → `api/v1/<domain>/<resource>.py` → `make apidoc` → `make frontend-api-check`.
- Migrations must stay rolling-upgrade safe (`make migration-check`).
- Live model evals cost money (`make eval-live` needs `XING_ALLOW_PAID_EVALS=1`); never run them unprompted.
- New background task: `worker/handlers.py` → `<domain>/handler.py` → `services/`.

## Boundaries

- Never commit `.env`, secrets, `backups/`, `.shots/`, `desktop/.shots/`, `.workbuddy/`, local `evals/` output, or `graphify-out/`.
- Never hand-edit generated files: `docs/API.md`, `desktop/dist/`, `browser-worker/dist/`, `desktop/release/`.
- Never duplicate existing docs; update the owning doc. Move stale docs to `docs/archive/` or `desktop/docs/archive/` and register them in the index.
- Sync `uv.lock` and `desktop/package-lock.json` when dependencies change.

## Docs map

`docs/architecture/as-built.md`, `layers-v3.md`, `MVP_BOUNDARIES.md`, `LANGGRAPH_AGENT_SPEC.md`; `docs/SECURITY_MODEL.md`, `AUTH_DESIGN.md`; `docs/PRD.md`, `BACKLOG.md`, `docs/plans/`; `design.md`, `desktop/docs/design-preview.html`, `desktop/AGENTS.md`.

## Issues

Task tracking uses Beads. Run `bd prime` for the workflow; `bd ready` lists work, `bd update <id> --claim` claims it. Do not use TodoWrite or markdown TODO lists.
