"""统一发现页推荐：资产派生 + 外部匹配 + 热点。"""

from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from xing.schemas.creative import RecommendationOut
from xing.services import brief_service, creative_service, lead_service


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def _lead_reasons(item) -> list[str]:
    reasons = list(item.match_reasons or [])
    if item.verdict and item.verdict.reason:
        reasons.append(item.verdict.reason)
    if item.verdict and item.verdict.evidence:
        reasons.append(f"原文：{item.verdict.evidence}")
    return reasons[:3]


def _interleave(groups: list[list[RecommendationOut]]) -> list[RecommendationOut]:
    out: list[RecommendationOut] = []
    max_len = max((len(group) for group in groups), default=0)
    for index in range(max_len):
        for group in groups:
            if index < len(group):
                out.append(group[index])
    return out


async def build_recommendations(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    limit: int = 10,
) -> list[RecommendationOut]:
    asset_quota = max(1, round(limit * 0.4))
    match_quota = max(1, round(limit * 0.4))
    hot_quota = max(1, limit - asset_quota - match_quota)

    brief = await brief_service.get_brief(session, workspace_id)
    assets = await creative_service.list_asset_candidates(
        session, workspace_id=workspace_id, limit=max(asset_quota * 2, 8)
    )
    matches = await lead_service.list_leads(
        session,
        workspace_id=workspace_id,
        brief=brief,
        kind="match",
        limit=max(match_quota * 3, 12),
        hours=48,
        judge=False,
    )
    hot = await lead_service.list_leads(
        session,
        workspace_id=workspace_id,
        brief=brief,
        kind="hot",
        limit=max(hot_quota * 3, 10),
        hours=48,
        judge=False,
    )

    asset_items: list[RecommendationOut] = []
    for asset in assets:
        asset_items.append(
            RecommendationOut(
                source="ASSET",
                id=str(asset.id),
                source_id=str(asset.id),
                title=asset.title,
                summary=asset.one_liner,
                score=round(asset.score / 100, 4),
                tier="READY",
                action="PROMOTE",
                reasons=[
                    f"信号：{' / '.join(asset.signal_types) or '未标注'}",
                    f"来源 {len(asset.source_assets)} 篇资产",
                    f"拟合 {asset.fit_score}，新颖 {asset.novelty_score}",
                ],
                promoted_topic_id=str(asset.promoted_topic_id) if asset.promoted_topic_id else None,
            )
        )

    match_items: list[RecommendationOut] = []
    for lead in matches:
        verdict = lead.verdict
        level: str
        action: Literal["PROMOTE", "RESEARCH", "OBSERVE", "SAVE"]
        tier = verdict.tier if verdict else None
        if tier == "topic":
            level, action = "READY", "RESEARCH"
        elif tier == "material":
            level, action = "MATERIAL", "SAVE"
        else:
            level, action = "OBSERVE", "OBSERVE"
        confidence = float(verdict.confidence) if verdict else 0.0
        score = (
            0.40 * confidence
            + 0.30 * lead.profile_match_score
            + 0.20 * lead.strategy_match_score
            + 0.10 * lead.heat
        )
        match_items.append(
            RecommendationOut(
                source="MATCH",
                id=str(lead.event_id),
                source_id=str(lead.event_id),
                title=lead.title,
                summary=lead.summary,
                score=round(score, 4),
                tier=level,
                action=action,
                reasons=_lead_reasons(lead),
                event_id=str(lead.event_id),
                verdict_id=str(verdict.id) if verdict else None,
                verdict_status=verdict.status if verdict else None,
            )
        )

    hot_items: list[RecommendationOut] = []
    for lead in hot:
        verdict = lead.verdict
        tier = verdict.tier if verdict else None
        if tier == "topic":
            level, action = "HOT", "RESEARCH"
        elif tier == "material":
            level, action = "HOT_MATERIAL", "SAVE"
        else:
            level, action = "OBSERVE", "OBSERVE"
        hot_items.append(
            RecommendationOut(
                source="HOT",
                id=str(lead.event_id),
                source_id=str(lead.event_id),
                title=lead.title,
                summary=lead.summary,
                score=round(lead.heat, 4),
                tier=level,
                action=action,
                reasons=_lead_reasons(lead) or [f"热度 {round(lead.heat * 100)}"],
                event_id=str(lead.event_id),
                verdict_id=str(verdict.id) if verdict else None,
                verdict_status=verdict.status if verdict else None,
            )
        )

    # 去重：资产按标题；外部按 event_id + 标题。
    seen_events: set[str] = set()
    seen_titles: set[str] = set()

    def keep(items: list[RecommendationOut]) -> list[RecommendationOut]:
        out: list[RecommendationOut] = []
        for rec in items:
            key_title = _norm(rec.title)
            if key_title in seen_titles:
                continue
            if rec.event_id and rec.event_id in seen_events:
                continue
            seen_titles.add(key_title)
            if rec.event_id:
                seen_events.add(rec.event_id)
            out.append(rec)
        return out

    asset_items = keep(asset_items)
    match_items = keep(match_items)
    hot_items = keep(hot_items)

    asset_sel = asset_items[:asset_quota]
    match_sel = match_items[:match_quota]
    hot_sel = hot_items[:hot_quota]

    # 配额不足时按 资产 → 匹配 → 热点 补齐。
    rest = asset_items[asset_quota:] + match_items[match_quota:] + hot_items[hot_quota:]
    result = _interleave([asset_sel, match_sel, hot_sel])
    if len(result) < limit:
        result.extend(rest[: limit - len(result)])
    return result[:limit]
