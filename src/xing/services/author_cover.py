"""作者作品封面缓存：把平台外链封面立刻拷进我们自己的 MinIO。

为什么由服务端拷：抖音/公众号的封面 URL 都是**带签名、短时效**的链接（过期就 403），
不能把外链直接给前端用；``author_works.cover_key`` 存 MinIO 对象键，列表接口
（``api/v1/creation/authors.list_author_works``）用 ``presign_get`` 现签。

三条硬规则：

- **域名白名单**：只下载已知的图片 CDN（douyinpic / byteimg / qpic …），其余一律
  不碰 —— 防 SSRF（含「白名单域名 302 到内网」的绕法：重定向后的最终地址也要过白名单）；
- **大小上限 + 超时**：>5MB 或非 ``image/*`` 一律丢弃；任何失败只记日志、不阻断同步
  （``cover_key`` 留空，下次同步再试）；
- **幂等**：已有 ``cover_key`` 的跳过，不重复下载。
"""

from __future__ import annotations

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.author import AuthorWork
from xing.storage import get_storage

log = structlog.get_logger(__name__)

#: 允许下载封面的图片 CDN 域名后缀（按平台）。想加域名只改这一处。
ALLOWED_COVER_HOSTS: dict[str, tuple[str, ...]] = {
    "douyin": ("douyinpic.com", "douyincdn.com", "byteimg.com", "douyin.com"),
    "wechat_mp": ("qpic.cn", "qlogo.cn", "wx.qq.com", "weixin.qq.com"),
}

#: 单张封面上限 5MB；下载超时 10s。
MAX_COVER_BYTES = 5 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 10.0

_MIME_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}


def _host_allowed(platform: str, host: str) -> bool:
    suffixes = ALLOWED_COVER_HOSTS.get(platform, ())
    normalized = host.lower().rstrip(".")
    if not normalized:
        return False
    return any(normalized == suffix or normalized.endswith("." + suffix) for suffix in suffixes)


def is_allowed_cover_url(platform: str, url: str) -> bool:
    """白名单：只接受 http(s) + 已知图片 CDN 域名（防 SSRF）。"""
    try:
        parsed = httpx.URL(url)
    except Exception:  # noqa: BLE001 - 非法 URL 一律拒绝
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    return _host_allowed(platform, parsed.host or "")


async def _download_cover(platform: str, url: str) -> tuple[bytes, str] | None:
    """下载封面字节 + 归一化 content-type；不合规返回 None。"""
    if not is_allowed_cover_url(platform, url):
        return None
    async with httpx.AsyncClient(
        timeout=DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=True
    ) as client:
        response = await client.get(url)
    if response.status_code != 200:
        return None
    # 重定向后的最终地址也要在白名单里（白名单域名被 302 到内网也是一种 SSRF）。
    final = response.url
    if final.scheme not in ("http", "https") or not _host_allowed(platform, final.host or ""):
        return None
    content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
    if not content_type.startswith("image/"):
        return None
    data = response.content
    if not data or len(data) > MAX_COVER_BYTES:
        return None
    return data, content_type


def _cover_key(work: AuthorWork, content_type: str) -> str:
    ext = _MIME_EXT.get(content_type, "img")
    return f"author-covers/{work.workspace_id}/{work.id}.{ext}"


async def cache_covers(session: AsyncSession, entries: list[tuple[AuthorWork, str]]) -> int:
    """逐条把 ``(work, cover_url)`` 的封面拷进 MinIO 并写 ``cover_key``。

    返回写入条数；任何单条失败只记日志，不影响其它条与作者同步本身。
    """
    if not entries:
        return 0
    storage = get_storage()
    stored = 0
    for work, url in entries:
        if work.cover_key:
            continue
        try:
            fetched = await _download_cover(work.platform, url)
        except Exception as exc:  # noqa: BLE001 - 封面失败不能拖垮作者同步
            log.warning(
                "author_cover.download_failed", work_id=str(work.id), error=str(exc)[:200]
            )
            continue
        if fetched is None:
            log.info("author_cover.rejected", work_id=str(work.id), platform=work.platform)
            continue
        data, content_type = fetched
        key = _cover_key(work, content_type)
        try:
            await storage.put(key, data, content_type=content_type)
        except Exception as exc:  # noqa: BLE001
            log.warning("author_cover.store_failed", work_id=str(work.id), error=str(exc)[:200])
            continue
        work.cover_key = key
        stored += 1
    if stored:
        await session.flush()
    return stored


__all__ = [
    "ALLOWED_COVER_HOSTS",
    "DOWNLOAD_TIMEOUT_SECONDS",
    "MAX_COVER_BYTES",
    "cache_covers",
    "is_allowed_cover_url",
]
