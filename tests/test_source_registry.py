"""爆款源能力表（``xing.sources.registry``）与 author-sync settings 的契约测试。"""

from __future__ import annotations

from typing import get_args

from xing.core.config import settings
from xing.schemas.author import AuthorPlatform
from xing.sources import registry
from xing.sources.registry import (
    METRIC_KEYS,
    SOURCE_CAPABILITIES,
    get_capability,
    list_capabilities,
)


def test_registry_covers_exactly_the_schema_platforms() -> None:
    """能力表的平台名必须与 ``AuthorPlatform`` 字面量一一对应。"""
    assert set(SOURCE_CAPABILITIES) == set(get_args(AuthorPlatform))


def test_douyin_capability_matches_measured_behaviour() -> None:
    cap = get_capability("douyin")
    assert cap is not None
    assert cap.transport == "browser"
    assert cap.requires_login is True
    assert cap.supports_author_works is True
    assert cap.supports_media is True
    assert cap.metric_keys == ("likes", "comments", "shares", "saves")
    assert set(cap.metric_keys) <= set(METRIC_KEYS)


def test_every_capability_only_claims_known_metric_keys() -> None:
    for cap in list_capabilities():
        assert set(cap.metric_keys) <= set(METRIC_KEYS), cap.platform
        assert cap.default_interval_seconds >= cap.min_interval_seconds
        assert cap.min_interval_seconds >= settings.author_sync_min_interval_seconds
        assert 1 <= cap.max_pages_per_sync <= settings.author_sync_max_pages


def test_unknown_platform_has_no_capability() -> None:
    assert get_capability("bilibili") is None  # Phase 3 才登记
    assert [cap.platform for cap in list_capabilities()] == list(SOURCE_CAPABILITIES)
    # 能力表是只读的：改一个 entry 不会影响原表
    assert isinstance(registry.SOURCE_CAPABILITIES["douyin"], registry.SourceCapability)


def test_author_sync_settings_default_to_off() -> None:
    assert settings.author_sync_enabled is False
    assert settings.author_sync_batch_size == 10
    assert settings.author_sync_default_interval_seconds == 21600
    assert settings.author_sync_min_interval_seconds == 900
    assert settings.author_sync_max_pages == 10
    assert settings.author_sync_page_size == 20
    assert settings.author_sync_lease_seconds == 300