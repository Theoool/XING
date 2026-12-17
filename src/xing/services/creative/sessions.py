"""Cohesive slice of creative_service: sessions."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
from xing.models.creative import (
    CreativeIdea,
    CreativeSession,
    CreativeSignal,
    IdeaStatus,
    ScopeMode,
    SessionStatus,
)
from xing.models.task import TaskStatus
from xing.models.topic import Topic
from xing.schemas.conversation import TaskRef
from xing.schemas.creative import (
    EvidenceOut,
    ScopeIn,
    SessionCreate,
    SessionDetailOut,
    SessionOut,
    SignalOut,
)
from xing.schemas.task import TaskCreate
from xing.services import task_service
from xing.services.creative.scope import _resolve_audience, _signal_counts, _to_out, resolve_scope
from xing.services.creative.shared import _PRIORITY, IDEA_TASK_TYPE, TASK_TYPE


async def create_session(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: SessionCreate,
) -> SessionOut:
    topic = None
    if payload.topic_id is not None:
        topic = await session.scalar(
            select(Topic).where(
                Topic.id == payload.topic_id,
                Topic.workspace_id == workspace_id,
            )
        )
        if topic is None:
            raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")
        if topic.status in ("REJECTED", "EXPIRED"):
            raise ApiError(409, "TOPIC_NOT_USABLE", "这条选题已被拒绝或过期")

    asset_ids = (
        await resolve_scope(session, workspace_id=workspace_id, scope=payload.source_scope)
        if payload.source_scope is not None and payload.source_scope.mode != ScopeMode.TOPIC
        else []
    )
    if not asset_ids and payload.topic_id is None:
        raise ApiError(409, "SESSION_NO_SOURCES", "至少需要一批资产或一条选题调研")

    audience = await _resolve_audience(
        session,
        workspace_id=workspace_id,
        payload_audience=payload.audience,
        topic=topic,
    )

    scope = payload.source_scope
    if scope is None:
        scope = ScopeIn(mode="TOPIC", ids=[payload.topic_id] if payload.topic_id else [])
    row = CreativeSession(
        workspace_id=workspace_id,
        created_by=user_id,
        topic_id=payload.topic_id,
        research_mode=payload.research_mode
        or (
            "HYBRID" if asset_ids and payload.topic_id else "TOPIC" if payload.topic_id else "ASSET"
        ),
        goal=payload.goal.strip(),
        audience=audience,
        format=payload.format.strip(),
        constraints=payload.constraints,
        source_scope=scope.model_dump(mode="json"),
        resolved_asset_ids=[str(item) for item in asset_ids],
        status=SessionStatus.DRAFT,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _to_out(row, 0)


async def list_sessions(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 20
) -> list[SessionOut]:
    rows = (
        (
            await session.execute(
                select(CreativeSession)
                .where(CreativeSession.workspace_id == workspace_id)
                .order_by(CreativeSession.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    counts = await _signal_counts(session, [row.id for row in rows])
    return [_to_out(row, counts.get(row.id, 0)) for row in rows]


async def _get_row(session: AsyncSession, workspace_id: UUID, session_id: UUID) -> CreativeSession:
    row = (
        await session.execute(
            select(CreativeSession).where(
                CreativeSession.id == session_id,
                CreativeSession.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(404, "SESSION_NOT_FOUND", "创作会话不存在")
    return row


async def get_session(
    session: AsyncSession, *, workspace_id: UUID, session_id: UUID
) -> SessionDetailOut:
    row = await _get_row(session, workspace_id, session_id)
    by_type = (
        await session.execute(
            select(CreativeSignal.signal_type, func.count())
            .where(CreativeSignal.session_id == session_id)
            .group_by(CreativeSignal.signal_type)
        )
    ).all()
    counts = {row_type: int(count) for row_type, count in by_type}
    base = _to_out(row, sum(counts.values()))
    return SessionDetailOut(**base.model_dump(), signal_counts=counts)


async def list_signals(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    session_id: UUID,
    signal_type: str | None = None,
) -> list[SignalOut]:
    await _get_row(session, workspace_id, session_id)

    stmt = select(CreativeSignal).where(
        CreativeSignal.session_id == session_id,
        CreativeSignal.workspace_id == workspace_id,
    )
    if signal_type:
        stmt = stmt.where(CreativeSignal.signal_type == signal_type)
    rows = (await session.execute(stmt.order_by(CreativeSignal.confidence.desc()))).scalars().all()

    # 标题现查：evidences 里只存 id 与版本，标题改了不该让历史信号跟着变。
    asset_ids = {UUID(item["asset_id"]) for row in rows for item in (row.evidences or [])}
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
        SignalOut(
            id=row.id,
            signal_type=row.signal_type,
            text=row.text,
            confidence=float(row.confidence),
            evidences=[
                EvidenceOut(
                    asset_id=UUID(item["asset_id"]),
                    asset_version=int(item["asset_version"]),
                    quote=str(item["quote"]),
                    title=item.get("title") or titles.get(UUID(item["asset_id"])),
                    source_type=str(item.get("source_type") or "CONTENT"),
                    url=item.get("url"),
                )
                for item in (row.evidences or [])
            ],
            created_at=row.created_at,
        )
        for row in rows
    ]


async def _mark_running(session: AsyncSession, row: CreativeSession, status: str) -> str:
    """先落状态、再建任务。

    任务一经 commit 就是 READY，空闲 worker 会在毫秒级领取；如果状态翻转在后面，
    worker 读到旧的 SIGNALS_READY/DRAFT 就会以 SESSION_STATE_INVALID 失败。
    返回原状态，建任务失败时用来回滚。
    """
    previous = row.status
    row.status = status
    row.updated_at = datetime.now(UTC)
    await session.commit()
    return previous


async def _restore_status(session: AsyncSession, row: CreativeSession, status: str) -> None:
    row.status = status
    row.updated_at = datetime.now(UTC)
    await session.commit()


async def enqueue_mining(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    session_id: UUID,
    force: bool = False,
) -> TaskRef:
    """排一次挖掘。

    只允许从 ``DRAFT`` 排；已经挖过（``SIGNALS_READY``）要重挖必须 ``force``。
    不是防手滑：重挖会整体替换信号，如果用户已经在看着某条信号想创意，
    一次误点就把它换掉了。
    """
    row = await _get_row(session, workspace_id, session_id)
    if row.status == SessionStatus.MINING:
        raise ApiError(409, "SESSION_MINING", "这次会话正在挖掘，等一下")
    if row.status not in (SessionStatus.DRAFT, SessionStatus.SIGNALS_READY):
        raise ApiError(
            409,
            "SESSION_STATE_INVALID",
            f"会话当前是 {row.status}，不能挖掘",
            details={"status": row.status},
        )
    if row.status == SessionStatus.SIGNALS_READY and not force:
        raise ApiError(
            409,
            "SESSION_ALREADY_MINED",
            "这次会话已经挖过信号；要重挖请带 force=true（会替换现有信号）",
        )
    if not (row.resolved_asset_ids or []) and row.topic_id is None:
        raise ApiError(409, "SESSION_NO_SOURCES", "这次会话既没有资产，也没有关联选题")

    previous = await _mark_running(session, row, SessionStatus.MINING)
    try:
        task = await task_service.create_task(
            session,
            workspace_id=workspace_id,
            created_by=row.created_by,
            payload=TaskCreate(
                task_type=TASK_TYPE,
                priority=_PRIORITY,
                input={"session_id": str(session_id), "force": force},
                dedup_key=await task_service.retry_aware_key(
                    session,
                    workspace_id=workspace_id,
                    base=f"mine:{session_id}" + (f":f{uuid4().hex[:8]}" if force else ""),
                ),
                assigned_agent="signal_miner",
            ),
        )
    except BaseException:
        await _restore_status(session, row, previous)
        raise
    if task.status == TaskStatus.SUCCEEDED:
        await _restore_status(session, row, SessionStatus.SIGNALS_READY)
    elif task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED):
        await _restore_status(session, row, previous)
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def enqueue_generation(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    session_id: UUID,
    force: bool = False,
) -> TaskRef:
    """排一次出题。

    ``from_status`` 随任务一起下发，不是多余的入参：出题失败时要把会话退回
    「生成前那一态」，而 worker 拿到任务时状态已经是 ``GENERATING``。
    从 ``IDEAS_READY`` 重生成失败却退回 ``SIGNALS_READY``，界面上原本好好的
    一批创意会突然消失。
    """
    row = await _get_row(session, workspace_id, session_id)
    if row.status == SessionStatus.GENERATING:
        raise ApiError(409, "SESSION_GENERATING", "这次会话正在出题，等一下")
    if row.status not in (SessionStatus.SIGNALS_READY, SessionStatus.IDEAS_READY):
        raise ApiError(
            409,
            "SESSION_STATE_INVALID",
            f"会话当前是 {row.status}，要先挖出信号才能出题",
            details={"status": row.status},
        )
    if row.status == SessionStatus.IDEAS_READY and not force:
        raise ApiError(
            409,
            "SESSION_ALREADY_GENERATED",
            "这次会话已经出过创意；要重新生成请带 force=true（会替换未采纳的那批）",
        )

    signal_count = await session.scalar(
        select(func.count())
        .select_from(CreativeSignal)
        .where(
            CreativeSignal.session_id == session_id,
            CreativeSignal.workspace_id == workspace_id,
        )
    )
    if not signal_count:
        raise ApiError(409, "SESSION_NO_SIGNALS", "这次会话还没有信号，先挖掘一次再出题")

    # 已经被人评价过的创意不能跟着「重新生成」一起删掉：采纳/拒绝是历史，
    # 不是草稿。W5 之后这里会拦住「先选了一条，又想重出一批」的操作。
    decided = await session.scalar(
        select(func.count())
        .select_from(CreativeIdea)
        .where(
            CreativeIdea.session_id == session_id,
            CreativeIdea.status != IdeaStatus.PROPOSED,
        )
    )
    if decided:
        raise ApiError(
            409,
            "SESSION_IDEAS_DECIDED",
            "这次会话里已经有被采纳或拒绝的创意，不能再整批重生成",
        )

    previous = row.status
    await _mark_running(session, row, SessionStatus.GENERATING)
    try:
        task = await task_service.create_task(
            session,
            workspace_id=workspace_id,
            created_by=row.created_by,
            payload=TaskCreate(
                task_type=IDEA_TASK_TYPE,
                priority=_PRIORITY,
                input={
                    "session_id": str(session_id),
                    "from_status": previous,
                    "force": force,
                },
                dedup_key=await task_service.retry_aware_key(
                    session,
                    workspace_id=workspace_id,
                    base=f"ideas:{session_id}" + (f":f{uuid4().hex[:8]}" if force else ""),
                ),
                assigned_agent="idea_generator",
            ),
        )
    except BaseException:
        await _restore_status(session, row, previous)
        raise
    if task.status == TaskStatus.SUCCEEDED:
        await _restore_status(session, row, SessionStatus.IDEAS_READY)
    elif task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED):
        await _restore_status(session, row, previous)
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)
