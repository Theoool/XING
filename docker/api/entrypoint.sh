#!/usr/bin/env bash
set -euo pipefail

# 迁移不再是 API/worker 启动的副作用：多副本会并发升级，滚动发布时旧进程还会
# 与未完成的新 schema 交错。必须由独立 migrate Job 串行执行。
if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  echo "[entrypoint] 拒绝启动：RUN_MIGRATIONS 已废弃，请改用一次性 migrate Job" >&2
  exit 1
fi

# 一次性迁移 Job 只使用 DATABASE_ADMIN_URL，不运行应用角色的 RLS 检查。
if [ "${PROCESS_ROLE:-api}" = "migrate" ]; then
  exec "$@"
fi

# RLS 前置检查
#
# 这一步不是锦上添花：superuser 和表 owner 会整体绕过行级安全策略，
# 也就是说连接用错角色时，policy 全部静默失效 —— 应用看起来正常，
# 隔离实际为零。宁可起不来，也不要带着假隔离跑。
#
# 同一段逻辑按进程角色分两个方向：
#   api    → 连接**不能**绕过 RLS
#   worker → 连接**必须**能绕过 RLS（跨租户领取）
if [ "${RLS_GUARD:-1}" != "1" ]; then
  echo "[entrypoint] 跳过角色检查（RLS_GUARD=0），仅用于排障"
elif [ "${PROCESS_ROLE:-api}" = "worker" ]; then
  # worker 的检查方向与 API 相反。
  #
  # API 要求「不能绕过 RLS」，worker 要求「必须能绕过 RLS」：
  # 领取查询要跨租户扫 tasks，若连接是 NOBYPASSRLS，policy 会把所有行过滤掉，
  # 表现是「队列里明明有任务，worker 一直空转」—— 没有报错，最难排查。
  python - <<'PY'
import asyncio
import os
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

url = os.environ.get("WORKER_DATABASE_URL", "")


async def verify() -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "select current_user as role, r.rolsuper, r.rolbypassrls, "
                        "       s.rolbypassrls as scoped_bypass, "
                        "       CASE WHEN s.rolname IS NOT NULL "
                        "            THEN pg_has_role(current_user, s.oid, 'MEMBER') ELSE false END "
                        "            as scoped_member "
                        "  from pg_roles r "
                        "  left join pg_roles s on s.rolname = 'xing_worker_scoped' "
                        " where r.rolname = current_user"
                    )
                )
            ).one()
    finally:
        await engine.dispose()

    print(
        f"[entrypoint] worker db role={row.role} "
        f"superuser={row.rolsuper} bypassrls={row.rolbypassrls}"
    )
    if row.scoped_bypass is None or row.scoped_bypass or not row.scoped_member:
        print(
            "[entrypoint] 拒绝启动：xing_worker_scoped 缺失、仍可绕过 RLS，",
            "或 xing_worker 无权切换过去；handler 将无法安全降权。",
            file=sys.stderr,
        )
        print(
            "[entrypoint] 修复：执行 ./dev.sh workerrole 重建 scoped 角色授权。",
            file=sys.stderr,
        )
        sys.exit(1)
    if not row.rolbypassrls:
        print(
            "[entrypoint] 拒绝启动：worker 连接不具备 BYPASSRLS，",
            "跨租户领取会被 policy 静默过滤成空队列。",
            file=sys.stderr,
        )
        print(
            "[entrypoint] 修复：./dev.sh workerrole 创建 xing_worker，"
            "并确认 WORKER_DATABASE_URL 指向它。",
            file=sys.stderr,
        )
        sys.exit(1)


try:
    asyncio.run(verify())
except SystemExit:
    raise
except Exception as exc:  # noqa: BLE001
    print(f"[entrypoint] 无法用 WORKER_DATABASE_URL 连接数据库：{exc}", file=sys.stderr)
    print("[entrypoint] 老数据卷请执行 ./dev.sh workerrole", file=sys.stderr)
    sys.exit(1)
PY
else
  python - <<'PY'
import asyncio
import os
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

url = os.environ["DATABASE_URL"]


async def verify() -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "select current_user as role, r.rolsuper, r.rolbypassrls "
                        "  from pg_roles r where r.rolname = current_user"
                    )
                )
            ).one()
    finally:
        await engine.dispose()

    print(
        f"[entrypoint] app db role={row.role} "
        f"superuser={row.rolsuper} bypassrls={row.rolbypassrls}"
    )
    if row.rolsuper or row.rolbypassrls:
        print(
            "[entrypoint] 拒绝启动：应用连接会绕过 RLS，租户隔离只剩应用层。",
            file=sys.stderr,
        )
        print(
            "[entrypoint] 修复：./dev.sh approle 创建 xing_app，并确认 DATABASE_URL 指向它。",
            file=sys.stderr,
        )
        print(
            "[entrypoint] 确需关闭此检查：设置 RLS_GUARD=0",
            file=sys.stderr,
        )
        sys.exit(1)


try:
    asyncio.run(verify())
except Exception as exc:  # noqa: BLE001
    print(f"[entrypoint] 无法用 DATABASE_URL 连接数据库：{exc}", file=sys.stderr)
    print(
        "[entrypoint] 若是新数据卷，应用角色应已由 init/02-app-role.sql 创建；"
        "老数据卷请执行 ./dev.sh approle",
        file=sys.stderr,
    )
    sys.exit(1)
PY
fi

exec "$@"
