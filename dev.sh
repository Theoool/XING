#!/usr/bin/env bash
# 不依赖 make 的命令入口。Windows 用户在 Git Bash 中执行 ./dev.sh <命令>
set -euo pipefail
cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

# 容器出网代理：宿主机代理通常只监听 127.0.0.1，容器里必须改写成
# host.docker.internal 才能连到。compose 里读的是 XING_* 而不是 HTTP_PROXY。
#
# 不能无条件相信继承来的 HTTP_PROXY：上层工具（IDE/Agent 沙箱等）注入的
# 临时代理随进程退出就关了，原样写进容器会让 api / worker 的所有出网请求
# 都变成 Connection error，接口跟着 500。所以这里先探测端口，失效就回退
# 到宿主机上常见的本地代理端口（Clash Verge 7897 / Clash 7890 等）。
_host_python_bin() {
  if [ -x .venv/Scripts/python.exe ]; then echo .venv/Scripts/python.exe
  elif [ -x .venv/bin/python ]; then echo .venv/bin/python
  else echo python
  fi
}

_to_container_proxy() {
  local url="${1:-}"
  [ -z "$url" ] && { printf ''; return; }
  printf '%s' "$url" | sed -E 's#://(127\.0\.0\.1|localhost|\[::1\])([:/]|$)#://host.docker.internal\2#'
}

# 在宿主机上探测代理端口是否真的在监听。host.docker.internal 在 Windows 宿主机
# 上解析出来是局域网地址，而代理一般只绑回环，所以探测时换回 127.0.0.1。
_proxy_listening() {
  local url="${1:-}" rest host port
  [ -z "$url" ] && return 1
  rest="${url#*://}"; rest="${rest%%/*}"
  host="${rest%%:*}"; port="${rest##*:}"
  [ "$host" = "$port" ] && port=80
  case "$host" in
    host.docker.internal|gateway.docker.internal|localhost) host=127.0.0.1 ;;
  esac
  "$(_host_python_bin)" - "$host" "$port" <<'PY' >/dev/null 2>&1
import socket, sys
try:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=0.5).close()
except (OSError, ValueError):
    sys.exit(1)
PY
}

# 在宿主机上探测常见本地代理端口，返回第一个可达的「容器内地址」。
_detect_local_proxy() {
  "$(_host_python_bin)" - <<'PY' 2>/dev/null || true
import socket
for port in (7897, 7890, 7891, 10809, 10808, 1080):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
    except OSError:
        continue
    print(f"http://host.docker.internal:{port}")
    break
PY
}

# 解析一个代理地址：显式配置（XING_*，来自 .env）始终尊重；继承来的
# HTTP(S)_PROXY 必须先验证可达，否则忽略并自动探测本地代理；都没有则直连。
_resolve_proxy() {
  local explicit="${1:-}" inherited="${2:-}"
  if [ -n "$explicit" ]; then
    _proxy_listening "$explicit" || \
      echo "  [warn] XING_*_PROXY=$explicit 在宿主机上探测不到端口，容器出网可能失败" >&2
    _to_container_proxy "$explicit"
    return
  fi
  if [ -n "$inherited" ]; then
    if _proxy_listening "$inherited"; then
      _to_container_proxy "$inherited"
      return
    fi
    echo "  [warn] 继承的代理 $inherited 已不可达（临时工具退出？），改为自动探测本地代理" >&2
  fi
  _detect_local_proxy
}

XING_HTTP_PROXY="$(_resolve_proxy "${XING_HTTP_PROXY:-}" "${HTTP_PROXY:-${http_proxy:-}}")"
XING_HTTPS_PROXY="$(_resolve_proxy "${XING_HTTPS_PROXY:-}" "${HTTPS_PROXY:-${https_proxy:-}}")"
export XING_HTTP_PROXY XING_HTTPS_PROXY
export XING_NO_PROXY="${XING_NO_PROXY:-localhost,127.0.0.1,::1,db,redis,minio,api,host.docker.internal}"

COMPOSE=(docker compose)

# 测试永远跑独立库，每次重建，绝不碰开发库 ${POSTGRES_DB:-xing}。
# 之前 pytest 直接在开发库上跑：每跑一次就多出 100+ 个 @x.test 账号、
# 一批 UUID 命名工作区和几千条 dev 会话（见 2026-12-15 清理记录）。
TEST_DB_NAME="${POSTGRES_TEST_DB:-xing_test}"
TEST_REDIS_DB_INDEX="${TEST_REDIS_DB:-1}"

