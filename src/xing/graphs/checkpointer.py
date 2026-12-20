"""对话图的 checkpointer 工厂（规范 §12 / §9.5 / E2）。

- 只有 ``orchestrator`` 带 checkpointer；``thread_id = str(conversation_id)``。
- 表由 alembic ``0108`` 建好（与 langgraph 的 DDL 一致并已预置版本行），
  所以这里**不调** ``setup()`` —— 运行期角色没有 DDL 权限。
- 连接走 worker 库（``xing_worker``，BYPASSRLS）：checkpointer 要按 thread_id
  读写自己的四张表；RLS 策略留给 ``xing_app`` 会话（按会话所属工作区限定）。
"""

from __future__ import annotations

from typing import Any, cast

from xing.core.config import settings

_saver: Any | None = None


def psycopg_conninfo() -> str:
    """SQLAlchemy 的 ``+asyncpg`` 方言前缀 psycopg 不认，去掉才是 libpq 形式。"""
    return settings.worker_database_url.replace("+asyncpg", "")


async def get_checkpointer() -> Any:
    """进程内复用的 ``AsyncPostgresSaver``（psycopg 连接池）。"""
    global _saver
    if _saver is None:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        pool = AsyncConnectionPool(
            conninfo=psycopg_conninfo(),
            max_size=4,
            open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        await pool.open(wait=True)
        _saver = AsyncPostgresSaver(cast(Any, pool))
    return _saver


async def reset_checkpointer() -> None:
    """测试/关停用：释放连接池。"""
    global _saver
    if _saver is not None:
        pool = getattr(_saver, "conn", None)
        close = getattr(pool, "close", None)
        if close is not None:
            await close()
    _saver = None


__all__ = ["get_checkpointer", "psycopg_conninfo", "reset_checkpointer"]
