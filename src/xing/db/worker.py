"""worker / agent 运行时专用数据库连接。

与主应用的 ``xing.db.session`` 刻意分开：

- 队列领取/运维协程用 ``xing_worker``（BYPASSRLS）跨租户扫描任务；
- 真正执行业务 handler 时，通过 ``bind_worker_tenant`` 在每个事务里切到
  ``xing_worker_scoped``（NOBYPASSRLS）并注入当前 workspace RLS 上下文。
  SQLAlchemy 的 Session 事件是基类级的，因此监听器同时检查连接是否属于
  worker engine，绝不能误改 API 的 SessionLocal 事务。

放在 ``db/`` 而不是 ``worker/``：Agent Runtime 也要用它，若留在 ``worker/``
就会变成 ``agents → worker`` 的反向依赖，而 ``worker.handlers`` 本身就依赖
``agents``。``worker/db.py`` 保留为转发模块，不破坏既有引用。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from xing.core.config import settings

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


@contextmanager
def bind_worker_tenant(*, workspace_id: UUID, user_id: UUID | None = None) -> Iterator[None]:
    """把一次任务执行限制在一个租户内。

    队列领取、回收、调度仍然使用 ``xing_worker`` 的 BYPASSRLS 能力；人触发的
    handler 在每个事务里切到 ``xing_worker_scoped``（继承 worker 的表权限，
    但不继承 BYPASSRLS）并注入 RLS 上下文。这样既不会扩大 API 角色权限，
    也能让数据库独立挡住跨租户误读。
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
    if tenant is None:
        return
    if tenant.user_id is not None:
        # 人触发的任务切到 NOBYPASSRLS 的 scoped 角色：即使业务代码漏了
        # 过滤，数据库也会把可见范围收在成员所属工作区内。
        connection.execute(text("SET LOCAL ROLE xing_worker_scoped"))  # type: ignore[attr-defined]
    # 系统任务没有 actor（例如历史定时任务）。不能伪造 user_id，否则成员
    # policy 会把合法的系统数据全部隐藏；保留 worker 身份，但业务 handler
    # 仍必须显式校验 task.workspace_id / 行归属。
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


WorkerSession = async_sessionmaker(
    bind=worker_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def dispose() -> None:
    await worker_engine.dispose()
