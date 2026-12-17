"""生产配置与可信代理的启动期校验。"""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError
from starlette.requests import Request

from xing.api.v1.identity.auth import client_ip
from xing.core import model_secrets
from xing.core.config import Settings, settings
from xing.services.lead_service import resolve_window_hours

_SAFE_PRODUCTION = {
    "app_env": "production",
    "app_debug": False,
    "session_cookie_secure": True,
    "cors_origins": "https://app.example.com",
    "app_secret_key": "prod-secret-value-with-at-least-32-bytes-1234",
}


def _settings(**overrides: object) -> Settings:
    values = {**_SAFE_PRODUCTION, **overrides}
    return Settings(_env_file=None, **values)


def test_valid_production_settings_are_accepted() -> None:
    value = _settings()
    assert value.is_production
    assert value.cors_origin_list == ["https://app.example.com"]


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"app_debug": True}, "APP_DEBUG"),
        ({"session_cookie_secure": False}, "SESSION_COOKIE_SECURE"),
        ({"cors_origins": "*"}, "CORS_ORIGINS"),
        ({"app_secret_key": "dev-only-change-me"}, "APP_SECRET_KEY"),
        ({"app_secret_key": "too-short"}, "APP_SECRET_KEY"),
    ],
)
def test_insecure_production_defaults_fail_at_load_time(
    overrides: dict[str, object], needle: str
) -> None:
    with pytest.raises(ValidationError) as exc:
        _settings(**overrides)
    assert needle in str(exc.value)


def test_invalid_trusted_proxy_cidr_fails_at_load_time() -> None:
    with pytest.raises(ValidationError) as exc:
        _settings(trusted_proxy_cidrs="10.0.0.0/8,not-a-cidr")
    assert "TRUSTED_PROXY_CIDRS" in str(exc.value)


def _request(peer: str, forwarded: str | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if forwarded is not None:
        headers.append((b"x-forwarded-for", forwarded.encode()))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
            "client": (peer, 12345),
            "scheme": "http",
            "server": ("test", 80),
            "query_string": b"",
        }
    )


def test_untrusted_direct_peer_cannot_spoof_forwarded_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "")
    assert client_ip(_request("203.0.113.10", "198.51.100.9")) == "203.0.113.10"


def test_trusted_proxy_uses_rightmost_untrusted_hop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "127.0.0.1/32,10.0.0.0/8")
    # 左端是客户端伪造值；代理链右侧才是真实来源。
    request = _request("127.0.0.1", "198.51.100.1, 203.0.113.7, 10.0.0.2")
    assert client_ip(request) == "203.0.113.7"


def test_untrusted_peer_is_never_replaced_by_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "10.0.0.0/8")
    assert client_ip(_request("203.0.113.10", "10.0.0.2, 198.51.100.9")) == "203.0.113.10"


def test_app_secret_key_is_used_for_model_credential_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "model_credential_key", "")
    monkeypatch.setattr(settings, "app_secret_key", SecretStr("A" * 32))
    first = model_secrets._master_key()
    monkeypatch.setattr(settings, "app_secret_key", SecretStr("B" * 32))
    second = model_secrets._master_key()
    assert len(first) == 32
    assert first != second


def test_lead_window_defaults_are_owned_by_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "lead_hot_window_hours", 48)
    monkeypatch.setattr(settings, "lead_match_window_hours", 168)
    assert resolve_window_hours("hot") == 48
    assert resolve_window_hours("match") == 168
    assert resolve_window_hours("match", 24) == 24
