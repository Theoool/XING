"""出网 URL 的 SSRF 防护：解析域名 → 逐个校验公网地址 → 固定已验证 IP。

RSS 抓取与爆款链接抓取面对的是同一种不可信输入（用户填的 URL），
所以「解析 → 校验公网 IP → 固定 IP 发请求 + 保留 Host/SNI」这段逻辑
只留这一份。异常类型、文案与错误码仍归各调用方所有：通过
:class:`UrlGuardErrors` 注入，避免统一错误码改变上层的失败分类。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

AddressResolver = Callable[[str], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class UrlGuardErrors:
    """调用方的异常工厂：抛什么类型、写什么文案与错误码由调用方决定。"""

    lookup_failed: Callable[[str], Exception]
    unsafe_address: Callable[[str], Exception]
    no_address: Callable[[str], Exception]
    invalid_scheme: Callable[[], Exception]
    missing_host: Callable[[], Exception]
    credentials: Callable[[], Exception]


def is_public_ip(value: str) -> bool:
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


def resolve_public_address_sync(
    host: str,
    errors: UrlGuardErrors,
    *,
    lookup: Callable[..., Any] | None = None,
) -> str:
    """解析主机并返回一个可直接连接的已校验 IP。

    真正发请求时不再把域名交给 HTTP 客户端重新解析，否则会出现
    「预检解析到公网、连接时解析到内网」的 DNS rebinding 窗口。
    只要任一 A/AAAA 结果不公网，就整体拒绝，避免客户端自行挑到内网地址。
    """
    literal = host.strip("[]")
    try:
        ipaddress.ip_address(literal)
    except ValueError:
        # 调用时才取 ``socket.getaddrinfo``：测试用 monkeypatch 替换它仍然生效。
        resolver = lookup or socket.getaddrinfo
        try:
            infos = resolver(literal, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise errors.lookup_failed(host) from exc
        resolved = [str(info[4][0]) for info in infos]
    else:
        resolved = [literal]

    addresses: list[str] = []
    for raw in resolved:
        if not is_public_ip(raw):
            raise errors.unsafe_address(host)
        addresses.append(raw)
    if not addresses:
        raise errors.no_address(host)
    return addresses[0]


async def resolve_public_address(host: str, errors: UrlGuardErrors) -> str:
    """在线程中执行阻塞 DNS 解析，并返回已校验的公网地址。"""
    return await asyncio.to_thread(resolve_public_address_sync, host, errors)


def validate_target(url: str, errors: UrlGuardErrors) -> tuple[str, str, str]:
    """返回 (hostname, Host header, scheme)，拒绝非 http(s)、无主机名或带凭据的 URL。"""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise errors.invalid_scheme()
    if not parsed.hostname:
        raise errors.missing_host()
    if parsed.username is not None or parsed.password is not None:
        raise errors.credentials()

    hostname = parsed.hostname.lower()
    host_header = f"[{hostname}]" if ":" in hostname else hostname
    if parsed.port is not None and not (
        (parsed.scheme == "http" and parsed.port == 80)
        or (parsed.scheme == "https" and parsed.port == 443)
    ):
        host_header = f"{host_header}:{parsed.port}"
    return hostname, host_header, parsed.scheme


async def pinned_target(
    url: str,
    errors: UrlGuardErrors,
    *,
    allow_private_hosts: bool,
    resolve: AddressResolver,
) -> tuple[str, str, str]:
    """返回 (hostname, 固定到已校验 IP 的 URL, Host header)。"""
    hostname, host_header, scheme = validate_target(url, errors)
    if allow_private_hosts:
        # 仅测试/内网部署显式开启；仍然返回原地址，让本地开发可以连接内网地址。
        return hostname, url, host_header
    address = await resolve(hostname)
    parsed = urlsplit(url)
    pinned_host = f"[{address}]" if ":" in address else address
    port = f":{parsed.port}" if parsed.port is not None else ""
    pinned = urlunsplit((scheme, f"{pinned_host}{port}", parsed.path, parsed.query, ""))
    return hostname, pinned, host_header