reset_test_db() {
  local db="$TEST_DB_NAME"
  if [[ ! "$db" =~ ^[a-z_][a-z0-9_]*_test$ ]]; then
    echo "测试库名必须以 _test 结尾（当前: ${db}）" >&2
    exit 1
  fi
  local pg_user="${POSTGRES_USER:-xing}"
  local pg_pass="${POSTGRES_PASSWORD:-xing_dev_pwd}"

  echo "==> 重建测试库 ${db}（不动开发库 ${POSTGRES_DB:-xing}）"
  "${COMPOSE[@]}" exec -T db psql -U "$pg_user" -d postgres -v ON_ERROR_STOP=1 \
    -c "DROP DATABASE IF EXISTS ${db} WITH (FORCE)" \
    -c "CREATE DATABASE ${db} OWNER ${pg_user} TEMPLATE template0 ENCODING 'UTF8'"
  # 扩展是库级对象，新库必须自己装；迁移依赖 vector / pg_trgm / btree_gin。
  "${COMPOSE[@]}" exec -T db psql -U "$pg_user" -d "$db" -v ON_ERROR_STOP=1 \
    -c "CREATE EXTENSION IF NOT EXISTS vector" \
    -c "CREATE EXTENSION IF NOT EXISTS pg_trgm" \
    -c "CREATE EXTENSION IF NOT EXISTS btree_gin"
  "${COMPOSE[@]}" exec -T \
    -e "DATABASE_ADMIN_URL=postgresql+asyncpg://${pg_user}:${pg_pass}@db:5432/${db}" \
    api alembic upgrade head >/dev/null
  # 角色是集群级，但 CONNECT / 表权限按库授予，必须对测试库再跑一遍。
  "${COMPOSE[@]}" exec -T db psql -U "$pg_user" -d "$db" -v ON_ERROR_STOP=1 -f - \
    < scripts/app_role.sql >/dev/null
  "${COMPOSE[@]}" exec -T db psql -U "$pg_user" -d "$db" -v ON_ERROR_STOP=1 -f - \
    < scripts/worker_role.sql >/dev/null
  # 限流/锁等缓存也隔离到单独的 redis db，避免测试冲掉开发缓存。
  "${COMPOSE[@]}" exec -T redis redis-cli -n "$TEST_REDIS_DB_INDEX" FLUSHDB >/dev/null
}

container_tests() {
  reset_test_db
  local pg="db:5432/${TEST_DB_NAME}"
  "${COMPOSE[@]}" exec -T \
    -e "DATABASE_URL=postgresql+asyncpg://xing_app:${APP_DB_PASSWORD:-xing_app_dev_pwd}@${pg}" \
    -e "DATABASE_ADMIN_URL=postgresql+asyncpg://${POSTGRES_USER:-xing}:${POSTGRES_PASSWORD:-xing_dev_pwd}@${pg}" \
    -e "WORKER_DATABASE_URL=postgresql+asyncpg://xing_worker:${WORKER_DB_PASSWORD:-xing_worker_dev_pwd}@${pg}" \
    -e "REDIS_URL=redis://redis:6379/${TEST_REDIS_DB_INDEX}" \
    api pytest -q "$@"
}

usage() {
  cat <<'EOF'
用法: ./dev.sh <命令>

  up          启动全部服务
  worker      启动后台执行进程（profile: worker，默认不跑）
  workerlog   跟踪 worker 日志
  workerrestart 重启 worker（改过 src/ 后必须执行：它不热重载）
  build       重建 api 镜像（改了 pyproject.toml 后必须执行）
  down        停止并移除容器（保留数据卷）
  stop        仅停止容器
  restart     重启
  logs        跟踪 api 日志
  logs-all    跟踪全部服务日志
  ps          查看服务状态
  sh          进入 api 容器
  db          进入 psql
  redis       进入 redis-cli
  migrate     应用迁移到最新
  approle     创建/修复 xing_app 应用角色并授权（RLS 依赖它）
  workerrole  创建/修复 xing_worker 后台执行角色（唯一 BYPASSRLS 角色）
  dbsmoke     数据库回归：全链路冒烟 + P0 约束 + Agent 契约（均自动回滚）
  rlscheck    以 xing_app 角色验证 RLS 隔离（自动回滚）
  ormcheck    校验 ORM 模型与数据库是否一致（空 diff 才算通过）
  revision    生成迁移，例: ./dev.sh revision "add topics table"
  downgrade   回滚一个版本
  test        运行测试（容器内，每次重建独立测试库 xing_test）
  test-local  在宿主机直跑测试（同样使用独立库 xing_test）
  lint        静态检查
  fmt         格式化
  typecheck   类型检查
  tools       启动 Adminer 数据库客户端
  health      检查就绪状态
  apidoc      重新生成 docs/API.md（宿主机 Python，读当前工作树）
  apidoc-check 校验 docs/API.md 是否最新
  frontend-api-check 校验桌面端 API 调用与后端 OpenAPI 是否一致
  contract-check 依次运行 apidoc-check 与 frontend-api-check
  reset       清空数据卷（需输入 yes 确认）
  help        显示本帮助
EOF
}

