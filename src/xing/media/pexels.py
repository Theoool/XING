"""Pexels 图片搜索。

Pexels 是网络图的主来源：授权字段明确（Pexels License），返回作者、原图尺寸
和页面 URL。我们只把结果当「发现」，图片字节仍会下载到本地 MinIO。
"""

from __future__ import annotations

import httpx

from xing.core.config import settings
from xing.media.base import ImageSearchResult, MediaError

PEXELS_LICENSE_URL = "https://www.pexels.com/license/"


class PexelsClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self._api_key = api_key if api_key is not None else settings.pexels_api_key
        self._base_url = (base_url or settings.pexels_base_url).rstrip("/")
        self._timeout = timeout or settings.pexels_timeout

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def search(
        self,
        query: str,
        *,
        per_page: int | None = None,
        orientation: str | None = None,
        size: str | None = None,
        locale: str | None = None,
        page: int = 1,
    ) -> list[ImageSearchResult]:
        if not self._api_key:
            raise MediaError("PEXELS_API_KEY 未配置")

        params: dict[str, str | int] = {
            "query": query,
            "per_page": max(1, min(int(per_page or settings.pexels_per_page), 80)),
            "page": max(1, int(page)),
        }
        if orientation:
            params["orientation"] = orientation
        if size:
            params["size"] = size
        if locale:
            params["locale"] = locale

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(
                    f"{self._base_url}/search",
                    params=params,
                    headers={"Authorization": self._api_key},
                )
        except httpx.HTTPError as exc:
            raise MediaError(f"Pexels 搜索失败（{query[:40]}）：{exc}") from exc

        if response.status_code == 401:
            raise MediaError("Pexels API key 无效")
        if response.status_code == 429:
            raise MediaError("Pexels 触发限流，请稍后重试")
        if response.status_code >= 400:
            raise MediaError(
                f"Pexels 返回 {response.status_code}（{query[:40]}）：{response.text[:300]}"
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise MediaError("Pexels 返回非 JSON") from exc

        results: list[ImageSearchResult] = []
        for photo in body.get("photos") or []:
            if not isinstance(photo, dict):
                continue
            src = photo.get("src") or {}
            image_url = (
                src.get("large2x")
                or src.get("large")
                or src.get("original")
                or src.get("medium")
            )
            if not image_url:
                continue
            photographer = _str(photo.get("photographer"))
            attribution = f"Photo by {photographer} / Pexels" if photographer else "Pexels"
            results.append(
                ImageSearchResult(
                    provider="pexels",
                    external_id=str(photo.get("id") or ""),
                    image_url=str(image_url),
                    page_url=_str(photo.get("url")),
                    source_domain="pexels.com",
                    title=_str(photo.get("alt")),
                    author=photographer,
                    width=_int(photo.get("width")),
                    height=_int(photo.get("height")),
                    license_type="LICENSE_FREE",
                    license_url=PEXELS_LICENSE_URL,
                    attribution_text=attribution,
                )
            )
        return results


def _str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _int(value: object) -> int | None:
    try:
        return int(str(value)) if value is not None else None
    except (TypeError, ValueError):
        return None


__all__ = ["PEXELS_LICENSE_URL", "PexelsClient"]

