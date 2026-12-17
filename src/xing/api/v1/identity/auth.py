"""认证接口。

路径都在 ``/auth`` 下，不挂工作区前缀 —— 登录发生在此之前，此时还没有租户。
唯一需要租户的是邀请接受（``/workspaces/{id}/invites/...``），放在 members 路由里。

## Cookie 与 Bearer 同时支持

浏览器拿 Cookie（HttpOnly，JS 读不到），移动端/小程序拿 Bearer。同一个 token，
两种携带方式。Cookie 的 ``max_age`` 与会话表里的 ``expires_at`` 保持一致，
否则会出现「浏览器还留着 cookie，服务端已经过期」的半死状态。
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode
from uuid import UUID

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
    OAuthDesktopExchangeRequest,
    OAuthDesktopStartOut,
    OAuthDesktopStartRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SessionOut,
    UpdateProfileRequest,
    UserOut,
    VerifyEmailRequest,
    WorkspaceMembership,
)
from xing.services import auth_service, oauth

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

#: 每个 provider 独立命名空间；state 里同时存 PKCE verifier。
OAUTH_STATE_PREFIX = "oauth:"
OAUTH_STATE_TTL = 600
OAUTH_BINDING_COOKIE = "xing_oauth_binding"
OAUTH_BINDING_PATH = "/api/v1/auth/oauth"

#: 桌面端回调后，后端把 code + verifier 换成 60 秒一次性票据。
DESKTOP_TICKET_PREFIX = "oauth:desktop:ticket:"
DESKTOP_TICKET_TTL = 60


@dataclass(frozen=True, slots=True)
class OAuthState:
    verifier: str
    #: 浏览器流程必须带上：只存 hash，原始随机值在 HttpOnly Cookie 里。
    binding_hash: str | None = None
    #: 只有桌面端流程才有；值是已校验的 127.0.0.1 回环地址。
    desktop_redirect_uri: str | None = None


# ---------------------------------------------------------------- 辅助


def _parse_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """解析直连地址或 XFF 单跳；兼容 ``[v6]:port`` 与 ``v4:port``。"""
    value = raw.strip().strip('"')
    if not value:
        return None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        value = value[1:end]
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        # XFF 中少数代理会附端口；只有「一个冒号」时才按 v4:port 尝试，避免误拆 v6。
        if value.count(":") != 1:
            return None
        host, port = value.rsplit(":", 1)
        if not port.isdigit():
            return None
        try:
            parsed = ipaddress.ip_address(host)
        except ValueError:
            return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def client_ip(request: Request) -> str | None:
    """返回用于限流的客户端 IP。

    ``X-Forwarded-For`` 只有在 TCP 直连对端属于 ``TRUSTED_PROXY_CIDRS`` 时才
    可信。解析时从右向左跳过可信代理，取最右侧的不可信跳；绝不直接采用
    客户端可控制的左起第一段。直连部署默认没有可信代理，因此任何伪造的
    XFF 都会被忽略。
    """
    peer_raw = request.client.host if request.client else ""
    peer = _parse_ip(peer_raw)
    if peer is None:
        return peer_raw[:64] or None

    networks = settings.trusted_proxy_networks
    if not networks or not any(peer in network for network in networks):
        return str(peer)

    hops: list[str] = []
    for header in request.headers.getlist("x-forwarded-for"):
        hops.extend(header.split(","))
    for raw in reversed(hops):
        hop = _parse_ip(raw)
        if hop is None:
            continue
        if not any(hop in network for network in networks):
            return str(hop)
    return str(peer)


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


def _oauth_binding_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _set_oauth_binding_cookie(response: Response, binding: str) -> None:
    response.set_cookie(
        key=OAUTH_BINDING_COOKIE,
        value=binding,
        max_age=OAUTH_STATE_TTL,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path=OAUTH_BINDING_PATH,
    )


def _clear_oauth_binding_cookie(response: Response) -> None:
    response.delete_cookie(
        key=OAUTH_BINDING_COOKIE,
        path=OAUTH_BINDING_PATH,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )


def _oauth_callback_redirect(url: str, *, clear_binding: bool = True) -> RedirectResponse:
    response = RedirectResponse(url, status_code=302)
    if clear_binding:
        _clear_oauth_binding_cookie(response)
    return response


def _oauth_binding_matches(request: Request, expected_hash: str | None) -> bool:
    # 桌面流程没有浏览器绑定 Cookie；它的安全边界是 127.0.0.1 回环监听 + 一次性票据。
    if expected_hash is None:
        return True
    binding = request.cookies.get(OAUTH_BINDING_COOKIE)
    if not binding:
        return False
    return secrets.compare_digest(_oauth_binding_hash(binding), expected_hash)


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


@router.post("/sessions/revoke-all", status_code=204, summary="退出其他所有设备")
async def revoke_all_sessions(user: CurrentUser, session_id: CurrentSessionId) -> Response:
    """撤销除当前设备外的全部会话，当前窗口保持登录。"""
    async with SessionLocal() as db:
        await auth_service.revoke_all(db, user_id=user.id, keep_session_id=session_id)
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
    return AuthProvidersOut(password=True, github=oauth.is_enabled("github"))


@router.get("/oauth/{provider}/start", summary="跳转第三方授权")
async def oauth_start(provider: str) -> RedirectResponse:
    config = oauth.get_provider(provider)
    if config is None:
        raise ApiError(404, "OAUTH_DISABLED", "未配置该登录方式")

    state = secrets.token_urlsafe(24)
    # GitHub 的 code_verifier 要求 43-128 字符；token_urlsafe(32) 正好 43 个。
    # PKCE 的 verifier 必须和 state 一起存，回调时才能完成换取。
    verifier = secrets.token_urlsafe(32)
    binding = secrets.token_urlsafe(32)
    payload = json.dumps(
        {
            "provider": provider,
            "verifier": verifier,
            "binding_hash": _oauth_binding_hash(binding),
        }
    )
    try:
        await get_redis().setex(_oauth_state_key(provider, state), OAUTH_STATE_TTL, payload)
    except Exception as exc:  # noqa: BLE001 - Redis 不可用时给出明确错误
        log.error("oauth.state_store_failed", provider=provider, error=str(exc))
        raise ApiError(503, "OAUTH_UNAVAILABLE", "登录服务暂时不可用") from exc

    url = await oauth.authorization_url(config, state=state, code_verifier=verifier)
    response = RedirectResponse(url, status_code=302)
    _set_oauth_binding_cookie(response, binding)
    return response


@router.post(
    "/oauth/{provider}/desktop/start",
    response_model=OAuthDesktopStartOut,
    summary="桌面端发起第三方授权",
)
async def oauth_desktop_start(
    payload: OAuthDesktopStartRequest, provider: str
) -> OAuthDesktopStartOut:
    """生成授权 URL，并把桌面端回环地址记进 state。

    GitHub 只登记了网页回调地址，所以这里仍然走网页回调；后端在回调里
    再把 code 封成一次性 ticket，302 到桌面端的 127.0.0.1 回环地址。
    """
    config = oauth.get_provider(provider)
    if config is None:
        raise ApiError(404, "OAUTH_DISABLED", "未配置该登录方式")
    if not oauth.is_loopback_redirect_uri(payload.redirect_uri):
        raise ApiError(
            400,
            "INVALID_REDIRECT_URI",
            "桌面端回调地址必须是 http://127.0.0.1:<端口>/callback",
        )

    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(32)
    state_payload = json.dumps(
        {
            "provider": provider,
            "verifier": verifier,
            "desktop_redirect_uri": payload.redirect_uri,
        }
    )
    try:
        await get_redis().setex(_oauth_state_key(provider, state), OAUTH_STATE_TTL, state_payload)
    except Exception as exc:  # noqa: BLE001 - Redis 不可用时给出明确错误
        log.error("oauth.state_store_failed", provider=provider, error=str(exc))
        raise ApiError(503, "OAUTH_UNAVAILABLE", "登录服务暂时不可用") from exc

    url = await oauth.authorization_url(config, state=state, code_verifier=verifier)
    return OAuthDesktopStartOut(authorize_url=url)


@router.get("/oauth/{provider}/callback", summary="第三方登录回调")
async def oauth_callback(
    request: Request, provider: str, code: str = "", state: str = ""
) -> RedirectResponse:
    """换取 token、归并账号、建会话，最后 302 回前端。

    失败也 302 回登录页并带 ``error``，而不是抛 JSON —— 这是浏览器主导航，
    直接展示一坨 problem+json 对用户没有意义。
    """
    base = settings.app_public_base_url.rstrip("/")
    config = oauth.get_provider(provider)
    if config is None:
        return _oauth_callback_redirect(f"{base}/login?error=oauth_disabled")
    if not state:
        return _oauth_callback_redirect(f"{base}/login?error=oauth_cancelled")

    redis = get_redis()
    if not code:
        # 用户在 GitHub 点了取消：如果这是桌面流程，要把错误送回回环地址，
        # 否则 Electron 会一直等到 5 分钟超时。
        try:
            raw = await redis.getdel(_oauth_state_key(provider, state))
        except Exception as exc:  # noqa: BLE001
            log.error("oauth.state_read_failed", provider=provider, error=str(exc))
            return _oauth_callback_redirect(f"{base}/login?error=oauth_unavailable")
        saved = _read_state(raw, provider)
        if saved and saved.desktop_redirect_uri:
            return _oauth_callback_redirect(
                f"{saved.desktop_redirect_uri}?{urlencode({'error': 'access_denied'})}",
                clear_binding=False,
            )
        return _oauth_callback_redirect(f"{base}/login?error=oauth_cancelled")

    try:
        # GETDEL 是原子的：同一个 state 被重放第二次就取不到，天然一次性。
        raw = await redis.getdel(_oauth_state_key(provider, state))
    except Exception as exc:  # noqa: BLE001
        log.error("oauth.state_read_failed", provider=provider, error=str(exc))
        return _oauth_callback_redirect(f"{base}/login?error=oauth_unavailable")

    saved = _read_state(raw, provider)
    if saved is None or not _oauth_binding_matches(request, saved.binding_hash):
        return _oauth_callback_redirect(f"{base}/login?error=oauth_state")

    # 桌面端流程：不在这里种 Cookie（浏览器 origin 不是桌面应用），
    # 而是把 code + verifier 封成 60 秒一次性票据，302 到本机回环地址。
    if saved.desktop_redirect_uri:
        ticket = secrets.token_urlsafe(32)
        ticket_payload = json.dumps(
            {"provider": provider, "code": code, "verifier": saved.verifier}
        )
        try:
            await redis.setex(_desktop_ticket_key(ticket), DESKTOP_TICKET_TTL, ticket_payload)
        except Exception as exc:  # noqa: BLE001
            log.error("oauth.ticket_store_failed", provider=provider, error=str(exc))
            return _oauth_callback_redirect(
                f"{saved.desktop_redirect_uri}?{urlencode({'error': 'oauth_unavailable'})}",
                clear_binding=False,
            )
        return _oauth_callback_redirect(
            f"{saved.desktop_redirect_uri}?{urlencode({'ticket': ticket})}",
            clear_binding=False,
        )

    try:
        profile = await oauth.fetch_profile(config, code=code, code_verifier=saved.verifier)
    except ApiError as exc:
        log.warning("oauth.profile_failed", provider=provider, code=exc.code)
        return _oauth_callback_redirect(f"{base}/login?error=oauth_failed")
    except Exception as exc:  # noqa: BLE001
        log.error("oauth.callback_error", provider=provider, error=str(exc))
        return _oauth_callback_redirect(f"{base}/login?error=oauth_failed")

    async with SessionLocal() as db:
        user, issued = await auth_service.login_with_oauth(
            db,
            provider=profile.provider,
            provider_user_id=profile.provider_user_id,
            login=profile.login,
            email=profile.email,
            avatar_url=profile.avatar_url,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )

    response = RedirectResponse(f"{base}/", status_code=302)
    _clear_oauth_binding_cookie(response)
    _set_session_cookie(response, issued)
    log.info("oauth.login_ok", provider=provider, user_id=str(user.id))
    return response


@router.post(
    "/oauth/{provider}/desktop/exchange",
    response_model=MeOut,
    summary="桌面端用一次性票据换取会话",
)
async def oauth_desktop_exchange(
    payload: OAuthDesktopExchangeRequest,
    provider: str,
    request: Request,
    response: Response,
) -> MeOut:
    """消费 ticket、换 token、建会话。

    请求必须经过桌面端的本地代理，否则 Set-Cookie 会落在 API 域，
    Electron 窗口的 127.0.0.1:<随机端口> origin 收不到。
    """
    config = oauth.get_provider(provider)
    if config is None:
        raise ApiError(404, "OAUTH_DISABLED", "未配置该登录方式")

    redis = get_redis()
    try:
        raw = await redis.getdel(_desktop_ticket_key(payload.ticket))
    except Exception as exc:  # noqa: BLE001
        log.error("oauth.ticket_read_failed", provider=provider, error=str(exc))
        raise ApiError(503, "OAUTH_UNAVAILABLE", "登录服务暂时不可用") from exc
    if raw is None:
        raise ApiError(400, "OAUTH_STATE", "登录票据已过期，请重新登录")

    try:
        saved = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ApiError(400, "OAUTH_STATE", "登录票据无效，请重新登录") from exc
    if not isinstance(saved, dict) or saved.get("provider") != provider:
        raise ApiError(400, "OAUTH_STATE", "登录票据无效，请重新登录")

    code = saved.get("code")
    verifier = saved.get("verifier")
    if not isinstance(code, str) or not code or not isinstance(verifier, str) or not verifier:
        raise ApiError(400, "OAUTH_STATE", "登录票据无效，请重新登录")

    profile = await oauth.fetch_profile(config, code=code, code_verifier=verifier)
    async with SessionLocal() as db:
        user, issued = await auth_service.login_with_oauth(
            db,
            provider=profile.provider,
            provider_user_id=profile.provider_user_id,
            login=profile.login,
            email=profile.email,
            avatar_url=profile.avatar_url,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        me = await _build_me(db, user)

    _set_session_cookie(response, issued)
    log.info("oauth.desktop_login_ok", provider=provider, user_id=str(user.id))
    return me


def _oauth_state_key(provider: str, state: str) -> str:
    return f"{OAUTH_STATE_PREFIX}{provider}:state:{state}"


def _desktop_ticket_key(ticket: str) -> str:
    return f"{DESKTOP_TICKET_PREFIX}{ticket}"


def _read_state(raw: bytes | str | None, provider: str) -> OAuthState | None:
    """校验 Redis 里的 state 载荷，返回 PKCE verifier 与可选的桌面回环地址。"""
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="strict")
    try:
        saved = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(saved, dict) or saved.get("provider") != provider:
        return None
    verifier = saved.get("verifier")
    if not isinstance(verifier, str) or not verifier:
        return None
    binding_hash = saved.get("binding_hash")
    if binding_hash is not None and (
        not isinstance(binding_hash, str)
        or len(binding_hash) != 64
        or any(ch not in "0123456789abcdef" for ch in binding_hash)
    ):
        return None
    desktop = saved.get("desktop_redirect_uri")
    if desktop is not None and (
        not isinstance(desktop, str) or not oauth.is_loopback_redirect_uri(desktop)
        or binding_hash is not None
    ):
        return None
    return OAuthState(
        verifier=verifier,
        binding_hash=binding_hash,
        desktop_redirect_uri=desktop,
    )
