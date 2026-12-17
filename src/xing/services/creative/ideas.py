"""Cohesive slice of creative_service: ideas."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.creative import (
    CreativeBrief,
    CreativeFeedback,
    CreativeIdea,
    CreativeSession,
    FeedbackAction,
    IdeaStatus,
    SessionStatus,
)
from xing.models.event import ExternalEvent, SourceType
from xing.models.topic import Topic, TopicEvent, TopicStatus
from xing.schemas.creative import (
    IdeaEvidenceOut,
    IdeaOut,
    IdeaReject,
    IdeaUpdate,
)
from xing.services import activity_service
from xing.services.creative.sessions import _get_row


async def list_ideas(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    session_id: UUID,
    status: str | None = None,
) -> list[IdeaOut]:
    """按 rank 升序返回创意。rank 是入库时算好的，不在这里重排。"""
    await _get_row(session, workspace_id, session_id)

    stmt = select(CreativeIdea).where(
        CreativeIdea.session_id == session_id,
        CreativeIdea.workspace_id == workspace_id,
    )
    if status:
        stmt = stmt.where(CreativeIdea.status == status)
    rows = (await session.execute(stmt.order_by(CreativeIdea.rank))).scalars().all()

    # 引用里的标题现查：标题会改，创意不该跟着变。
    asset_ids = {UUID(item) for row in rows for item in (row.source_asset_ids or [])}
    asset_ids.update(
        UUID(str(item["asset_id"])) for row in rows for item in (row.evidence_refs or [])
    )
    titles: dict[UUID, str] = {}
    if asset_ids:
        titles = {
            item[0]: item[1]
            for item in (
                await session.execute(
                    select(Content.id, Content.title).where(
                        Content.workspace_id == workspace_id,
                        Content.id.in_(asset_ids),
                    )
                )
            ).all()
        }

    return [
        IdeaOut(
            id=row.id,
            session_id=row.session_id,
            idea_type=row.idea_type,
            rank=row.rank,
            title=row.title,
            one_liner=row.one_liner,
            thesis=row.thesis,
            angle=row.angle,
            why_now=row.why_now,
            why_you=row.why_you,
            audience=row.audience,
            format=row.format,
            evidence_refs=[
                IdeaEvidenceOut(
                    signal_id=UUID(item["signal_id"]),
                    asset_id=UUID(item["asset_id"]),
                    asset_version=int(item["asset_version"]),
                    quote=str(item["quote"]),
                    title=item.get("title") or titles.get(UUID(item["asset_id"])),
                    source_type=str(item.get("source_type") or "CONTENT"),
                    url=item.get("url"),
                )
                for item in (row.evidence_refs or [])
            ],
            source_asset_ids=[UUID(item) for item in (row.source_asset_ids or [])],
            asset_gap=row.asset_gap,
            differentiation=row.differentiation,
            risk=row.risk,
            first_step=row.first_step,
            fit_score=row.fit_score,
            novelty_score=row.novelty_score,
            risk_score=row.risk_score,
            effort_score=row.effort_score,
            basis=row.basis or {},
            status=row.status,
            created_at=row.created_at,
        )
        for row in rows
    ]


async def _get_idea_row(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID
) -> CreativeIdea:
    row = await session.scalar(
        select(CreativeIdea).where(
            CreativeIdea.id == idea_id,
            CreativeIdea.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "IDEA_NOT_FOUND", "创意不存在")
    return row


async def get_idea(session: AsyncSession, *, workspace_id: UUID, idea_id: UUID) -> IdeaOut:
    row = await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    ideas = await list_ideas(session, workspace_id=workspace_id, session_id=row.session_id)
    return next(item for item in ideas if item.id == idea_id)


async def update_idea(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    idea_id: UUID,
    payload: IdeaUpdate,
    user_id: UUID,
) -> IdeaOut:
    row = await session.scalar(
        select(CreativeIdea)
        .where(
            CreativeIdea.id == idea_id,
            CreativeIdea.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(404, "IDEA_NOT_FOUND", "创意不存在")
    if row.status == IdeaStatus.ARCHIVED:
        raise ApiError(409, "IDEA_ARCHIVED", "已归档的创意不能编辑")

    changed = payload.model_dump(exclude_unset=True)
    if not changed:
        raise ApiError(422, "EMPTY_UPDATE", "没有要修改的字段")
    for field, value in changed.items():
        if field != "asset_gap" and value is None:
            raise ApiError(422, "NULL_FIELD", f"{field} 不能为 null")
    for field, value in changed.items():
        if field == "asset_gap":
            row.asset_gap = {"missing": value} if value else None
        else:
            setattr(row, field, value)
    row.updated_at = datetime.now(UTC)
    session.add(
        CreativeFeedback(
            workspace_id=workspace_id,
            idea_id=idea_id,
            action=FeedbackAction.EDIT,
            edited_fields={key: value for key, value in changed.items()},
            created_by=user_id,
        )
    )
    await session.commit()
    return await get_idea(session, workspace_id=workspace_id, idea_id=idea_id)


async def select_idea(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID, user_id: UUID
) -> IdeaOut:
    row = await session.scalar(
        select(CreativeIdea)
        .where(
            CreativeIdea.id == idea_id,
            CreativeIdea.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(404, "IDEA_NOT_FOUND", "创意不存在")
    if row.status == IdeaStatus.ARCHIVED:
        raise ApiError(409, "IDEA_ARCHIVED", "已归档的创意不能采纳")
    if row.status != IdeaStatus.SELECTED:
        await session.execute(
            update(CreativeIdea)
            .where(
                CreativeIdea.session_id == row.session_id,
                CreativeIdea.workspace_id == workspace_id,
                CreativeIdea.status == IdeaStatus.SELECTED,
            )
            .values(status=IdeaStatus.PROPOSED, updated_at=func.now())
        )
        row.status = IdeaStatus.SELECTED
        row.updated_at = datetime.now(UTC)
        session.add(
            CreativeFeedback(
                workspace_id=workspace_id,
                idea_id=idea_id,
                action=FeedbackAction.ACCEPT,
                created_by=user_id,
            )
        )
        session_row = await session.get(CreativeSession, row.session_id)
        if session_row is not None:
            session_row.status = SessionStatus.SELECTED
            session_row.updated_at = datetime.now(UTC)
        await activity_service.record(
            session,
            workspace_id=workspace_id,
            actor_id=user_id,
            source="CREATIVE",
            event_type="creative.accepted",
            importance=4,
            entity_type="creative_idea",
            entity_id=idea_id,
            payload={"session_id": str(row.session_id), "title": row.title},
            dedupe_key=f"creative:{idea_id}:accepted",
        )
        await session.commit()
    return await get_idea(session, workspace_id=workspace_id, idea_id=idea_id)


async def reject_idea(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    idea_id: UUID,
    payload: IdeaReject,
    user_id: UUID,
) -> IdeaOut:
    row = await session.scalar(
        select(CreativeIdea)
        .where(
            CreativeIdea.id == idea_id,
            CreativeIdea.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if row is None:
        raise ApiError(404, "IDEA_NOT_FOUND", "创意不存在")
    if row.status == IdeaStatus.ARCHIVED:
        raise ApiError(409, "IDEA_ARCHIVED", "已归档的创意不能拒绝")
    if row.status != IdeaStatus.REJECTED:
        previous = row.status
        row.status = IdeaStatus.REJECTED
        row.updated_at = datetime.now(UTC)
        session.add(
            CreativeFeedback(
                workspace_id=workspace_id,
                idea_id=idea_id,
                action=FeedbackAction.REJECT,
                reason_code=payload.reason_code,
                reason_text=payload.reason_text,
                created_by=user_id,
            )
        )
        if previous == IdeaStatus.SELECTED:
            session_row = await session.get(CreativeSession, row.session_id)
            if session_row is not None:
                session_row.status = SessionStatus.IDEAS_READY
                session_row.updated_at = datetime.now(UTC)
        await session.commit()
    return await get_idea(session, workspace_id=workspace_id, idea_id=idea_id)


def _quote_digest(quote: str) -> str:
    return hashlib.sha1(quote.encode("utf-8")).hexdigest()[:12]


async def _ensure_topic_for_idea(
    session: AsyncSession, *, workspace_id: UUID, idea: CreativeIdea
) -> UUID:
    """给创意卡建一条可被写稿链路引用的选题。

    幂等键用 ``topics.brief->>'creative_idea_id'``：重跑 create_brief 时
    不能再建一条新选题，否则同一篇稿子会有两个来源，追溯就没有意义了。
    """
    existing = await session.scalar(
        select(Topic.id).where(
            Topic.workspace_id == workspace_id,
            Topic.brief["creative_idea_id"].astext == str(idea.id),
        )
    )
    if existing is not None:
        return existing

    topic = Topic(
        workspace_id=workspace_id,
        title=idea.title[:200],
        description=idea.one_liner,
        status=TopicStatus.SELECTED,
        brief={
            "creative_idea_id": str(idea.id),
            "creative_session_id": str(idea.session_id),
            "angle": idea.angle,
            "audience": idea.audience,
            "thesis": idea.thesis,
            "why_now": idea.why_now,
            "differentiator": idea.differentiation,
            "counterpoints": [],
        },
        selected_at=datetime.now(UTC),
    )
    session.add(topic)
    await session.flush()
    return topic.id


async def _ensure_asset_event(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    asset_id: UUID,
    ref: dict,
    quote: str,
) -> UUID:
    """把「我的旧文里的一句话」落成一条可编号的 ASSET 事件。

    复用 ``external_events`` 而不是另建一张表：写稿链路的编号不变量是
    「简报编号 = 正文编号 = topic_events 里能反查到的证据」，多一条并行通路
    就多一处会漂的地方。``source_type='ASSET'`` 让「这不是外部新闻」可被查询，
    热门话题与事件列表据此过滤。
    """
    version = int(ref.get("asset_version") or 0)
    external_id = f"asset:{asset_id}:v{version}:{_quote_digest(quote)}"
    inserted = await session.scalar(
        pg_insert(ExternalEvent)
        .values(
            workspace_id=workspace_id,
            source_type=SourceType.ASSET,
            source_kind="UGC",
            external_id=external_id,
            title=str(ref.get("title") or "我的旧文")[:200],
            summary=quote,
            url=ref.get("url") or None,
            raw_payload={
                "content_id": str(asset_id),
                "asset_version": version,
                "source_label": "我的旧文",
            },
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "source_type", "external_id"])
        .returning(ExternalEvent.id)
    )
    if inserted is not None:
        return inserted

    existing = await session.scalar(
        select(ExternalEvent.id).where(
            ExternalEvent.workspace_id == workspace_id,
            ExternalEvent.source_type == SourceType.ASSET,
            ExternalEvent.external_id == external_id,
        )
    )
    if existing is None:
        raise ApiError(500, "ASSET_EVENT_MISSING", "资产证据落库失败")
    return existing


async def _link_idea_evidence(
    session: AsyncSession, *, workspace_id: UUID, topic_id: UUID, idea: CreativeIdea
) -> list[int]:
    """把创意的可点回引用挂到选题上，返回它们在正文里的编号。

    编号由 ``weight`` 锁定（1.00, 0.99, …），因为 ``load_citable_evidence``
    按 ``weight DESC`` 排序。只用 ``created_at`` 排序不够：同一事务里插入的
    行时间戳相同，顺序只能由主键决定，而主键是随机的。
    """
    linked: list[int] = []
    seen: set[UUID] = set()
    for ref in idea.evidence_refs or []:
        if not isinstance(ref, dict):
            continue
        quote = str(ref.get("quote") or "").strip()
        if not quote:
            continue
        try:
            asset_id = UUID(str(ref.get("asset_id")))
        except (TypeError, ValueError):
            continue

        source_type = str(ref.get("source_type") or "CONTENT")
        if source_type == "OPINION_STANCE":
            # 选题调研收集的外部立场：asset_id 本身就是 external_event id。
            event_id = await session.scalar(
                select(ExternalEvent.id).where(
                    ExternalEvent.id == asset_id,
                    ExternalEvent.workspace_id == workspace_id,
                )
            )
            if event_id is None or event_id in seen:
                continue
        else:
            event_id = await _ensure_asset_event(
                session, workspace_id=workspace_id, asset_id=asset_id, ref=ref, quote=quote
            )
            if event_id in seen:
                continue

        seen.add(event_id)
        index = len(linked) + 1
        await session.execute(
            pg_insert(TopicEvent)
            .values(
                topic_id=topic_id,
                event_id=event_id,
                role="PRIMARY",
                quote=quote,
                weight=Decimal("1.0") - Decimal(index - 1) / Decimal(100),
            )
            .on_conflict_do_nothing(index_elements=["topic_id", "event_id"])
        )
        linked.append(index)
    return linked


async def delete_idea(session: AsyncSession, *, workspace_id: UUID, idea_id: UUID) -> None:
    """删掉一条创意。

    已经产出简报的创意不允许删：简报是下游写作的输入，删掉创意会让
    那份简报变成孤儿（``creative_briefs.idea_id`` 是 CASCADE，会一起消失）。
    要删先删简报，或者干脆拒绝 —— 这里选拒绝，并说清原因。
    """
    row = await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    has_brief = await session.scalar(
        select(func.count())
        .select_from(CreativeBrief)
        .where(
            CreativeBrief.workspace_id == workspace_id,
            CreativeBrief.idea_id == idea_id,
        )
    )
    if has_brief:
        raise ApiError(
            409, "IDEA_HAS_BRIEF", "这条创意已经写了简报，删掉会连带删掉简报；先处理简报再删"
        )
    await session.delete(row)
    await session.commit()


def _is_uuid(value: Any) -> bool:
    try:
        UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False


async def promote_idea_to_topic(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID
) -> UUID:
    """把一条创意提升为选题。幂等：同一 idea 只产生一条 topic。

    资产派生选题的证据来自作者旧文，不是外部舆论；因此 ``brief.opinion``
    标记为 ASSET，并保留 evidence_refs，让选题闸门与工作台都能看到出处。
    """
    idea = await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    if idea.status == IdeaStatus.REJECTED:
        raise ApiError(409, "IDEA_REJECTED", "已拒绝的创意不能提升为选题")

    existing = await session.scalar(
        select(Topic.id).where(
            Topic.workspace_id == workspace_id,
            Topic.brief["idea_id"].as_string() == str(idea_id),
        )
    )
    if existing is not None:
        return existing

    brief = {
        "stage": "ASSET",
        "origin": "ASSET",
        "idea_id": str(idea.id),
        "session_id": str(idea.session_id),
        "thesis": idea.thesis,
        "angle": idea.angle,
        "audience": idea.audience,
        "why_now": idea.why_now,
        "source_asset_ids": list(idea.source_asset_ids or []),
        "evidence_refs": list(idea.evidence_refs or []),
        "stances": [],
        "opinion": {
            "checked": True,
            "verdict": "GROUNDED",
            "source": "ASSET",
            "coverage": {
                "asset_count": len(idea.source_asset_ids or []),
                "evidence_count": len(idea.evidence_refs or []),
            },
        },
    }
    topic = Topic(
        workspace_id=workspace_id,
        seed_task_id=None,
        seed_event_id=None,
        primary_event_id=None,
        title=idea.title[:500],
        description=idea.one_liner or idea.angle,
        status=TopicStatus.RECOMMENDED,
        trend_score=None,
        relevance_score=Decimal(str(idea.fit_score)) / 100,
        potential_score=Decimal(str(idea.novelty_score)) / 100,
        risk_score=Decimal(str(idea.risk_score)) / 100,
        brief=brief,
    )
    session.add(topic)
    await session.commit()
    await session.refresh(topic)
    return topic.id
