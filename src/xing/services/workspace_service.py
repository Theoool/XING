"""工作区服务（ORM 版）。

workspaces / workspace_members 没有开 RLS（它们是租户的源头，开 RLS 会自引用），
所以这里每一个查询都必须显式按成员关系过滤——这是唯一的防线，不能省。

这个约束在 ORM 里反而更安全：成员过滤变成 ``join(WorkspaceMember)`` 的一部分，
是一条必写的语句，而不是一段可以被忘记拼进字符串的 WHERE 片段。
"""

from __future__ import annotations

from uuid import UUID

import structlog
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.authz import Perm, has_permission
from xing.core.errors import ApiError
from xing.models.core import User, Workspace, WorkspaceMember, WorkspaceRole
from xing.schemas.workspace import WorkspaceOut

log = structlog.get_logger(__name__)


def _member_scope[*Ts](stmt: Select[*Ts], user_id: UUID) -> Select[*Ts]:
    """把「必须是成员」这个条件钉进查询。

    抽成函数是为了让新增查询不可能漏掉它 —— 漏掉的后果是跨租户读取。
    """
    return stmt.join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id).where(
        WorkspaceMember.user_id == user_id
    )


def _require_role(role: str, permission: Perm) -> None:
    if not has_permission(role, permission):
        raise ApiError(
            403,
            "FORBIDDEN",
            f"当前角色（{role}）没有这个操作的权限",
            details={"permission": str(permission), "role": role},
        )


async def list_workspaces(
    session: AsyncSession, *, user_id: UUID, include_archived: bool = False
) -> list[WorkspaceOut]:
    stmt = _member_scope(select(Workspace), user_id).order_by(Workspace.created_at.desc())
    if not include_archived:
        stmt = stmt.where(Workspace.status != "ARCHIVED")

    workspaces = (await session.execute(stmt)).scalars().unique().all()
    return [WorkspaceOut.model_validate(workspace) for workspace in workspaces]


async def create_workspace(session: AsyncSession, *, user_id: UUID, name: str) -> WorkspaceOut:
    user = await session.get(User, user_id)
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")

    # 注册时已经自动建了首个工作区；再建第二个起要求邮箱已验证，
    # 防止用未验证邮箱批量刷工作区。
    if user.email_verified_at is None:
        owned = await session.scalar(
            select(func.count())
            .select_from(WorkspaceMember)
            .where(WorkspaceMember.user_id == user_id)
        )
        if int(owned or 0) > 0:
            raise ApiError(403, "EMAIL_NOT_VERIFIED", "请先验证邮箱后再创建新的工作区")

    workspace = Workspace(name=name, status="ACTIVE", created_by=user_id)
    session.add(workspace)
    await session.flush()

    # 创建者自动成 OWNER。两个 INSERT 同一个事务：不能出现「工作区存在但没人属于它」
    session.add(
        WorkspaceMember(
            workspace_id=workspace.id,
            user_id=user_id,
            role=WorkspaceRole.OWNER,
        )
    )
    await session.commit()
    return await get_workspace(session, workspace_id=workspace.id, user_id=user_id)


async def get_workspace(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID
) -> WorkspaceOut:
    workspace = (
        await session.execute(
            _member_scope(select(Workspace), user_id)
            .where(Workspace.id == workspace_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()

    if workspace is None:
        # 不区分「不存在」和「不是成员」，避免探测他人工作区是否存在。
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "工作区不存在或无权访问")
    return WorkspaceOut.model_validate(workspace)


async def update_workspace(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    name: str | None = None,
    status: str | None = None,
) -> WorkspaceOut:
    row = (
        await session.execute(
            _member_scope(select(Workspace, WorkspaceMember.role), user_id)
            .where(Workspace.id == workspace_id)
            # 只锁 workspaces 这一侧：FOR UPDATE 默认会把 join 里的
            # workspace_members 也锁上，那是没必要的争用。
            .with_for_update(of=Workspace)
        )
    ).one_or_none()

    if row is None:
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "工作区不存在或无权访问")

    workspace, role = row
    _require_role(role, Perm.WORKSPACE_UPDATE)

    if name is not None:
        workspace.name = name
    if status is not None:
        workspace.status = status

    await session.commit()
    return await get_workspace(session, workspace_id=workspace_id, user_id=user_id)


async def delete_workspace(session: AsyncSession, *, workspace_id: UUID, user_id: UUID) -> None:
    row = (
        await session.execute(
            _member_scope(select(Workspace, WorkspaceMember.role), user_id)
            .where(Workspace.id == workspace_id)
            .with_for_update(of=Workspace)
        )
    ).one_or_none()

    if row is None:
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "工作区不存在或无权访问")

    workspace, role = row
    _require_role(role, Perm.WORKSPACE_DELETE)

    await session.delete(workspace)
    await session.commit()
    log.info(
        "workspace.deleted",
        workspace_id=str(workspace_id),
        actor_id=str(user_id),
    )
