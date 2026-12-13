"""Tavily 图片搜索（Pexels 的补充源）。

Tavily 的 ``images[]`` 只有 url/title/description，没有授权、尺寸、页面 URL。
所以这里统一标 ``UNKNOWN``；下载和尺寸测量交给 ``fetch_remote_image``。
中文生活场景用中文 query，比 Pexels 的英文库存图更容易命中。
"""

from __future__ import annotations

import hashlib
from urllib.parse import urlparse

import httpx

from xing.core.config import settings
from xing.media.base import ImageSearchResult, MediaError

_BLOCKED_DOMAINS = (
    "instagram.com",
    "lookaside.instagram.com",
    "pinterest.",
    "facebook.",
    "xiaohongshu.com",
    "weibo.com",
    "zhihu.com",
    "baidu.com",
    "st-note.com",
    "googleusercontent.com",
    "ytimg.com",
    "youtube.com",
    "bilibili.com",
    "hdslb.com",
    "douyin.com",
    "byteimg.com",
    "xhscdn.com",
    "sinaimg.cn",
    "zhimg.com",
    "alicdn.com",
)


class TavilyImageClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key if api_key is not None else settings.search_api_key
        self._base_url = (base_url or settings.search_base_url).rstrip("/")
        self._timeout = timeout or settings.search_timeout
        self._client = client

    @property
    def enabled(self) -> bool:
        return bool(settings.tavily_image_search_enabled and self._api_key)

    async def search(
        self, query: str, *, max_results: int | None = None
    ) -> list[ImageSearchResult]:
        if not self._api_key:
            raise MediaError("SEARCH_API_KEY 未配置，Tavily 图片搜索不可用")
        payload = {
            "api_key": self._api_key,
            "query": query,
            "max_results": max(1, min(int(max_results or settings.tavily_image_max_results), 10)),
            "search_depth": "basic",
            "include_images": True,
            "include_image_descriptions": True,
        }
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            if self._client is not None:
                response = await self._client.post(
                    f"{self._base_url}/search", json=payload, headers=headers
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(
                        f"{self._base_url}/search", json=payload, headers=headers
                    )
        except httpx.HTTPError as exc:
            raise MediaError(f"Tavily 图片搜索失败（{query[:40]}）：{exc}") from exc

        if response.status_code >= 400:
            raise MediaError(
                f"Tavily 返回 {response.status_code}（{query[:40]}）：{response.text[:300]}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise MediaError("Tavily 返回非 JSON") from exc
        return _to_results(body)


def _to_results(body: dict[str, object]) -> list[ImageSearchResult]:
    images = body.get("images") if isinstance(body, dict) else None
    if not isinstance(images, list):
        return []
    results: list[ImageSearchResult] = []
    seen: set[str] = set()
    for item in images:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url or url in seen:
            continue
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            continue
        domain = parsed.hostname.lower()
        if any(blocked in domain for blocked in _BLOCKED_DOMAINS):
            continue
        seen.add(url)
        title = str(item.get("title") or "").strip() or None
        description = str(item.get("description") or "").strip() or None
        results.append(
            ImageSearchResult(
                provider="tavily",
                external_id=hashlib.sha1(url.encode("utf-8")).hexdigest()[:16],
                image_url=url,
                page_url=None,
                source_domain=domain.removeprefix("www."),
                title=title or description,
                author=None,
                width=None,
                height=None,
                license_type="UNKNOWN",
                license_url=None,
                attribution_text=f"来源：{domain.removeprefix('www.')}",
            )
        )
    return results


__all__ = ["TavilyImageClient"]
