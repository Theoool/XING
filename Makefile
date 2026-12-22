SHELL := /bin/bash
COMPOSE := docker compose
.DEFAULT_GOAL := help

# 文档生成与契约校验读的是当前工作树，必须在宿主机跑：api 容器没挂 docs/ 与
# desktop/，在容器里执行会写进容器文件系统、或扫到镜像里的旧前端。
HOST_PY := $(shell if [ -x .venv/Scripts/python.exe ]; then echo .venv/Scripts/python.exe; elif [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo python; fi)

.PHONY: help up build down stop restart logs logs-all ps sh db redis \
        migrate approle dbsmoke rlscheck ormcheck revision downgrade test test-local \
        lint fmt typecheck tools health reset desktop desktop-install desktop-build \
        apidoc apidoc-check frontend-api-check migration-check contract-check         architecture-check eval-gate eval-live

help: ## 显示所有可用命令
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

up: ## 启动全部服务（后台）
	$(COMPOSE) up -d
	@echo "API   -> http://localhost:$${API_PORT:-8000}/docs"
	@echo "Admin -> make tools  (http://localhost:8080)"

build: ## 重新构建 api 镜像（改了 pyproject.toml 后必须执行）
	$(COMPOSE) build --no-cache api

down: ## 停止并移除容器（保留数据卷）
	$(COMPOSE) down

stop: ## 仅停止容器
	$(COMPOSE) stop

restart: down up ## 重启

logs: ## 跟踪 api 日志
	$(COMPOSE) logs -f api

logs-all: ## 跟踪全部服务日志
	$(COMPOSE) logs -f

ps: ## 查看服务状态
	$(COMPOSE) ps

sh: ## 进入 api 容器
	$(COMPOSE) exec api bash

db: ## 进入 psql
	$(COMPOSE) exec db psql -U $${POSTGRES_USER:-xing} -d $${POSTGRES_DB:-xing}

redis: ## 进入 redis-cli
	$(COMPOSE) exec redis redis-cli

migrate: ## 用一次性 Job 应用迁移到最新
	$(COMPOSE) run --rm migrate

approle: ## 创建/修复 xing_app 应用角色并授权（RLS 前提）
	$(COMPOSE) exec -T db psql -U $${POSTGRES_USER:-xing} -d $${POSTGRES_DB:-xing} \
	  -v ON_ERROR_STOP=1 -f - < scripts/app_role.sql

dbsmoke: ## 数据库回归：全链路冒烟 + P0 约束 + Agent 层契约（自动回滚）
	@for f in tests/sql/smoke_v01.sql tests/sql/p0_check.sql tests/sql/agent_check.sql; do \
	  echo "== $$f =="; \
	  $(COMPOSE) exec -T db psql -U $${POSTGRES_USER:-xing} -d $${POSTGRES_DB:-xing} \
	    -v ON_ERROR_STOP=1 -f - < $$f || exit 1; \
	done

rlscheck: ## 以 xing_app 角色验证 RLS 隔离（自动回滚）
	$(COMPOSE) exec -T -e PGPASSWORD=$${APP_DB_PASSWORD:-xing_app_dev_pwd} db psql \
	  -U xing_app -h 127.0.0.1 -d $${POSTGRES_DB:-xing} \
	  -v ON_ERROR_STOP=1 -f - < tests/sql/rls_check.sql

ormcheck: ## 校验 ORM 模型与数据库是否一致（空 diff 才算通过）
	$(COMPOSE) exec -T api alembic check

revision: ## 生成迁移，用法：make revision m="add topics table"
	$(COMPOSE) exec api alembic revision --autogenerate -m "$(m)"

downgrade: ## 回滚一个版本
	$(COMPOSE) exec api alembic downgrade -1

test: ## 运行测试（容器内，独立库 xing_test，每次重建）
	./dev.sh test

# 宿主机直跑：db/redis 仍用容器。实现放在 dev.sh（它负责挑 venv 的 python 并
# 覆盖那三个连接串），这里只转发，避免两处逻辑漂移。
test-local: ## 在宿主机跑测试（需先 make up，使用独立库 xing_test）
	./dev.sh test-local

backup: ## 全量备份：pg_dump + workspace 导出（需 XING_TOKEN）
	./scripts/backup.sh

lint: ## 静态检查
	$(COMPOSE) exec api ruff check src tests

fmt: ## 格式化
	$(COMPOSE) exec api ruff format src tests

typecheck: ## 类型检查
	$(COMPOSE) exec api mypy src

tools: ## 启动 Adminer 数据库客户端
	$(COMPOSE) --profile tools up -d adminer
	@echo "Adminer -> http://localhost:$${ADMINER_PORT:-8080}"

health: ## 检查就绪状态
	@curl -sS http://localhost:$${API_PORT:-8000}/readyz

reset: ## 清空数据库与缓存（危险，需输入 yes 确认）
	@echo "即将删除数据卷 xing-pgdata / xing-miniodata，数据不可恢复。"
	@read -r -p "输入 yes 继续: " ans; [ "$$ans" = "yes" ] || { echo "已取消"; exit 1; }
	$(COMPOSE) down -v
	@echo "已清空。下次 make up 会重新初始化。"

desktop-install: ## 安装桌面端依赖
	cd desktop && npm install

desktop: ## 启动桌面端开发服务器（http://localhost:5174）
	cd desktop && npm run dev

desktop-build: ## 构建桌面端渲染层（先跑类型检查）
	cd desktop && npm run build

apidoc: ## 重新生成 docs/API.md（宿主机 Python，读当前工作树）
	$(HOST_PY) scripts/dev/generate_api_doc.py

apidoc-check: ## 校验 docs/API.md 是否最新（过期时打印差异并失败）
	$(HOST_PY) scripts/dev/generate_api_doc.py --check

frontend-api-check: ## 校验桌面端 API 调用与后端 OpenAPI 是否一致（宿主机 Python）
	$(HOST_PY) scripts/dev/check_frontend_api.py

architecture-check: ## 校验分层依赖与事务边界（新违例直接失败）
	$(HOST_PY) scripts/dev/check_architecture.py

MIGRATION_BASE ?= origin/main
migration-check: ## 检查相对基线的迁移是否兼容滚动升级
	$(HOST_PY) scripts/dev/check_migration_safety.py --base $(MIGRATION_BASE)

contract-check: apidoc-check frontend-api-check migration-check ## 文档、前端契约与迁移安全校验（CI 入口）

eval-datasets: ## 列出本地 LangSmith dataset catalog（dry-run）
	$(HOST_PY) scripts/eval/sync_langsmith_datasets.py

eval-sync-datasets: ## 上传本地 datasets 到 LangSmith（需 API Key）
	$(HOST_PY) scripts/eval/sync_langsmith_datasets.py --apply

eval-gate: ## AI 质量离线门禁（不调模型；CI 必跑）
	$(HOST_PY) scripts/eval/eval_gate.py

eval-live: ## 真实模型跑分并按阈值验收（会花钱，需 XING_ALLOW_PAID_EVALS=1）
	$(HOST_PY) scripts/eval/eval_gate.py --run-live
