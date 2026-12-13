"""把选中配图导出成可交付的 ZIP（Markdown + images + manifest）。"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.content import segments as segment_tools
from xing.core.errors import ApiError
from xing.models.content import Content, ContentVersion
from xing.models.media import IllustrationCandidate, IllustrationSlot, MediaAsset
from xing.storage import get_storage


@dataclass(slots=True)
class _Selected:
    slot: IllustrationSlot
    candidate: IllustrationCandidate
    media: MediaAsset


async def export_zip(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    version_number: int | None = None,
) -> tuple[str, bytes]:
    content = await session.scalar(
        select(Content).where(
            Content.id == content_id,
            Content.workspace_id == workspace_id,
            Content.deleted_at.is_(None),
        )
    )
    if content is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")
    number = version_number or content.current_version_number
    version = await session.scalar(
        select(ContentVersion).where(
            ContentVersion.content_id == content.id,
            ContentVersion.workspace_id == workspace_id,
            ContentVersion.version_number == number,
        )
    )
    if version is None:
        raise ApiError(404, "VERSION_NOT_FOUND", "正文版本不存在")

    rows = (
        await session.execute(
            select(IllustrationSlot, IllustrationCandidate, MediaAsset)
            .join(
                IllustrationCandidate,
                IllustrationCandidate.id == IllustrationSlot.selected_candidate_id,
            )
            .join(MediaAsset, MediaAsset.id == IllustrationCandidate.media_asset_id)
            .where(
                IllustrationSlot.workspace_id == workspace_id,
                IllustrationSlot.content_id == content.id,
                IllustrationSlot.content_version_id == version.id,
                IllustrationSlot.status == "SELECTED",
            )
            .order_by(IllustrationSlot.sort_order.asc())
        )
    ).all()
    selected = [
        _Selected(slot=slot, candidate=candidate, media=media)
        for slot, candidate, media in rows
    ]

    body = version.body
    segments = segment_tools.split(body)
    after: dict[int, list[_Selected]] = {}
    cover: _Selected | None = None
    for item in selected:
        if item.slot.role == "COVER":
            cover = item
            continue
        if item.slot.anchor_segment_index is None:
            continue
        after.setdefault(item.slot.anchor_segment_index, []).append(item)

    parts: list[str] = []
    cursor = 0
    for segment in segments:
        parts.append(body[cursor : segment.end])
        cursor = segment.end
        for item in after.get(segment.index, []):
            parts.append(_image_markdown(item))
    parts.append(body[cursor:])
    article = "".join(parts).strip() + "\n"

    buffer = io.BytesIO()
    manifest_images: list[dict[str, object]] = []
    storage = get_storage()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("article.md", article)
        if cover is not None:
            name = f"images/cover{_ext(cover.media)}"
            archive.writestr(name, await storage.get(cover.media.storage_key))
            manifest_images.append(_manifest_item(cover, name))
        for item in selected:
            if item.slot.role == "COVER":
                continue
            name = f"images/{item.slot.slot_key}{_ext(item.media)}"
            archive.writestr(name, await storage.get(item.media.storage_key))
            manifest_images.append(_manifest_item(item, name))
        manifest = {
            "format": "xing.illustrations.v1",
            "content_id": str(content.id),
            "title": content.title,
            "version": version.version_number,
            "images": manifest_images,
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    stem = _safe_stem(content.title, content.id)
    return f"{stem}-illustrated.zip", buffer.getvalue()


def _image_markdown(item: _Selected) -> str:
    caption = (item.media.caption or item.slot.purpose or "配图").replace("]", "】")
    ext = _ext(item.media)
    return f"\n\n![{caption}](images/{item.slot.slot_key}{ext})\n\n"


def _manifest_item(item: _Selected, filename: str) -> dict[str, object]:
    return {
        "slot_key": item.slot.slot_key,
        "role": item.slot.role,
        "anchor_segment_index": item.slot.anchor_segment_index,
        "file": filename,
        "source_type": item.candidate.source_type,
        "provider": item.media.provider,
        "source_page_url": item.media.source_page_url,
        "author": item.media.author,
        "license_type": item.media.license_type,
        "license_url": item.media.license_url,
        "attribution_text": item.media.attribution_text,
        "caption": item.media.caption,
        "ai_generated": item.media.ai_generated,
    }


def _ext(media: MediaAsset) -> str:
    return ".png" if media.mime == "image/png" else ".jpg"


def _safe_stem(title: str, content_id: UUID) -> str:
    stem = re.sub(r'[\\/:*?"<>|\s]+', "-", title).strip("-.")
    stem = (stem or "untitled")[:60].rstrip("-.")
    return f"{stem}-{str(content_id)[:8]}"


__all__ = ["export_zip"]
