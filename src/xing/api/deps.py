"""FastAPI 依赖：当前用户、带 RLS 上下文的会话。

四件事在这里收敛：

1. 当前用户从哪来 —— ``get_current_user()`` 读 Cookie 或 Bearer，查会话表。
2. 租户从哪来 —— 路径里的 workspace_id，不接受 header。这样「header 与路径
   不一致」这类越权 bug 在结构上就不存在。
3. RLS 上下文怎么注入 —— ``bind_rls()`` + ``SessionEvents.after_begin``，
   每次事务自动重设，commit 之后依然有效。
4. 角色从哪来 —— ``WorkspaceContext`` 在同一次查询里带回 role。

依赖缓存：``CurrentUserId`` 依赖 ``CurrentUser``，FastAPI 对同一请求内的同一
依赖只求值一次，所以一次请求只查一次会话表，不会因为多个路由参数而重复查。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.actor import set_model_actor
from xing.core.authz import Perm, has_permission
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_browser_agent_rls, bind_rls
from xing.db.worker import reset_worker_tenant, set_worker_tenant
from xing.models.core import User, Workspace, WorkspaceMember, WorkspaceStatus
from xing.services import auth_service, browser_device_service
from xing.services.browser_device_service import BrowserDeviceContext


def token_from_request(request: Request) -> str | None:
    """先看 Authorization，再看 Cookie。

    Bearer 优先是刻意的：小程序/移动端没有 Cookie，而浏览器带 Cookie 时
    也可能同时带一个（过期的）Authorization 头 —— 显式头应当胜出。
    """
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        value = header[7:].strip()
        if value:
            return value
    return request.cookies.get(settings.session_cookie_name)


async def get_current_user(request: Request) -> User:
    """解析会话，返回用户。任何失败都是 401，不区分原因。"""
    token = token_from_request(request)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "请先登录")

    # 认证查询用不绑 RLS 的会话：users / user_sessions 没有租户维度。
    # 每个请求多一次连接借用，换来的是「认证在业务事务之外」，不会因为业务
    # 回滚而影响会话续期。
    async with SessionLocal() as db:
        user_session, user = await auth_service.resolve_session(db, token)

    request.state.user = user
    request.state.session_id = user_session.id
    request.state.session_token = token
    set_model_actor(user_id=user.id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_current_user_id(user: CurrentUser) -> UUID:
    return user.id


CurrentUserId = Annotated[UUID, Depends(get_current_user_id)]


def current_session_id(request: Request) -> UUID:
    """当前会话 id。由 ``get_current_user`` 写入 request.state。"""
    value = getattr(request.state, "session_id", None)
    if value is None:
        raise ApiError(401, "UNAUTHENTICATED", "请先登录")
    return value


CurrentSessionId = Annotated[UUID, Depends(current_session_id)]


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    """一个请求的租户 + 角色。

    路由声明 ``ctx: WorkspaceCtx`` 就能同时拿到 workspace_id 与 role，
    不需要再查一次成员表。
    """

    workspace_id: UUID
    user_id: UUID
    role: str

    def is_member(self) -> bool:
        return bool(self.role)


async def _membership(workspace_id: UUID, user_id: UUID) -> tuple[str, str]:
    """返回 (role, status)；非成员一律 404，不区分不存在与无权访问。"""
    async with SessionLocal() as db:
        row = (
            await db.execute(
                select(WorkspaceMember.role, Workspace.status)
                .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
                .where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id == user_id,
                )
            )
        ).one_or_none()

    if row is None:
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "工作区不存在或无权访问")
    return row[0], row[1]


async def get_workspace_context(
    workspace_id: UUID,
    user_id: CurrentUserId,
) -> WorkspaceContext:
    """解析路径里的工作区，并确认当前用户是成员。

    这一步在 RLS 绑定之前发生（成员表没有 RLS），所以查询必须显式带 user_id。
    非成员返回 404 而不是 403：不区分「不存在」与「无权访问」，避免探测。
    归档工作区仍然对成员可见（详情/列表），但所有租户上下文中的业务入口
    统一返回 410，避免在只读语义之外继续产生写操作。
    """
    role, status = await _membership(workspace_id, user_id)
    if status == WorkspaceStatus.ARCHIVED:
        raise ApiError(410, "WORKSPACE_ARCHIVED", "工作区已归档")
    set_model_actor(user_id=user_id, workspace_id=workspace_id)
    return WorkspaceContext(workspace_id=workspace_id, user_id=user_id, role=role)


async def get_workspace_delete_context(
    workspace_id: UUID,
    user_id: CurrentUserId,
) -> WorkspaceContext:
    """删除工作区的上下文：归档工作区也允许 OWNER 删除。

    不能复用会返回 410 的 ``get_workspace_context``，否则「归档后再删除」
    这条最自然的清理路径会走不通；权限仍在依赖里按 ``WORKSPACE_DELETE`` 校验。
    """
    role, _status = await _membership(workspace_id, user_id)
    if not has_permission(role, Perm.WORKSPACE_DELETE):
        raise ApiError(
            403,
            "FORBIDDEN",
            f"当前角色（{role}）没有这个操作的权限",
            details={"permission": str(Perm.WORKSPACE_DELETE), "role": role},
        )
    set_model_actor(user_id=user_id, workspace_id=workspace_id)
    return WorkspaceContext(workspace_id=workspace_id, user_id=user_id, role=role)


WorkspaceCtx = Annotated[WorkspaceContext, Depends(get_workspace_context)]


def require(permission: Perm) -> Callable[[WorkspaceContext], Awaitable[WorkspaceContext]]:
    """生成一个「必须拥有某权限」的依赖。

    写成依赖而不是在函数体里 ``if``，是为了让它出现在 OpenAPI 的依赖树里 ——
    「这个接口需要什么权限」变成可扫描的元数据，而不是散落在每个函数第一行。
    """

    async def dependency(ctx: WorkspaceCtx) -> WorkspaceContext:
        if not has_permission(ctx.role, permission):
            raise ApiError(
                403,
                "FORBIDDEN",
                f"当前角色（{ctx.role}）没有这个操作的权限",
                details={"permission": str(permission), "role": ctx.role},
            )
        return ctx

    return dependency


async def workspace_db(
    ctx: WorkspaceCtx,
) -> AsyncIterator[AsyncSession]:
    """绑定租户上下文的会话。所有业务路由都用它。

    注意上下文绑在会话上、注入在事务开始时发生：路由里 commit 多少次都不会丢。
    非成员访问时 RLS 会让读返回空、写抛 42501（映射成 403），不需要额外判权。
    """
    # 模型调用与运行时使用 WorkerSession 连接池；同时把它限制在当前租户，
    # 避免 API 进程因为拥有 worker 连接而静默绕过 RLS。
    tenant_token = set_worker_tenant(
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
    )
    try:
        async with SessionLocal() as session:
            await bind_rls(session, user_id=ctx.user_id, workspace_id=ctx.workspace_id)
            try:
                yield session
            except Exception:
                await session.rollback()
                raise
    finally:
        reset_worker_tenant(tenant_token)


WorkspaceDb = Annotated[AsyncSession, Depends(workspace_db)]


def browser_agent_bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise ApiError(401, "BROWSER_AGENT_UNAUTHENTICATED", "缺少设备令牌")
    token = header[7:].strip()
    if not token:
        raise ApiError(401, "BROWSER_AGENT_UNAUTHENTICATED", "缺少设备令牌")
    return token


async def get_browser_device_context(request: Request) -> BrowserDeviceContext:
    token = browser_agent_bearer_token(request)
    ctx = await browser_device_service.authenticate_device_token(token)
    request.state.browser_device_id = ctx.device_id
    return ctx


BrowserAgentCtx = Annotated[BrowserDeviceContext, Depends(get_browser_device_context)]


async def browser_agent_db(
    device: BrowserAgentCtx,
) -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        await bind_browser_agent_rls(
            session,
            device_id=device.device_id,
            workspace_id=device.workspace_id,
        )
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


BrowserAgentDb = Annotated[AsyncSession, Depends(browser_agent_db)]


async def user_db(user_id: CurrentUserId) -> AsyncIterator[AsyncSession]:
    """只绑定用户上下文的会话，给 /me 下的个人资源用。

    model_connections 的 RLS 同时认 ``app.current_user_id()`` 和
    ``app.current_workspace_id()``；个人连接只需要前者。绑定后即使
    service 忘记加 owner 过滤，数据库也不会把别人的连接读出来。
    """
    async with SessionLocal() as session:
        await bind_rls(session, user_id=user_id)
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def public_db() -> AsyncIterator[AsyncSession]:
    """不绑定租户上下文的会话，只给公共数据（热榜）用。

    热榜表没有 ``workspace_id``、不开 RLS，所以不需要租户上下文；反过来，
    这个会话读任何 RLS 表都会是空集，不能拿它查业务数据。
    """
    async with SessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


PublicDb = Annotated[AsyncSession, Depends(public_db)]
UserDb = Annotated[AsyncSession, Depends(user_db)]


async def anon_db() -> AsyncIterator[AsyncSession]:
    """不绑定租户上下文的会话：给还没有工作区上下文的入口（接受邀请 / 离开工作区）。"""
    async with SessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


AnonDb = Annotated[AsyncSession, Depends(anon_db)]


def anon_session() -> AsyncSession:
    """一次性的无租户会话（等价于 ``async with SessionLocal() as db``）。

    给 auth 这类「登录前还没有租户」的接口用，api 层不直接 import SessionLocal。
    """
    return SessionLocal()

# ---------------------------------------------------------------- 权限别名
#
# 路由里写 ``_: ContentWrite`` 比 ``_: Annotated[WorkspaceContext,
# Depends(require(Perm.CONTENT_WRITE))]`` 短得多，也更容易看出「这个接口要什么」。
# 这些别名只做声明，不返回值（下划线参数），真正的校验发生在依赖里。
ContentWrite = Annotated[WorkspaceContext, Depends(require(Perm.CONTENT_WRITE))]
ContentApprove = Annotated[WorkspaceContext, Depends(require(Perm.CONTENT_APPROVE))]
ContentPublish = Annotated[WorkspaceContext, Depends(require(Perm.CONTENT_PUBLISH))]
TopicWrite = Annotated[WorkspaceContext, Depends(require(Perm.TOPIC_WRITE))]
EventWrite = Annotated[WorkspaceContext, Depends(require(Perm.EVENT_WRITE))]
ProfileWrite = Annotated[WorkspaceContext, Depends(require(Perm.PROFILE_WRITE))]
StrategyWrite = Annotated[WorkspaceContext, Depends(require(Perm.STRATEGY_WRITE))]
KnowledgeWrite = Annotated[WorkspaceContext, Depends(require(Perm.KNOWLEDGE_WRITE))]
MemberInvite = Annotated[WorkspaceContext, Depends(require(Perm.MEMBER_INVITE))]
MemberManage = Annotated[WorkspaceContext, Depends(require(Perm.MEMBER_UPDATE_ROLE))]
WorkspaceUpdate = Annotated[WorkspaceContext, Depends(require(Perm.WORKSPACE_UPDATE))]
WorkspaceDelete = Annotated[WorkspaceContext, Depends(get_workspace_delete_context)]
AnalyticsRead = Annotated[WorkspaceContext, Depends(require(Perm.ANALYTICS_READ))]
AnalyticsCost = Annotated[WorkspaceContext, Depends(require(Perm.ANALYTICS_COST))]
ActivityRead = Annotated[WorkspaceContext, Depends(require(Perm.ACTIVITY_READ))]
DigestRead = Annotated[WorkspaceContext, Depends(require(Perm.DIGEST_READ))]
MemoryRead = Annotated[WorkspaceContext, Depends(require(Perm.MEMORY_READ))]
MemoryWrite = Annotated[WorkspaceContext, Depends(require(Perm.MEMORY_WRITE))]
AgentUse = Annotated[WorkspaceContext, Depends(require(Perm.AGENT_USE))]
