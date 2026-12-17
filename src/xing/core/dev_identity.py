"""开发期的固定账号。

认证接通之后，这里**不再**是「绕过登录的捷径」——它只保证库里存在一个可用的
开发账号，让你在本地用邮箱密码登录：

    email     dev@xing.local
    password  xing-dev-2026
    workspace XING Dev（该用户是 OWNER）

保留它的理由很具体：本地库会重装、``make reset`` 会清表，每次都要手点注册太烦，
而注册接口的限流在反复调试时很容易撞上。**只在 ``APP_ENV=development`` 下创建**，
生产环境的 ``ensure_dev_identity`` 直接返回 None。

密码是在这里算的（而不是迁移里写死一个哈希）：哈希参数改了之后，下一次启动
会自动重算，不需要再来一次迁移。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import structlog
from sqlalchemy import func, select

from xing.core.config import settings
from xing.core.security import hash_password, verify_password
from xing.db.session import SessionLocal
from xing.models.core import User, Workspace, WorkspaceMember, WorkspaceRole, WorkspaceStatus

log = structlog.get_logger(__name__)

# 不能用 .local / .test：email-validator 把这两个 TLD 视为保留域名，
# 注册与登录接口的 EmailStr 会在校验阶段就拒掉，报的是 422 而不是「密码错」——
# 排查起来像业务 bug，实际只是域名不可用于真实邮箱。
DEV_EMAIL = "dev@xing.dev"
DEV_DISPLAY_NAME = "Dev User"
DEV_WORKSPACE_NAME = "XING Dev"
DEV_PASSWORD = "xing-dev-2026"


@dataclass(frozen=True, slots=True)
class DevIdentity:
    user_id: UUID
    workspace_id: UUID


_identity: DevIdentity | None = None
_lock = asyncio.Lock()


async def ensure_dev_identity() -> DevIdentity | None:
    """幂等地保证 dev 用户与工作区存在，结果缓存在进程内。

    非开发环境返回 None，调用方必须处理这个分支。
    """
    global _identity
    if not settings.is_dev:
        return None
    if _identity is not None:
        return _identity

    async with _lock:
        if _identity is not None:
            return _identity

        async with SessionLocal() as session:
            # 查用 lower(email) 才命中 users_email_lower_unique
            user = (
                await session.execute(select(User).where(func.lower(User.email) == DEV_EMAIL))
            ).scalar_one_or_none()

            if user is None:
                # 早期版本的开发账号用的是 dev@xing.local（保留域名，无法通过
                # EmailStr 校验）。原地改掉邮箱，保住它名下的工作区与内容。
                legacy = (
                    await session.execute(
                        select(User).where(func.lower(User.email) == "dev@xing.local")
                    )
                ).scalar_one_or_none()
                if legacy is not None:
                    legacy.email = DEV_EMAIL
                    user = legacy
                    log.info("dev_identity.email_migrated", user_id=str(legacy.id))

            if user is None:
                user = User(
                    email=DEV_EMAIL,
                    display_name=DEV_DISPLAY_NAME,
                    password_hash=hash_password(DEV_PASSWORD),
                    status="ACTIVE",
                    email_verified_at=datetime.now(UTC),
                )
                session.add(user)
                await session.flush()
                log.info("dev_identity.user_created", user_id=str(user.id))
            else:
                if not verify_password(DEV_PASSWORD, user.password_hash):
                    # 密码被改过（或从来没设）：重置成文档里写的那个，
                    # 否则「照着 README 登录」会失败，而且看不出原因。
                    user.password_hash = hash_password(DEV_PASSWORD)
                    log.info("dev_identity.password_reset", user_id=str(user.id))
                if user.email_verified_at is None:
                    # 开发账号跳过注册邮件，但业务规则（再建工作区、邀请成员）
                    # 要求邮箱已验证；不补这一步，测试里建第二个工作区会被 403 挡住。
                    user.email_verified_at = datetime.now(UTC)
                    log.info("dev_identity.email_verified", user_id=str(user.id))

            workspace = (
                await session.execute(
                    select(Workspace)
                    .where(
                        Workspace.created_by == user.id,
                        Workspace.name == DEV_WORKSPACE_NAME,
                        Workspace.status == WorkspaceStatus.ACTIVE,
                    )
                    .order_by(Workspace.created_at)
                    .limit(1)
                )
            ).scalar_one_or_none()

            if workspace is None:
                workspace = Workspace(
                    name=DEV_WORKSPACE_NAME,
                    created_by=user.id,
                    status=WorkspaceStatus.ACTIVE,
                )
                session.add(workspace)
                await session.flush()
                session.add(
                    WorkspaceMember(
                        workspace_id=workspace.id,
                        user_id=user.id,
                        role=WorkspaceRole.OWNER,
                    )
                )
                log.info("dev_identity.workspace_created", workspace_id=str(workspace.id))

            await session.commit()
            user_id, workspace_id = user.id, workspace.id

        _identity = DevIdentity(user_id=user_id, workspace_id=workspace_id)
        return _identity