host_python() {
  if [ -x .venv/Scripts/python.exe ]; then echo .venv/Scripts/python.exe
  elif [ -x .venv/bin/python ]; then echo .venv/bin/python
  else echo python; fi
}

local_tests() {
  local PY
  PY="$(host_python)"

  # 脚本开头已把 .env 全部导出，其中的 host 是 db / redis（compose 服务名），
  # 宿主机解析不了；而那三个连接串正是 compose 用来注入容器的变量，不能改
  # 文件。这里只对本次进程强制覆盖成 localhost，并且指向独立测试库。
  reset_test_db
  local pg="localhost:${DB_PORT:-${POSTGRES_PORT:-5432}}/${TEST_DB_NAME}"
  export DATABASE_URL="postgresql+asyncpg://xing_app:${APP_DB_PASSWORD:-xing_app_dev_pwd}@${pg}"
  export DATABASE_ADMIN_URL="postgresql+asyncpg://${POSTGRES_USER:-xing}:${POSTGRES_PASSWORD:-xing_dev_pwd}@${pg}"
  export WORKER_DATABASE_URL="postgresql+asyncpg://xing_worker:${WORKER_DB_PASSWORD:-xing_worker_dev_pwd}@${pg}"
  export REDIS_URL="redis://localhost:${REDIS_PORT:-6379}/${TEST_REDIS_DB_INDEX}"

  # 宿主机跑测试最常见的坑不是密码，是端口被别的进程占着：TCP 能建连、协议
  # 不通，pytest 会在几分钟后以几十个 ConnectionError 收场。先做一次协议级
  # 自检，几秒内给出可执行的线索。
  "$PY" - <<'PY' || exit 1
import asyncio
import os
import socket
import sys
from urllib.parse import urlparse


def hostport(url, fallback):
    parsed = urlparse(url.replace("+asyncpg", ""))
    return parsed.hostname or "127.0.0.1", parsed.port or fallback


def tcp_ok(host, port):
    try:
        socket.create_connection((host, port), timeout=2).close()
        return True
    except OSError:
        return False


db_host, db_port = hostport(os.environ["DATABASE_ADMIN_URL"], 5432)
redis_url = os.environ.get("REDIS_URL") or "redis://127.0.0.1:6379/0"
rd_host, rd_port = hostport(redis_url, 6379)

if not tcp_ok(db_host, db_port):
    sys.exit(f"PostgreSQL {db_host}:{db_port} 连不上 —— 先执行 ./dev.sh up")

if tcp_ok(rd_host, rd_port):
    import redis.asyncio as redis_client

    async def ping():
        client = redis_client.Redis.from_url(
            os.environ.get("REDIS_URL") or f"redis://{rd_host}:{rd_port}/0"
        )
        try:
            await asyncio.wait_for(client.ping(), timeout=3)
            return True
        except Exception:
            return False
        finally:
            await client.aclose()

    if not asyncio.run(ping()):
        sys.exit(
            f"Redis {rd_host}:{rd_port} 端口可连但 PING 失败 —— 多半是别的进程占了它。\n"
            "  查占用者（PowerShell）: Get-NetTCPConnection -LocalPort 6379 -State Listen\n"
            "  若占用者是 wslrelay 或另一个 redis，改用容器内跑: ./dev.sh test"
        )
PY

  "$PY" -m pytest -q
}

