"""作者作品的媒体下载（T1.6）：把 ``author_works.media_urls`` 里的视频流拉下来。

视频直链来自 browser-worker 截到的抖音 CDN 签名 URL（短时效）。这里只允许
抖音 CDN 的常见域名后缀——URL 来自页面响应，不能当 SSRF 跳板。
"""

from __future__ import annotations

from collections.abc import Sequence

import httpx

from xing.core.config import settings

#: 抖音视频 CDN 的常见域名后缀（只允许这些 host）。
_ALLOWED_HOST_SUFFIXES: tuple[str, ...] = (
    "douyin.com",
    "douyinpic.com",
    "douyinvod.com",
    "zjcdn.com",
    "byteimg.com",
    "bytecdn.cn",
    "ibytedtos.com",
    "pstatp.com",
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.douyin.com/",
}


class MediaDownloadError(RuntimeError):
    """视频下载失败（无可用 URL / 非白名单 host / HTTP 错误 / 超过大小上限）。"""


def is_allowed_media_url(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
    except Exception:  # noqa: BLE001 - 非法 URL 一律拒绝
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.host or "").lower()
    if not host:
        return False
    return any(host == suffix or host.endswith("." + suffix) for suffix in _ALLOWED_HOST_SUFFIXES)


async def download_author_work_video(urls: Sequence[str]) -> tuple[bytes, str]:
    """按顺序尝试候选 URL，返回 (data, content_type)；全部失败抛 MediaDownloadError。"""
    max_bytes = settings.viral_video_max_mb * 1024 * 1024
    candidates = [url for url in urls if url and is_allowed_media_url(url)]
    if not candidates:
        raise MediaDownloadError("没有可用的视频直链（可能已过期）")

    last_error = "unknown"
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        for url in candidates:
            try:
                async with client.stream("GET", url, headers=_HEADERS) as response:
                    if response.status_code != 200:
                        last_error = f"HTTP {response.status_code}"
                        continue
                    chunks: list[bytes] = []
                    total = 0
                    too_big = False
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            too_big = True
                            break
                        chunks.append(chunk)
                    if too_big:
                        last_error = f"视频超过上限 {settings.viral_video_max_mb}MB"
                        continue
                    if not chunks:
                        last_error = "空响应"
                        continue
                    content_type = (
                        response.headers.get("content-type", "video/mp4").split(";")[0].strip()
                        or "video/mp4"
                    )
                    return b"".join(chunks), content_type
            except Exception as exc:  # noqa: BLE001 - 换下一个候选 URL
                last_error = str(exc)[:200]
    raise MediaDownloadError(f"视频下载失败：{last_error}")


__all__ = ["MediaDownloadError", "download_author_work_video", "is_allowed_media_url"]