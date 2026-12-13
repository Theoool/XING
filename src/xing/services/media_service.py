"""本地素材库服务：检索、入库、上传、远程图片本地化。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import jieba
import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.core.errors import ApiError
from xing.media.base import FetchedImage, ImageSearchResult
from xing.media.fetch import fetch_remote_image, normalize_image_bytes
from xing.models.media import MediaAsset
from xing.schemas.media import MediaAssetOut
from xing.storage import Storage, get_storage

log = structlog.get_logger(__name__)

_SAFE_LICENSES = {
    "OWNED",
    "PUBLIC_DOMAIN",
    "CC0",
    "CC_BY",
    "CC_BY_SA",
    "LICENSE_FREE",
}


@dataclass(slots=True)
class LibraryHit:
    asset: MediaAsset
    score: float
    reason: str


async def list_assets(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str | None = None,
    source_type: str | None = None,
    license_type: str | None = None,
    tags: list[str] | None = None,
    limit: int = 30,
) -> list[MediaAssetOut]:
    hits = await search_library(
        session,
        workspace_id=workspace_id,
        query=query,
        tags=tags,
        limit=limit,
        license_safe_only=False,
    )
    assets = [hit.asset for hit in hits]
    if source_type:
        assets = [asset for asset in assets if asset.source_type == source_type]
    if license_type:
        assets = [asset for asset in assets if asset.license_type == license_type]
    return [await to_out(asset) for asset in assets]


async def get_asset(
    session: AsyncSession, *, workspace_id: UUID, asset_id: UUID
) -> MediaAssetOut:
    asset = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == asset_id,
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.deleted_at.is_(None),
        )
    )
    if asset is None:
        raise ApiError(404, "MEDIA_NOT_FOUND", "素材不存在")
    return await to_out(asset)


async def search_library(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str | None,
    tags: list[str] | None = None,
    limit: int = 12,
    license_safe_only: bool = False,
    orientation: str | None = None,
) -> list[LibraryHit]:
    stmt = select(MediaAsset).where(
        MediaAsset.workspace_id == workspace_id,
        MediaAsset.deleted_at.is_(None),
    )
    if query and query.strip():
        like = f"%{query.strip()}%"
        stmt = stmt.where(
            or_(
                MediaAsset.caption.ilike(like),
                MediaAsset.alt_text.ilike(like),
                MediaAsset.caption_tokens.ilike(like),
                func.array_to_string(MediaAsset.tags, " ").ilike(like),
            )
        )
    if tags:
        stmt = stmt.where(MediaAsset.tags.contains(tags))
    if license_safe_only:
        stmt = stmt.where(MediaAsset.license_type.in_(_SAFE_LICENSES))
    if orientation == "landscape":
        stmt = stmt.where(MediaAsset.width >= MediaAsset.height)
    elif orientation == "portrait":
        stmt = stmt.where(MediaAsset.width < MediaAsset.height)
    stmt = stmt.order_by(MediaAsset.created_at.desc()).limit(max(1, min(limit, 50)))

    assets = list((await session.execute(stmt)).scalars().all())
    hits: list[LibraryHit] = []
    for asset in assets:
        score, reason = _score_asset(asset, query or "", tags or [])
        hits.append(LibraryHit(asset=asset, score=score, reason=reason))
    hits.sort(key=lambda item: item.score, reverse=True)
    return hits


def _score_asset(asset: MediaAsset, query: str, tags: list[str]) -> tuple[float, str]:
    caption = (asset.caption or "") + " " + (asset.alt_text or "")
    score = 0.35
    reasons: list[str] = []
    if query:
        if query.lower() in caption.lower():
            score = 0.82
            reasons.append("描述直接命中查询")
        else:
            words = [word for word in jieba.cut(query) if word.strip()]
            hit = [word for word in words if word in caption]
            if hit:
                score = 0.62
                reasons.append(f"描述命中：{'、'.join(hit[:3])}")
    if tags:
        overlap = set(tags) & set(asset.tags or [])
        if overlap:
            score = min(0.95, score + 0.12)
            reasons.append(f"标签命中：{'、'.join(sorted(overlap)[:4])}")
    if asset.license_type in _SAFE_LICENSES:
        score = min(0.95, score + 0.03)
        reasons.append("授权明确")
    return round(score, 4), "；".join(reasons) or "素材库候选"


async def save_web_result(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None,
    result: ImageSearchResult,
) -> tuple[MediaAsset, bool]:
    fetched = await fetch_remote_image(result.image_url)
    return await save_fetched(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        fetched=fetched,
        provider=result.provider,
        external_id=result.external_id,
        source_type="WEB",
        source_url=result.image_url,
        source_page_url=result.page_url,
        source_domain=result.source_domain,
        source_title=result.title,
        author=result.author,
        license_type=result.license_type,
        license_url=result.license_url,
        attribution_text=result.attribution_text,
        caption=result.title,
        alt_text=result.title,
        tags=[],
    )


async def save_pexels_result(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None,
    result: ImageSearchResult,
) -> tuple[MediaAsset, bool]:
    """兼容旧调用名；实际逻辑与 save_web_result 相同。"""
    return await save_web_result(
        session, workspace_id=workspace_id, user_id=user_id, result=result
    )


async def save_fetched(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None,
    fetched: FetchedImage,
    provider: str,
    external_id: str | None,
    source_type: str,
    source_url: str | None,
    source_page_url: str | None,
    source_domain: str | None,
    source_title: str | None,
    author: str | None,
    license_type: str,
    license_url: str | None,
    attribution_text: str | None,
    caption: str | None,
    alt_text: str | None,
    tags: list[str],
    ai_generated: bool = False,
    storage: Storage | None = None,
) -> tuple[MediaAsset, bool]:
    existing = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.sha256 == fetched.sha256,
            MediaAsset.deleted_at.is_(None),
        )
    )
    if existing is not None:
        return existing, False

    store = storage or get_storage()
    ext = "png" if fetched.mime == "image/png" else "jpg"
    key = f"media/{workspace_id}/{fetched.sha256[:2]}/{fetched.sha256}.{ext}"
    thumb_key = f"media/{workspace_id}/thumbs/{fetched.sha256[:2]}/{fetched.sha256}.{ext}"
    await store.put(key, fetched.data, content_type=fetched.mime)
    await store.put(thumb_key, fetched.thumb_data, content_type=fetched.mime)

    asset = MediaAsset(
        workspace_id=workspace_id,
        kind="IMAGE",
        provider=provider,
        external_id=external_id,
        storage_key=key,
        thumb_key=thumb_key,
        mime=fetched.mime,
        width=fetched.width,
        height=fetched.height,
        bytes=len(fetched.data),
        sha256=fetched.sha256,
        phash=fetched.phash,
        source_type=source_type,
        source_url=source_url,
        source_page_url=source_page_url,
        source_domain=source_domain,
        source_title=source_title,
        author=author,
        license_type=license_type,
        license_url=license_url,
        attribution_text=attribution_text,
        caption=caption,
        caption_tokens=_tokens(caption),
        alt_text=alt_text,
        tags=tags,
        ai_generated=ai_generated,
        safety_status="UNKNOWN",
        created_by=user_id,
    )
    session.add(asset)
    await session.flush()
    log.info(
        "media.saved",
        workspace_id=str(workspace_id),
        asset_id=str(asset.id),
        provider=provider,
        source_type=source_type,
    )
    return asset, True


async def presign_upload(
    *, workspace_id: UUID, filename: str, content_type: str, size_bytes: int
) -> tuple[UUID, str, str, int]:
    store = get_storage()
    media_id = uuid4()
    key = f"media/{workspace_id}/uploads/{media_id}"
    ttl = 3600
    url = await store.presign_put(key, ttl=ttl)
    return media_id, key, url, ttl


async def commit_upload(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    media_id: UUID,
) -> tuple[MediaAssetOut, bool]:
    store = get_storage()
    key = f"media/{workspace_id}/uploads/{media_id}"
    info = await store.stat(key)
    if info is None or info.size == 0:
        raise ApiError(409, "UPLOAD_MISSING", "上传未完成或已过期")
    if info.size > settings.media_max_download_bytes:
        raise ApiError(422, "FILE_TOO_LARGE", "图片超过大小上限")
    data = await store.get(key)
    fetched = normalize_image_bytes(data, info.content_type)
    asset, created = await save_fetched(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        fetched=fetched,
        provider="upload",
        external_id=None,
        source_type="UPLOAD",
        source_url=None,
        source_page_url=None,
        source_domain=None,
        source_title=None,
        author=None,
        license_type="OWNED",
        license_url=None,
        attribution_text=None,
        caption=None,
        alt_text=None,
        tags=[],
        storage=store,
    )
    await store.delete(key)
    return await to_out(asset), not created


async def soft_delete(
    session: AsyncSession, *, workspace_id: UUID, asset_id: UUID
) -> None:
    asset = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == asset_id,
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.deleted_at.is_(None),
        )
    )
    if asset is None:
        raise ApiError(404, "MEDIA_NOT_FOUND", "素材不存在")
    asset.deleted_at = datetime.now(UTC)
    await session.flush()


async def to_out(asset: MediaAsset, *, storage: Storage | None = None) -> MediaAssetOut:
    store = storage or get_storage()
    url = None
    thumb_url = None
    try:
        url = await store.presign_get(asset.storage_key, ttl=3600)
        if asset.thumb_key:
            thumb_url = await store.presign_get(asset.thumb_key, ttl=3600)
    except Exception as exc:  # noqa: BLE001 - 预签名失败不应阻断列表
        log.warning("media.presign_failed", asset_id=str(asset.id), error=str(exc)[:200])
    return MediaAssetOut(
        id=asset.id,
        provider=asset.provider,
        source_type=asset.source_type,
        source_domain=asset.source_domain,
        source_page_url=asset.source_page_url,
        author=asset.author,
        license_type=asset.license_type,
        license_url=asset.license_url,
        attribution_text=asset.attribution_text,
        caption=asset.caption,
        alt_text=asset.alt_text,
        tags=list(asset.tags or []),
        width=asset.width,
        height=asset.height,
        ai_generated=asset.ai_generated,
        created_at=asset.created_at,
        url=url,
        thumb_url=thumb_url,
    )


def _tokens(text: str | None) -> str | None:
    if not text:
        return None
    return " ".join(token for token in jieba.cut(text) if token.strip()) or None


__all__ = [
    "LibraryHit",
    "commit_upload",
    "get_asset",
    "list_assets",
    "presign_upload",
    "save_fetched",
    "save_pexels_result",
    "save_web_result",
    "search_library",
    "soft_delete",
    "to_out",
]

