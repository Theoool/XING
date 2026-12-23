"""内容缺口 service：竞品在问（``owner=competitor`` 且 OPEN）、我还没答的问题。

判定规则在 ``xing.topics.gap``（纯函数）；这里只做取数、计数与排序。

* 覆盖集 = 非 competitor 的问题（自己的号 / 手动录入）∪ 任何 ``ANSWERED`` 的问题；
* 覆盖 = 与覆盖集最高相似度 ≥ ``SIMILARITY_THRESHOLD``；
* 缺口按「被问次数」降序，其次最近被问，其次相似度低的在前。
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.models.topic_ledger import AudienceQuestion
from xing.schemas.topic_gap import TopicGapItemOut, TopicGapOut
from xing.topics import gap

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def _comment_ids(question: AudienceQuestion) -> list[str]:
    ref = question.source_ref if isinstance(question.source_ref, dict) else {}
    raw = ref.get("comment_ids")
    if isinstance(raw, list):
        return [str(item) for item in raw]
    return []


def _author_id(question: AudienceQuestion) -> str | None:
    ref = question.source_ref if isinstance(question.source_ref, dict) else {}
    value = ref.get("author_id")
    return str(value) if value else None


async def list_gaps(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    limit: int = DEFAULT_LIMIT,
    min_frequency: int = 1,
) -> TopicGapOut:
    """算出当前工作区的「内容缺口」清单。"""
    rows = list(
        (
            await session.execute(
                select(AudienceQuestion).where(AudienceQuestion.workspace_id == workspace_id)
            )
        ).scalars()
    )

    competitor = [q for q in rows if gap.owner_of(q.source_ref) == "competitor"]
    # 覆盖集：不是竞品的问题（自己的号 / 手动录入）＋ 任何已答过的（含竞品自己已答）。
    coverage_texts = [
        q.question
        for q in rows
        if gap.owner_of(q.source_ref) != "competitor" or q.status == "ANSWERED"
    ]

    open_rows = [q for q in competitor if q.status == "OPEN"]
    covered = 0
    candidates: list[tuple[float, AudienceQuestion]] = []
    for q in open_rows:
        similarity = gap.coverage_similarity(q.question, coverage_texts)
        if similarity >= gap.SIMILARITY_THRESHOLD:
            covered += 1
            continue
        if q.frequency < min_frequency:
            continue
        candidates.append((similarity, q))

    candidates.sort(
        key=lambda pair: (
            -pair[1].frequency,
            -pair[1].last_asked_at.timestamp(),
            pair[0],
        )
    )
    top = max(1, min(limit, MAX_LIMIT))
    items = [
        TopicGapItemOut(
            question_id=q.id,
            question=q.question,
            audience=q.audience,
            frequency=q.frequency,
            last_asked_at=q.last_asked_at,
            similarity=round(similarity, 4),
            comment_ids=_comment_ids(q),
            author_id=_author_id(q),
        )
        for similarity, q in candidates[:top]
    ]
    return TopicGapOut(
        competitor_total=len(competitor),
        open=len(open_rows),
        covered=covered,
        gaps=len(candidates),
        items=items,
    )


__all__ = ["DEFAULT_LIMIT", "MAX_LIMIT", "list_gaps"]
