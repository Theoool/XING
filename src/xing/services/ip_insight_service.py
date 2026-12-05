"""S5: derive an editable IP draft and expose opinion/style insights."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.core import Workspace
from xing.models.knowledge import KnowledgeItem
from xing.models.profile import IpProfile
from xing.schemas.profile import (
    OpinionPointOut,
    ProfileCreate,
    ProfileDeriveRequest,
    ProfileOut,
    ProfilePatch,
    StyleProfileOut,
)
from xing.services import ip_profile_service
from xing.skills.tool_handlers import measure_style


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


async def derive_profile(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: ProfileDeriveRequest,
) -> ProfileOut:
    asset_ids, data = await _measure(
        session, workspace_id=workspace_id, requested=payload.asset_ids
    )
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None:
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "工作区不存在")
    terms = [str(item["term"]) for item in data.get("top_terms", [])[:5]]
    domain = " / ".join(terms[:3]) if terms else None
    persona = f"关注{domain}的从业者" if domain else None
    voice = {
        "style": data.get("metrics", {}),
        "traits": data.get("traits", []),
        "top_terms": data.get("top_terms", []),
        "sample_count": data.get("sample_count", len(asset_ids)),
    }
    change_summary = f"{payload.change_summary}（{len(asset_ids)} 篇资产）"
    existing = await session.scalar(
        select(IpProfile.id).where(IpProfile.workspace_id == workspace_id)
    )
    if existing is None:
        return await ip_profile_service.create_profile(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            payload=ProfileCreate(
                display_name=workspace.name,
                headline=f"{domain}创作者" if domain else None,
                domain=domain,
                positioning="从自己的资产和判断出发，解释具体问题。",
                target_audience=persona,
                business_goal=None,
                voice=voice,
                change_summary=change_summary,
            ),
        )
    return await ip_profile_service.patch_profile(
        session,
        workspace_id=workspace_id,
        profile_id=existing,
        user_id=user_id,
        payload=ProfilePatch(
            headline=f"{domain}创作者" if domain else None,
            domain=domain,
            positioning="从自己的资产和判断出发，解释具体问题。",
            target_audience=persona,
            voice=voice,
            change_summary=change_summary,
        ),
    )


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


__all__ = ["derive_profile", "opinion_map", "style_profile"]
