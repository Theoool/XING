"""反馈回流 service：把发布后的表现折回选题（卡 → 系列 / 来源 / 栏目）。

链路：``topic_cards.expand_task_id → topics.seed_task_id → contents.topic_id →
productions.content_id → publications.production_id → performance_snapshots``。

* 口径（取哪个快照桶、表现分怎么算、分位与 Beta 收缩）在 ``xing.topics.feedback``；
  这里只做取数与折叠；
* **不落表**：读时聚合。样本量小、查询是两条 IN + 三条 GROUP BY，缓存只会带来
  「刚发的稿没进反馈」的困惑；
* 没有已发布卡 → 返回空结构（不造 0 分，也不编系数）。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.content import Content
from xing.models.metrics import PerformanceSnapshot
from xing.models.production import Production, Publication
from xing.models.topic import Topic
from xing.models.topic_ledger import TopicCard, TopicSeries
from xing.schemas.topic_feedback import (
    LedgerFeedbackCardOut,
    LedgerFeedbackGroupOut,
    LedgerFeedbackOut,
)
from xing.topics import feedback

DEFAULT_WINDOW_DAYS = 90
MAX_CARDS = 100


@dataclass
class _CardAgg:
    card: TopicCard
    publications: int = 0
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    saves: int = 0
    completion_values: list[float] = field(default_factory=list)
    last_published_at: datetime | None = None
    platform: str | None = None
    engagement_rate: float | None = None
    completion_rate: float | None = None
    performance: float | None = None
    outcome: float | None = None

    @property
    def interactions(self) -> int:
        return self.likes + self.comments + self.shares + self.saves


def _group_out(
    items: list[tuple[str, str, float]],
) -> list[LedgerFeedbackGroupOut]:
    """把 ``(key, name, 分位)`` 折成组：样本数 = 有分位的卡数；系数经 Beta 收缩。"""
    buckets: dict[tuple[str, str], list[float]] = defaultdict(list)
    for key, name, outcome in items:
        buckets[(key, name)].append(outcome)
    groups: list[LedgerFeedbackGroupOut] = []
    for (key, name), outcomes in buckets.items():
        shrunk = feedback.shrunk_outcome(outcomes)
        groups.append(
            LedgerFeedbackGroupOut(
                key=key,
                name=name,
                published=len(outcomes),
                outcome=round(shrunk, 4),
                factor=feedback.factor_for(shrunk),
            )
        )
    groups.sort(key=lambda item: (item.factor, item.published), reverse=True)
    return groups


async def ledger_feedback(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    window_days: int = DEFAULT_WINDOW_DAYS,
    limit: int = MAX_CARDS,
    now: datetime | None = None,
) -> LedgerFeedbackOut:
    """最近 ``window_days`` 天内发布过的卡的表现 + 分组偏好系数。"""
    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(days=window_days)

    cards = (
        (
            await session.execute(
                select(TopicCard).where(
                    TopicCard.workspace_id == workspace_id,
                    TopicCard.expand_task_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    task_to_card: dict[UUID, TopicCard] = {
        card.expand_task_id: card for card in cards if card.expand_task_id is not None
    }
    if not task_to_card:
        return LedgerFeedbackOut(window_days=window_days)

    topic_rows = (
        await session.execute(
            select(Topic.id, Topic.seed_task_id).where(
                Topic.workspace_id == workspace_id,
                Topic.seed_task_id.in_(list(task_to_card)),
            )
        )
    ).all()
    topic_to_task: dict[UUID, UUID] = {
        topic_id: seed_task_id for topic_id, seed_task_id in topic_rows if seed_task_id is not None
    }
    if not topic_to_task:
        return LedgerFeedbackOut(window_days=window_days)

    content_rows = (
        await session.execute(
            select(Content.id, Content.topic_id).where(
                Content.workspace_id == workspace_id,
                Content.topic_id.in_(list(topic_to_task)),
                Content.deleted_at.is_(None),
            )
        )
    ).all()
    content_to_topic: dict[UUID, UUID] = {
        content_id: topic_id for content_id, topic_id in content_rows if topic_id is not None
    }
    if not content_to_topic:
        return LedgerFeedbackOut(window_days=window_days)

    publication_rows = (
        await session.execute(
            select(
                Publication.id,
                Publication.platform,
                Publication.published_at,
                Production.content_id,
            )
            .join(Production, Production.id == Publication.production_id)
            .where(
                Publication.workspace_id == workspace_id,
                Publication.status == "PUBLISHED",
                Publication.published_at.is_not(None),
                Publication.published_at >= cutoff,
                Production.content_id.in_(list(content_to_topic)),
            )
        )
    ).all()
    if not publication_rows:
        return LedgerFeedbackOut(window_days=window_days)

    publication_ids = [row[0] for row in publication_rows]
    snapshot_rows = (
        (
            await session.execute(
                select(PerformanceSnapshot).where(
                    PerformanceSnapshot.publication_id.in_(publication_ids)
                )
            )
        )
        .scalars()
        .all()
    )
    # 每条发布只取一个桶：越成熟越优先（7D → 30D → 24H → 6H → 1H）。
    best_snapshot: dict[UUID, PerformanceSnapshot] = {}
    for candidate in snapshot_rows:
        current = best_snapshot.get(candidate.publication_id)
        if current is None or feedback.bucket_rank(candidate.age_bucket) < feedback.bucket_rank(
            current.age_bucket
        ):
            best_snapshot[candidate.publication_id] = candidate

    aggs: dict[UUID, _CardAgg] = {card.id: _CardAgg(card=card) for card in task_to_card.values()}
    for publication_id, platform, published_at, content_id in publication_rows:
        topic_id = content_to_topic.get(content_id)
        seed_task_id = topic_to_task.get(topic_id) if topic_id is not None else None
        card = task_to_card.get(seed_task_id) if seed_task_id is not None else None
        if card is None:
            continue
        agg = aggs[card.id]
        agg.publications += 1
        if agg.last_published_at is None or (
            published_at is not None and published_at > agg.last_published_at
        ):
            agg.last_published_at = published_at
            agg.platform = platform
        snap = best_snapshot.get(publication_id)
        if snap is None:
            continue
        agg.views += int(snap.views)
        agg.likes += int(snap.likes)
        agg.comments += int(snap.comments)
        agg.shares += int(snap.shares)
        agg.saves += int(snap.saves)
        if snap.completion_rate is not None:
            agg.completion_values.append(float(snap.completion_rate))

    published = [agg for agg in aggs.values() if agg.publications > 0]
    if not published:
        return LedgerFeedbackOut(window_days=window_days)

    for agg in published:
        if agg.views > 0:
            agg.engagement_rate = agg.interactions / agg.views
        if agg.completion_values:
            agg.completion_rate = sum(agg.completion_values) / len(agg.completion_values)
        agg.performance = feedback.performance_score(
            engagement_rate=agg.engagement_rate,
            completion_rate=agg.completion_rate,
        )

    scored = [agg for agg in published if agg.performance is not None]
    scores = [agg.performance for agg in scored if agg.performance is not None]
    for agg, rank in zip(scored, feedback.percentile_ranks(scores), strict=False):
        agg.outcome = rank

    published.sort(
        key=lambda agg: (
            agg.outcome is None,
            -(agg.outcome if agg.outcome is not None else 0.0),
            -agg.views,
        )
    )

    series_names: dict[UUID, str] = {}
    series_ids = {agg.card.series_id for agg in published if agg.card.series_id is not None}
    if series_ids:
        series_names = {
            row_id: name
            for row_id, name in (
                await session.execute(
                    select(TopicSeries.id, TopicSeries.name).where(
                        TopicSeries.workspace_id == workspace_id,
                        TopicSeries.id.in_(list(series_ids)),
                    )
                )
            ).all()
        }

    total_views = sum(agg.views for agg in published)
    total_interactions = sum(agg.interactions for agg in published)

    return LedgerFeedbackOut(
        window_days=window_days,
        published_cards=len(published),
        total_views=total_views,
        avg_engagement_rate=(
            round(total_interactions / total_views, 6) if total_views > 0 else None
        ),
        cards=[
            LedgerFeedbackCardOut(
                card_id=agg.card.id,
                title=agg.card.title,
                origin=agg.card.origin,
                series_id=agg.card.series_id,
                series_name=(
                    series_names.get(agg.card.series_id) if agg.card.series_id is not None else None
                ),
                pillar_id=agg.card.pillar_id,
                published_count=agg.publications,
                views=agg.views,
                likes=agg.likes,
                comments=agg.comments,
                shares=agg.shares,
                saves=agg.saves,
                engagement_rate=(
                    round(agg.engagement_rate, 6) if agg.engagement_rate is not None else None
                ),
                completion_rate=(
                    round(agg.completion_rate, 4) if agg.completion_rate is not None else None
                ),
                performance=agg.performance,
                outcome=round(agg.outcome, 4) if agg.outcome is not None else None,
                last_published_at=agg.last_published_at,
                platform=agg.platform,
            )
            for agg in published[:limit]
        ],
        by_series=_group_out(
            [
                (
                    str(agg.card.series_id),
                    series_names.get(agg.card.series_id, "未命名系列"),
                    agg.outcome,
                )
                for agg in published
                if agg.card.series_id is not None and agg.outcome is not None
            ]
        ),
        by_origin=_group_out(
            [
                (agg.card.origin, agg.card.origin, agg.outcome)
                for agg in published
                if agg.outcome is not None
            ]
        ),
        by_pillar=_group_out(
            [
                (agg.card.pillar_id, agg.card.pillar_id, agg.outcome)
                for agg in published
                if agg.card.pillar_id and agg.outcome is not None
            ]
        ),
    )


__all__ = ["DEFAULT_WINDOW_DAYS", "MAX_CARDS", "ledger_feedback"]
