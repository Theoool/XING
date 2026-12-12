"""OAuth 2.0 第三方登录适配层。

只负责上游握手：生成授权 URL、换 token、拉用户资料。登录成功后仍由
``auth_service`` 签发服务端会话（``user_sessions`` + HttpOnly Cookie），
不引入 JWT，也不改变现有前端协议。

目前只注册 GitHub。新增 provider 时在 ``get_provider`` 里加一条配置，
并在 ``fetch_profile`` 里补对应的资料映射即可；state / PKCE / Redis
一次性校验是共用的。
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from authlib.integrations.base_client import OAuthError
from authlib.integrations.httpx_client import AsyncOAuth2Client

from xing.core.config import settings
from xing.core.errors import ApiError


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    name: str
    client_id: str
    client_secret: str
    authorize_url: str
    token_url: str
    userinfo_url: str
    emails_url: str | None
    scope: str
    redirect_uri: str
    token_endpoint_auth_method: str = "client_secret_basic"


@dataclass(frozen=True, slots=True)
class OAuthProfile:
    provider: str
    provider_user_id: str
    login: str
    email: str | None
    avatar_url: str | None


def get_provider(name: str) -> ProviderConfig | None:
    """按名字取 provider 配置；未配置时返回 None（登录页据此隐藏入口）。"""
    if name == "github" and settings.github_enabled:
        return ProviderConfig(
            name="github",
            client_id=settings.github_client_id,
            client_secret=settings.github_client_secret,
            authorize_url="https://github.com/login/oauth/authorize",
            token_url="https://github.com/login/oauth/access_token",
            userinfo_url="https://api.github.com/user",
            emails_url="https://api.github.com/user/emails",
            scope="read:user user:email",
            redirect_uri=settings.github_callback_url,
            # GitHub 只接受 client_secret_post，不支持 HTTP Basic。
            token_endpoint_auth_method="client_secret_post",
        )
    return None


def is_enabled(name: str) -> bool:
    return get_provider(name) is not None


def is_loopback_redirect_uri(value: str) -> bool:
    """桌面端回调只允许 ``http://127.0.0.1:<port>/callback``。

    不接收 ``localhost``（RFC 8252 建议用字面量回环地址）、查询串或片段，
    避免把票据重定向到不可控的位置。
    """
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "http"
        and parsed.hostname == "127.0.0.1"
        and parsed.username is None
        and parsed.password is None
        and parsed.path == "/callback"
        and not parsed.query
        and not parsed.fragment
        and port is not None
        and 1 <= port <= 65535
    )


def _client(provider: ProviderConfig) -> AsyncOAuth2Client:
    return AsyncOAuth2Client(
        client_id=provider.client_id,
        client_secret=provider.client_secret,
        redirect_uri=provider.redirect_uri,
        scope=provider.scope,
        token_endpoint_auth_method=provider.token_endpoint_auth_method,
        code_challenge_method="S256",
        timeout=15.0,
    )


async def authorization_url(provider: ProviderConfig, *, state: str, code_verifier: str) -> str:
    """生成带 state 与 PKCE 的授权地址。code_verifier 由调用方存入 Redis。"""
    async with _client(provider) as client:
        url, _ = client.create_authorization_url(
            provider.authorize_url,
            state=state,
            code_verifier=code_verifier,
        )
    return url


async def fetch_profile(provider: ProviderConfig, *, code: str, code_verifier: str) -> OAuthProfile:
    """换 token 并读取用户资料。只有通过平台验证的邮箱才会返回。"""
    async with _client(provider) as client:
        try:
            token = await client.fetch_token(
                provider.token_url,
                code=code,
                code_verifier=code_verifier,
                # GitHub 默认返回 form-encoded，显式要 JSON。
                headers={"Accept": "application/json"},
            )
        except OAuthError as exc:
            raise ApiError(
                401,
                "OAUTH_TOKEN_FAILED",
                f"{provider.name} 授权失败",
                details={"error": getattr(exc, "error", None)},
            ) from exc

        if not token.get("access_token"):
            raise ApiError(401, "OAUTH_TOKEN_FAILED", f"{provider.name} 授权失败")

        if provider.name == "github":
            return await _fetch_github_profile(client, provider)

    raise ApiError(404, "OAUTH_DISABLED", "不支持的登录方式")


async def _fetch_github_profile(
    client: AsyncOAuth2Client,
    provider: ProviderConfig,
) -> OAuthProfile:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    response = await client.get(provider.userinfo_url, headers=headers)
    if response.status_code != 200:
        raise ApiError(502, "OAUTH_PROFILE_FAILED", "读取 GitHub 资料失败")
    profile = response.json()

    raw_id = profile.get("id")
    if raw_id is None:
        raise ApiError(502, "OAUTH_PROFILE_FAILED", "GitHub 返回的资料缺少用户 ID")

    email: str | None = None
    if provider.emails_url:
        emails_response = await client.get(provider.emails_url, headers=headers)
        if emails_response.status_code == 200:
            emails = emails_response.json()
            if isinstance(emails, list):
                primary = next(
                    (item for item in emails if item.get("primary") and item.get("verified")),
                    None,
                )
                fallback = next((item for item in emails if item.get("verified")), None)
                chosen = primary or fallback
                if chosen:
                    email = str(chosen["email"]).lower()

    avatar = profile.get("avatar_url")
    return OAuthProfile(
        provider=provider.name,
        provider_user_id=str(raw_id),
        login=str(profile.get("login") or "github-user"),
        email=email,
        avatar_url=avatar if isinstance(avatar, str) else None,
    )
