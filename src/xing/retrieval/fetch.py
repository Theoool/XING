"""按需抓取正文。

只对「已经进入证据链」的 URL 抓 —— 不是所有搜索结果都值得一次 HTTP 请求，
更不是所有站点都允许。抓不到必须显式标记（BLOCKED / PAYWALL / NO_TEXT），
否则「引文准确」又会退化成「在一段摘要里准确」。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import httpx
import structlog
import trafilatura

log = structlog.get_logger(__name__)

#: 单篇正文上限。超过就截断并标 TOO_LARGE —— 全文进 prompt 之前还要再裁。
MAX_CHARS = 200_000
#: 页面原始 HTML 上限，防止一个 50MB 的页面把进程拖死。
MAX_HTML_BYTES = 5_000_000

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36 XING/0.1"
    )
}


@dataclass(frozen=True, slots=True)
class FetchResult:
    text: str | None
    status: str


async def fetch_full_text(url: str, *, timeout: float = 10.0) -> FetchResult:
    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers=_HEADERS
        ) as client:
            response = await client.get(url)
    except httpx.TimeoutException:
        return FetchResult(None, "ERROR")
    except httpx.HTTPError as exc:
        log.info("fetch.http_error", url=url[:200], error=str(exc)[:120])
        return FetchResult(None, "ERROR")

    if response.status_code in (401, 402, 403):
        return FetchResult(None, "BLOCKED")
    if response.status_code == 451:
        return FetchResult(None, "BLOCKED")
    if response.status_code >= 400:
        return FetchResult(None, "ERROR")

    html = response.text
    if len(html.encode("utf-8", errors="ignore")) > MAX_HTML_BYTES:
        html = html[:MAX_HTML_BYTES]

    extracted = trafilatura.extract(html, include_comments=False, include_tables=True)
    text = (extracted or "").strip()
    if not text:
        return FetchResult(None, "NO_TEXT")
    if len(text) > MAX_CHARS:
        return FetchResult(text[:MAX_CHARS], "TOO_LARGE")
    return FetchResult(text, "FULL")


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


__all__ = ["FetchResult", "content_hash", "fetch_full_text"]
