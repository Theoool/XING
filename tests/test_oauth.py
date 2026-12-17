"""OAuth 登录适配层测试。

只测不依赖外网的判断：授权 URL 的 PKCE/state、state 一次性消费、
token 请求的客户端认证方式、邮箱只取 verified 的那条。
真实 GitHub 回调仍由手工验证（与 test_auth.py 的取舍一致）。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx2
import pytest
from authlib.integrations.httpx_client import AsyncOAuth2Client
from httpx import ASGITransport, AsyncClient

from xing.api.v1.identity import auth as auth_module
from xing.api.v1.identity.auth import _read_state
from xing.cache.redis import get_redis
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.main import app
from xing.schemas.auth import MeOut, UserOut
from xing.services import auth_service, oauth

API = "/api/v1"


@pytest.fixture
async def anon():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as instance:
        yield instance


def _enable_github(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "github_client_id", "test-client")
    monkeypatch.setattr(settings, "github_client_secret", "test-secret")


async def test_authorization_url_contains_state_and_pkce(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_github(monkeypatch)
    provider = oauth.get_provider("github")
    assert provider is not None

    url = await oauth.authorization_url(provider, state="state-123", code_verifier="v" * 43)
    parsed = urlparse(url)
    query = parse_qs(parsed.query)

    assert parsed.netloc == "github.com"
    assert query["state"] == ["state-123"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) == 43
    assert query["client_id"] == ["test-client"]
    assert query["scope"] == ["read:user user:email"]


async def test_fetch_profile_uses_client_secret_post_and_verified_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_github(monkeypatch)
    provider = oauth.get_provider("github")
    assert provider is not None

    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if request.url.path == "/login/oauth/access_token":
            return httpx2.Response(200, json={"access_token": "gh-token", "token_type": "bearer"})
        if request.url.path == "/user":
            return httpx2.Response(
                200,
                json={
                    "id": 42,
                    "login": "octocat",
                    "avatar_url": "https://avatars.example/octocat.png",
                },
            )
        if request.url.path == "/user/emails":
            return httpx2.Response(
                200,
                json=[
                    {"email": "unverified@example.com", "primary": False, "verified": False},
                    {"email": "Private@Example.com", "primary": True, "verified": True},
                ],
            )
        return httpx2.Response(404)

    transport = httpx2.MockTransport(handler)

    def client_for(_: oauth.ProviderConfig) -> AsyncOAuth2Client:
        return AsyncOAuth2Client(
            client_id=provider.client_id,
            client_secret=provider.client_secret,
            redirect_uri=provider.redirect_uri,
            scope=provider.scope,
            token_endpoint_auth_method="client_secret_post",
            code_challenge_method="S256",
            transport=transport,
            timeout=15.0,
        )

    monkeypatch.setattr(oauth, "_client", client_for)
    profile = await oauth.fetch_profile(provider, code="the-code", code_verifier="v" * 43)

    token_request = seen[0]
    body = token_request.content.decode()
    assert "client_id=test-client" in body
    assert "client_secret=test-secret" in body
    assert "code=the-code" in body
    assert f"code_verifier={'v' * 43}" in body
    assert "authorization" not in token_request.headers

    assert profile.provider == "github"
    assert profile.provider_user_id == "42"
    assert profile.login == "octocat"
    assert profile.email == "private@example.com"
    assert profile.avatar_url == "https://avatars.example/octocat.png"


def test_read_state_rejects_missing_or_wrong_provider() -> None:
    assert _read_state(None, "github") is None
    assert _read_state("not-json", "github") is None
    assert _read_state(json.dumps({"provider": "google", "verifier": "v"}), "github") is None
    assert _read_state(json.dumps({"provider": "github"}), "github") is None

    state = _read_state(json.dumps({"provider": "github", "verifier": "v"}), "github")
    assert state is not None
    assert state.verifier == "v"
    assert state.desktop_redirect_uri is None
    assert state.binding_hash is None

    invalid_binding = _read_state(
        json.dumps({"provider": "github", "verifier": "v", "binding_hash": "not-hex"}),
        "github",
    )
    assert invalid_binding is None

    desktop = _read_state(
        json.dumps(
            {
                "provider": "github",
                "verifier": "v",
                "desktop_redirect_uri": "http://127.0.0.1:43821/callback",
            }
        ),
        "github",
    )
    assert desktop is not None
    assert desktop.desktop_redirect_uri == "http://127.0.0.1:43821/callback"

    assert (
        _read_state(
            json.dumps(
                {
                    "provider": "github",
                    "verifier": "v",
                    "desktop_redirect_uri": "http://evil.example/callback",
                }
            ),
            "github",
        )
        is None
    )


def test_loopback_uri_validation() -> None:
    assert oauth.is_loopback_redirect_uri("http://127.0.0.1:43821/callback")
    assert not oauth.is_loopback_redirect_uri("http://localhost:43821/callback")
    assert not oauth.is_loopback_redirect_uri("https://127.0.0.1:43821/callback")
    assert not oauth.is_loopback_redirect_uri("http://127.0.0.1:43821/other")
    assert not oauth.is_loopback_redirect_uri("http://127.0.0.1:43821/callback?x=1")
    assert not oauth.is_loopback_redirect_uri("http://127.0.0.1/callback")


async def test_start_stores_state_and_callback_consumes_it_once(
    anon: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_github(monkeypatch)

    started = await anon.get(f"{API}/auth/oauth/github/start")
    assert started.status_code == 302
    location = started.headers["location"]
    assert location.startswith("https://github.com/login/oauth/authorize?")
    state = parse_qs(urlparse(location).query)["state"][0]

    redis = get_redis()
    key = f"oauth:github:state:{state}"
    raw = await redis.get(key)
    assert raw is not None
    saved = json.loads(raw)
    assert saved["provider"] == "github"
    assert len(saved["verifier"]) >= 43

    async def failing_fetch(*args: object, **kwargs: object) -> oauth.OAuthProfile:
        raise ApiError(401, "OAUTH_TOKEN_FAILED", "test")

    monkeypatch.setattr(oauth, "fetch_profile", failing_fetch)

    first = await anon.get(f"{API}/auth/oauth/github/callback?code=c&state={state}")
    assert first.status_code == 302
    assert first.headers["location"].endswith("/login?error=oauth_failed")
    assert await redis.get(key) is None

    replayed = await anon.get(f"{API}/auth/oauth/github/callback?code=c&state={state}")
    assert replayed.status_code == 302
    assert replayed.headers["location"].endswith("/login?error=oauth_state")


async def test_oauth_state_is_bound_to_starting_browser(
    anon: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_github(monkeypatch)
    started = await anon.get(f"{API}/auth/oauth/github/start")
    assert started.status_code == 302
    state = parse_qs(urlparse(started.headers["location"]).query)["state"][0]
    assert auth_module.OAUTH_BINDING_COOKIE in started.cookies
    binding_cookie = started.headers.get("set-cookie", "")
    assert "HttpOnly" in binding_cookie
    assert "SameSite=lax" in binding_cookie
    assert f"Path={auth_module.OAUTH_BINDING_PATH}" in binding_cookie

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as victim:
        response = await victim.get(
            f"{API}/auth/oauth/github/callback?code=attacker-code&state={state}"
        )
    assert response.status_code == 302
    assert response.headers["location"].endswith("/login?error=oauth_state")
    assert settings.session_cookie_name not in response.cookies


async def test_unknown_provider_is_404(anon: AsyncClient) -> None:
    response = await anon.get(f"{API}/auth/oauth/unknown/start")
    assert response.status_code == 404
    assert response.json()["code"] == "OAUTH_DISABLED"


async def test_desktop_start_rejects_non_loopback(
    anon: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_github(monkeypatch)

    response = await anon.post(
        f"{API}/auth/oauth/github/desktop/start",
        json={"redirect_uri": "http://evil.example/callback"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REDIRECT_URI"


async def test_desktop_ticket_is_relayed_and_exchanged_once(
    anon: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_github(monkeypatch)
    redis = get_redis()
    loopback = "http://127.0.0.1:43821/callback"

    started = await anon.post(
        f"{API}/auth/oauth/github/desktop/start",
        json={"redirect_uri": loopback},
    )
    assert started.status_code == 200, started.text
    authorize_url = started.json()["authorize_url"]
    state = parse_qs(urlparse(authorize_url).query)["state"][0]

    raw_state = await redis.get(f"oauth:github:state:{state}")
    assert raw_state is not None
    assert json.loads(raw_state)["desktop_redirect_uri"] == loopback

    relayed = await anon.get(f"{API}/auth/oauth/github/callback?code=the-code&state={state}")
    assert relayed.status_code == 302
    location = relayed.headers["location"]
    assert location.startswith(loopback + "?")
    ticket = parse_qs(urlparse(location).query)["ticket"][0]
    assert "set-cookie" not in relayed.headers
    assert await redis.get(f"oauth:github:state:{state}") is None

    monkeypatch.setattr(
        oauth,
        "fetch_profile",
        lambda *args, **kwargs: _profile(),
    )
    monkeypatch.setattr(auth_service, "login_with_oauth", _fake_login)
    monkeypatch.setattr(auth_module, "_build_me", _fake_me)

    exchanged = await anon.post(
        f"{API}/auth/oauth/github/desktop/exchange", json={"ticket": ticket}
    )
    assert exchanged.status_code == 200, exchanged.text
    assert settings.session_cookie_name in exchanged.headers.get("set-cookie", "")
    assert exchanged.json()["user"]["email"] == "desktop@example.com"

    replayed = await anon.post(f"{API}/auth/oauth/github/desktop/exchange", json={"ticket": ticket})
    assert replayed.status_code == 400
    assert replayed.json()["code"] == "OAUTH_STATE"


async def _profile() -> oauth.OAuthProfile:
    return oauth.OAuthProfile(
        provider="github",
        provider_user_id="42",
        login="octocat",
        email="desktop@example.com",
        avatar_url=None,
    )


async def _fake_login(*args: object, **kwargs: object):
    return SimpleNamespace(id=uuid4()), auth_service.IssuedSession(
        token="desktop-session-token",
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


async def _fake_me(*args: object, **kwargs: object) -> MeOut:
    now = datetime.now(UTC)
    return MeOut(
        user=UserOut(
            id=uuid4(),
            email="desktop@example.com",
            display_name="octocat",
            avatar_url=None,
            email_verified_at=now,
            status="ACTIVE",
            created_at=now,
        ),
        workspaces=[],
    )


async def test_desktop_cancel_relays_error_to_loopback(
    anon: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_github(monkeypatch)
    loopback = "http://127.0.0.1:43822/callback"

    started = await anon.post(
        f"{API}/auth/oauth/github/desktop/start",
        json={"redirect_uri": loopback},
    )
    assert started.status_code == 200
    state = parse_qs(urlparse(started.json()["authorize_url"]).query)["state"][0]

    cancelled = await anon.get(
        f"{API}/auth/oauth/github/callback?state={state}&error=access_denied"
    )
    assert cancelled.status_code == 302
    parsed = urlparse(cancelled.headers["location"])
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == loopback
    assert parse_qs(parsed.query)["error"] == ["access_denied"]
