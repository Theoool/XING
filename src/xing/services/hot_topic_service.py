"""Rank external events against the user's own asset vocabulary."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from uuid import UUID

import jieba
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.content import Content
from xing.models.event import LEAD_SOURCE_TYPES, ExternalEvent
from xing.models.taxonomy import ContentAssetTag, ContentTag
from xing.schemas.event import HotTopicOut

_STOP = {
    "这个", "那个", "我们", "你们", "他们", "因为", "所以", "但是", "可以",
    "不是", "没有", "一个", "以及", "对于", "关于", "如何", "什么",
}
_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,}")


def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return {
        token.lower()
        for token in jieba.cut(text)
        if len(token.strip()) >= 2
        and token.strip() not in _STOP
        and _TOKEN_RE.search(token.strip())
    }


async def list_hot_topics(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 20
) -> list[HotTopicOut]:
    now = datetime.now(UTC)
    events = (
        await session.execute(
            select(ExternalEvent)
            .where(
                ExternalEvent.workspace_id == workspace_id,
                # 只把真正的外部线索放进发现页：
                # - SEARCH 是研究检索产生的证据材料，不是线索；
                # - ASSET 是自己的旧文引文，不是外部事件。
                ExternalEvent.source_type.in_(LEAD_SOURCE_TYPES),
            )
            .order_by(ExternalEvent.discovered_at.desc())
            .limit(max(limit * 3, 20))
        )
    ).scalars().all()

    contents = (
        await session.execute(
            select(Content).where(
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
            )
        )
    ).scalars().all()
    tag_rows = (
        await session.execute(
            select(ContentAssetTag.content_id, ContentTag.name)
            .join(ContentTag, ContentTag.id == ContentAssetTag.tag_id)
            .where(ContentAssetTag.workspace_id == workspace_id)
        )
    ).all()
    tags_by_content: dict[UUID, list[str]] = {}
    for content_id, tag_name in tag_rows:
        tags_by_content.setdefault(content_id, []).append(tag_name)

    asset_tokens: dict[UUID, set[str]] = {
        content.id: _tokens(
            " ".join(
                [
                    content.title or "",
                    content.summary or "",
                    *tags_by_content.get(content.id, []),
                ]
            )
        )
        for content in contents
    }
    content_by_id = {content.id: content for content in contents}

    results: list[HotTopicOut] = []
    for event in events:
        event_tokens = _tokens(f"{event.title} {event.summary or ''}")
        if not event_tokens:
            continue
        best_content_id: UUID | None = None
        best_terms: set[str] = set()
        best_score = 0.0
        for content_id, tokens in asset_tokens.items():
            matched = event_tokens & tokens
            score = len(matched) / max(1, len(event_tokens))
            if score > best_score:
                best_score = score
                best_content_id = content_id
                best_terms = matched

        anchor = event.source_published_at or event.discovered_at
        age_days = max(0.0, (now - anchor).total_seconds() / 86400)
        freshness = math.exp(-age_days / 7)
        fit_score = round(min(1.0, best_score), 4)
        final_score = round(0.6 * fit_score + 0.25 * freshness, 4)
        suitable = fit_score > 0
        matched_asset_ids = [best_content_id] if best_content_id and suitable else []
        matched_terms = sorted(best_terms)[:8]
        if suitable and best_content_id is not None:
            reason = f"与《{content_by_id[best_content_id].title}》有资产交集"
        else:
            reason = "你不适合写：与现有资产没有交集"
        results.append(
            HotTopicOut(
                event_id=event.id,
                title=event.title,
                summary=event.summary,
                url=event.url,
                source_published_at=event.source_published_at,
                discovered_at=event.discovered_at,
                freshness_score=round(freshness, 4),
                asset_match_score=fit_score,
                final_score=final_score,
                suitable=suitable,
                fit_reason=reason,
                matched_asset_ids=matched_asset_ids,
                matched_terms=matched_terms,
            )
        )

    results.sort(key=lambda item: (item.suitable, item.final_score), reverse=True)
    return results[:limit]


__all__ = ["list_hot_topics"]
