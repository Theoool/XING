"""RSS 抓取：条件 GET + SSRF 防护 + 大小上限。

RSS 源是用户填的 URL，所以抓取器和 ``/knowledge/url`` 面对同一种风险：
不能让请求侧把服务器当代理去读内网、云元数据或本机端口。
解析域名后逐个地址检查，并且在重定向后再检查一次最终地址。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

from xing.core.config import settings
from xing.core.errors import NonRetryableError

MAX_FEED_BYTES = 5 * 1024 * 1024


class FeedFetchError(Exception):
    """网络失败。``status_code`` 供 worker 的失败分类器识别 429/5xx。"""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class FetchedFeed:
    content: bytes
    final_url: str
    status_code: int
    etag: str | None
    last_modified: str | None
    not_modified: bool = False


def _host_is_public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        raise FeedFetchError(f"无法解析域名：{host}") from exc
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
            or address.is_unspecified
        ):
            return False
    return True


async def ensure_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise NonRetryableError("RSS 地址只支持 http / https", code="RSS_UNSAFE_URL")
    if not parsed.hostname:
        raise NonRetryableError("RSS 地址缺少主机名", code="RSS_UNSAFE_URL")
    if settings.rss_allow_private_hosts:
        return
    public = await asyncio.to_thread(_host_is_public, parsed.hostname)
    if not public:
        raise NonRetryableError(
            f"不允许抓取内网地址：{parsed.hostname}", code="RSS_UNSAFE_URL"
        )


async def fetch_feed(
    url: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    timeout: float | None = None,
) -> FetchedFeed:
    """抓取 feed，支持 If-None-Match / If-Modified-Since。

    304 不是失败：返回 ``not_modified=True``，调用方只更新成功时间。
    """
    headers = {
        "User-Agent": settings.rss_user_agent,
        "Accept": (
            "application/rss+xml, application/atom+xml, application/xml, "
            "text/xml;q=0.9, */*;q=0.8"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified

    request_timeout = timeout if timeout is not None else settings.rss_fetch_timeout_seconds
    try:
        async with httpx.AsyncClient(
            timeout=request_timeout,
            # 手动跟随重定向：每一跳先验目标地址，避免公网 URL 302 到内网。
            follow_redirects=False,
            headers=headers,
        ) as client:
            current = url
            response: httpx.Response | None = None
            for _ in range(5):
                await ensure_public_url(current)
                response = await client.get(current)
                if response.status_code not in {301, 302, 303, 307, 308}:
                    break
                location = response.headers.get("location")
                if not location:
                    break
                current = urljoin(str(response.url), location)
                await response.aclose()
            else:
                raise FeedFetchError("重定向次数过多")
    except httpx.TimeoutException as exc:
        raise FeedFetchError("抓取超时") from exc
    except httpx.HTTPError as exc:
        raise FeedFetchError(f"抓取失败：{exc}") from exc

    if response is None:
        raise FeedFetchError("没有拿到响应")
    if response.status_code == 304:
        return FetchedFeed(
            content=b"",
            final_url=str(response.url),
            status_code=304,
            etag=response.headers.get("etag") or etag,
            last_modified=response.headers.get("last-modified") or last_modified,
            not_modified=True,
        )

    if response.status_code >= 400:
        raise FeedFetchError(
            f"目标站点返回 {response.status_code}", status_code=response.status_code
        )

    if len(response.content) > MAX_FEED_BYTES:
        raise FeedFetchError(f"feed 超过 {MAX_FEED_BYTES // 1024 // 1024}MB 上限")

    return FetchedFeed(
        content=response.content,
        final_url=str(response.url),
        status_code=response.status_code,
        etag=response.headers.get("etag"),
        last_modified=response.headers.get("last-modified"),
    )


__all__ = ["MAX_FEED_BYTES", "FeedFetchError", "FetchedFeed", "ensure_public_url", "fetch_feed"]

