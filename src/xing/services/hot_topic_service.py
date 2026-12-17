"""Rank external leads against the user's IP, strategy and assets."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.event import LEAD_SOURCE_TYPES, ExternalEvent
from xing.schemas.event import HotTopicOut
from xing.services import lead_relevance


def _pick_diverse(items: list[HotTopicOut], limit: int) -> list[HotTopicOut]:
    """社媒可以很高频，但不能挤掉所有非社媒线索。

    最多保留 60% 的社媒条目；其余按原分数顺序填充。
    """
    selected: list[HotTopicOut] = []
    social = 0
    max_social = max(1, int(limit * 0.6))
    for item in items:
        if item.source_type == "SOCIAL":
            if social >= max_social:
                continue
            social += 1
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected


async def list_hot_topics(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 20
) -> list[HotTopicOut]:
    now = datetime.now(UTC)
    events = (
        await session.execute(
            select(ExternalEvent)
            .where(
                ExternalEvent.workspace_id == workspace_id,
                ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
            )
            .order_by(ExternalEvent.discovered_at.desc())
            .limit(max(limit * 6, 60))
        )
    ).scalars().all()
    ctx = await lead_relevance.load_context(
        session,
        workspace_id=workspace_id,
        corpus=[f"{event.title or ''} {event.summary or ''}" for event in events],
    )
    await lead_relevance.prepare_semantic(session, ctx, events)

    results: list[HotTopicOut] = []
    for event in events:
        score = lead_relevance.score_lead(
            ctx=ctx,
            title=event.title,
            summary=event.summary,
            source_type=event.source_type,
            source_kind=event.source_kind,
            occurred_at=event.source_published_at or event.discovered_at,
            url=event.url,
            now=now,
            semantic=lead_relevance.semantic_match(ctx, event),
        )
        results.append(
            HotTopicOut(
                event_id=event.id,
                title=event.title,
                summary=event.summary,
                url=event.url,
                source_published_at=event.source_published_at,
                discovered_at=event.discovered_at,
                source_type=event.source_type,
                source_kind=event.source_kind,
                freshness_score=score.freshness,
                asset_match_score=score.asset_match,
                profile_match_score=score.profile_match,
                strategy_match_score=score.strategy_match,
                style_match_score=score.style_match,
                personal_fit_score=score.personal_fit,
                final_score=score.hot_score,
                suitable=score.suitable,
                fit_reason="；".join(score.reasons),
                matched_asset_ids=[score.best_asset_id] if score.best_asset_id else [],
                matched_terms=score.matched_terms,
                match_reasons=score.reasons,
                context_missing=score.context_missing,
            )
        )

    results.sort(key=lambda item: (item.suitable, item.final_score), reverse=True)
    return _pick_diverse(results, limit)


__all__ = ["list_hot_topics"]
