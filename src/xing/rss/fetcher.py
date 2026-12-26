"""RSS 抓取：条件 GET + SSRF 防护 + 大小上限。

RSS 源是用户填的 URL，所以抓取器和 ``/knowledge/url`` 面对同一种风险：
不能让请求侧把服务器当代理去读内网、云元数据或本机端口。
解析域名后逐个地址检查，并且在重定向后再检查一次最终地址。
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from xing.core import url_guard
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


_URL_GUARD_ERRORS = url_guard.UrlGuardErrors(
    lookup_failed=lambda host: FeedFetchError(f"无法解析域名：{host}"),
    unsafe_address=lambda host: NonRetryableError(
        f"不允许抓取内网地址：{host}", code="RSS_UNSAFE_URL"
    ),
    no_address=lambda host: FeedFetchError(f"域名没有可用地址：{host}"),
    invalid_scheme=lambda: NonRetryableError(
        "RSS 地址只支持 http / https", code="RSS_UNSAFE_URL"
    ),
    missing_host=lambda: NonRetryableError("RSS 地址缺少主机名", code="RSS_UNSAFE_URL"),
    credentials=lambda: NonRetryableError("RSS 地址不能包含用户名或密码", code="RSS_UNSAFE_URL"),
)


#: 兼容旧调用方：原先本模块的私有名字，现在是 ``xing.core.url_guard`` 的别名。
_is_public_ip = url_guard.is_public_ip


def _resolve_public_address_sync(host: str) -> str:
    return url_guard.resolve_public_address_sync(host, _URL_GUARD_ERRORS, lookup=socket.getaddrinfo)


async def _resolve_public_address(host: str) -> str:
    return await url_guard.resolve_public_address(host, _URL_GUARD_ERRORS)


def _validate_target(url: str) -> tuple[str, str, str]:
    """返回 (hostname, pinned_url, Host header)。"""
    return url_guard.validate_target(url, _URL_GUARD_ERRORS)


async def _pinned_target(url: str) -> tuple[str, str, str]:
    return await url_guard.pinned_target(
        url,
        _URL_GUARD_ERRORS,
        allow_private_hosts=settings.rss_allow_private_hosts,
        resolve=_resolve_public_address,
    )


async def ensure_public_url(url: str) -> None:
    """校验 URL 本身及其解析结果；不会发请求。"""
    await _pinned_target(url)


async def fetch_feed(
    url: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    timeout: float | None = None,
) -> FetchedFeed:
    """抓取 feed，支持条件 GET、逐跳 SSRF 校验和流式大小上限。"""
    base_headers = {
        "User-Agent": settings.rss_user_agent,
        "Accept": (
            "application/rss+xml, application/atom+xml, application/xml, "
            "text/xml;q=0.9, */*;q=0.8"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if etag:
        base_headers["If-None-Match"] = etag
    if last_modified:
        base_headers["If-Modified-Since"] = last_modified

    request_timeout = timeout if timeout is not None else settings.rss_fetch_timeout_seconds
    current = url
    response: httpx.Response | None = None
    try:
        async with httpx.AsyncClient(
            timeout=request_timeout,
            follow_redirects=False,
        ) as client:
            for _ in range(5):
                hostname, pinned, host_header = await _pinned_target(current)
                headers = {**base_headers, "Host": host_header}
                extensions = {"sni_hostname": hostname} if current.startswith("https://") else None
                request = client.build_request(
                    "GET",
                    pinned,
                    headers=headers,
                    extensions=extensions,
                )
                response = await client.send(request, stream=True)
                if response.status_code not in {301, 302, 303, 307, 308}:
                    break
                location = response.headers.get("location")
                await response.aclose()
                response = None
                if not location:
                    raise FeedFetchError("重定向响应缺少 Location")
                current = urljoin(current, location)
            else:
                raise FeedFetchError("重定向次数过多")

            assert response is not None
            if response.status_code == 304:
                return FetchedFeed(
                    content=b"",
                    final_url=current,
                    status_code=304,
                    etag=response.headers.get("etag") or etag,
                    last_modified=response.headers.get("last-modified") or last_modified,
                    not_modified=True,
                )

            if response.status_code >= 400:
                raise FeedFetchError(
                    f"目标站点返回 {response.status_code}",
                    status_code=response.status_code,
                )

            # 流式累加，不先构造完整 response.content —— 上限必须在下载过程中生效。
            data = bytearray()
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > MAX_FEED_BYTES:
                    raise FeedFetchError(
                        f"feed 超过 {MAX_FEED_BYTES // 1024 // 1024}MB 上限"
                    )
                data.extend(chunk)
            return FetchedFeed(
                content=bytes(data),
                final_url=current,
                status_code=response.status_code,
                etag=response.headers.get("etag"),
                last_modified=response.headers.get("last-modified"),
            )
    except httpx.TimeoutException as exc:
        raise FeedFetchError("抓取超时") from exc
    except httpx.HTTPError as exc:
        raise FeedFetchError(f"抓取失败：{exc}") from exc
    finally:
        if response is not None:
            await response.aclose()


__all__ = ["MAX_FEED_BYTES", "FeedFetchError", "FetchedFeed", "ensure_public_url", "fetch_feed"]

