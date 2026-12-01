"""认证接口。

路径都在 ``/auth`` 下，不挂工作区前缀 —— 登录发生在此之前，此时还没有租户。
唯一需要租户的是邀请接受（``/workspaces/{id}/invites/...``），放在 members 路由里。

## Cookie 与 Bearer 同时支持

浏览器拿 Cookie（HttpOnly，JS 读不到），移动端/小程序拿 Bearer。同一个 token，
两种携带方式。Cookie 的 ``max_age`` 与会话表里的 ``expires_at`` 保持一致，
否则会出现「浏览器还留着 cookie，服务端已经过期」的半死状态。
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from uuid import UUID

import httpx
import structlog
from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.api.deps import CurrentSessionId, CurrentUser, token_from_request
from xing.cache.redis import get_redis
from xing.core.authz import permission_names
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.db.session import SessionLocal
from xing.models.core import User, Workspace, WorkspaceMember, WorkspaceStatus
from xing.schemas.auth import (
    AuthProvidersOut,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    MeOut,
    RegisterRequest,
    ResetPasswordRequest,
    SessionOut,
    UpdateProfileRequest,
    UserOut,
    VerifyEmailRequest,
    WorkspaceMembership,
)
from xing.services import auth_service

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

GITHUB_STATE_PREFIX = "oauth:github:state:"
GITHUB_STATE_TTL = 600


# ---------------------------------------------------------------- 辅助


def client_ip(request: Request) -> str | None:
    """取客户端 IP。

    信任 ``X-Forwarded-For`` 的第一段。这在直连时是可伪造的 —— 但伪造只影响
    限流维度（让攻击者换个 IP 继续试），不影响认证本身。生产必须由反向代理
    覆盖这个头，否则限流会退化成「按伪造值计数」。
    """
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()[:64] or None
    return request.client.host if request.client else None


def _set_session_cookie(response: Response, issued: auth_service.IssuedSession) -> None:
    max_age = max(60, int((issued.expires_at - datetime.now(UTC)).total_seconds()))
    response.set_cookie(
        key=settings.session_cookie_name,
        value=issued.token,
        max_age=max_age,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )


async def _build_me(db: AsyncSession, user: User) -> MeOut:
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


# ---------------------------------------------------------------- 注册 / 登录


@router.post(
    "/register",
    response_model=MeOut,
    status_code=201,
    summary="注册（自动建首个工作区并登录）",
)
async def register(payload: RegisterRequest, request: Request, response: Response) -> MeOut:
    async with SessionLocal() as db:
        user, issued, verification_sent = await auth_service.register(
            db,
            email=str(payload.email),
            password=payload.password,
            display_name=payload.display_name,
            workspace_name=payload.workspace_name,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        me = await _build_me(db, user)

    _set_session_cookie(response, issued)
    if not verification_sent:
        # 账号已经建成，只是邮件没发出去。前端据此提示「去设置里重发」，
        # 而不是把整个注册判为失败 —— 那样用户会重复注册，然后撞上 EMAIL_TAKEN。
        log.warning("auth.register_without_verification_mail", user_id=str(user.id))
    return me


@router.post("/login", response_model=MeOut, summary="登录")
async def login(payload: LoginRequest, request: Request, response: Response) -> MeOut:
    async with SessionLocal() as db:
        user, issued = await auth_service.authenticate(
            db,
            email=str(payload.email),
            password=payload.password,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
            remember=payload.remember,
        )
        me = await _build_me(db, user)

    _set_session_cookie(response, issued)
    return me


@router.post("/logout", status_code=204, summary="退出登录")
async def logout(request: Request) -> Response:
    token = token_from_request(request)
    if token:
        async with SessionLocal() as db:
            await auth_service.revoke_by_token(db, token)
    response = Response(status_code=204)
    _clear_session_cookie(response)
    return response


# ---------------------------------------------------------------- 当前用户


@router.get("/me", response_model=MeOut, summary="当前用户与工作区")
async def me(user: CurrentUser) -> MeOut:
    async with SessionLocal() as db:
        return await _build_me(db, user)


@router.patch("/me", response_model=MeOut, summary="修改个人资料")
async def update_me(payload: UpdateProfileRequest, user: CurrentUser) -> MeOut:
    async with SessionLocal() as db:
        target = await db.get(User, user.id)
        if target is None:
            raise ApiError(404, "USER_NOT_FOUND", "用户不存在")
        if payload.display_name is not None:
            name = payload.display_name.strip()
            if not name:
                raise ApiError(422, "INVALID_DISPLAY_NAME", "显示名不能为空")
            target.display_name = name
        if payload.avatar_url is not None:
            target.avatar_url = payload.avatar_url or None
        await db.commit()
        return await _build_me(db, target)


@router.post("/password", status_code=204, summary="修改密码（踢掉其他设备）")
async def change_password(
    payload: ChangePasswordRequest,
    user: CurrentUser,
    session_id: CurrentSessionId,
) -> Response:
    async with SessionLocal() as db:
        await auth_service.change_password(
            db,
            user_id=user.id,
            current_session_id=session_id,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    return Response(status_code=204)


# ---------------------------------------------------------------- 会话管理


@router.get("/sessions", response_model=list[SessionOut], summary="我的登录设备")
async def list_sessions(user: CurrentUser, session_id: CurrentSessionId) -> list[SessionOut]:
    async with SessionLocal() as db:
        rows = await auth_service.list_sessions(db, user_id=user.id)
    return [
        SessionOut(
            id=row.id,
            auth_method=row.auth_method,
            user_agent=row.user_agent,
            ip=row.ip,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            expires_at=row.expires_at,
            current=row.id == session_id,
        )
        for row in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204, summary="踢掉某个设备")
async def revoke_session(session_id: UUID, user: CurrentUser) -> Response:
    async with SessionLocal() as db:
        await auth_service.revoke_session(db, user_id=user.id, session_id=session_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- 邮箱 / 密码找回


@router.post("/verify-email", response_model=UserOut, summary="验证邮箱")
async def verify_email(payload: VerifyEmailRequest) -> UserOut:
    async with SessionLocal() as db:
        user = await auth_service.verify_email(db, raw_token=payload.token)
        return UserOut.model_validate(user)


@router.post("/resend-verification", status_code=202, summary="重发验证邮件")
async def resend_verification(user: CurrentUser) -> Response:
    async with SessionLocal() as db:
        await auth_service.send_verification_email(db, user=user)
    return Response(status_code=202)


@router.post("/forgot-password", status_code=202, summary="发送重置邮件（永远成功）")
async def forgot_password(payload: ForgotPasswordRequest) -> Response:
    async with SessionLocal() as db:
        await auth_service.request_password_reset(db, email=str(payload.email))
    return Response(status_code=202)


@router.post("/reset-password", status_code=204, summary="用邮件令牌设置新密码")
async def reset_password(payload: ResetPasswordRequest) -> Response:
    async with SessionLocal() as db:
        await auth_service.set_password_from_token(
            db, raw_token=payload.token, new_password=payload.new_password
        )
    return Response(status_code=204)


# ---------------------------------------------------------------- 第三方登录


@router.get("/providers", response_model=AuthProvidersOut, summary="可用的登录方式")
async def providers() -> AuthProvidersOut:
    return AuthProvidersOut(password=True, github=settings.github_enabled)


@router.get("/oauth/github/start", summary="跳转 GitHub 授权")
async def github_start() -> RedirectResponse:
    if not settings.github_enabled:
        raise ApiError(404, "OAUTH_DISABLED", "未配置 GitHub 登录")

    state = secrets.token_urlsafe(24)
    try:
        await get_redis().setex(GITHUB_STATE_PREFIX + state, GITHUB_STATE_TTL, "1")
    except Exception as exc:  # noqa: BLE001 - Redis 不可用时给出明确错误
        log.error("oauth.state_store_failed", error=str(exc))
        raise ApiError(503, "OAUTH_UNAVAILABLE", "登录服务暂时不可用") from exc

    params = {
        "client_id": settings.github_client_id,
        "redirect_uri": settings.github_callback_url,
        "scope": "read:user user:email",
        "state": state,
        "allow_signup": "true",
    }
    url = httpx.URL("https://github.com/login/oauth/authorize", params=params)
    return RedirectResponse(str(url), status_code=302)


@router.get("/oauth/github/callback", summary="GitHub 回调")
async def github_callback(request: Request, code: str = "", state: str = "") -> RedirectResponse:
    """换取 token、归并账号、建会话，最后 302 回前端。

    失败也 302 回登录页并带 ``error``，而不是抛 JSON —— 这是浏览器主导航，
    直接展示一坨 problem+json 对用户没有意义。
    """
    base = settings.app_public_base_url.rstrip("/")
    if not settings.github_enabled:
        return RedirectResponse(f"{base}/login?error=oauth_disabled", status_code=302)
    if not code or not state:
        return RedirectResponse(f"{base}/login?error=oauth_cancelled", status_code=302)

    redis = get_redis()
    try:
        key = GITHUB_STATE_PREFIX + state
        # GETDEL 是原子的：同一个 state 被重放第二次就取不到，天然一次性。
        if await redis.getdel(key) is None:
            return RedirectResponse(f"{base}/login?error=oauth_state", status_code=302)
    except Exception as exc:  # noqa: BLE001
        log.error("oauth.state_read_failed", error=str(exc))
        return RedirectResponse(f"{base}/login?error=oauth_unavailable", status_code=302)

    try:
        profile, email = await _fetch_github_profile(code)
    except ApiError as exc:
        log.warning("oauth.github_failed", code=exc.code)
        return RedirectResponse(f"{base}/login?error=oauth_failed", status_code=302)
    except Exception as exc:  # noqa: BLE001
        log.error("oauth.github_error", error=str(exc))
        return RedirectResponse(f"{base}/login?error=oauth_failed", status_code=302)

    avatar = profile.get("avatar_url")

    async with SessionLocal() as db:
        user, issued = await auth_service.login_with_github(
            db,
            provider_user_id=str(profile["id"]),
            login=str(profile.get("login") or "github-user"),
            email=email,
            avatar_url=avatar if isinstance(avatar, str) else None,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )

    response = RedirectResponse(f"{base}/", status_code=302)
    _set_session_cookie(response, issued)
    log.info("oauth.github_ok", user_id=str(user.id))
    return response


async def _fetch_github_profile(code: str) -> tuple[dict[str, object], str | None]:
    """三步：换 token → 取用户 → 取邮箱。

    ``user:email`` scope 是必须的：GitHub 用户可以把邮箱设为私有，此时 ``/user``
    返回的 email 是 null，只能走 ``/user/emails`` 找 primary + verified 的那条。
    """
    async with httpx.AsyncClient(timeout=15.0) as client:
        token_response = await client.post(
            "https://github.com/login/oauth/access_token",
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": settings.github_callback_url,
            },
            headers={"Accept": "application/json"},
        )
        token_payload = token_response.json()
        access_token = token_payload.get("access_token")
        if not access_token:
            raise ApiError(
                401,
                "OAUTH_TOKEN_FAILED",
                "GitHub 授权失败",
                details={"error": token_payload.get("error")},
            )

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        user_response = await client.get("https://api.github.com/user", headers=headers)
        if user_response.status_code != 200:
            raise ApiError(502, "OAUTH_PROFILE_FAILED", "读取 GitHub 资料失败")
        profile = user_response.json()

        email = None
        emails_response = await client.get("https://api.github.com/user/emails", headers=headers)
        if emails_response.status_code == 200:
            emails = emails_response.json()
            primary = next(
                (item for item in emails if item.get("primary") and item.get("verified")), None
            )
            fallback = next((item for item in emails if item.get("verified")), None)
            chosen = primary or fallback
            if chosen:
                email = str(chosen["email"]).lower()

        # 平台给的 primary email 优先；没有 verified 邮箱则为 None（由 service 拒绝）。
        return profile, email
