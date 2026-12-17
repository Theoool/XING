"""选题 ↔ 知识的连接层（K3）与人工事件（K4）。

三件事只在这里做：

1. **关系写入**：一行 = 一条原子以一个明确关系挂在一个选题上。关系可删，
   被否掉的先留行再删，因为「被召回又被否掉」是最值钱的排序信号。
2. **证据包**：``topic.context`` 一次返回模型需要的一整包信息，而不是让它
   用五六次单点调用去拼。读取路径不写业务表，只读。
3. **状态机**：AI 只能写 ``PENDING``；``CONFIRMED`` / ``REJECTED`` 必须由人
   动作触发，且状态变化与 ``knowledge_usage_events`` 在同一个事务里提交。
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.knowledge import usage
from xing.models.content import Content
from xing.models.knowledge import (
    KnowledgeAsset,
    KnowledgeItem,
    KnowledgeTemplate,
    TopicKnowledge,
)
from xing.models.lead import WorkspaceBrief
from xing.models.topic import Topic
from xing.schemas.knowledge import (
    ItemTopicRef,
    TopicKnowledgeCreate,
    TopicKnowledgeOut,
    TopicKnowledgeRelation,
    TopicKnowledgeState,
    TopicKnowledgeUpdate,
)
from xing.services import memory_service

RELATIONS: frozenset[str] = frozenset({"SUPPORTS", "CONTRASTS", "CONTEXT", "SOURCE"})
STATES: frozenset[str] = frozenset({"PENDING", "CONFIRMED", "REJECTED"})

#: 证据包最多带多少条。再多也不会让模型写得更好，只会把预算吃满。
EVIDENCE_LIMIT = 8
#: 单条引文上限。``body`` 永远不进证据包 —— 它是整篇文档时会把预算一次烧光。
QUOTE_CHARS = 240


def _check_relation(value: str) -> str:
    if value not in RELATIONS:
        raise ApiError(422, "INVALID_RELATION", f"未知的选题知识关系: {value}")
    return value


def _check_state(value: str) -> str:
    if value not in STATES:
        raise ApiError(422, "INVALID_STATE", f"未知的选题知识状态: {value}")
    return value


async def _require_topic(session: AsyncSession, *, workspace_id: UUID, topic_id: UUID) -> Topic:
    topic = await session.get(Topic, topic_id)
    if topic is None or topic.workspace_id != workspace_id:
        raise ApiError(404, "TOPIC_NOT_FOUND", "没有这个选题")
    return topic


async def _require_item(
    session: AsyncSession, *, workspace_id: UUID, item_id: UUID
) -> KnowledgeItem:
    item = await session.get(KnowledgeItem, item_id)
    if item is None or item.workspace_id != workspace_id:
        raise ApiError(404, "ITEM_NOT_FOUND", "没有这条知识")
    return item


def _quote(item: KnowledgeItem) -> str:
    text = item.evidence_quote or item.body
    flat = " ".join(text.split())
    if len(flat) <= QUOTE_CHARS:
        return flat
    return f"{flat[:QUOTE_CHARS]}…"


async def _row_to_out(
    session: AsyncSession, row: TopicKnowledge
) -> TopicKnowledgeOut:
    item = await session.get(KnowledgeItem, row.item_id)
    if item is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "没有这条知识")
    source = ""
    title = item.title
    if item.asset_id is not None:
        asset = await session.get(KnowledgeAsset, item.asset_id)
        if asset is not None:
            source = asset.filename
    elif item.source_asset_id is not None:
        content = await session.get(Content, item.source_asset_id)
        if content is not None:
            source = content.title
            title = title or content.title
    return TopicKnowledgeOut(
        topic_id=row.topic_id,
        item_id=row.item_id,
        relation=row.relation,  # type: ignore[arg-type]
        weight=float(row.weight),
        state=row.state,  # type: ignore[arg-type]
        note=row.note,
        created_at=row.created_at,
        item_title=title,
        item_kind=item.kind,  # type: ignore[arg-type]
        item_library=item.library,  # type: ignore[arg-type]
        quote=_quote(item),
        source_grade=item.source_grade,  # type: ignore[arg-type]
        source=source,
    )


async def link(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    payload: TopicKnowledgeCreate,
    created_by: UUID | None = None,
    commit: bool = True,
) -> TopicKnowledgeOut:
    """建立一条关系。AI 与人共用，状态由调用方随后决定。

    重复挂同一条关系是更新权重 / 备注，不是插入第二行：主键本来就是
    ``(topic_id, item_id, relation)``。
    """
    await _require_topic(session, workspace_id=workspace_id, topic_id=topic_id)
    await _require_item(session, workspace_id=workspace_id, item_id=payload.item_id)
    relation = _check_relation(payload.relation)

    row = await session.scalar(
        select(TopicKnowledge).where(
            TopicKnowledge.workspace_id == workspace_id,
            TopicKnowledge.topic_id == topic_id,
            TopicKnowledge.item_id == payload.item_id,
            TopicKnowledge.relation == relation,
        )
    )
    if row is None:
        row = TopicKnowledge(
            workspace_id=workspace_id,
            topic_id=topic_id,
            item_id=payload.item_id,
            relation=relation,
            weight=payload.weight,
            state="PENDING",
            note=payload.note,
            created_by=created_by,
        )
        session.add(row)
    else:
        row.weight = Decimal(str(payload.weight))
        if payload.note is not None:
            row.note = payload.note
        if created_by is not None:
            row.created_by = created_by

    if commit:
        await session.commit()
        await session.refresh(row)
    else:
        await session.flush()
    return await _row_to_out(session, row)


async def set_state(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    item_id: UUID,
    payload: TopicKnowledgeUpdate,
    user_id: UUID,
) -> TopicKnowledgeOut:
    """人工确认 / 否掉一条关系，并把这次判断写成事件。

    同一个状态重复提交不重复记事件：状态机只在「变化」时产生事实。
    """
    relation = _check_relation(payload.relation)
    state = _check_state(payload.state)

    row = await session.scalar(
        select(TopicKnowledge).where(
            TopicKnowledge.workspace_id == workspace_id,
            TopicKnowledge.topic_id == topic_id,
            TopicKnowledge.item_id == item_id,
            TopicKnowledge.relation == relation,
        )
    )
    if row is None:
        raise ApiError(404, "LINK_NOT_FOUND", "这条知识没有挂在这个选题上")

    previous = row.state
    row.state = state
    if payload.note is not None:
        row.note = payload.note
    row.created_by = user_id

    if state != previous and state in {"CONFIRMED", "REJECTED"}:
        await usage.record_event(
            session,
            workspace_id=workspace_id,
            item_id=item_id,
            event_type="ACCEPTED" if state == "CONFIRMED" else "REJECTED",
            topic_id=topic_id,
        )

    await session.commit()
    await session.refresh(row)
    return await _row_to_out(session, row)


async def unlink(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    item_id: UUID,
    relation: str = "SUPPORTS",
    user_id: UUID | None = None,
) -> None:
    """删掉一条关系；删之前把「人否掉」记成事件。

    删除是清理动作，但也是判断：这条素材不该出现在这个选题里。事件保留下来，
    关系行不必保留。
    """
    relation = _check_relation(relation)
    row = await session.scalar(
        select(TopicKnowledge).where(
            TopicKnowledge.workspace_id == workspace_id,
            TopicKnowledge.topic_id == topic_id,
            TopicKnowledge.item_id == item_id,
            TopicKnowledge.relation == relation,
        )
    )
    if row is None:
        raise ApiError(404, "LINK_NOT_FOUND", "这条知识没有挂在这个选题上")

    if row.state != "REJECTED":
        await usage.record_event(
            session,
            workspace_id=workspace_id,
            item_id=item_id,
            event_type="REJECTED",
            topic_id=topic_id,
        )
    await session.delete(row)
    await session.commit()


async def list_links(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    topic_id: UUID,
    state: TopicKnowledgeState | None = None,
    relation: TopicKnowledgeRelation | None = None,
    include_rejected: bool = True,
    limit: int = 100,
) -> list[TopicKnowledgeOut]:
    # 一次 JOIN 取回列表需要的全部字段。逐行回库会让一个 200 条关系的选题
    # 变成 400 次往返，而 ``topic.context`` 的整个意义就是「一次调用」。
    stmt = (
        select(
            TopicKnowledge,
            KnowledgeItem.title,
            KnowledgeItem.kind,
            KnowledgeItem.library,
            KnowledgeItem.evidence_quote,
            KnowledgeItem.body,
            KnowledgeItem.source_grade,
            KnowledgeAsset.filename,
            Content.title.label("content_title"),
        )
        .join(KnowledgeItem, KnowledgeItem.id == TopicKnowledge.item_id)
        .outerjoin(KnowledgeAsset, KnowledgeAsset.id == KnowledgeItem.asset_id)
        .outerjoin(Content, Content.id == KnowledgeItem.source_asset_id)
        .where(
            TopicKnowledge.workspace_id == workspace_id,
            TopicKnowledge.topic_id == topic_id,
        )
        .order_by(TopicKnowledge.created_at.desc())
        .limit(limit)
    )
    if state is not None:
        stmt = stmt.where(TopicKnowledge.state == state)
    elif not include_rejected:
        stmt = stmt.where(TopicKnowledge.state != "REJECTED")
    if relation is not None:
        stmt = stmt.where(TopicKnowledge.relation == relation)

    rows = (await session.execute(stmt)).all()
    result: list[TopicKnowledgeOut] = []
    for row in rows:
        link = row.TopicKnowledge
        text = row.evidence_quote or row.body
        flat = " ".join(text.split())
        quote = flat if len(flat) <= QUOTE_CHARS else f"{flat[:QUOTE_CHARS]}…"
        result.append(
            TopicKnowledgeOut(
                topic_id=link.topic_id,
                item_id=link.item_id,
                relation=link.relation,  # type: ignore[arg-type]
                weight=float(link.weight),
                state=link.state,  # type: ignore[arg-type]
                note=link.note,
                created_at=link.created_at,
                item_title=row.title or row.content_title,
                item_kind=row.kind,  # type: ignore[arg-type]
                item_library=row.library,  # type: ignore[arg-type]
                quote=quote,
                source_grade=row.source_grade,  # type: ignore[arg-type]
                source=row.filename or row.content_title or "",
            )
        )
    return result


async def list_topics_for_item(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    item_id: UUID,
    limit: int = 50,
) -> list[ItemTopicRef]:
    await _require_item(session, workspace_id=workspace_id, item_id=item_id)
    rows = (
        await session.execute(
            select(TopicKnowledge, Topic.title)
            .join(Topic, Topic.id == TopicKnowledge.topic_id)
            .where(
                TopicKnowledge.workspace_id == workspace_id,
                TopicKnowledge.item_id == item_id,
            )
            .order_by(TopicKnowledge.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        ItemTopicRef(
            topic_id=row.TopicKnowledge.topic_id,
            topic_title=row.title,
            relation=row.TopicKnowledge.relation,  # type: ignore[arg-type]
            state=row.TopicKnowledge.state,  # type: ignore[arg-type]
            note=row.TopicKnowledge.note,
            created_at=row.TopicKnowledge.created_at,
        )
        for row in rows
    ]


def _recency(created_at: datetime) -> float:
    """30 天半衰期。权重相同的时候，新采到的证据先占预算。"""
    now = datetime.now(UTC)
    age_days = max(0.0, (now - created_at).total_seconds() / 86400)
    return 1.0 / (1.0 + age_days / 30.0)


def _rank(link: TopicKnowledgeOut) -> float:
    return link.weight * _recency(link.created_at)


def _evidence_dict(link: TopicKnowledgeOut) -> dict[str, Any]:
    """证据包的字段名对齐工具契约：``kind`` / ``library``，不是 ORM 列名。"""
    return {
        "item_id": str(link.item_id),
        "title": link.item_title,
        "kind": link.item_kind,
        "library": link.item_library,
        "quote": link.quote,
        "source_grade": link.source_grade,
        "source": link.source,
        "relation": link.relation,
        "weight": link.weight,
        "state": link.state,
        "note": link.note,
    }


async def _active_brief(session: AsyncSession, workspace_id: UUID) -> WorkspaceBrief | None:
    return await session.scalar(
        select(WorkspaceBrief).where(
            WorkspaceBrief.workspace_id == workspace_id,
            WorkspaceBrief.is_active.is_(True),
        )
    )


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _resolve_pillar(
    topic: Topic, brief: WorkspaceBrief | None
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    if brief is None:
        return None, []
    pillars = [p for p in (brief.pillars or []) if isinstance(p, dict)]
    compact = [
        {"id": p.get("id"), "name": p.get("name")}
        for p in pillars
        if p.get("name")
    ]
    brief_data = topic.brief or {}
    wanted_id = str(brief_data.get("pillar_id") or "")
    wanted_name = str(brief_data.get("pillar_name") or brief_data.get("pillar") or "")

    match = None
    for pillar in pillars:
        if wanted_id and str(pillar.get("id") or "") == wanted_id:
            match = pillar
            break
        if wanted_name and str(pillar.get("name") or "") == wanted_name:
            match = pillar
            break
    if match is None and len(pillars) == 1:
        match = pillars[0]
    if match is None:
        return None, compact
    return (
        {
            "id": match.get("id"),
            "name": match.get("name"),
            "share": match.get("share"),
            "must_have": _str_list(match.get("must_have")),
            "must_not": _str_list(match.get("must_not")),
        },
        compact,
    )


async def _templates(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 6
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(KnowledgeTemplate)
            .where(
                KnowledgeTemplate.workspace_id == workspace_id,
                KnowledgeTemplate.status == "ACTIVE",
            )
            .order_by(KnowledgeTemplate.use_count.desc(), KnowledgeTemplate.created_at.desc())
            .limit(limit)
        )
    ).scalars()
    return [
        {
            "id": str(row.id),
            "name": row.name,
            "template_kind": row.template_kind,
            "skeleton": row.skeleton,
            "variables": list(row.variables or []),
            "use_count": row.use_count,
        }
        for row in rows
    ]


async def _positions(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID
) -> list[dict[str, Any]]:
    positions: list[dict[str, Any]] = []
    for kind in ("DECISION", "PREFERENCE"):
        memories = await memory_service.list_memories(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            scope="WORKSPACE",
            kind=kind,
            status="ACTIVE",
            limit=2,
        )
        for memory in memories:
            positions.append(
                {
                    "memory_id": str(memory.id),
                    "kind": memory.kind,
                    "title": memory.title,
                    "body": memory.content,
                    "valid_from": memory.valid_from.isoformat(),
                }
            )
    return positions[:4]


async def context_pack(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    topic_id: UUID,
    budget_tokens: int = 2000,
) -> dict[str, Any]:
    """组装 ``topic.context`` 的完整证据包。

    这里返回的是「决策单位」，不是存储单位：模型拿到的是按关系分好组、
    带来源与反方、并明确告诉它还缺什么的证据包。
    """
    topic = await _require_topic(session, workspace_id=workspace_id, topic_id=topic_id)
    links = await list_links(
        session,
        workspace_id=workspace_id,
        topic_id=topic_id,
        include_rejected=False,
        # 证据包要按 weight × recency 全局排序后再取前 8；先截 200 条会让
        # 第 201 条的高权重证据永远见不到。1000 是防御上限，不是分页。
        limit=1000,
    )
    evidence = sorted(
        (link for link in links if link.relation != "CONTRASTS"), key=_rank, reverse=True
    )
    contrasts = sorted(
        (link for link in links if link.relation == "CONTRASTS"), key=_rank, reverse=True
    )
    rejected = await session.scalar(
        select(func.count())
        .select_from(TopicKnowledge)
        .where(
            TopicKnowledge.workspace_id == workspace_id,
            TopicKnowledge.topic_id == topic_id,
            TopicKnowledge.state == "REJECTED",
        )
    )

    brief = await _active_brief(session, workspace_id)
    pillar, pillars = _resolve_pillar(topic, brief)
    positions = await _positions(session, workspace_id=workspace_id, user_id=user_id)
    templates = await _templates(session, workspace_id=workspace_id)

    evidence_out = [_evidence_dict(link) for link in evidence[:EVIDENCE_LIMIT]]
    contrasts_out = [_evidence_dict(link) for link in contrasts[:EVIDENCE_LIMIT]]

    has_primary = any(
        link.source_grade == "PRIMARY" for link in [*evidence, *contrasts]
    )
    gaps: list[str] = []
    if not evidence_out:
        gaps.append("缺少支撑素材")
    if not contrasts_out:
        gaps.append("缺少反方证据")
    if not has_primary:
        gaps.append("缺少一手来源")
    if not positions:
        gaps.append("没有已确认的立场可参考")
    if pillar is None:
        gaps.append("选题未关联栏目")
    if brief is None:
        gaps.append("尚未编译工作区判据")
    if not templates:
        gaps.append("没有可套用的结构模板")

    brief_data = topic.brief or {}
    return {
        "topic": {
            "id": str(topic.id),
            "title": topic.title,
            "description": topic.description,
            "status": topic.status,
            "fit_pillar_id": pillar.get("id") if pillar else None,
            "angle": brief_data.get("angle"),
            "audience": brief_data.get("audience"),
            "thesis": brief_data.get("thesis"),
            "why_now": brief_data.get("why_now"),
        },
        "pillar": pillar,
        "pillars": pillars,
        "guards": list(brief.guards or []) if brief is not None else [],
        "title_rules": dict(brief.title_rules or {}) if brief is not None else {},
        "evidence": evidence_out,
        "contrasts": contrasts_out,
        "existing_positions": positions,
        "templates": templates,
        "coverage": {
            "evidence": len(evidence_out),
            "evidence_total": len(evidence),
            "contrasts": len(contrasts_out),
            "contrasts_total": len(contrasts),
            "rejected": int(rejected or 0),
            "budget_tokens": budget_tokens,
            "gaps": gaps,
        },
    }


__all__ = [
    "RELATIONS",
    "STATES",
    "context_pack",
    "link",
    "list_links",
    "list_topics_for_item",
    "set_state",
    "unlink",
]
