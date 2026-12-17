"""发布登记与指标录入。

复盘闭环的第一段不是分析，而是**先有数**：``publications`` 与
``performance_snapshots`` 已经存在，但此前没有任何写入路径。这里只做两件
确定性的事：

- 登记发布：找/建当前版本的 production，再写 publication；
- 录指标：按 ``(publication_id, age_bucket)`` UPSERT，不追加重复快照。

不在这里做「哪篇更好」的判断 —— 样本量够之前，那是周报候选的事。
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.metrics import PerformanceSnapshot
from xing.models.production import Production, Publication
from xing.schemas.production import (
    MetricsRecord,
    PerformanceSnapshotOut,
    PublicationOut,
    PublicationRegister,
)
from xing.services import activity_service


async def register_publication(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    user_id: UUID,
    payload: PublicationRegister,
) -> PublicationOut:
    content = await session.get(Content, content_id)
    if content is None or content.workspace_id != workspace_id or content.deleted_at is not None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")
    if not content.current_version_number:
        raise ApiError(422, "CONTENT_EMPTY", "内容还没有版本，不能登记发布")

    production = await session.scalar(
        select(Production)
        .where(
            Production.workspace_id == workspace_id,
            Production.content_id == content_id,
            Production.content_version_number == content.current_version_number,
        )
        .order_by(Production.created_at.desc())
        .limit(1)
    )
    now = datetime.now(UTC)
    if production is None:
        production = Production(
            workspace_id=workspace_id,
            content_id=content_id,
            content_version_number=content.current_version_number,
            status="SUCCEEDED",
            production_type="OTHER",
            output_uri=payload.publish_url,
            started_at=now,
            completed_at=now,
        )
        session.add(production)
        await session.flush()

    published_at = payload.published_at or now
    publication = Publication(
        workspace_id=workspace_id,
        production_id=production.id,
        platform=payload.platform,
        status="PUBLISHED",
        publish_url=payload.publish_url,
        external_post_id=payload.external_post_id,
        published_at=published_at,
    )
    session.add(publication)
    await session.flush()

    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="CONTENT",
        event_type="content.published",
        importance=3,
        entity_type="publication",
        entity_id=publication.id,
        payload={
            "content_id": str(content_id),
            "platform": payload.platform,
            "publish_url": payload.publish_url,
        },
        dedupe_key=f"publish:{publication.id}",
        commit=False,
    )
    await session.commit()
    await session.refresh(publication)
    return PublicationOut(
        id=publication.id,
        content_id=content_id,
        production_id=publication.production_id,
        platform=publication.platform,
        status=publication.status,
        publish_url=publication.publish_url,
        external_post_id=publication.external_post_id,
        published_at=publication.published_at,
        created_at=publication.created_at,
    )


async def record_metrics(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    publication_id: UUID,
    payload: MetricsRecord,
) -> PerformanceSnapshotOut:
    publication = await session.get(Publication, publication_id)
    if publication is None or publication.workspace_id != workspace_id:
        raise ApiError(404, "PUBLICATION_NOT_FOUND", "发布记录不存在")

    engagement = (
        Decimal(payload.likes + payload.comments + payload.shares + payload.saves)
        / Decimal(payload.views)
        if payload.views > 0
        else None
    )
    values = {
        "workspace_id": workspace_id,
        "publication_id": publication_id,
        "age_bucket": payload.age_bucket,
        "views": payload.views,
        "likes": payload.likes,
        "comments": payload.comments,
        "shares": payload.shares,
        "saves": payload.saves,
        "followers_gained": payload.followers_gained,
        "watch_time_ms": payload.watch_time_ms,
        "completion_rate": (
            Decimal(str(payload.completion_rate)) if payload.completion_rate is not None else None
        ),
        "engagement_rate": engagement,
        "raw_metrics": payload.raw_metrics,
    }
    update: dict[str, Any] = {
        key: value
        for key, value in values.items()
        if key not in {"workspace_id", "publication_id", "age_bucket"}
    }
    update["captured_at"] = func.now()
    snapshot_id = await session.scalar(
        pg_insert(PerformanceSnapshot)
        .values(**values)
        .on_conflict_do_update(
            index_elements=["publication_id", "age_bucket"], set_=update
        )
        .returning(PerformanceSnapshot.id)
    )
    await session.commit()
    row = await session.get(PerformanceSnapshot, snapshot_id)
    assert row is not None
    return PerformanceSnapshotOut(
        id=row.id,
        publication_id=row.publication_id,
        age_bucket=row.age_bucket,  # type: ignore[arg-type]
        captured_at=row.captured_at,
        views=row.views,
        likes=row.likes,
        comments=row.comments,
        shares=row.shares,
        saves=row.saves,
        followers_gained=row.followers_gained,
        watch_time_ms=row.watch_time_ms,
        completion_rate=float(row.completion_rate) if row.completion_rate is not None else None,
        engagement_rate=float(row.engagement_rate) if row.engagement_rate is not None else None,
    )


PUBLICATION_AGE_ORDER = {"1H": 0, "6H": 1, "24H": 2, "7D": 3, "30D": 4}


def _publication_out(row: Publication, content_id: UUID) -> PublicationOut:
    return PublicationOut(
        id=row.id,
        content_id=content_id,
        production_id=row.production_id,
        platform=row.platform,
        status=row.status,
        publish_url=row.publish_url,
        external_post_id=row.external_post_id,
        published_at=row.published_at,
        created_at=row.created_at,
    )


def _snapshot_out(row: PerformanceSnapshot) -> PerformanceSnapshotOut:
    return PerformanceSnapshotOut(
        id=row.id,
        publication_id=row.publication_id,
        age_bucket=row.age_bucket,  # type: ignore[arg-type]
        captured_at=row.captured_at,
        views=row.views,
        likes=row.likes,
        comments=row.comments,
        shares=row.shares,
        saves=row.saves,
        followers_gained=row.followers_gained,
        watch_time_ms=row.watch_time_ms,
        completion_rate=float(row.completion_rate) if row.completion_rate is not None else None,
        engagement_rate=float(row.engagement_rate) if row.engagement_rate is not None else None,
    )


async def list_publications(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    content_id: UUID,
    limit: int = 50,
) -> list[PublicationOut]:
    content = await session.get(Content, content_id)
    if content is None or content.workspace_id != workspace_id or content.deleted_at is not None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "内容不存在")

    rows = (
        await session.execute(
            select(Publication)
            .join(Production, Production.id == Publication.production_id)
            .where(
                Publication.workspace_id == workspace_id,
                Production.content_id == content_id,
            )
            .order_by(Publication.created_at.desc(), Publication.id.desc())
            .limit(limit)
        )
    ).scalars()
    return [_publication_out(row, content_id) for row in rows]


async def list_metrics(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    publication_id: UUID,
) -> list[PerformanceSnapshotOut]:
    publication = await session.get(Publication, publication_id)
    if publication is None or publication.workspace_id != workspace_id:
        raise ApiError(404, "PUBLICATION_NOT_FOUND", "发布记录不存在")

    rows = (
        await session.execute(
            select(PerformanceSnapshot).where(
                PerformanceSnapshot.workspace_id == workspace_id,
                PerformanceSnapshot.publication_id == publication_id,
            )
        )
    ).scalars()
    ordered = sorted(rows, key=lambda row: PUBLICATION_AGE_ORDER.get(row.age_bucket, 99))
    return [_snapshot_out(row) for row in ordered]


__all__ = [
    "list_metrics",
    "list_publications",
    "record_metrics",
    "register_publication",
]
