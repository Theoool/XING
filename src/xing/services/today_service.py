"""今天工作台聚合。

今天页只需要三类只读数据：作品摘要、待判断选题与热点线索。把它们合成一个
响应，既消除浏览器侧的四个并行请求，也避免前端自己拼一份服务端口径。
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.editorial.presentation import next_label, progress, stage_label
from xing.models.content import Content
from xing.models.topic import Topic
from xing.schemas.today import TodayWorkOut, WorkspaceTodayOut
from xing.services import editorial_service, lead_service, topic_service

_WORK_LIMIT = 50
_TOPIC_LIMIT = 100
_LEAD_LIMIT = 50


async def get_today(session: AsyncSession, *, workspace_id: UUID) -> WorkspaceTodayOut:
    runs = await editorial_service.list_runs(
        session, workspace_id=workspace_id, limit=_WORK_LIMIT
    )
    topics = await topic_service.list_topics(
        session, workspace_id=workspace_id, status=None, limit=_TOPIC_LIMIT
    )
    leads = await lead_service.list_leads_out(
        session, workspace_id=workspace_id, kind="hot", limit=_LEAD_LIMIT
    )

    topic_titles = {topic.id: topic.title for topic in topics}
    missing_topic_ids = {
        run.topic_id
        for run in runs
        if run.topic_id is not None and run.topic_id not in topic_titles
    }
    if missing_topic_ids:
        rows = await session.execute(
            select(Topic.id, Topic.title).where(
                Topic.workspace_id == workspace_id,
                Topic.id.in_(missing_topic_ids),
            )
        )
        topic_titles.update({row.id: row.title for row in rows})

    content_ids = {run.content_id for run in runs if run.content_id is not None}
    content_titles: dict[UUID, str] = {}
    if content_ids:
        rows = await session.execute(
            select(Content.id, Content.title).where(
                Content.workspace_id == workspace_id,
                Content.id.in_(content_ids),
            )
        )
        content_titles = {row.id: row.title for row in rows}

    works = []
    for run in runs:
        topic_title = topic_titles.get(run.topic_id) if run.topic_id is not None else None
        content_title = content_titles.get(run.content_id) if run.content_id is not None else None
        title = topic_title or content_title or f"作品 {str(run.id)[:6]}"
        raw_reason = (run.state or {}).get("reason")
        works.append(
            TodayWorkOut(
                id=run.id,
                origin=run.origin,
                stage=run.stage,
                stage_label=stage_label(run.stage),
                status=run.status,
                topic_id=run.topic_id,
                content_id=run.content_id,
                title=title,
                progress=progress(status=run.status, stage=run.stage),
                next_label=next_label(status=run.status, stage=run.stage),
                reason=str(raw_reason) if raw_reason else None,
                updated_at=run.updated_at,
            )
        )

    return WorkspaceTodayOut(
        generated_at=datetime.now(UTC),
        works=works,
        topics=topics,
        leads=leads,
    )


__all__ = ["get_today"]
