"""成员与邀请接口。

读成员只需要是成员；改角色/移除/邀请需要 ADMIN 起步；转让所有权只有 OWNER。
权限由 ``require()`` 在进入函数前挡掉，服务层只负责业务约束
（最后一个 OWNER、不能移除自己、邮箱必须匹配）。

``POST /invites/{token}/accept`` 是唯一不带 workspace 前缀的写操作：
接受邀请的人此时还不是成员，拿不到租户上下文。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.api.deps import (
    CurrentUser,
    CurrentUserId,
    MemberInvite,
    MemberManage,
    WorkspaceCtx,
    WorkspaceDb,
)
from xing.core.errors import ApiError
from xing.db.session import get_session
from xing.models.auth import WorkspaceInvite
from xing.models.core import User
from xing.schemas.member import (
    InviteAcceptedOut,
    InviteCreate,
    InviteCreatedOut,
    InviteOut,
    MemberOut,
    MemberRoleUpdate,
)
from xing.services import mail, member_service

router = APIRouter(tags=["members"])

DbSession = Annotated[AsyncSession, Depends(get_session)]


@router.get(
    "/workspaces/{workspace_id}/members",
    response_model=list[MemberOut],
    summary="成员列表",
)
async def list_members(
    workspace_id: UUID, session: WorkspaceDb, _ctx: WorkspaceCtx
) -> list[MemberOut]:
    rows = await member_service.list_members(session, workspace_id=workspace_id)
    return [
        MemberOut(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            avatar_url=user.avatar_url,
            role=role,
            joined_at=joined_at,
        )
        for user, role, joined_at in rows
    ]


@router.patch(
    "/workspaces/{workspace_id}/members/{user_id}",
    status_code=204,
    summary="改成员角色",
)
async def update_member_role(
    workspace_id: UUID,
    user_id: UUID,
    payload: MemberRoleUpdate,
    session: WorkspaceDb,
    actor_id: CurrentUserId,
    ctx: WorkspaceCtx,
    _perm: MemberManage,
) -> None:
    await member_service.update_role(
        session,
        workspace_id=workspace_id,
        actor_id=actor_id,
        actor_role=ctx.role,
        target_user_id=user_id,
        role=payload.role,
    )


@router.delete(
    "/workspaces/{workspace_id}/members/{user_id}",
    status_code=204,
    summary="移除成员",
)
async def remove_member(
    workspace_id: UUID,
    user_id: UUID,
    session: WorkspaceDb,
    actor_id: CurrentUserId,
    ctx: WorkspaceCtx,
    _perm: MemberManage,
) -> None:
    await member_service.remove_member(
        session,
        workspace_id=workspace_id,
        actor_id=actor_id,
        actor_role=ctx.role,
        target_user_id=user_id,
    )


@router.post(
    "/workspaces/{workspace_id}/members/{user_id}/transfer-ownership",
    status_code=204,
    summary="转让所有权",
)
async def transfer_ownership(
    workspace_id: UUID,
    user_id: UUID,
    session: WorkspaceDb,
    actor_id: CurrentUserId,
    _perm: MemberManage,
) -> None:
    # service 里再确认 actor 是 OWNER：MEMBER_MANAGE 只到 ADMIN，
    # 而转让所有权比「改个角色」重得多。
    await member_service.transfer_ownership(
        session, workspace_id=workspace_id, actor_id=actor_id, target_user_id=user_id
    )


async def _deliver_invite(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    actor_id: UUID,
    invite: WorkspaceInvite,
    raw_token: str,
) -> InviteCreatedOut:
    """返回明文链接并尽力发邮件；邮件失败不影响邀请本身。"""
    link = member_service.invite_link(raw_token)
    # 邮件失败不影响邀请本身：链接已经返回给前端，可以复制发送。
    try:
        workspace_name = await member_service.workspace_display_name(session, workspace_id)
        inviter = (
            await session.execute(select(User.display_name).where(User.id == actor_id))
        ).scalar_one_or_none() or "有人"
        await mail.send_workspace_invite(
            to=invite.email,
            workspace_name=workspace_name,
            inviter=inviter,
            link=link,
        )
    except ApiError:
        pass

    return InviteCreatedOut(invite=InviteOut.model_validate(invite), link=link)


@router.get(
    "/workspaces/{workspace_id}/invites",
    response_model=list[InviteOut],
    summary="待接受的邀请",
)
async def list_invites(
    workspace_id: UUID, session: WorkspaceDb, _perm: MemberInvite
) -> list[InviteOut]:
    rows = await member_service.list_invites(session, workspace_id=workspace_id)
    return [InviteOut.model_validate(row) for row in rows]


@router.post(
    "/workspaces/{workspace_id}/invites",
    response_model=InviteCreatedOut,
    status_code=201,
    summary="创建邀请链接",
)
async def create_invite(
    workspace_id: UUID,
    payload: InviteCreate,
    session: WorkspaceDb,
    actor_id: CurrentUserId,
    _perm: MemberInvite,
) -> InviteCreatedOut:
    invite, raw = await member_service.create_invite(
        session,
        workspace_id=workspace_id,
        inviter_id=actor_id,
        email=str(payload.email),
        role=payload.role,
    )
    return await _deliver_invite(
        session,
        workspace_id=workspace_id,
        actor_id=actor_id,
        invite=invite,
        raw_token=raw,
    )


@router.post(
    "/workspaces/{workspace_id}/invites/{invite_id}/resend",
    response_model=InviteCreatedOut,
    summary="重发邀请链接",
)
async def resend_invite(
    workspace_id: UUID,
    invite_id: UUID,
    session: WorkspaceDb,
    actor_id: CurrentUserId,
    _perm: MemberInvite,
) -> InviteCreatedOut:
    invite, raw = await member_service.resend_invite(
        session,
        workspace_id=workspace_id,
        invite_id=invite_id,
        inviter_id=actor_id,
    )
    return await _deliver_invite(
        session,
        workspace_id=workspace_id,
        actor_id=actor_id,
        invite=invite,
        raw_token=raw,
    )


@router.delete(
    "/workspaces/{workspace_id}/invites/{invite_id}",
    status_code=204,
    summary="撤销邀请",
)
async def revoke_invite(
    workspace_id: UUID, invite_id: UUID, session: WorkspaceDb, _perm: MemberInvite
) -> None:
    await member_service.revoke_invite(session, workspace_id=workspace_id, invite_id=invite_id)


@router.post(
    "/workspaces/{workspace_id}/leave",
    status_code=204,
    summary="离开工作区",
)
async def leave_workspace(
    workspace_id: UUID,
    session: DbSession,
    actor_id: CurrentUserId,
) -> None:
    # 自己离开不需要 MEMBER_REMOVE 权限；最后一个 OWNER 由服务层挡住。
    await member_service.leave_workspace(session, workspace_id=workspace_id, user_id=actor_id)


@router.post(
    "/invites/{token}/accept",
    response_model=InviteAcceptedOut,
    summary="接受邀请",
)
async def accept_invite(token: str, user: CurrentUser, session: DbSession) -> InviteAcceptedOut:
    workspace_id, role, outcome = await member_service.accept_invite(
        session, raw_token=token, user_id=user.id, user_email=user.email
    )
    return InviteAcceptedOut(workspace_id=workspace_id, role=role, outcome=outcome)
