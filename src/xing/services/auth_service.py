"""注册、登录、会话、找回密码、第三方登录。

## 谁负责 commit

这个文件里的写操作**自己 commit**，与 ``workspace_service`` 保持一致的风格。
理由：注册要「用户 + 工作区 + 成员 + 会话」四张表原子成功，任何一个失败都不能
留下半个账号；而发邮件必须在 commit 之后 —— 事务回滚时邮件已经飞出去了，
用户会收到一个打不开的链接。

## 为什么认证查询用不绑 RLS 的会话

``users`` / ``workspaces`` / ``workspace_members`` 没有 RLS（成员表是 RLS 策略
自己要查的那张表，给它开 RLS 会自引用）。认证发生在「知道你是谁」之前，
此时没有 workspace 上下文可绑。业务查询仍然必须走 ``workspace_db``。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from anyio import to_thread
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core import ratelimit, security
from xing.core.authz import permission_names
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.db.transaction import commit_phase
from xing.models.auth import AuthMethod, AuthToken, AuthTokenPurpose, UserSession
from xing.models.core import User, Workspace, WorkspaceMember, WorkspaceRole, WorkspaceStatus
from xing.schemas.auth import MeOut, UpdateProfileRequest, UserOut, WorkspaceMembership
from xing.services import mail

log = structlog.get_logger(__name__)

#: 会话的 ``last_seen_at`` 只在超过这个间隔才写库。
#: 每请求一次 UPDATE 会让「读接口」变成写接口，连接池与 WAL 都不划算；
#: 而设备列表精确到 5 分钟完全够用。
LAST_SEEN_WRITE_INTERVAL = timedelta(minutes=5)

#: 邮箱验证 24 小时、重置密码 1 小时。前者可以宽松（只是确认邮箱可达），
#: 后者必须短（它等价于一次性改密权限）。
VERIFY_TTL = timedelta(hours=24)
RESET_TTL = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """登录/注册的结果。`token` 只在这一刻存在于内存，之后库里只有哈希。"""

    token: str
    expires_at: datetime


# ---------------------------------------------------------------- 内部工具


def _now() -> datetime:
    return datetime.now(UTC)


async def _find_user_by_email(db: AsyncSession, email: str) -> User | None:
    # 唯一索引建在 lower(email) 上，查询也必须 lower()，否则走全表扫。
    return (
        await db.execute(select(User).where(func.lower(User.email) == email))
    ).scalar_one_or_none()


async def _issue_session(
    db: AsyncSession,
    user: User,
    *,
    auth_method: str,
    ip: str | None,
    user_agent: str | None,
    remember: bool,
) -> IssuedSession:
    ttl = (
        timedelta(days=settings.session_ttl_days)
        if remember
        else timedelta(hours=settings.session_ttl_short_hours)
    )
    now = _now()
    token = security.generate_token()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=security.hash_token(token),
            auth_method=auth_method,
            user_agent=(user_agent or "")[:400] or None,
            ip=ip,
            created_at=now,
            last_seen_at=now,
            expires_at=now + ttl,
        )
    )
    return IssuedSession(token=token, expires_at=now + ttl)


def _rowcount(result: object) -> int:
    """SQLAlchemy 的 execute 返回类型在 mypy 眼里是 Result，没有 rowcount。

    asyncpg 实际返回的是 CursorResult，它当然有。与其到处 cast，这里收口一次。
    """
    value = getattr(result, "rowcount", 0)
    return value if isinstance(value, int) else 0


async def _guard(key: str, *, limit: int, window: int, message: str) -> None:
    if await ratelimit.count(key, window_seconds=window) >= limit:
        raise ApiError(429, "RATE_LIMITED", message)


# ---------------------------------------------------------------- 注册


async def register(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str,
    ip: str | None,
    user_agent: str | None,
    workspace_name: str | None = None,
) -> tuple[User, IssuedSession, bool]:
    """注册并登录，同时建第一个工作区。

    返回 ``(user, session, verification_sent)``。``verification_sent`` 为 False 表示
    账号已建成但邮件没发出去 —— 前端应提示「去设置里重发」，而不是说注册失败。
    """
    email = security.normalize_email(email)
    display_name = display_name.strip()
    if not display_name:
        raise ApiError(422, "INVALID_DISPLAY_NAME", "显示名不能为空")
    if ip:
        await _guard(
            ratelimit.register_ip_key(ip),
            limit=10,
            window=3600,
            message="注册过于频繁，请稍后再试",
        )
    security.validate_password(password, email=email)

    if await _find_user_by_email(db, email) is not None:
        # 注册接口允许暴露「邮箱已占用」：不说清楚的话，用户会以为是网络问题，
        # 反复重试。登录接口则不暴露（见 authenticate）。
        raise ApiError(409, "EMAIL_TAKEN", "这个邮箱已经注册过了")

    password_hash = await to_thread.run_sync(security.hash_password, password)
    user = User(
        email=email,
        display_name=display_name,
        password_hash=password_hash,
        last_login_at=_now(),
    )
    try:
        async with db.begin_nested():
            db.add(user)
            await db.flush()
    except IntegrityError as exc:
        # 两个请求同时注册同一邮箱：先查后插的窗口由唯一索引兜住。
        raise ApiError(409, "EMAIL_TAKEN", "这个邮箱已经注册过了") from exc

    workspace = Workspace(
        name=(workspace_name or f"{display_name} 的工作区")[:100],
        status=WorkspaceStatus.ACTIVE,
        created_by=user.id,
    )
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER))

    issued = await _issue_session(
        db, user, auth_method=AuthMethod.PASSWORD, ip=ip, user_agent=user_agent, remember=True
    )
    await db.flush()
    await commit_phase(db)

    verification_sent = await _send_verification(db, user)
    return user, issued, verification_sent


# ---------------------------------------------------------------- 登录


async def authenticate(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    ip: str | None,
    user_agent: str | None,
    remember: bool,
) -> tuple[User, IssuedSession]:
    email = security.normalize_email(email)
    fail_key = ratelimit.login_failure_key(email)
    ip_key = ratelimit.login_ip_key(ip or "unknown")

    await _guard(fail_key, limit=5, window=900, message="尝试次数过多，请 15 分钟后再试")
    await _guard(ip_key, limit=20, window=900, message="尝试次数过多，请 15 分钟后再试")

    user = await _find_user_by_email(db, email)
    if user is None:
        # 拉平耗时：不存在的邮箱也要跑一次完整哈希校验。
        await to_thread.run_sync(security.verify_password, password, None)
        await ratelimit.hit(fail_key, limit=5, window_seconds=900)
        await ratelimit.hit(ip_key, limit=20, window_seconds=900)
        raise ApiError(401, "INVALID_CREDENTIALS", "邮箱或密码不正确")

    if user.status != "ACTIVE":
        raise ApiError(403, "ACCOUNT_SUSPENDED", "账号已被停用，请联系管理员")

    if not user.password_hash:
        # 统一报「密码错误」会让 GitHub 注册的用户永远试不出来：他们根本不知道
        # 自己没有密码。这里给出可操作提示 —— 邮箱是否存在的枚举风险在注册接口
        # 已经存在，不值得为它牺牲可用性。
        raise ApiError(
            403,
            "PASSWORD_NOT_SET",
            "这个账号没有设置密码，请使用 GitHub 登录或通过邮件重置密码",
        )

    ok = await to_thread.run_sync(security.verify_password, password, user.password_hash)
    if not ok:
        await ratelimit.hit(fail_key, limit=5, window_seconds=900)
        await ratelimit.hit(ip_key, limit=20, window_seconds=900)
        raise ApiError(401, "INVALID_CREDENTIALS", "邮箱或密码不正确")

    # 成功一次抹掉失败记录：用户可能只是上次记错了密码。
    await ratelimit.reset(fail_key)

    if security.password_needs_rehash(user.password_hash):
        user.password_hash = await to_thread.run_sync(security.hash_password, password)
        log.info("auth.password_rehashed", user_id=str(user.id))

    user.last_login_at = _now()
    issued = await _issue_session(
        db,
        user,
        auth_method=AuthMethod.PASSWORD,
        ip=ip,
        user_agent=user_agent,
        remember=remember,
    )
    await db.flush()
    return user, issued


# ---------------------------------------------------------------- 会话


async def resolve_session(db: AsyncSession, token: str) -> tuple[UserSession, User]:
    """校验 token 并返回会话与用户。失败一律 401，不区分原因。

    「会话不存在 / 已撤销 / 已过期」对客户端是同一件事：重新登录。
    分开报只会给攻击者提供「这个 token 曾经有效」的信息。
    """
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "请先登录")

    row = (
        await db.execute(
            select(UserSession, User)
            .join(User, User.id == UserSession.user_id)
            .where(UserSession.token_hash == security.hash_token(token))
        )
    ).one_or_none()
    if row is None:
        raise ApiError(401, "UNAUTHENTICATED", "登录状态已失效，请重新登录")

    user_session, user = row
    now = _now()
    if user_session.revoked_at is not None:
        raise ApiError(401, "UNAUTHENTICATED", "登录状态已失效，请重新登录")
    if user_session.expires_at <= now:
        raise ApiError(401, "SESSION_EXPIRED", "登录已过期，请重新登录")
    if user.status != "ACTIVE":
        raise ApiError(403, "ACCOUNT_SUSPENDED", "账号已被停用")

    # 滑动续期：剩余不足一半时按原 TTL 续满。用 created_at 推算原 TTL，
    # 而不是直接取 session_ttl_days —— 否则「记住我」12 小时的会话会被续成 30 天。
    original_ttl = user_session.expires_at - user_session.created_at
    changed = False
    if (user_session.expires_at - now) < original_ttl / 2:
        user_session.expires_at = now + original_ttl
        changed = True
    if now - user_session.last_seen_at > LAST_SEEN_WRITE_INTERVAL:
        user_session.last_seen_at = now
        changed = True
    if changed:
        await db.flush()

    return user_session, user


async def revoke_session(db: AsyncSession, *, user_id: UUID, session_id: UUID) -> None:
    """踢掉某个设备。必须带 user_id，否则拿到别人的会话 id 就能踢人。"""
    result = await db.execute(
        update(UserSession)
        .where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    if _rowcount(result) == 0:
        raise ApiError(404, "SESSION_NOT_FOUND", "会话不存在")
    await db.flush()


async def revoke_by_token(db: AsyncSession, token: str) -> None:
    """登出。已经失效的 token 不报错 —— 重复登出是幂等的。"""
    if not token:
        return
    await db.execute(
        update(UserSession)
        .where(
            UserSession.token_hash == security.hash_token(token),
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    await db.flush()


async def list_sessions(db: AsyncSession, *, user_id: UUID) -> list[UserSession]:
    return list(
        (
            await db.execute(
                select(UserSession)
                .where(
                    UserSession.user_id == user_id,
                    UserSession.revoked_at.is_(None),
                    UserSession.expires_at > _now(),
                )
                .order_by(UserSession.last_seen_at.desc())
            )
        )
        .scalars()
        .all()
    )


async def revoke_all(
    db: AsyncSession, *, user_id: UUID, keep_session_id: UUID | None = None
) -> int:
    stmt = update(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    )
    if keep_session_id is not None:
        stmt = stmt.where(UserSession.id != keep_session_id)
    result = await db.execute(stmt.values(revoked_at=_now()))
    await db.flush()
    return _rowcount(result)


# ---------------------------------------------------------------- 密码


async def change_password(
    db: AsyncSession,
    *,
    user_id: UUID,
    current_session_id: UUID,
    current_password: str | None,
    new_password: str,
) -> None:
    """改密。成功后踢掉其他所有设备，当前设备保留。

    第三方登录注册的账号 ``password_hash`` 为空，此时不要求旧密码 —— 能拿出一个
    有效会话，本身就证明了这个请求来自账号本人。

    接 ``user_id`` 而不是 ``User`` 对象：路由拿到的 user 来自认证用的那个会话，
    会话已经关闭，对象是 detached 的。改完直接 commit 不会落库，是个静默的坑。
    """
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
    if user.password_hash:
        if not current_password:
            raise ApiError(422, "CURRENT_PASSWORD_REQUIRED", "请输入当前密码")
        ok = await to_thread.run_sync(
            security.verify_password, current_password, user.password_hash
        )
        if not ok:
            raise ApiError(403, "INVALID_CURRENT_PASSWORD", "当前密码不正确")

    security.validate_password(new_password, email=user.email)
    # 用局部变量而不是 user.password_hash：mypy 不会把「上一行 if 里的非空」
    # 带到下一句，拆出来才能明确 narrow 成 str。
    current_hash = user.password_hash
    if current_hash:
        same = await to_thread.run_sync(security.verify_password, new_password, current_hash)
        if same:
            raise ApiError(422, "SAME_PASSWORD", "新密码不能和当前密码相同")

    user.password_hash = await to_thread.run_sync(security.hash_password, new_password)
    await db.flush()
    await revoke_all(db, user_id=user.id, keep_session_id=current_session_id)


async def set_password_from_token(db: AsyncSession, *, raw_token: str, new_password: str) -> User:
    user = await _consume_token(db, raw_token=raw_token, purpose=AuthTokenPurpose.RESET_PASSWORD)
    security.validate_password(new_password, email=user.email)
    user.password_hash = await to_thread.run_sync(security.hash_password, new_password)
    # 重置密码通常是「账号可能已经被别人拿到」，所以踢掉全部会话。
    await db.flush()
    await revoke_all(db, user_id=user.id)
    return user


# ---------------------------------------------------------------- 邮箱令牌


async def _create_token(db: AsyncSession, *, user_id: UUID, purpose: str, ttl: timedelta) -> str:
    raw = security.generate_token()
    now = _now()
    db.add(
        AuthToken(
            user_id=user_id,
            purpose=purpose,
            token_hash=security.hash_token(raw),
            created_at=now,
            expires_at=now + ttl,
        )
    )
    await db.flush()
    return raw


async def _consume_token(db: AsyncSession, *, raw_token: str, purpose: str) -> User:
    row = (
        await db.execute(
            select(AuthToken, User)
            .join(User, User.id == AuthToken.user_id)
            .where(
                AuthToken.token_hash == security.hash_token(raw_token),
                AuthToken.purpose == purpose,
            )
        )
    ).one_or_none()
    if row is None:
        raise ApiError(400, "INVALID_TOKEN", "链接无效或已被使用")

    token, user = row
    now = _now()
    if token.used_at is not None:
        raise ApiError(400, "TOKEN_USED", "链接已经被使用过了")
    if token.expires_at <= now:
        raise ApiError(400, "TOKEN_EXPIRED", "链接已过期，请重新申请")

    # 条件 UPDATE 才是真正的「一次性消费」。先 SELECT 再在 ORM 对象上赋值的
    # 写法会让两个并发请求都通过 used_at IS NULL 的检查。
    consumed = await db.scalar(
        update(AuthToken)
        .where(
            AuthToken.id == token.id,
            AuthToken.used_at.is_(None),
            AuthToken.expires_at > now,
        )
        .values(used_at=now)
        .returning(AuthToken.id)
        .execution_options(synchronize_session=False)
    )
    if consumed is None:
        raise ApiError(400, "TOKEN_USED", "链接已经被使用过了")
    return user


async def _send_verification(db: AsyncSession, user: User) -> bool:
    raw = await _create_token(
        db, user_id=user.id, purpose=AuthTokenPurpose.VERIFY_EMAIL, ttl=VERIFY_TTL
    )
    link = f"{settings.app_public_base_url.rstrip('/')}/verify-email?token={raw}"
    try:
        await mail.send_verification(to=user.email, link=link)
        return True
    except ApiError:
        return False


async def send_verification_email(db: AsyncSession, *, user: User) -> None:
    if user.email_verified_at is not None:
        raise ApiError(400, "ALREADY_VERIFIED", "邮箱已经验证过了")
    await _guard(
        ratelimit.email_send_key(user.email, "verify"),
        limit=3,
        window=3600,
        message="验证邮件发送过于频繁，请一小时后再试",
    )
    sent = await _send_verification(db, user)
    if not sent:
        raise ApiError(502, "MAIL_DELIVERY_FAILED", "邮件发送失败，请稍后重试")


async def verify_email(db: AsyncSession, *, raw_token: str) -> User:
    user = await _consume_token(db, raw_token=raw_token, purpose=AuthTokenPurpose.VERIFY_EMAIL)
    if user.email_verified_at is None:
        user.email_verified_at = _now()
    await db.flush()
    return user


async def request_password_reset(db: AsyncSession, *, email: str) -> None:
    """永远返回成功。

    这个接口是账号枚举的高危点：如果「邮箱不存在」返回 404，攻击者可以用它
    批量筛出注册用户。所以对不存在的邮箱静默返回，只在内部记日志。
    """
    email = security.normalize_email(email)
    await _guard(
        ratelimit.email_send_key(email, "reset"),
        limit=3,
        window=3600,
        message="重置邮件发送过于频繁，请一小时后再试",
    )
    user = await _find_user_by_email(db, email)
    if user is None or user.status != "ACTIVE":
        log.info("auth.reset_requested_for_unknown_email")
        return

    raw = await _create_token(
        db, user_id=user.id, purpose=AuthTokenPurpose.RESET_PASSWORD, ttl=RESET_TTL
    )
    link = f"{settings.app_public_base_url.rstrip('/')}/reset-password?token={raw}"
    try:
        await mail.send_password_reset(to=user.email, link=link)
    except ApiError:
        # 不把邮件故障暴露给调用方：那会变成「这个邮箱存在且我们发信失败了」。
        log.warning("auth.reset_mail_failed", user_id=str(user.id))


# ---------------------------------------------------------------- 第三方登录


async def login_with_oauth(
    db: AsyncSession,
    *,
    provider: str,
    provider_user_id: str,
    login: str,
    email: str | None,
    avatar_url: str | None,
    ip: str | None,
    user_agent: str | None,
    remember: bool = True,
) -> tuple[User, IssuedSession]:
    """第三方登录的账号归并规则，见 docs/AUTH_DESIGN.md §2.6。

    先按 ``(provider, provider_user_id)`` 找已绑定账号；没有绑定时才看邮箱。
    只有 provider 明确提供已验证邮箱时才允许按邮箱归并，避免未验证邮箱抢占账号。
    """
    from xing.models.auth import UserOAuthAccount

    account = (
        await db.execute(
            select(UserOAuthAccount).where(
                UserOAuthAccount.provider == provider,
                UserOAuthAccount.provider_user_id == provider_user_id,
            )
        )
    ).scalar_one_or_none()

    if account is not None:
        user = await db.get(User, account.user_id)
        if user is None:
            raise ApiError(401, "UNAUTHENTICATED", "账号不存在")
        if user.status != "ACTIVE":
            raise ApiError(403, "ACCOUNT_SUSPENDED", "账号已被停用")
    else:
        if not email:
            raise ApiError(
                403,
                "OAUTH_EMAIL_REQUIRED",
                "该登录方式没有提供已验证的邮箱，请先在对应平台验证邮箱",
            )
        normalized = security.normalize_email(email)
        user = await _find_user_by_email(db, normalized)
        if user is None:
            user = User(
                email=normalized,
                display_name=login[:100],
                avatar_url=avatar_url,
                # provider 返回的已验证邮箱直接视为已验证，省掉一次验证邮件。
                email_verified_at=_now(),
            )
            db.add(user)
            await db.flush()

            workspace = Workspace(
                name=f"{login[:90]} 的工作区",
                status=WorkspaceStatus.ACTIVE,
                created_by=user.id,
            )
            db.add(workspace)
            await db.flush()
            db.add(
                WorkspaceMember(
                    workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER
                )
            )
        elif user.status != "ACTIVE":
            raise ApiError(403, "ACCOUNT_SUSPENDED", "账号已被停用")

        try:
            async with db.begin_nested():
                db.add(
                    UserOAuthAccount(
                        user_id=user.id,
                        provider=provider,
                        provider_user_id=provider_user_id,
                        provider_login=login[:100],
                        email=email,
                    )
                )
                await db.flush()
        except IntegrityError as exc:
            # 同一个第三方账号被两个并发回调同时绑定。
            raise ApiError(409, "OAUTH_ALREADY_LINKED", "该第三方账号已绑定其他用户") from exc

    user.last_login_at = _now()
    issued = await _issue_session(
        db,
        user,
        auth_method=provider,
        ip=ip,
        user_agent=user_agent,
        remember=remember,
    )
    await db.flush()
    log.info("auth.oauth_login", provider=provider, user_id=str(user.id), login=login)
    return user, issued


async def build_me(db: AsyncSession, user: User) -> MeOut:
    """组装 ``MeOut``：当前用户 + 未归档的工作区及角色/权限。"""
    rows = (
        await db.execute(
            select(Workspace, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(
                WorkspaceMember.user_id == user.id,
                Workspace.status != WorkspaceStatus.ARCHIVED,
            )
            .order_by(Workspace.created_at)
        )
    ).all()

    workspaces = [
        WorkspaceMembership(
            id=workspace.id,
            name=workspace.name,
            status=workspace.status,
            created_by=workspace.created_by,
            created_at=workspace.created_at,
            updated_at=workspace.updated_at,
            role=role,
            permissions=permission_names(role),
        )
        for workspace, role in rows
    ]
    return MeOut(user=UserOut.model_validate(user), workspaces=workspaces)


async def update_profile(
    db: AsyncSession, *, user_id: UUID, payload: UpdateProfileRequest
) -> MeOut:
    """修改个人资料（显示名 / 头像），返回最新 ``MeOut``。"""
    target = await db.get(User, user_id)
    if target is None:
        raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
    if payload.display_name is not None:
        name = payload.display_name.strip()
        if not name:
            raise ApiError(422, "INVALID_DISPLAY_NAME", "显示名不能为空")
        target.display_name = name
    if payload.avatar_url is not None:
        target.avatar_url = payload.avatar_url or None
    await db.flush()
    return await build_me(db, target)
