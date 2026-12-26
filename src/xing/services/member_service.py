"""工作区成员与邀请。

## 「最后一个 OWNER」为什么必须在事务里数

两个 ADMIN 同时把对方降级，各自看到的 owner 数量都是 2，结果一个不剩 ——
工作区从此没有人能改配置、也没人能再邀请人。所以判「是不是最后一个」时要把
该工作区的成员行锁住（``select ... for update``），让并发请求排队。

## 邀请为什么不能重新读出来

库里只存 token 的 SHA-256。列表接口因此拿不到明文链接 —— 这不是缺失，
是设计：能看列表的人如果能拿到链接，就等于能替别人加入工作区。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core import security
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.models.auth import WorkspaceInvite
from xing.models.core import User, Workspace, WorkspaceMember, WorkspaceRole
from xing.schemas.member import InviteCreatedOut, InviteOut
from xing.services import mail

log = structlog.get_logger(__name__)

INVITE_TTL = timedelta(days=7)


async def list_members(db: AsyncSession, *, workspace_id: UUID) -> list[tuple[User, str, datetime]]:
    rows = (
        await db.execute(
            select(User, WorkspaceMember.role, WorkspaceMember.created_at)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(WorkspaceMember.created_at)
        )
    ).all()
    return [(user, role, joined_at) for user, role, joined_at in rows]


async def _locked_members(db: AsyncSession, workspace_id: UUID) -> list[WorkspaceMember]:
    """锁住该工作区的成员行，用于「最后一个 OWNER」判定。"""
    return list(
        (
            await db.execute(
                select(WorkspaceMember)
                .where(WorkspaceMember.workspace_id == workspace_id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )


def _guard_target(actor_role: str, target_role: str) -> None:
    if target_role == WorkspaceRole.OWNER and actor_role != WorkspaceRole.OWNER:
        raise ApiError(403, "FORBIDDEN", "只有 OWNER 能管理 OWNER")


async def update_role(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    actor_id: UUID,
    actor_role: str,
    target_user_id: UUID,
    role: str,
) -> None:
    members = await _locked_members(db, workspace_id)
    target = next((m for m in members if m.user_id == target_user_id), None)
    if target is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "该用户不是这个工作区的成员")

    _guard_target(actor_role, target.role)

    if target.role == WorkspaceRole.OWNER and role != WorkspaceRole.OWNER:
        owners = [m for m in members if m.role == WorkspaceRole.OWNER]
        if len(owners) <= 1:
            raise ApiError(409, "LAST_OWNER", "工作区至少要有一个 OWNER")

    if target.role == role:
        return

    target.role = role
    await db.flush()
    log.info(
        "member.role_changed",
        workspace_id=str(workspace_id),
        actor_id=str(actor_id),
        target_id=str(target_user_id),
        role=role,
    )


async def remove_member(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    actor_id: UUID,
    actor_role: str,
    target_user_id: UUID,
) -> None:
    members = await _locked_members(db, workspace_id)
    target = next((m for m in members if m.user_id == target_user_id), None)
    if target is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "该用户不是这个工作区的成员")

    _guard_target(actor_role, target.role)
    if target.user_id == actor_id:
        # 自己退出是另一个动作（离开工作区），不该和「被管理员移除」共用一条路径：
        # 前者的后果是立刻失去访问权，后者需要事后通知。
        raise ApiError(422, "CANNOT_REMOVE_SELF", "不能移除自己")

    if target.role == WorkspaceRole.OWNER:
        owners = [m for m in members if m.role == WorkspaceRole.OWNER]
        if len(owners) <= 1:
            raise ApiError(409, "LAST_OWNER", "工作区至少要有一个 OWNER")

    await db.delete(target)
    await db.flush()
    log.info(
        "member.removed",
        workspace_id=str(workspace_id),
        actor_id=str(actor_id),
        target_id=str(target_user_id),
    )


async def _require_verified_inviter(db: AsyncSession, inviter_id: UUID) -> None:
    row = (
        await db.execute(select(User.email_verified_at).where(User.id == inviter_id))
    ).one_or_none()
    if row is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
    if row[0] is None:
        raise ApiError(403, "EMAIL_NOT_VERIFIED", "请先验证邮箱后再邀请成员")


async def create_invite(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    inviter_id: UUID,
    email: str,
    role: str,
) -> tuple[WorkspaceInvite, str]:
    email = security.normalize_email(email)
    await _require_verified_inviter(db, inviter_id)

    # 已经是成员就别再发邀请：接受时会变成「ALREADY_MEMBER」，用户白点一次。
    existing = (
        await db.execute(
            select(WorkspaceMember.user_id)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                func.lower(User.email) == email,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ApiError(409, "ALREADY_MEMBER", "这个邮箱已经是工作区成员了")

    now = datetime.now(UTC)
    # 过期的 pending 邀请仍占用部分唯一索引 workspace_invites_pending_unique；
    # 先标记撤销，否则「过期后重新邀请同一邮箱」会撞成 409。
    await db.execute(
        update(WorkspaceInvite)
        .where(
            WorkspaceInvite.workspace_id == workspace_id,
            func.lower(WorkspaceInvite.email) == email,
            WorkspaceInvite.accepted_at.is_(None),
            WorkspaceInvite.revoked_at.is_(None),
            WorkspaceInvite.expires_at <= now,
        )
        .values(revoked_at=now)
    )

    raw = security.generate_token()
    invite = WorkspaceInvite(
        workspace_id=workspace_id,
        email=email,
        role=role,
        token_hash=security.hash_token(raw),
        invited_by=inviter_id,
        expires_at=now + INVITE_TTL,
    )
    try:
        async with db.begin_nested():
            db.add(invite)
            await db.flush()
    except IntegrityError as exc:
        # 部分唯一索引 workspace_invites_pending_unique 兜住「同一邮箱重复邀请」。
        raise ApiError(409, "INVITE_PENDING", "这个邮箱已经有一张待接受的邀请了") from exc

    return invite, raw


async def resend_invite(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    invite_id: UUID,
    inviter_id: UUID,
) -> tuple[WorkspaceInvite, str]:
    await _require_verified_inviter(db, inviter_id)
    invite = (
        await db.execute(
            select(WorkspaceInvite)
            .where(
                WorkspaceInvite.id == invite_id,
                WorkspaceInvite.workspace_id == workspace_id,
                WorkspaceInvite.accepted_at.is_(None),
                WorkspaceInvite.revoked_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if invite is None:
        raise ApiError(404, "INVITE_NOT_FOUND", "邀请不存在或已被处理")

    raw = security.generate_token()
    invite.token_hash = security.hash_token(raw)
    invite.expires_at = datetime.now(UTC) + INVITE_TTL
    await db.flush()
    return invite, raw


def invite_link(raw_token: str) -> str:
    return f"{settings.app_public_base_url.rstrip('/')}/invite?token={raw_token}"


async def list_invites(db: AsyncSession, *, workspace_id: UUID) -> list[WorkspaceInvite]:
    now = datetime.now(UTC)
    return list(
        (
            await db.execute(
                select(WorkspaceInvite)
                .where(
                    WorkspaceInvite.workspace_id == workspace_id,
                    WorkspaceInvite.accepted_at.is_(None),
                    WorkspaceInvite.revoked_at.is_(None),
                    WorkspaceInvite.expires_at > now,
                )
                .order_by(WorkspaceInvite.created_at.desc())
            )
        )
        .scalars()
        .all()
    )


async def revoke_invite(db: AsyncSession, *, workspace_id: UUID, invite_id: UUID) -> None:
    result = await db.execute(
        update(WorkspaceInvite)
        .where(
            WorkspaceInvite.id == invite_id,
            WorkspaceInvite.workspace_id == workspace_id,
            WorkspaceInvite.accepted_at.is_(None),
            WorkspaceInvite.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )
    if getattr(result, "rowcount", 0) == 0:
        raise ApiError(404, "INVITE_NOT_FOUND", "邀请不存在或已被处理")
    await db.flush()


async def accept_invite(
    db: AsyncSession, *, raw_token: str, user_id: UUID, user_email: str
) -> tuple[UUID, str, str]:
    """接受邀请。

    走 ``app.accept_invite``（SECURITY DEFINER）：此时用户还不是成员，
    ``workspace_invites`` 的 RLS 会把他挡在外面，而应用层不应该为了这一个动作
    拿一条绕过 RLS 的连接。判定与插入都在库里、同一个事务。

    邮箱必须匹配：链接可能被转发，凭 token 就能进工作区等于邀请函可以随便送人。
    """
    row = (
        await db.execute(
            text("select workspace_id, role, outcome from app.accept_invite(:hash, :uid, :email)"),
            {"hash": security.hash_token(raw_token), "uid": user_id, "email": user_email},
        )
    ).one()

    workspace_id, role, outcome = row
    if outcome in {"NOT_FOUND", "REVOKED"}:
        raise ApiError(404, "INVITE_NOT_FOUND", "邀请不存在或已被撤销")
    if outcome == "EMAIL_MISMATCH":
        # 不返回「这张邀请是发给谁的」：那等于把别人的邮箱告诉了持链接的人。
        raise ApiError(403, "INVITE_EMAIL_MISMATCH", "这张邀请不是发给当前账号的")
    if outcome == "EXPIRED":
        raise ApiError(410, "INVITE_EXPIRED", "邀请已过期，请让管理员重新发送")
    if outcome == "WORKSPACE_ARCHIVED":
        raise ApiError(410, "WORKSPACE_ARCHIVED", "工作区已归档，无法加入")
    if outcome == "ALREADY_ACCEPTED":
        raise ApiError(409, "INVITE_ACCEPTED", "这张邀请已经被使用过了")

    await db.flush()
    log.info(
        "invite.accepted",
        workspace_id=str(workspace_id),
        user_id=str(user_id),
        outcome=outcome,
    )
    return workspace_id, role, outcome


async def leave_workspace(db: AsyncSession, *, workspace_id: UUID, user_id: UUID) -> None:
    """主动离开工作区。最后一个 OWNER 不能离开，必须先转让或删除工作区。"""
    members = await _locked_members(db, workspace_id)
    member = next((m for m in members if m.user_id == user_id), None)
    if member is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "你不是这个工作区的成员")

    if member.role == WorkspaceRole.OWNER:
        owners = [m for m in members if m.role == WorkspaceRole.OWNER]
        if len(owners) <= 1:
            raise ApiError(
                409,
                "LAST_OWNER",
                "工作区至少要有一个 OWNER；请先转让所有权或删除工作区",
            )

    await db.delete(member)
    await db.flush()
    log.info(
        "member.left",
        workspace_id=str(workspace_id),
        user_id=str(user_id),
    )


async def transfer_ownership(
    db: AsyncSession, *, workspace_id: UUID, actor_id: UUID, target_user_id: UUID
) -> None:
    """转让所有权：目标升 OWNER，自己降 ADMIN。

    单独一条路径而不是「把两个 role 各改一次」：中间状态（两个 OWNER 或零个
    OWNER）不能对外可见，也不该由客户端编排。
    """
    members = await _locked_members(db, workspace_id)
    actor = next((m for m in members if m.user_id == actor_id), None)
    target = next((m for m in members if m.user_id == target_user_id), None)
    if actor is None or actor.role != WorkspaceRole.OWNER:
        raise ApiError(403, "FORBIDDEN", "只有 OWNER 能转让所有权")
    if target is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "该用户不是这个工作区的成员")

    target.role = WorkspaceRole.OWNER
    actor.role = WorkspaceRole.ADMIN
    await db.flush()


async def workspace_display_name(db: AsyncSession, workspace_id: UUID) -> str:
    name = (
        await db.execute(select(Workspace.name).where(Workspace.id == workspace_id))
    ).scalar_one_or_none()
    return name or "工作区"

async def deliver_invite(
    db: AsyncSession,
    *,
    workspace_id: UUID,
    actor_id: UUID,
    invite: WorkspaceInvite,
    raw_token: str,
) -> InviteCreatedOut:
    """返回明文链接并尽力发邮件；邮件失败不影响邀请本身。"""
    link = invite_link(raw_token)
    try:
        workspace_name = await workspace_display_name(db, workspace_id)
        inviter = (
            await db.execute(select(User.display_name).where(User.id == actor_id))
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
