"""资产导出：单篇 Markdown + 整库 ZIP。

导出不是“把正文复制出来”：front matter 里必须带标签、来源、版本和关系，
否则文件离开平台后，用户看不出这段文字是从哪篇、哪一版、引用了谁。
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import yaml  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.asset import AssetEvent
from xing.models.content import Content, ContentVersion
from xing.models.core import Workspace
from xing.models.creative import CreativeBrief, CreativeIdea
from xing.models.knowledge import KnowledgeItem
from xing.models.taxonomy import ContentAssetTag, ContentCollection, ContentTag

EXPORT_FORMAT = "xing.export.v1"
RELATIONS_FORMAT = "xing.relations.v1"
MAX_SYNC_EXPORT_ASSETS = 200


@dataclass(slots=True)
class ExportAsset:
    content: Content
    version: ContentVersion | None
    tags: list[tuple[str, str]]
    collection_name: str | None
    derived_from: UUID | None
    created_from: list[UUID]
    atom_count: int


def _safe_filename(title: str, content_id: UUID) -> str:
    stem = re.sub(r'[\\/:*?"<>|\s]+', "-", title).strip("-.")
    if not stem:
        stem = "untitled"
    stem = stem[:60].rstrip("-.") or "untitled"
    return f"{stem}-{str(content_id)[:8]}.md"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _front_matter(asset: ExportAsset) -> dict[str, Any]:
    content = asset.content
    return {
        "id": str(content.id),
        "title": content.title,
        "asset_type": content.asset_type,
        "asset_kind": content.asset_kind,
        "content_type": content.content_type,
        "status": content.status,
        "language": content.language,
        "visibility": content.visibility,
        "source_type": content.source_type,
        "source_ref": content.source_ref,
        "parent_asset_id": str(content.parent_asset_id) if content.parent_asset_id else None,
        "collection_id": str(content.collection_id) if content.collection_id else None,
        "collection_name": asset.collection_name,
        "tags": [{"dimension": dimension, "name": name} for dimension, name in asset.tags],
        "created_at": _iso(content.created_at),
        "updated_at": _iso(content.updated_at),
        "ready_at": _iso(content.ready_at),
        "current_version_number": content.current_version_number,
        "version_created_at": _iso(asset.version.created_at) if asset.version else None,
        "relations": {
            "derived_from": str(asset.derived_from) if asset.derived_from else None,
            "created_from": [str(item) for item in asset.created_from],
        },
        "atom_count": asset.atom_count,
    }


def render_markdown(asset: ExportAsset) -> str:
    front = yaml.safe_dump(
        _front_matter(asset),
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    body = asset.version.body.rstrip() if asset.version is not None else ""
    return f"---\n{front}\n---\n\n{body}\n"


async def _load_export_assets(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID | None = None,
) -> list[ExportAsset]:
    stmt = select(Content).where(
        Content.workspace_id == workspace_id,
        Content.deleted_at.is_(None),
    )
    if content_id is not None:
        stmt = stmt.where(Content.id == content_id)
    else:
        stmt = stmt.order_by(Content.updated_at.desc()).limit(MAX_SYNC_EXPORT_ASSETS + 1)
    contents = list((await session.execute(stmt)).scalars().all())

    if content_id is not None and not contents:
        raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
    if len(contents) > MAX_SYNC_EXPORT_ASSETS:
        raise ApiError(
            409,
            "EXPORT_TOO_LARGE",
            f"一次最多同步导出 {MAX_SYNC_EXPORT_ASSETS} 篇；更多请等异步导出（P1）",
            details={"max": MAX_SYNC_EXPORT_ASSETS},
        )
    if not contents:
        return []

    ids = [row.id for row in contents]
    current_versions = {row.id: row.current_version_number for row in contents}
    # 先按内容取全部版本，再按各自的当前版号过滤。不用
    # (content_id, version_number) IN (...) 是因为 PostgreSQL 的行值 IN
    # 在 SQLAlchemy 里要额外拼 tuple_，这里 50 篇的量级不值得。
    version_rows = (
        await session.execute(
            select(ContentVersion).where(
                ContentVersion.workspace_id == workspace_id,
                ContentVersion.content_id.in_(ids),
            )
        )
    ).scalars().all()
    versions = {
        row.content_id: row
        for row in version_rows
        if row.version_number == current_versions.get(row.content_id)
    }

    tag_rows = (
        await session.execute(
            select(ContentAssetTag.content_id, ContentTag.dimension, ContentTag.name)
            .join(ContentTag, ContentTag.id == ContentAssetTag.tag_id)
            .where(
                ContentAssetTag.workspace_id == workspace_id,
                ContentAssetTag.content_id.in_(ids),
            )
            .order_by(ContentTag.dimension.asc(), ContentTag.name.asc())
        )
    ).all()
    tags: dict[UUID, list[tuple[str, str]]] = {}
    for tag_row in tag_rows:
        tags.setdefault(tag_row.content_id, []).append(
            (tag_row.dimension, tag_row.name)
        )

    collection_ids = {row.collection_id for row in contents if row.collection_id}
    collections = (
        {
            row.id: row.name
            for row in (
                await session.execute(
                    select(ContentCollection).where(
                        ContentCollection.workspace_id == workspace_id,
                        ContentCollection.id.in_(collection_ids),
                    )
                )
            )
            .scalars()
            .all()
        }
        if collection_ids
        else {}
    )

    brief_rows = (
        await session.execute(
            select(CreativeBrief.content_id, CreativeIdea.source_asset_ids)
            .join(CreativeIdea, CreativeIdea.id == CreativeBrief.idea_id)
            .where(
                CreativeBrief.workspace_id == workspace_id,
                CreativeBrief.content_id.in_(ids),
            )
        )
    ).all()
    created_from: dict[UUID, list[UUID]] = {}
    for brief_row in brief_rows:
        created_from.setdefault(brief_row.content_id, []).extend(
            UUID(str(item)) for item in (brief_row.source_asset_ids or [])
        )

    atom_rows = (
        await session.execute(
            select(KnowledgeItem.source_asset_id)
            .where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.source_asset_id.in_(ids),
                KnowledgeItem.evidence_quote.is_not(None),
            )
        )
    ).all()
    atom_counts: dict[UUID, int] = {}
    for atom_row in atom_rows:
        atom_counts[atom_row.source_asset_id] = (
            atom_counts.get(atom_row.source_asset_id, 0) + 1
        )

    return [
        ExportAsset(
            content=row,
            version=versions.get(row.id),
            tags=tags.get(row.id, []),
            collection_name=collections.get(row.collection_id) if row.collection_id else None,
            derived_from=row.parent_asset_id,
            created_from=created_from.get(row.id, []),
            atom_count=atom_counts.get(row.id, 0),
        )
        for row in contents
    ]


def _relations_payload(assets: list[ExportAsset]) -> dict[str, Any]:
    relations: list[dict[str, str]] = []
    for asset in assets:
        if asset.derived_from is not None:
            relations.append(
                {
                    "from": str(asset.content.id),
                    "type": "DERIVED_FROM",
                    "to": str(asset.derived_from),
                }
            )
        for source_id in asset.created_from:
            relations.append(
                {
                    "from": str(asset.content.id),
                    "type": "CREATED_FROM",
                    "to": str(source_id),
                }
            )
    return {"format": RELATIONS_FORMAT, "relations": relations}


async def _record_export(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    assets: list[ExportAsset],
    user_id: UUID,
    export_format: str,
    bundle: bool,
) -> None:
    for asset in assets:
        session.add(
            AssetEvent(
                workspace_id=workspace_id,
                content_id=asset.content.id,
                event_type="EXPORTED",
                actor_id=user_id,
                payload={
                    "format": export_format,
                    "bundle": bundle,
                    "version": asset.content.current_version_number,
                },
            )
        )
    await session.commit()


async def export_single(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
) -> tuple[str, str]:
    assets = await _load_export_assets(
        session, workspace_id=workspace_id, content_id=content_id
    )
    asset = assets[0]
    markdown = render_markdown(asset)
    await _record_export(
        session,
        workspace_id=workspace_id,
        assets=assets,
        user_id=user_id,
        export_format="markdown",
        bundle=False,
    )
    return _safe_filename(asset.content.title, asset.content.id), markdown


async def export_workspace_zip(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID
) -> tuple[str, bytes]:
    workspace_name = await session.scalar(
        select(Workspace.name).where(Workspace.id == workspace_id)
    )
    assets = await _load_export_assets(session, workspace_id=workspace_id)

    manifest_assets: list[dict[str, Any]] = []
    relations_payload = _relations_payload(assets)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for asset in assets:
            path = f"assets/{_safe_filename(asset.content.title, asset.content.id)}"
            archive.writestr(path, render_markdown(asset))
            manifest_assets.append(
                {
                    "id": str(asset.content.id),
                    "path": path,
                    "title": asset.content.title,
                    "status": asset.content.status,
                    "version": asset.content.current_version_number,
                }
            )
        manifest = {
            "format": EXPORT_FORMAT,
            "workspace_id": str(workspace_id),
            "workspace_name": workspace_name,
            "exported_at": datetime.now(UTC).isoformat(),
            "asset_count": len(assets),
            "assets": manifest_assets,
        }
        archive.writestr(
            "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2)
        )
        archive.writestr(
            "relations.json", json.dumps(relations_payload, ensure_ascii=False, indent=2)
        )
        archive.writestr(
            "README.md",
            "# XING 资产导出\n\n"
            "每篇资产是 `assets/` 下的 Markdown 文件，front matter 含标签、来源与关系。\n"
            "`manifest.json` 是清单；`relations.json` 记录「派生自」和"
            "「由哪些资产创作」两类关系。\n",
        )

    await _record_export(
        session,
        workspace_id=workspace_id,
        assets=assets,
        user_id=user_id,
        export_format="zip",
        bundle=True,
    )
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"xing-export-{stamp}.zip", buffer.getvalue()


__all__ = [
    "EXPORT_FORMAT",
    "MAX_SYNC_EXPORT_ASSETS",
    "RELATIONS_FORMAT",
    "export_single",
    "export_workspace_zip",
    "render_markdown",
]
