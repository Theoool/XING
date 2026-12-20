"""线索列表的 API 载荷与缓存。

``/leads`` 与今天页聚合接口共用这份实现；认证、查询和判定规则仍在
``lead_service``，这里只负责把内部 ``LeadItem`` 编成对外结构。
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from xing.schemas.lead import LeadOut
from xing.services import brief_service, lead_cache
from xing.services.lead_output import verdict_out

if TYPE_CHECKING:
    from xing.services.lead_service import LeadItem


def _lead_out(item: LeadItem) -> LeadOut:
    return LeadOut(
        event_id=item.event_id,
        title=item.title,
        url=item.url,
        summary=item.summary,
        source_names=item.source_names,
        source_count=item.source_count,
        published_at=item.published_at,
        heat=item.heat,
        social=item.social,
        momentum=item.momentum,
        profile_match_score=item.profile_match_score,
        strategy_match_score=item.strategy_match_score,
        asset_match_score=item.asset_match_score,
        style_match_score=item.style_match_score,
        match_reasons=item.match_reasons,
        context_missing=item.context_missing,
        verdict=verdict_out(item.verdict) if item.verdict is not None else None,
        researching_topic_id=item.researching_topic_id,
    )


async def list_leads_out(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    kind: str = "hot",
    limit: int = 20,
    hours: int | None = None,
) -> list[LeadOut]:
    """读取线索并返回 API 载荷；缓存与序列化对 /leads、/today 共用。"""

    # 延迟取模块，避免 lead_service <-> lead_listing 的循环导入；
    # 测试仍可 monkeypatch lead_service.list_leads 统计真实调用次数。
    from xing.services import lead_service

    window_hours = lead_service.resolve_window_hours(kind, hours)
    cache_generation = await lead_cache.generation(workspace_id)
    cache_key = lead_cache.key(
        workspace_id,
        generation=cache_generation,
        kind=kind,
        limit=limit,
        window_hours=window_hours,
    )
    cached = await lead_cache.get(cache_key)
    if cached is not None:
        return [LeadOut.model_validate(item) for item in cached]

    brief = await brief_service.get_brief(session, workspace_id, allow_compile=False)
    items = await lead_service.list_leads(
        session,
        workspace_id=workspace_id,
        brief=brief,
        kind=kind,
        limit=limit,
        hours=hours,
        judge=False,
    )
    payload = [_lead_out(item) for item in items]
    await lead_cache.set(cache_key, [item.model_dump(mode="json") for item in payload])
    return payload


__all__ = ["list_leads_out"]
