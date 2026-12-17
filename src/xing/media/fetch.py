"""远程图片下载与本地化。

LLM 只给 URL，不直接碰文件。这里负责：

1. SSRF 防护：私网/环回/链路本地/云元数据地址一律拒绝，重定向逐跳校验。
2. 大小与格式限制：只收 JPEG/PNG/WebP，最大 10MB，最大 8000×8000。
3. 去 EXIF、重编码、缩略图、sha256、dHash。

下载后的字节只存在内存里，随后立刻写 MinIO；不落临时文件。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image, ImageOps

from xing.core.config import settings
from xing.media.base import FetchedImage, MediaError

_ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
_MAX_REDIRECTS = 3
_USER_AGENT = "XING-MediaFetcher/0.1 (+https://xing.local)"


async def fetch_remote_image(
    url: str,
    *,
    max_bytes: int | None = None,
    timeout: float | None = None,
) -> FetchedImage:
    limit = max_bytes or settings.media_max_download_bytes
    data: bytes | None = None
    content_type: str | None = None
    last_error: MediaError | None = None
    for attempt in range(2):
        try:
            data, content_type = await _download(
                url, max_bytes=limit, timeout=timeout or 25.0
            )
            break
        except MediaError as exc:
            last_error = exc
            # 供应商 OSS 域名的 DNS 偶发失败：重试一次，别让整张图直接作废。
            if attempt == 0 and "无法解析 host" in str(exc):
                await asyncio.sleep(1.0)
                continue
            raise
    if data is None:
        raise last_error or MediaError("图片下载失败")
    return _normalize(data, content_type)


async def _download(
    url: str, *, max_bytes: int, timeout: float
) -> tuple[bytes, str | None]:
    current = url
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, headers={"User-Agent": _USER_AGENT}
    ) as client:
        for _ in range(_MAX_REDIRECTS + 1):
            await _assert_public_url(current)
            try:
                async with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise MediaError("重定向缺少 Location")
                        current = urljoin(current, location)
                        continue
                    if response.status_code >= 400:
                        raise MediaError(f"图片下载失败：HTTP {response.status_code}")
                    content_type = (response.headers.get("content-type") or "").split(";")[0]
                    if content_type and not content_type.startswith("image/"):
                        raise MediaError(f"不是图片：{content_type}")
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise MediaError(f"图片超过大小上限：{max_bytes} bytes")
                        chunks.append(chunk)
                    return b"".join(chunks), content_type or None
            except httpx.HTTPError as exc:
                raise MediaError(f"图片下载失败：{exc}") from exc
    raise MediaError("重定向次数过多")


async def _assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise MediaError(f"不允许的协议：{parsed.scheme}")
    host = parsed.hostname
    if not host:
        raise MediaError("URL 缺少 host")
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".local"):
        raise MediaError("不允许访问本地地址")
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except OSError as exc:
        raise MediaError(f"无法解析 host：{host}") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise MediaError(f"host 没有地址：{host}")
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise MediaError(f"非法地址：{raw}") from exc
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise MediaError(f"不允许访问内网地址：{raw}")


def normalize_image_bytes(data: bytes, content_type: str | None = None) -> FetchedImage:
    """对已在内存里的图片做与远程下载相同的校验/重编码。"""
    return _normalize(data, content_type)


def _normalize(data: bytes, content_type: str | None) -> FetchedImage:
    if not data:
        raise MediaError("图片为空")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        image: Image.Image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 - Pillow 的异常类型不稳定
        raise MediaError("无法解码图片") from exc

    if image.format not in _ALLOWED_FORMATS:
        raise MediaError(f"不支持的图片格式：{image.format}")
    if image.width > 8000 or image.height > 8000:
        raise MediaError(f"图片尺寸过大：{image.width}×{image.height}")

    image = ImageOps.exif_transpose(image)
    has_alpha = image.mode in {"RGBA", "LA"} or (
        image.mode == "P" and "transparency" in image.info
    )
    if has_alpha:
        image = image.convert("RGBA")
        fmt, mime = "PNG", "image/png"
    else:
        image = image.convert("RGB")
        fmt, mime = "JPEG", "image/jpeg"

    max_edge = 2400
    if max(image.width, image.height) > max_edge:
        image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)

    output = io.BytesIO()
    if fmt == "JPEG":
        image.save(output, format=fmt, quality=88, optimize=True)
    else:
        image.save(output, format=fmt, optimize=True)
    normalized = output.getvalue()

    thumb = image.copy()
    thumb.thumbnail(
        (settings.media_thumb_max_px, settings.media_thumb_max_px),
        Image.Resampling.LANCZOS,
    )
    thumb_out = io.BytesIO()
    if fmt == "JPEG":
        thumb.save(thumb_out, format="JPEG", quality=82, optimize=True)
    else:
        thumb.save(thumb_out, format="PNG", optimize=True)

    return FetchedImage(
        data=normalized,
        thumb_data=thumb_out.getvalue(),
        mime=mime,
        width=image.width,
        height=image.height,
        sha256=hashlib.sha256(normalized).hexdigest(),
        phash=_dhash(image),
    )


def _dhash(image: Image.Image) -> str:
    """64 位差值哈希。只用于近重复提示，不用于任何安全判断。"""
    small = image.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(small.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            left = pixels[row * 9 + col]
            right = pixels[row * 9 + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


__all__ = ["fetch_remote_image", "normalize_image_bytes"]
