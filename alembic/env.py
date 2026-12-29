"""Alembic 环境，异步驱动（asyncpg）。"""

import asyncio
import contextlib

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import async_engine_from_config

from xing.core.config import settings
from xing.models import Base  # noqa: F401 - 触发所有模型注册

config = context.config

# settings 里可能含 % 字符，set_main_option 会做插值，需转义
# 迁移必须走表 owner 连接：应用角色没有 DDL 权限（也刻意不给）。
config.set_main_option(
    "sqlalchemy.url", settings.migration_database_url.replace("%", "%%")
)

target_metadata = Base.metadata

#: LangGraph checkpointer 自带的四张表：由 0108 迁移按 langgraph 的 DDL 建出来，
#: 但**不归我们的 ORM 管**（结构随 langgraph 依赖版本走）。``alembic check`` 与
#: autogenerate 必须忽略它们，否则每次都会提议「删表」。
_EXTERNAL_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)

#: 已下线支线遗留的表：ORM 模型 / 服务 / 路由已删，但迁移与表（含数据）保留。
#: 这些表不再归 ORM 管，``alembic check`` 与 autogenerate 必须跳过，
#: 否则会提议删表。新增条目须确认对应迁移仍然在、表不能删。
_RETIRED_TABLES = frozenset({"viral_reports"})

_IGNORED_TABLES = _EXTERNAL_TABLES | _RETIRED_TABLES


def _include_object(obj: object, name: str | None, type_: str, reflected: bool, compare_to: object) -> bool:
    """让 autogenerate 跳过外部 schema（见 ``_EXTERNAL_TABLES``）与已停支线遗留表。"""
    if type_ == "table":
        return name not in _IGNORED_TABLES
    table = getattr(obj, "table", None)
    if table is not None and getattr(table, "name", None) in _IGNORED_TABLES:
        return False
    if type_ in {"index", "unique_constraint", "foreign_key_constraint"}:
        return name not in _IGNORED_TABLES
    return True

#: PostgreSQL advisory lock 的固定键：同库同时只允许一个迁移进程进入。
MIGRATION_LOCK_KEY = 0x58494E47


def run_migrations_offline() -> None:
    """离线模式：只生成 SQL，不连库。"""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        include_schemas=False,
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        # 会话级 advisory lock 跨事务保留：即使多个发布 Job 同时启动，也只有一个
        # 真正执行 upgrade，其余排队。进程异常断开时 PostgreSQL 自动释放锁。
        await connection.execute(
            text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY}
        )
        await connection.commit()
        try:
            await connection.run_sync(do_run_migrations)
        finally:
            with contextlib.suppress(Exception):
                await connection.rollback()
            with contextlib.suppress(Exception):
                await connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY}
                )
                await connection.commit()
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
