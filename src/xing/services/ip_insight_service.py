"""S5: expose deterministic style and opinion-map insights."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.knowledge import KnowledgeItem
from xing.recipes.tool_handlers import measure_style
from xing.schemas.profile import (
    OpinionPointOut,
    StyleProfileOut,
)


async def _latest_asset_ids(
    session: AsyncSession, *, workspace_id: UUID, requested: list[UUID] | None
) -> list[UUID]:
    if requested:
        return requested[:20]
    rows = (
        await session.execute(
            select(Content.id)
            .where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
            )
            .order_by(Content.updated_at.desc())
            .limit(20)
        )
    ).scalars().all()
    if not rows:
        raise ApiError(409, "NO_ASSETS", "至少需要导入一篇资产")
    return list(rows)


async def _measure(
    session: AsyncSession, *, workspace_id: UUID, requested: list[UUID] | None
) -> tuple[list[UUID], dict]:
    asset_ids = await _latest_asset_ids(
        session, workspace_id=workspace_id, requested=requested
    )
    data = await measure_style(workspace_id, {"asset_ids": [str(item) for item in asset_ids]})
    return asset_ids, data


async def style_profile(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    requested: list[UUID] | None = None,
) -> StyleProfileOut:
    asset_ids, data = await _measure(session, workspace_id=workspace_id, requested=requested)
    return StyleProfileOut(asset_ids=asset_ids, **data)


async def opinion_map(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 100
) -> list[OpinionPointOut]:
    rows = (
        await session.execute(
            select(KnowledgeItem, Content.title, Content.created_at)
            .join(Content, Content.id == KnowledgeItem.source_asset_id)
            .where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.kind == "OPINION",
                Content.deleted_at.is_(None),
            )
            .order_by(Content.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        OpinionPointOut(
            content_id=item.source_asset_id,
            title=title,
            observed_at=created_at,
            statement=item.body,
            quote=item.evidence_quote or item.body,
        )
        for item, title, created_at in rows
        if item.source_asset_id is not None
    ]


__all__ = ["opinion_map", "style_profile"]
