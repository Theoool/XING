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
