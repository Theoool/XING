#requires -Version 5.1
<#
.SYNOPSIS
  在宿主机跑后端 pytest（独立测试库，等价于 ./dev.sh test-local，但不需要 bash / WSL）。

.DESCRIPTION
  1. 重建本 worktree 专属测试库（默认 xing_dedup_test），绝不碰开发库 xing。
  2. 用本 worktree 的 .venv 跑 alembic upgrade head（不是容器里 main checkout 的代码）。
  3. 给测试库授予 xing_app / xing_worker 角色权限，并清空专属 redis 逻辑库。
  4. 覆盖 DATABASE_URL / DATABASE_ADMIN_URL / WORKER_DATABASE_URL / REDIS_URL 后运行 pytest。

  前置条件：docker compose 的 db / redis 已启动（make up / ./dev.sh up），
  且本 worktree 已执行过 `uv sync --frozen`（有自己的 .venv）。

.PARAMETER DbName
  测试库名，必须以 _test 结尾。默认 xing_dedup_test（本 worktree 专属）。

.PARAMETER RedisDb
  redis 逻辑库编号（0-15），与其它 worktree 错开。默认 4。

.PARAMETER SkipReset
  跳过重建库与迁移，只重设连接串后跑 pytest（库已存在时用）。

.PARAMETER PytestArgs
  透传给 pytest 的额外参数（单个字符串，按空白拆分），例如 "tests/test_api_flow.py" 或 "tests/test_x.py -k foo"。
  不传则跑全量。

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev/run-tests-local.ps1
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts/dev/run-tests-local.ps1 -PytestArgs "tests/test_api_flow.py"
#>
param(
    [string]$DbName = 'xing_dedup_test',
    [int]$RedisDb = 4,
    [switch]$SkipReset,
    [string]$PytestArgs = ''
)

$ErrorActionPreference = 'Continue'

$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
Set-Location -LiteralPath $root

if ($DbName -notmatch '^[a-z_][a-z0-9_]*_test$') {
    throw "测试库名必须以 _test 结尾（当前: $DbName）"
}
if ($RedisDb -lt 0 -or $RedisDb -gt 15) {
    throw "RedisDb 必须在 0-15 之间（当前: $RedisDb）"
}

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "找不到 $python —— 请先在本 worktree 执行 uv sync --frozen"
}

# 与 dev.sh 一样从 worktree 根目录的 .env 读默认凭据（没有就用 dev 默认值）
$cfg = @{}
$envFile = Join-Path $root '.env'
if (Test-Path -LiteralPath $envFile) {
    foreach ($line in (Get-Content -LiteralPath $envFile -Encoding UTF8)) {
        if ($line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$') {
            $cfg[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'")
        }
    }
}
$u = $cfg['POSTGRES_USER']; if (-not $u) { $u = 'xing' }
$pw = $cfg['POSTGRES_PASSWORD']; if (-not $pw) { $pw = 'xing_dev_pwd' }
$appPw = $cfg['APP_DB_PASSWORD']; if (-not $appPw) { $appPw = 'xing_app_dev_pwd' }
$workerPw = $cfg['WORKER_DB_PASSWORD']; if (-not $workerPw) { $workerPw = 'xing_worker_dev_pwd' }
$pgPort = $cfg['POSTGRES_PORT']; if (-not $pgPort) { $pgPort = '5432' }
$redisPort = $cfg['REDIS_PORT']; if (-not $redisPort) { $redisPort = '6379' }

if (-not $SkipReset) {
    Write-Host "==> 重建测试库 $DbName（不碰开发库）"
    docker compose exec -T db psql -U $u -d postgres -v ON_ERROR_STOP=1 `
        -c "DROP DATABASE IF EXISTS $DbName WITH (FORCE)" `
        -c "CREATE DATABASE $DbName OWNER $u TEMPLATE template0 ENCODING 'UTF8'"
    if ($LASTEXITCODE -ne 0) { throw "创建测试库 $DbName 失败" }

    docker compose exec -T db psql -U $u -d $DbName -v ON_ERROR_STOP=1 `
        -c "CREATE EXTENSION IF NOT EXISTS vector" `
        -c "CREATE EXTENSION IF NOT EXISTS pg_trgm" `
        -c "CREATE EXTENSION IF NOT EXISTS btree_gin"
    if ($LASTEXITCODE -ne 0) { throw "创建扩展失败" }

    # 用本 worktree 的 .venv 跑迁移（容器里挂的是 main checkout 的代码，不能用来跑别的 worktree 的迁移）
    $env:DATABASE_ADMIN_URL = "postgresql+asyncpg://${u}:${pw}@localhost:${pgPort}/$DbName"
    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "alembic upgrade head 失败" }

    # 角色是集群级、授权按库生效：文件名带库名，避免多个 worktree 并行时互相覆盖 /tmp 里的脚本
    docker compose cp scripts/app_role.sql "db:/tmp/${DbName}_app_role.sql" | Out-Null
    docker compose exec -T db psql -U $u -d $DbName -v ON_ERROR_STOP=1 -f "/tmp/${DbName}_app_role.sql" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "app_role.sql 失败" }

    docker compose cp scripts/worker_role.sql "db:/tmp/${DbName}_worker_role.sql" | Out-Null
    docker compose exec -T db psql -U $u -d $DbName -v ON_ERROR_STOP=1 -f "/tmp/${DbName}_worker_role.sql" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "worker_role.sql 失败" }

    docker compose exec -T redis redis-cli -n $RedisDb FLUSHDB | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "清空 redis db $RedisDb 失败" }
}

$env:DATABASE_URL = "postgresql+asyncpg://xing_app:${appPw}@localhost:${pgPort}/$DbName"
$env:DATABASE_ADMIN_URL = "postgresql+asyncpg://${u}:${pw}@localhost:${pgPort}/$DbName"
$env:WORKER_DATABASE_URL = "postgresql+asyncpg://xing_worker:${workerPw}@localhost:${pgPort}/$DbName"
$env:REDIS_URL = "redis://localhost:${redisPort}/$RedisDb"

$extra = @()
if ($PytestArgs.Trim()) { $extra = @($PytestArgs -split '\s+' | Where-Object { $_ }) }

Write-Host "==> pytest (db=$DbName, redis=$RedisDb, args=$($extra -join ' '))"
& $python -m pytest -q @extra
exit $LASTEXITCODE
