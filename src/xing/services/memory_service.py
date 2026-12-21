"""Memory kernel: write, consolidate, recall.

Storage rules:

* One row is one fact with a validity window. Changing a fact closes the old
  row and inserts a new one; nothing is overwritten in place.
* Every row carries provenance (``source_event_ids``) and scope.
* Recall is hybrid (pgvector + jieba/tsvector), fused with RRF.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.knowledge.tokenize import to_tsquery, tsv_source
from xing.llm import task_runtime as runtime
from xing.models.activity import ActivityEvent
from xing.models.memory import MemoryItem
from xing.models.runtime import LlmPurpose
from xing.schemas.memory import (
    MemoryCreate,
    MemoryHit,
    MemoryKind,
    MemoryOut,
    MemorySearchIn,
    MemoryUpdate,
)
from xing.schemas.task import TaskCreate
from xing.services import activity_service, task_service

log = structlog.get_logger(__name__)

RRF_K = 60
VECTOR_TOP_K = 20
TSV_TOP_K = 20


class _CandidateDraft(BaseModel):
    kind: str = "FACT"
    title: str
    content: str
    importance: int = 3
    confidence: float = 0.7


class _ExtractionDraft(BaseModel):
    items: list[_CandidateDraft] = Field(default_factory=list)


_EXTRACT_SHAPE = {
    "items": [
        {
            "kind": "enum:FACT|PREFERENCE|DECISION|GOAL",
            "title": "str",
            "content": "str",
            "importance": "int",
            "confidence": "float",
        }
    ]
}


def _hash(content: str) -> str:
    return hashlib.sha256(content.strip().encode("utf-8")).hexdigest()


async def _embed(session: AsyncSession, workspace_id: UUID, text: str) -> list[float] | None:
    """记忆的语义向量；算不出来返回 ``None``，让召回退回全文。

    必须带 ``session`` + ``workspace_id``：向量模型是按空间配的，拿平台客户端
    算出来的向量与库里的向量不在同一空间里 —— 那种「能查、但相似度全是噪声」
    比报错更难发现。
    """
    from xing.retrieval.service import embed_query

    try:
        return await embed_query(text, session=session, workspace_id=workspace_id)
    except Exception:  # noqa: BLE001 - recall must still work with FTS only
        log.warning("memory.embedding_failed", exc_info=True)
        return None


async def _find_duplicate(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    scope: str,
    user_id: UUID | None,
    content_hash: str,
) -> MemoryItem | None:
    stmt = select(MemoryItem).where(
        MemoryItem.workspace_id == workspace_id,
        MemoryItem.scope == scope,
        MemoryItem.content_hash == content_hash,
        MemoryItem.status != "DELETED",
    )
    if user_id is None:
        stmt = stmt.where(MemoryItem.user_id.is_(None))
    else:
        stmt = stmt.where(MemoryItem.user_id == user_id)
    return (await session.execute(stmt)).scalars().first()


async def remember(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None,
    payload: MemoryCreate,
    explicit: bool = False,
    commit: bool = True,
) -> MemoryOut:
    content = payload.content.strip()
    content_hash = _hash(content)
    duplicate = await _find_duplicate(
        session,
        workspace_id=workspace_id,
        scope=payload.scope,
        user_id=user_id if payload.scope == "USER" else None,
        content_hash=content_hash,
    )
    if duplicate is not None:
        if payload.importance > duplicate.importance:
            duplicate.importance = payload.importance
            duplicate.updated_at = datetime.now(UTC)
            if commit:
                await session.commit()
        return MemoryOut.model_validate(duplicate)

    status = (
        "ACTIVE"
        if explicit or (payload.confidence >= 0.75 and payload.importance >= 3)
        else "CANDIDATE"
    )
    item = MemoryItem(
        workspace_id=workspace_id,
        user_id=user_id if payload.scope == "USER" else None,
        scope=payload.scope,
        kind=payload.kind,
        title=payload.title.strip(),
        content=content,
        content_hash=content_hash,
        content_tokens=tsv_source(content),
        entities=payload.entities,
        confidence=payload.confidence,
        importance=payload.importance,
        source_event_ids=payload.source_event_ids,
        source_entity_refs=[],
        embedding=await _embed(session, workspace_id, content),
        status=status,
    )
    session.add(item)
    await session.flush()
    if commit:
        await session.commit()
    await session.refresh(item)
    return MemoryOut.model_validate(item)


async def update_memory(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    memory_id: UUID,
    payload: MemoryUpdate,
) -> MemoryOut:
    old = await _get(session, workspace_id=workspace_id, memory_id=memory_id)
    if old.user_id is not None and old.user_id != user_id:
        raise PermissionError("不能修改其他用户的私有记忆")

    new_content = (payload.content or old.content).strip()
    new_item = MemoryItem(
        workspace_id=workspace_id,
        user_id=old.user_id,
        scope=old.scope,
        kind=old.kind,
        title=(payload.title or old.title).strip(),
        content=new_content,
        content_hash=_hash(new_content),
        content_tokens=tsv_source(new_content),
        entities=old.entities,
        confidence=payload.confidence if payload.confidence is not None else float(old.confidence),
        importance=payload.importance if payload.importance is not None else old.importance,
        source_event_ids=old.source_event_ids,
        source_entity_refs=old.source_entity_refs,
        embedding=await _embed(session, workspace_id, new_content),
        status="ACTIVE",
    )
    session.add(new_item)
    await session.flush()

    old.valid_to = datetime.now(UTC)
    old.superseded_by = new_item.id
    old.status = "ARCHIVED"
    old.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(new_item)
    return MemoryOut.model_validate(new_item)


async def forget(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID, memory_id: UUID
) -> None:
    item = await _get(session, workspace_id=workspace_id, memory_id=memory_id)
    if item.user_id is not None and item.user_id != user_id:
        raise PermissionError("不能删除其他用户的私有记忆")
    item.status = "DELETED"
    item.valid_to = datetime.now(UTC)
    item.embedding = None
    item.updated_at = datetime.now(UTC)
    await session.commit()


async def feedback(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    memory_id: UUID,
    useful: bool,
) -> MemoryOut:
    item = await _get(session, workspace_id=workspace_id, memory_id=memory_id)
    if item.user_id is not None and item.user_id != user_id:
        raise PermissionError("不能评价其他用户的私有记忆")
    now = datetime.now(UTC)
    if useful:
        item.use_count += 1
        item.last_used_at = now
    else:
        item.confidence = max(0.0, float(item.confidence) - 0.1)
        if float(item.confidence) < 0.4 and item.status == "ACTIVE":
            item.status = "CANDIDATE"
    item.updated_at = now
    await session.commit()
    await session.refresh(item)
    return MemoryOut.model_validate(item)


async def _get(session: AsyncSession, *, workspace_id: UUID, memory_id: UUID) -> MemoryItem:
    item = (
        await session.execute(
            select(MemoryItem).where(
                MemoryItem.id == memory_id,
                MemoryItem.workspace_id == workspace_id,
                MemoryItem.status != "DELETED",
            )
        )
    ).scalar_one_or_none()
    if item is None:
        raise ValueError("memory not found")
    return item


def _scope_filter(user_id: UUID) -> Any:
    return (MemoryItem.scope == "WORKSPACE") | (MemoryItem.user_id == user_id)


async def recall(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: MemorySearchIn,
) -> list[MemoryHit]:
    base_filters = [
        MemoryItem.workspace_id == workspace_id,
        MemoryItem.status == "ACTIVE",
        MemoryItem.valid_to.is_(None),
        _scope_filter(user_id),
    ]
    if payload.kinds:
        base_filters.append(MemoryItem.kind.in_(payload.kinds))
    if payload.scope:
        base_filters.append(MemoryItem.scope == payload.scope)

    items: dict[UUID, MemoryItem] = {}
    scores: dict[UUID, float] = defaultdict(float)
    paths: dict[UUID, set[str]] = defaultdict(set)

    vector = await _embed(session, workspace_id, payload.query)
    if vector is not None:
        distance = MemoryItem.embedding.cosine_distance(vector)
        rows = (
            await session.execute(
                select(MemoryItem, distance.label("distance"))
                .where(*base_filters, MemoryItem.embedding.is_not(None))
                .order_by(distance)
                .limit(VECTOR_TOP_K)
            )
        ).all()
        for rank, (item, _distance) in enumerate(rows):
            items[item.id] = item
            scores[item.id] += 1.0 / (RRF_K + rank + 1)
            paths[item.id].add("vector")

    query_ts = to_tsquery(payload.query)
    if query_ts:
        tsquery = func.to_tsquery("simple", query_ts)
        rank_expr = func.ts_rank_cd(MemoryItem.tsv, tsquery)
        fts_rows = (
            await session.execute(
                select(MemoryItem, rank_expr.label("rank"))
                .where(*base_filters, MemoryItem.tsv.op("@@")(tsquery))
                .order_by(rank_expr.desc())
                .limit(TSV_TOP_K)
            )
        ).all()
        for rank, (item, _rank) in enumerate(fts_rows):
            items[item.id] = item
            scores[item.id] += 1.0 / (RRF_K + rank + 1)
            paths[item.id].add("fts")

    if not items:
        fallback_rows = (
            (
                await session.execute(
                    select(MemoryItem)
                    .where(*base_filters)
                    .order_by(MemoryItem.importance.desc(), MemoryItem.updated_at.desc())
                    .limit(payload.limit)
                )
            )
            .scalars()
            .all()
        )
        for item in fallback_rows:
            items[item.id] = item
            scores[item.id] = 0.0
            paths[item.id].add("recent")

    now = datetime.now(UTC)
    ranked: list[MemoryHit] = []
    for memory_id, item in items.items():
        age_days = max(0.0, (now - item.updated_at).total_seconds() / 86400)
        recency = max(0.0, 0.01 - age_days * 0.0002)
        score = (
            scores[memory_id] + 0.004 * item.importance + 0.01 * float(item.confidence) + recency
        )
        ranked.append(
            MemoryHit(
                memory=MemoryOut.model_validate(item),
                score=round(score, 6),
                match_path="+".join(sorted(paths[memory_id])),
            )
        )
    ranked.sort(key=lambda hit: hit.score, reverse=True)
    return ranked[: payload.limit]


async def list_memories(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    scope: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[MemoryOut]:
    stmt = select(MemoryItem).where(
        MemoryItem.workspace_id == workspace_id,
        MemoryItem.status != "DELETED",
        _scope_filter(user_id),
    )
    if scope:
        stmt = stmt.where(MemoryItem.scope == scope)
    if kind:
        stmt = stmt.where(MemoryItem.kind == kind)
    if status:
        stmt = stmt.where(MemoryItem.status == status)
    stmt = stmt.order_by(MemoryItem.importance.desc(), MemoryItem.updated_at.desc())
    stmt = stmt.limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [MemoryOut.model_validate(row) for row in rows]


async def _rule_candidates(events: list[ActivityEvent], user_id: UUID) -> list[MemoryCreate]:
    candidates: list[MemoryCreate] = []
    for event in events:
        payload = event.payload or {}
        if event.event_type in {"decision.approved", "decision.rejected"}:
            title = f"决策{('通过' if event.event_type.endswith('approved') else '驳回')}"
            detail = payload.get("selected_option") or payload.get("decision_type") or ""
            candidates.append(
                MemoryCreate(
                    scope="USER",
                    kind="DECISION",
                    title=title,
                    content=f"{title}：{detail}".strip("："),
                    importance=4,
                    confidence=0.8,
                    source_event_ids=[event.id],
                )
            )
        elif event.event_type == "creative.accepted":
            title = "采纳创意"
            detail = payload.get("title") or ""
            candidates.append(
                MemoryCreate(
                    scope="USER",
                    kind="DECISION",
                    title=title,
                    content=f"采纳了创意：{detail}".strip("："),
                    importance=4,
                    confidence=0.8,
                    source_event_ids=[event.id],
                )
            )
    return candidates


async def _llm_candidates(*, workspace_id: UUID, events: list[ActivityEvent]) -> list[MemoryCreate]:
    if settings.llm_provider == "stub" or not events:
        return []
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name="memory_extractor",
            goal="从活动账本抽取长期记忆",
            max_steps=1,
            max_cost=Decimal("0.2"),
        )
    )
    try:
        lines = "\n".join(
            f"- {event.event_type}: {(event.payload or {}).get('title', '')}" for event in events
        )
        draft = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.EXTRACT,
            step_no=0,
            system=(
                "你从工作活动里抽取长期有用的事实、偏好、决策、目标。"
                "只抽取用户明确表达或明确发生的内容；不要猜测；不要抽取临时状态。"
                "每条 content 用一句中文陈述。"
            ),
            prompt=(
                f"活动：\n{lines}\n\n"
                "只输出一个 JSON 对象：\n"
                '{"items": [{"kind": "FACT|PREFERENCE|DECISION|GOAL", "'
                'title": "短标题", "content": "一句中文陈述", "'
                'importance": 3, "confidence": 0.7}]}'
            ),
            schema=_ExtractionDraft,
            shape=_EXTRACT_SHAPE,
            max_output_tokens=800,
        )
        await runtime.finish_run(run_id, output={"items": len(draft.items)})
        return [
            MemoryCreate(
                scope="USER",
                kind=cast(
                    MemoryKind,
                    item.kind
                    if item.kind in {"FACT", "PREFERENCE", "DECISION", "GOAL", "ENTITY", "RELATION"}
                    else "FACT",
                ),
                title=item.title[:200],
                content=item.content[:4000],
                importance=max(1, min(5, item.importance)),
                confidence=max(0.0, min(1.0, item.confidence)),
                source_event_ids=[event.id for event in events[:5]],
            )
            for item in draft.items
            if item.content.strip()
        ]
    except Exception:
        log.warning("memory.llm_extraction_failed", exc_info=True)
        await runtime.close_run_safely(run_id, RuntimeError("memory extraction failed"))
        return []


async def extraction_input(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    day,
    tz_name: str = "Asia/Shanghai",
) -> list[str]:
    """返回当天可抽取记忆的活动行，供 LangGraph handler 与规则路径共用。"""
    start, end = activity_service.day_bounds(day, tz_name)
    events = (
        (
            await session.execute(
                select(ActivityEvent)
                .where(
                    ActivityEvent.workspace_id == workspace_id,
                    ActivityEvent.actor_id == user_id,
                    ActivityEvent.occurred_at >= start,
                    ActivityEvent.occurred_at < end,
                    ActivityEvent.importance >= settings.memory_min_importance,
                )
                .order_by(ActivityEvent.occurred_at.asc())
                .limit(settings.memory_extract_batch)
            )
        )
        .scalars()
        .all()
    )
    return [f"- {event.event_type}: {(event.payload or {}).get('title', '')}" for event in events]


async def extract_from_events(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    day,
    tz_name: str = "Asia/Shanghai",
    llm_items: list[MemoryCreate] | None = None,
) -> int:
    start, end = activity_service.day_bounds(day, tz_name)
    events = (
        (
            await session.execute(
                select(ActivityEvent)
                .where(
                    ActivityEvent.workspace_id == workspace_id,
                    ActivityEvent.actor_id == user_id,
                    ActivityEvent.occurred_at >= start,
                    ActivityEvent.occurred_at < end,
                    ActivityEvent.importance >= settings.memory_min_importance,
                )
                .order_by(ActivityEvent.occurred_at.asc())
                .limit(settings.memory_extract_batch)
            )
        )
        .scalars()
        .all()
    )
    if not events:
        return 0

    candidates = await _rule_candidates(list(events), user_id)
    if llm_items is None:
        candidates.extend(await _llm_candidates(workspace_id=workspace_id, events=list(events)))
    else:
        candidates.extend(llm_items)

    written = 0
    for candidate in candidates:
        await remember(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            payload=candidate,
            explicit=False,
            commit=False,
        )
        written += 1
    await session.commit()
    return written


async def enqueue_extraction(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    day,
    tz_name: str = "Asia/Shanghai",
) -> None:
    await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type="extract_memories",
            input={
                "user_id": str(user_id),
                "day": day.isoformat(),
                "timezone": tz_name,
            },
            dedup_key=f"memory:{workspace_id}:{user_id}:{day.isoformat()}",
        ),
        created_by=user_id,
        action_kind="extract_memory",
    )


__all__ = [
    "enqueue_extraction",
    "extract_from_events",
    "extraction_input",
    "feedback",
    "forget",
    "list_memories",
    "recall",
    "remember",
    "update_memory",
]