cmd="${1:-help}"
shift || true
case "$cmd" in
  up)        "${COMPOSE[@]}" up -d && echo "API -> http://localhost:${API_PORT:-8000}/docs" ;;
  build)     "${COMPOSE[@]}" build --no-cache api ;;
  down)      "${COMPOSE[@]}" down ;;
  stop)      "${COMPOSE[@]}" stop ;;
  restart)   "${COMPOSE[@]}" down && "${COMPOSE[@]}" up -d ;;
  logs)      "${COMPOSE[@]}" logs -f api ;;
  logs-all)  "${COMPOSE[@]}" logs -f ;;
  ps)        "${COMPOSE[@]}" ps ;;
  worker)    "${COMPOSE[@]}" --profile worker up -d worker ;;
  workerlog) "${COMPOSE[@]}" --profile worker logs -f worker ;;
  # worker 跑的是 `python -m xing.worker.main`，启动时把模块导入内存，改 src/ 对它
  # 无效。API 那边有 --reload，很容易让人以为「都热重载了」—— 这个子命令就是
  # 为了让那条假设不成立时有一个不需要记住的命令。
  workerrestart) "${COMPOSE[@]}" --profile worker restart worker ;;
  sh)        "${COMPOSE[@]}" exec api bash ;;
  db)        "${COMPOSE[@]}" exec db psql -U "${POSTGRES_USER:-xing}" -d "${POSTGRES_DB:-xing}" ;;
  redis)     "${COMPOSE[@]}" exec redis redis-cli ;;
  migrate)   "${COMPOSE[@]}" run --rm migrate ;;
  dbsmoke)
    for f in tests/sql/smoke_v01.sql tests/sql/p0_check.sql tests/sql/agent_check.sql; do
      echo "== ${f} =="
      "${COMPOSE[@]}" exec -T db psql \
        -U "${POSTGRES_USER:-xing}" -d "${POSTGRES_DB:-xing}" \
        -v ON_ERROR_STOP=1 -f - < "$f"
    done
    ;;
  approle)
    "${COMPOSE[@]}" exec -T db psql \
      -U "${POSTGRES_USER:-xing}" -d "${POSTGRES_DB:-xing}" \
      -v ON_ERROR_STOP=1 -f - < scripts/app_role.sql
    ;;
  workerrole)
    "${COMPOSE[@]}" exec -T db psql \
      -U "${POSTGRES_USER:-xing}" -d "${POSTGRES_DB:-xing}" \
      -v ON_ERROR_STOP=1 -f - < scripts/worker_role.sql
    ;;
  rlscheck)
    "${COMPOSE[@]}" exec -T -e PGPASSWORD="${APP_DB_PASSWORD:-xing_app_dev_pwd}" db psql \
      -U xing_app -h 127.0.0.1 -d "${POSTGRES_DB:-xing}" \
      -v ON_ERROR_STOP=1 -f - < tests/sql/rls_check.sql
    ;;
  ormcheck)
    # 模型与库不一致时 alembic check 会打印待执行的 upgrade 操作并非零退出。
    # 这是 ORM 化过程中唯一的漂移防线：模型改了但没写迁移，这里立刻会红。
    "${COMPOSE[@]}" exec -T api alembic check
    ;;
  revision)
    if [ $# -lt 1 ]; then
      echo '缺少迁移说明，例: ./dev.sh revision "add topics table"'
      exit 1
    fi
    "${COMPOSE[@]}" exec api alembic revision --autogenerate -m "$1"
    ;;
  downgrade) "${COMPOSE[@]}" exec api alembic downgrade -1 ;;
  test)      container_tests "$@" ;;
  test-local) local_tests ;;
  lint)      "${COMPOSE[@]}" exec api ruff check src tests ;;
  fmt)       "${COMPOSE[@]}" exec api ruff format src tests ;;
  typecheck) "${COMPOSE[@]}" exec api mypy src ;;
  tools)     "${COMPOSE[@]}" --profile tools up -d adminer && echo "Adminer -> http://localhost:${ADMINER_PORT:-8080}" ;;
  health)    curl -sS "http://localhost:${API_PORT:-8000}/readyz" && echo ;;
  apidoc)    "$(host_python)" scripts/dev/generate_api_doc.py ;;
  apidoc-check) "$(host_python)" scripts/dev/generate_api_doc.py --check ;;
  frontend-api-check) "$(host_python)" scripts/dev/check_frontend_api.py ;;
  contract-check)
    "$(host_python)" scripts/dev/generate_api_doc.py --check
    "$(host_python)" scripts/dev/check_frontend_api.py
    "$(host_python)" scripts/dev/check_migration_safety.py --base origin/main
    ;;
  reset)
    echo "即将删除数据卷 xing-pgdata / xing-redisdata，数据不可恢复。"
    read -r -p "输入 yes 继续: " ans
    if [ "$ans" != "yes" ]; then echo "已取消"; exit 1; fi
    "${COMPOSE[@]}" down -v
    ;;
  help|-h|--help) usage ;;
  *)
    echo "未知命令: $cmd"
    echo
    usage
    exit 1
    ;;
esac
