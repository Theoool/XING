"""爆款源能力表（source capability registry）。

每个可追踪平台一条 :class:`SourceCapability`：采集通道、能力开关、通用指标键、
默认同步节奏与登录要求。它回答的是「这个平台现在支持什么」——跟着代码走
版本控制（adapter 实现了才有这一行），不是 workspace 级配置。

新增平台 = 写一个 adapter + 在这里加一行；领域层 / UI / 调度不改。
契约见 ``docs/architecture/AUTHOR_TRACKING_PLAN.md`` §2–§3。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Transport = Literal["browser", "http"]

#: 通用指标键。adapter 负责把平台字段映射过来
#: （如抖音 ``digg_count`` → ``likes``）；快照只存这些键。
METRIC_KEYS: tuple[str, ...] = ("likes", "comments", "shares", "saves", "views")


@dataclass(frozen=True, slots=True)
class SourceCapability:
    """一个平台的采集能力声明（结构契约，见 AUTHOR_TRACKING_PLAN §2）。"""

    platform: str
    label: str
    #: browser = 本机 browser-worker（登录态 Chrome）；http = 服务端 worker
    transport: Transport
    supports_author_works: bool
    supports_media: bool
    #: 该平台能给出的通用指标键（子集 of METRIC_KEYS；空 = 没有可用指标）
    metric_keys: tuple[str, ...]
    requires_login: bool
    #: 新追踪作者时的默认间隔（秒）；实际生效还要过全局下限/上限
    default_interval_seconds: int
    min_interval_seconds: int = 900
    #: 单次 backfill 的最大页数（每页 author_sync_page_size 条）
    max_pages_per_sync: int = 1
    note: str = ""
    #: 能否采集该平台作品下的评论正文（默认 false）。
    supports_comments: bool = False


SOURCE_CAPABILITIES: dict[str, SourceCapability] = {
    "douyin": SourceCapability(
        platform="douyin",
        label="抖音",
        transport="browser",
        supports_author_works=True,
        supports_media=True,
        supports_comments=True,
        metric_keys=("likes", "comments", "shares", "saves"),
        requires_login=True,
        default_interval_seconds=21600,
        min_interval_seconds=900,
        max_pages_per_sync=10,
        note=(
            "游客只返回作者作品首页 20 条（guest_fallback）；翻页需要登录态。"
            "评论正文：截 /aweme/v1/web/comment/list/ 响应，只取默认排序前几页。"
        ),
    ),
    "wechat_mp": SourceCapability(
        platform="wechat_mp",
        label="微信公众号",
        transport="browser",
        supports_author_works=True,
        supports_media=False,
        metric_keys=(),
        requires_login=True,
        default_interval_seconds=21600,
        min_interval_seconds=900,
        max_pages_per_sync=10,
        note=(
            "Phase 2：mp 后台 searchbiz（按名称搜号）→ appmsg list_ex；"
            "需公众号管理员登录；阅读数不可得。"
        ),
    ),
}


def get_capability(platform: str) -> SourceCapability | None:
    """按平台取能力声明；未登记的平台返回 None。"""
    return SOURCE_CAPABILITIES.get(platform)


def list_capabilities() -> list[SourceCapability]:
    """全部已登记平台（字典插入顺序，稳定）。"""
    return list(SOURCE_CAPABILITIES.values())


__all__ = [
    "METRIC_KEYS",
    "SOURCE_CAPABILITIES",
    "SourceCapability",
    "Transport",
    "get_capability",
    "list_capabilities",
]