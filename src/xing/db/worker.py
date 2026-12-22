"""Worker / agent 数据库连接与租户执行边界。

这里有两类完全不同的权限身份：

* 队列领取、维护、回收等**显式运维操作**可以跨租户扫描，必须通过
  :func:`privileged_worker_session` 申请，使用 ``xing_worker``（BYPASSRLS）。
* 业务 handler / graph / tool 默认使用 :data:`WorkerSession`。它要求调用栈里
  必须有 :func:`bind_worker_tenant`（或 ``set_worker_tenant``），每个事务都会
  切换到 ``xing_worker_scoped``（NOBYPASSRLS）并注入 workspace / user 的 RLS
  上下文。系统任务没有用户时仍然切到 scoped，RLS policy 会把“无用户”视为
  合法的系统执行者；不再需要用 BYPASSRLS 冒充系统任务。

没绑租户却直接使用 ``WorkerSession`` 会抛错，属于 fail-closed。需要跨租户的
运维代码必须显式写成 ``async with privileged_worker_session()``，不能靠忘记
bind 租户“顺便”获得特权。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from xing.core.config import settings
from xing.db.transaction import TransactionalAsyncSession

worker_engine = create_async_engine(
    settings.worker_database_url,
    echo=settings.sql_echo,
    pool_size=max(4, settings.db_pool_size // 2),
    max_overflow=settings.db_max_overflow,
    pool_recycle=settings.db_pool_recycle,
    pool_pre_ping=True,
)


@dataclass(frozen=True, slots=True)
class WorkerTenant:
    workspace_id: UUID
    user_id: UUID | None = None


_worker_tenant: ContextVar[WorkerTenant | None] = ContextVar(
    "xing_worker_tenant", default=None
)
_PRIVILEGED_INFO_KEY = "xing_worker_privileged"


@contextmanager
def bind_worker_tenant(*, workspace_id: UUID, user_id: UUID | None = None) -> Iterator[None]:
    """把一段业务执行限制在一个 workspace 内。

    没有 ``user_id`` 的不是“特权任务”，而是系统执行者：它同样使用 scoped
    角色，只是 ``app.user_id`` 为空，由 RLS policy 处理系统任务语义。
    """

    token = _worker_tenant.set(WorkerTenant(workspace_id=workspace_id, user_id=user_id))
    try:
        yield
    finally:
        _worker_tenant.reset(token)


def set_worker_tenant(
    *, workspace_id: UUID, user_id: UUID | None = None
) -> Token[WorkerTenant | None]:
    return _worker_tenant.set(WorkerTenant(workspace_id=workspace_id, user_id=user_id))


def reset_worker_tenant(token: Token[WorkerTenant | None]) -> None:
    _worker_tenant.reset(token)


@event.listens_for(Session, "after_begin")
def _scope_worker_transaction(
    session: Session,
    transaction: object,  # noqa: ARG001 - SQLAlchemy 事件签名固定
    connection: object,
) -> None:
    if getattr(connection, "engine", None) is not worker_engine.sync_engine:
        # Session 事件注册在 SQLAlchemy 基类上，会同样收到 API SessionLocal 的事件。
        # 只处理 worker 自己的连接，绝不能在 API 会话上切换角色。
        return

    tenant = _worker_tenant.get()
    privileged = bool(session.info.get(_PRIVILEGED_INFO_KEY))
    if privileged:
        # 特权必须由调用方显式写 ``privileged_worker_session``；它不是默认路径。
        return

    if tenant is None:
        raise RuntimeError(
            "WorkerSession 必须在 bind_worker_tenant / set_worker_tenant 内使用；"
            "队列、调度、维护等跨租户操作请显式使用 privileged_worker_session()"
        )

    connection.execute(text("SET LOCAL ROLE xing_worker_scoped"))  # type: ignore[attr-defined]
    connection.execute(  # type: ignore[attr-defined]
        text(
            "select set_config('app.user_id', :user_id, true),"
            "       set_config('app.workspace_id', :workspace_id, true)"
        ),
        {
            "user_id": "" if tenant.user_id is None else str(tenant.user_id),
            "workspace_id": str(tenant.workspace_id),
        },
    )


WorkerSession: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=worker_engine,
    class_=TransactionalAsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


@asynccontextmanager
async def privileged_worker_session() -> AsyncIterator[AsyncSession]:
    """Explicit BYPASSRLS session for queue/admin/maintenance operations only."""

    async with WorkerSession() as session:
        # 权限标记挂在 session 本身，而不是 ContextVar：否则 run_task 外层
        # 的运维 session 会把特权泄露给它调用的业务 handler。
        session.sync_session.info[_PRIVILEGED_INFO_KEY] = True
        yield session


async def dispose() -> None:
    await worker_engine.dispose()


__all__ = [
    "WorkerSession",
    "WorkerTenant",
    "bind_worker_tenant",
    "dispose",
    "privileged_worker_session",
    "reset_worker_tenant",
    "set_worker_tenant",
    "worker_engine",
]
