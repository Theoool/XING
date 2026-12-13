"""图片素材的 provider 协议与值对象。"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["FetchedImage", "ImageSearchResult", "MediaError"]


class MediaError(RuntimeError):
    """图片搜索/下载/生成的基类异常。"""


@dataclass(frozen=True, slots=True)
class ImageSearchResult:
    provider: str
    external_id: str
    image_url: str
    page_url: str | None
    source_domain: str
    title: str | None
    author: str | None
    width: int | None
    height: int | None
    license_type: str
    license_url: str | None = None
    attribution_text: str | None = None


@dataclass(frozen=True, slots=True)
class FetchedImage:
    data: bytes
    thumb_data: bytes
    mime: str
    width: int
    height: int
    sha256: str
    phash: str
