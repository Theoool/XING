"""Normalize tracked-author identities across Douyin and WeChat accounts."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qs, urlsplit

from xing.core.errors import ApiError
from xing.schemas.author import AuthorCreateIn

_DOUYIN_AUTHOR_URL = re.compile(r"douyin\.com/user/([A-Za-z0-9_-]+)")


def _extract_wechat_biz(url: str) -> str | None:
    """从公众号文章链接里取 ``__biz`` —— 它与 mp 后台 appmsg 接口的 ``fakeid`` 同值。"""
    try:
        values = parse_qs(urlsplit(url).query).get("__biz") or []
    except ValueError:
        return None
    if not values:
        return None
    biz = values[0].strip()
    return biz or None


#: 公众号作者尚未解析出 fakeid 时的占位前缀（browser-worker 据此触发 searchbiz / 文章页解析）。
PENDING_AUTHOR_ID_PREFIX = "pending:"
_WECHAT_NAME_PENDING_PREFIX = "pending:wechat:"
_WECHAT_URL_PENDING_PREFIX = "pending:url:"


def _hash_placeholder(prefix: str, seed: str) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]
    return f"{prefix}{digest}"


def _wechat_author_id(platform_author_id: str, url: str, nickname: str) -> str:
    """公众号 author id：显式 fakeid → 文章链接 __biz → 占位（待 worker 解析）。"""
    if platform_author_id and not platform_author_id.startswith(PENDING_AUTHOR_ID_PREFIX):
        return platform_author_id
    if url and "mp.weixin.qq.com" in url:
        biz = _extract_wechat_biz(url)
        if biz is not None:
            return biz
        # 短文章链接 / 不带 __biz 的链接：先存占位，browser-worker 打开文章页解析。
        return _hash_placeholder(_WECHAT_URL_PENDING_PREFIX, url)
    if nickname:
        # 只给名称：browser-worker 调 mp 后台 searchbiz 解析 fakeid + 资料快照。
        return _hash_placeholder(_WECHAT_NAME_PENDING_PREFIX, nickname)
    raise ApiError(
        422,
        "AUTHOR_URL_UNRECOGNIZED",
        "公众号需要文章链接、fakeid 或名称（链接里没有 __biz 时请改用公众号名称添加）",
    )


def resolve_identity(payload: AuthorCreateIn) -> tuple[str, str]:
    """从 ``platform`` + 链接 / id / 名称解析出 (platform, platform_author_id)。

    - 抖音：主页链接 ``douyin.com/user/<sec_uid>`` 或 ``platform_author_id``
    - 公众号：文章链接里的 ``__biz`` → fakeid；无 ``__biz`` 的短链 → ``pending:url:`` 占位；
      只有名称 → ``pending:wechat:`` 占位（worker 用 searchbiz 解析）
    - 未显式给 ``platform``：保持旧行为——有 id 或抖音链接按抖音；mp 链接 / 仅名称按公众号
    """
    platform = payload.platform
    explicit_id = (payload.platform_author_id or "").strip()
    url = (payload.url or "").strip()
    nickname = (payload.nickname or "").strip()

    if platform == "wechat_mp":
        return "wechat_mp", _wechat_author_id(explicit_id, url, nickname)

    if platform == "douyin":
        if explicit_id:
            return "douyin", explicit_id
        match = _DOUYIN_AUTHOR_URL.search(url)
        if match is not None:
            return "douyin", match.group(1)
        raise ApiError(
            422,
            "AUTHOR_URL_UNRECOGNIZED",
            "无法从链接里解析出抖音作者 id（暂不支持按名称添加抖音作者）",
        )

    if explicit_id:
        return "douyin", explicit_id
    if url and "mp.weixin.qq.com" in url:
        return "wechat_mp", _wechat_author_id("", url, nickname)
    if url and "douyin.com" in url:
        match = _DOUYIN_AUTHOR_URL.search(url)
        if match is not None:
            return "douyin", match.group(1)
        raise ApiError(422, "AUTHOR_URL_UNRECOGNIZED", "无法从链接里解析出抖音作者 id")
    if nickname and not url:
        return "wechat_mp", _wechat_author_id("", url, nickname)
    raise ApiError(422, "AUTHOR_URL_UNRECOGNIZED", "无法识别这个链接属于哪个平台")
