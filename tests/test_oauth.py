"""OAuth 登录适配层测试。

只测不依赖外网的判断：授权 URL 的 PKCE/state、state 一次性消费、
token 请求的客户端认证方式、邮箱只取 verified 的那条。
真实 GitHub 回调仍由手工验证（与 test_auth.py 的取舍一致）。
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from authlib.integrations.httpx_client import AsyncOAuth2Client
from httpx import ASGITransport, AsyncClient

from xing.api.v1.auth import _read_state
from xing.cache.redis import get_redis
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.main import app
from xing.services import oauth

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
    assert _read_state(json.dumps({"provider": "github", "verifier": "v"}), "github") == "v"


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


async def test_unknown_provider_is_404(anon: AsyncClient) -> None:
    response = await anon.get(f"{API}/auth/oauth/unknown/start")
    assert response.status_code == 404
    assert response.json()["code"] == "OAUTH_DISABLED"
