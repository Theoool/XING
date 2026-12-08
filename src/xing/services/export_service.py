"""资产导出：单篇 Markdown + 整库 ZIP。

导出不是“把正文复制出来”：front matter 里必须带标签、来源、版本和关系，
否则文件离开平台后，用户看不出这段文字是从哪篇、哪一版、引用了谁。
"""

from __future__ import annotations

import html as html_lib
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


_WECHAT_WRAP_STYLE = (
    "font-size:16px;line-height:1.85;color:#333;letter-spacing:0.4px;"
    "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;"
)
_WECHAT_H1_STYLE = "font-size:24px;line-height:1.4;font-weight:700;margin:0 0 18px;color:#1a1a1a;"
_WECHAT_H2_STYLE = (
    "font-size:19px;line-height:1.5;font-weight:700;margin:30px 0 14px;color:#1a1a1a;"
    "padding-left:10px;border-left:4px solid #07c160;"
)
_WECHAT_H3_STYLE = (
    "font-size:17px;line-height:1.5;font-weight:700;margin:22px 0 10px;color:#1a1a1a;"
)
_WECHAT_P_STYLE = "margin:0 0 18px;text-align:justify;"
_WECHAT_QUOTE_STYLE = (
    "margin:18px 0;padding:12px 14px;background:#f7f7f7;border-left:3px solid #d9d9d9;"
    "color:#666;font-size:15px;"
)
_WECHAT_CODE_STYLE = (
    "background:#f6f8fa;padding:2px 5px;border-radius:3px;"
    "font-family:Menlo,Consolas,monospace;font-size:14px;"
)
_WECHAT_IMG_STYLE = "max-width:100%;height:auto;display:block;margin:16px auto;border-radius:4px;"


