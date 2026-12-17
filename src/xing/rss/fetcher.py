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
from urllib.parse import urljoin, urlsplit, urlunsplit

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


def _is_public_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return bool(
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_reserved
        and not address.is_multicast
        and not address.is_unspecified
    )


def _resolve_public_address_sync(host: str) -> str:
    """解析主机并返回一个可直接连接的已校验 IP。

    真正发请求时不再把域名交给 HTTP 客户端重新解析，否则会出现
    「预检解析到公网、连接时解析到内网」的 DNS rebinding 窗口。
    只要任一 A/AAAA 结果不公网，就整体拒绝，避免客户端自行挑到内网地址。
    """
    literal = host.strip("[]")
    try:
        ipaddress.ip_address(literal)
    except ValueError:
        try:
            infos = socket.getaddrinfo(literal, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise FeedFetchError(f"无法解析域名：{host}") from exc
        resolved = [str(info[4][0]) for info in infos]
    else:
        resolved = [literal]

    addresses: list[str] = []
    for raw in resolved:
        if not _is_public_ip(raw):
            raise NonRetryableError(
                f"不允许抓取内网地址：{host}",
                code="RSS_UNSAFE_URL",
            )
        addresses.append(raw)
    if not addresses:
        raise FeedFetchError(f"域名没有可用地址：{host}")
    return addresses[0]


async def _resolve_public_address(host: str) -> str:
    """在线程中执行阻塞 DNS 解析，并返回已校验的公网地址。"""
    return await asyncio.to_thread(_resolve_public_address_sync, host)


def _validate_target(url: str) -> tuple[str, str, str]:
    """返回 (hostname, pinned_url, Host header)。"""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise NonRetryableError("RSS 地址只支持 http / https", code="RSS_UNSAFE_URL")
    if not parsed.hostname:
        raise NonRetryableError("RSS 地址缺少主机名", code="RSS_UNSAFE_URL")
    if parsed.username is not None or parsed.password is not None:
        raise NonRetryableError("RSS 地址不能包含用户名或密码", code="RSS_UNSAFE_URL")

    hostname = parsed.hostname.lower()
    host_header = f"[{hostname}]" if ":" in hostname else hostname
    if parsed.port is not None and not (
        (parsed.scheme == "http" and parsed.port == 80)
        or (parsed.scheme == "https" and parsed.port == 443)
    ):
        host_header = f"{host_header}:{parsed.port}"
    return hostname, host_header, parsed.scheme


async def _pinned_target(url: str) -> tuple[str, str, str]:
    hostname, host_header, scheme = _validate_target(url)
    if settings.rss_allow_private_hosts:
        # 仅测试/内网部署显式开启；仍然返回原地址，让本地开发可以连接内网 feed。
        return hostname, url, host_header
    address = await _resolve_public_address(hostname)
    parsed = urlsplit(url)
    pinned_host = f"[{address}]" if ":" in address else address
    port = f":{parsed.port}" if parsed.port is not None else ""
    pinned = urlunsplit((scheme, f"{pinned_host}{port}", parsed.path, parsed.query, ""))
    return hostname, pinned, host_header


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