def _inline_markdown(text: str) -> str:
    escaped = html_lib.escape(text)
    escaped = re.sub(
        r"!\[([^\]]*)\]\((https?://[^)\s]+)\)",
        lambda m: (
            f'<img src="{html_lib.escape(m.group(2), quote=True)}" '
            f'alt="{html_lib.escape(m.group(1), quote=True)}" style="{_WECHAT_IMG_STYLE}">'
        ),
        escaped,
    )
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        lambda m: (
            f'<a href="{html_lib.escape(m.group(2), quote=True)}" '
            'style="color:#576b95;text-decoration:none;">'
            f"{m.group(1)}</a>"
        ),
        escaped,
    )
    escaped = re.sub(r"`([^`]+)`", rf'<code style="{_WECHAT_CODE_STYLE}">\1</code>', escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    return escaped


def render_wechat_html(
    asset: ExportAsset, *, include_title: bool = True, include_summary: bool = True
) -> str:
    """Render a WeChat-editor-friendly HTML fragment with inline styles."""
    body = asset.version.body if asset.version is not None else ""
    lines = body.replace("\r\n", "\n").split("\n")
    blocks: list[str] = []

    if include_title:
        blocks.append(
            f'<h1 style="{_WECHAT_H1_STYLE}">{html_lib.escape(asset.content.title)}</h1>'
        )
    if include_summary and asset.content.summary:
        blocks.append(
            f'<p style="margin:0 0 22px;color:#666;font-size:15px;line-height:1.8;">'
            f"{_inline_markdown(asset.content.summary)}</p>"
        )

    paragraph: list[str] = []
    list_items: list[str] = []
    list_tag: str | None = None
    quote_lines: list[str] = []
    code_lines: list[str] = []
    in_code = False

    def flush_paragraph() -> None:
        if paragraph:
            content = _inline_markdown(" ".join(paragraph))
            blocks.append(f'<p style="{_WECHAT_P_STYLE}">{content}</p>')
            paragraph.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if list_items and list_tag:
            items_html = "".join(
                f"<li style='margin:6px 0;'>{_inline_markdown(item)}</li>"
                for item in list_items
            )
            blocks.append(
                f'<{list_tag} style="margin:0 0 18px;padding-left:1.4em;">'
                + items_html
                + f"</{list_tag}>"
            )
            list_items.clear()
            list_tag = None

    def flush_quote() -> None:
        if quote_lines:
            quote_html = "".join(
                f"<p style='margin:4px 0;'>{_inline_markdown(line)}</p>"
                for line in quote_lines
            )
            blocks.append(
                f'<blockquote style="{_WECHAT_QUOTE_STYLE}">'
                + quote_html
                + "</blockquote>"
            )
            quote_lines.clear()

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("```"):
            if in_code:
                blocks.append(
                    '<pre style="margin:0 0 18px;padding:12px;background:#f6f8fa;'
                    'border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.6;">'
                    f'<code>{html_lib.escape(chr(10).join(code_lines))}</code></pre>'
                )
                code_lines.clear()
                in_code = False
            else:
                flush_paragraph()
                flush_list()
                flush_quote()
                in_code = True
            continue
        if in_code:
            code_lines.append(raw)
            continue

        if not stripped:
            flush_paragraph()
            flush_list()
            flush_quote()
            continue

        if stripped.startswith("### "):
            flush_paragraph()
            flush_list()
            flush_quote()
            blocks.append(f'<h3 style="{_WECHAT_H3_STYLE}">{_inline_markdown(stripped[4:])}</h3>')
            continue
        if stripped.startswith("## "):
            flush_paragraph()
            flush_list()
            flush_quote()
            blocks.append(f'<h2 style="{_WECHAT_H2_STYLE}">{_inline_markdown(stripped[3:])}</h2>')
            continue
        if stripped.startswith("# "):
            flush_paragraph()
            flush_list()
            flush_quote()
            blocks.append(f'<h2 style="{_WECHAT_H2_STYLE}">{_inline_markdown(stripped[2:])}</h2>')
            continue
        if stripped in {"---", "***", "___"}:
            flush_paragraph()
            flush_list()
            flush_quote()
            blocks.append('<hr style="border:0;border-top:1px solid #e5e5e5;margin:26px 0;">')
            continue
        if stripped.startswith("> "):
            flush_paragraph()
            flush_list()
            quote_lines.append(stripped[2:])
            continue
        if re.match(r"^[-*]\s+", stripped):
            flush_paragraph()
            flush_quote()
            if list_tag not in (None, "ul"):
                flush_list()
            list_tag = "ul"
            list_items.append(re.sub(r"^[-*]\s+", "", stripped))
            continue
        if re.match(r"^\d+\.\s+", stripped):
            flush_paragraph()
            flush_quote()
            if list_tag not in (None, "ol"):
                flush_list()
            list_tag = "ol"
            list_items.append(re.sub(r"^\d+\.\s+", "", stripped))
            continue

        flush_list()
        flush_quote()
        if re.fullmatch(r"!\[[^\]]*\]\(https?://[^)\s]+\)", stripped):
            blocks.append(f'<p style="margin:16px 0;">{_inline_markdown(stripped)}</p>')
        else:
            paragraph.append(stripped)

    flush_paragraph()
    flush_list()
    flush_quote()
    if code_lines:
        blocks.append(
            '<pre style="margin:0 0 18px;padding:12px;background:#f6f8fa;'
            'border-radius:6px;overflow-x:auto;font-size:13px;line-height:1.6;">'
            f'<code>{html_lib.escape(chr(10).join(code_lines))}</code></pre>'
        )

    return (
        f'<section data-xing-export="wechat-html" style="{_WECHAT_WRAP_STYLE}">'
        + "".join(blocks)
        + "</section>"
    )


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


async def export_wechat_html(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    include_title: bool = True,
    include_summary: bool = True,
) -> tuple[str, str]:
    assets = await _load_export_assets(
        session, workspace_id=workspace_id, content_id=content_id
    )
    asset = assets[0]
    html = render_wechat_html(
        asset, include_title=include_title, include_summary=include_summary
    )
    await _record_export(
        session,
        workspace_id=workspace_id,
        assets=assets,
        user_id=user_id,
        export_format="wechat_html",
        bundle=False,
    )
    filename = _safe_filename(asset.content.title, asset.content.id).removesuffix(".md") + ".html"
    return filename, html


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
    "render_wechat_html",
]
