"""创作会话：把「想写点什么」变成一次可复现的挖掘。

## 范围解析只做一次

创建时解析出 ``resolved_asset_ids`` 并冻结，预览接口返回的也是同一份清单。
「预览时 12 篇、挖的时候 13 篇」不会报错，只会让用户觉得系统在瞎猜 —— 而
一次挖掘要花几十秒和几毛钱，猜错的代价不是零。

## COLLECTION 范围

集合既支持旧 ``contents.collection_id``，也支持 ``content_collection_items``
多对多成员关系；两者取并集，避免旧数据在升级后突然消失。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.creative.handoff import TitleRule, title_rule_of
from xing.models.content import Content, ContentVersion
from xing.models.conversation import ConversationMessage
from xing.models.creative import (
    CreativeBrief,
    CreativeFeedback,
    CreativeIdea,
    CreativeSession,
    CreativeSignal,
    FeedbackAction,
    IdeaStatus,
    ScopeMode,
    SessionStatus,
)
from xing.models.event import ExternalEvent, SourceType
from xing.models.knowledge import KnowledgeItem
from xing.models.strategy import Strategy, StrategyStatus, StrategyVersion
from xing.models.task import Task, TaskStatus
from xing.models.taxonomy import ContentAssetTag, ContentCollectionItem
from xing.models.topic import Topic, TopicEvent, TopicStatus
from xing.schemas.brief import BriefDoc, BriefSection
from xing.schemas.conversation import BriefEdit, ConversationCreate, DraftRequest, TaskRef
from xing.schemas.creative import (
    MAX_SCOPE_ASSETS,
    AssetCandidateOut,
    AssetPipelineOut,
    CreativeBriefOut,
    CreativeBriefUpdate,
    CreativeFeedbackOut,
    EvidenceOut,
    IdeaEvidenceOut,
    IdeaOut,
    IdeaReject,
    IdeaUpdate,
    ScopeIn,
    ScopePreviewOut,
    SessionCreate,
    SessionDetailOut,
    SessionOut,
    SignalOut,
)
from xing.schemas.task import TaskCreate
from xing.services import activity_service, conversation_service, task_service

TASK_TYPE = "mine_signals"
IDEA_TASK_TYPE = "generate_ideas"
_PRIORITY = 10


async def resolve_scope(session: AsyncSession, *, workspace_id: UUID, scope: ScopeIn) -> list[UUID]:
    """把范围声明解析成内容 id 列表。超过上限直接报错，不静默截断。"""
    if scope.mode == ScopeMode.TOPIC:
        return []
    if scope.mode == ScopeMode.COLLECTION:
        if not scope.ids:
            raise ApiError(400, "SCOPE_IDS_REQUIRED", "按集合选择时至少要给一个集合")
        member_ids = select(ContentCollectionItem.content_id).where(
            ContentCollectionItem.workspace_id == workspace_id,
            ContentCollectionItem.collection_id.in_(scope.ids),
        )
        rows = (
            (
                await session.execute(
                    select(Content.id)
                    .where(
                        Content.workspace_id == workspace_id,
                        Content.status != "ARCHIVED",
                        Content.deleted_at.is_(None),
                        or_(
                            Content.collection_id.in_(scope.ids),
                            Content.id.in_(member_ids),
                        ),
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        asset_ids = list(rows)
    elif scope.mode == ScopeMode.ALL:
        rows = (
            (
                await session.execute(
                    select(Content.id).where(
                        Content.workspace_id == workspace_id,
                        Content.status != "ARCHIVED",
                        Content.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        asset_ids = list(rows)
    elif scope.mode == ScopeMode.TAG:
        if not scope.ids:
            raise ApiError(400, "SCOPE_IDS_REQUIRED", "按标签选择时至少要给一个标签")
        rows = (
            (
                await session.execute(
                    select(Content.id)
                    .join(ContentAssetTag, ContentAssetTag.content_id == Content.id)
                    .where(
                        Content.workspace_id == workspace_id,
                        Content.status != "ARCHIVED",
                        Content.deleted_at.is_(None),
                        ContentAssetTag.tag_id.in_(scope.ids),
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        asset_ids = list(rows)
    else:  # ASSET
        if not scope.ids:
            raise ApiError(400, "SCOPE_IDS_REQUIRED", "按单篇选择时至少要给一篇")
        rows = (
            (
                await session.execute(
                    select(Content.id).where(
                        Content.workspace_id == workspace_id,
                        Content.id.in_(scope.ids),
                        Content.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        found = set(rows)
        missing = [str(item) for item in scope.ids if item not in found]
        if missing:
            raise ApiError(
                404,
                "CONTENT_NOT_FOUND",
                "有内容不存在或不属于当前工作区",
                details={"missing": missing},
            )
        # 保持用户给定的顺序：界面上的勾选顺序就是他心里的排序
        asset_ids = [item for item in scope.ids if item in found]

    if len(asset_ids) > MAX_SCOPE_ASSETS:
        raise ApiError(
            422,
            "SCOPE_TOO_LARGE",
            f"选了 {len(asset_ids)} 篇，单次会话最多 {MAX_SCOPE_ASSETS} 篇，请缩小范围",
            details={"count": len(asset_ids), "max": MAX_SCOPE_ASSETS},
        )
    return asset_ids


async def preview_scope(
    session: AsyncSession, *, workspace_id: UUID, scope: ScopeIn
) -> ScopePreviewOut:
    asset_ids = await resolve_scope(session, workspace_id=workspace_id, scope=scope)
    return ScopePreviewOut(asset_ids=asset_ids, count=len(asset_ids))


async def _signal_counts(session: AsyncSession, session_ids: list[UUID]) -> dict[UUID, int]:
    if not session_ids:
        return {}
    rows = (
        await session.execute(
            select(CreativeSignal.session_id, func.count())
            .where(CreativeSignal.session_id.in_(session_ids))
            .group_by(CreativeSignal.session_id)
        )
    ).all()
    return {row[0]: int(row[1]) for row in rows}


def _to_out(row: CreativeSession, signal_count: int) -> SessionOut:
    return SessionOut(
        id=row.id,
        goal=row.goal,
        audience=row.audience,
        format=row.format,
        status=row.status,
        source_scope=row.source_scope,
        topic_id=row.topic_id,
        research_mode=row.research_mode,
        resolved_count=len(row.resolved_asset_ids or []),
        signal_count=signal_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _strategy_config(session: AsyncSession, workspace_id: UUID) -> dict[str, Any]:
    """当前生效战略的配置快照；没有就返回空字典。

    创意链路本来就不依赖战略（没有战略也能出题），所以这里不抛错 ——
    它只用来补齐受众与语气，缺了就退回中性兜底。
    """
    row = (
        await session.execute(
            select(StrategyVersion.strategy_config)
            .join(Strategy, Strategy.id == StrategyVersion.strategy_id)
            .where(
                Strategy.workspace_id == workspace_id,
                Strategy.status == StrategyStatus.ACTIVE,
                StrategyVersion.version_number == Strategy.current_version_number,
            )
            .limit(1)
        )
    ).first()
    return dict(row[0] or {}) if row is not None else {}


def _audience_from_strategy(config: dict[str, Any]) -> str:
    """从战略里取一个受众描述。

    取 ``strategy_config_for_system.target_audience`` 优先：那是喂给模型的那一份，
    与提示词里实际生效的措辞一致；完整版的 ``audience`` 往往是长段分析，不适合
    直接写进创意提示词。
    """
    compact = config.get("strategy_config_for_system")
    if isinstance(compact, dict):
        target = compact.get("target_audience")
        if isinstance(target, str) and target.strip():
            return target.strip()
    return ""


async def _resolve_audience(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload_audience: str | None,
    topic: Topic | None,
) -> str:
    """按「载荷 → 选题简报 → 生效战略」解析受众，取不到就拒绝。

    写死默认值的代价在这里体现得最清楚：有了默认值，这三条来源都可以不成立，
    而系统照样能跑，只是跑出来的东西是写给别人的。宁可在创建时失败一次，
    也不要产出一条方向错的创意链 —— 后面每一步都在放大这个错误。
    """
    explicit = (payload_audience or "").strip()
    if explicit:
        return explicit

    if topic is not None and isinstance(topic.brief, dict):
        from_topic = topic.brief.get("audience")
        if isinstance(from_topic, str) and from_topic.strip():
            return from_topic.strip()

    from_strategy = _audience_from_strategy(await _strategy_config(session, workspace_id))
    if from_strategy:
        return from_strategy

    raise ApiError(
        422,
        "SESSION_AUDIENCE_REQUIRED",
        "这条会话还没有受众：选题简报里没有，战略里也没有，请在创建时填写",
    )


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
                    base=f"mine:{session_id}"
                    + (f":f{uuid4().hex[:8]}" if force else ""),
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
                    base=f"ideas:{session_id}"
                    + (f":f{uuid4().hex[:8]}" if force else ""),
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


#: 简报的最后兜底，不是业务默认值。
#:
#: 真正该有的是「这个号的语气」和「这个号的收尾方式」，它们属于战略。这里只在
#: 工作区还没配战略时保证简报能通过校验 —— 所以两句话都刻意写得中性，不预设
#: 体裁（既不假设是深度分析，也不假设是情感随笔），避免把某个号的偏好偷偷
#: 变成所有人的默认。
_BRIEF_STYLE_FALLBACK = "具体、克制、少形容词；用事实托住判断。"
_BRIEF_CTA_FALLBACK = "如果这篇说中了你，欢迎在评论区说说你自己那一版。"


def _style_from_strategy(config: dict[str, Any]) -> str:
    """从战略里取一句语气描述，取不到返回空串。

    顺序是「喂给模型的那份 tone → 完整版 voice 的句法/用词规则」。这两处都是
    用户亲手写的，比模板里写死一句「冷静、具体、以判断为主」更接近这个号本身。
    """
    compact = config.get("strategy_config_for_system")
    if isinstance(compact, dict):
        tone = compact.get("tone")
        if isinstance(tone, str) and tone.strip():
            return tone.strip()
    voice = config.get("voice")
    if isinstance(voice, dict):
        parts = [
            voice[key].strip()
            for key in ("syntax", "diction")
            if isinstance(voice.get(key), str) and voice[key].strip()
        ]
        if parts:
            return "；".join(parts)
    return ""


def _cta_from_strategy(config: dict[str, Any]) -> str:
    compact = config.get("strategy_config_for_system")
    if isinstance(compact, dict):
        cta = compact.get("cta")
        if isinstance(cta, str) and cta.strip():
            return cta.strip()
    return ""


def _split_head(text: str, cap: int) -> str:
    """取标题的第一个短句，并压到 cap 字以内。"""
    clean = "".join(str(text or "").split())
    if not clean:
        return ""
    for sep in ("，", "。", "：", "；", "、", "！", "？", ",", "."):
        if sep not in clean:
            continue
        head = clean.split(sep, 1)[0]
        if head:
            clean = head
            break
    return clean[:cap]


def _title_options(idea: CreativeIdea, *, topic_title: str, rule: TitleRule) -> list[str]:
    """候选标题必须服从战略的硬规则，否则模型写 30 字标题会一路带到成稿。

    顺序：模型自己给的候选 → 选题标题 → 创意标题 → 从判断/角度里切出的短句。
    全部过一遍 ``rule.accepts``，重复的去掉；一条都不剩时退回创意标题本身，
    宁可只有一个选项，也不拿违反规则的模板句凑数。
    """
    cap = rule.max_chars or 24
    basis = idea.basis if isinstance(idea.basis, dict) else {}
    raw = basis.get("title_options")
    candidates: list[str] = [str(item).strip() for item in raw or [] if str(item).strip()]
    candidates.append(topic_title.strip())
    candidates.append(idea.title.strip())
    candidates.append(_split_head(idea.thesis, cap))
    candidates.append(_split_head(idea.angle, cap))
    candidates.append(_split_head(idea.one_liner, cap))

    kept: list[str] = []
    for item in candidates:
        text = "".join(item.split())
        if not text or text in kept:
            continue
        if len(text) > cap:
            text = _split_head(text, cap)
        if text and text not in kept and rule.accepts(text):
            kept.append(text)
        if len(kept) >= 12:
            break
    if not kept:
        fallback = _split_head(idea.title, cap) or "未命名"
        kept = [fallback]
    return kept


def _outline_from(
    idea: CreativeIdea,
    *,
    structure: list[str],
    topic_brief: dict[str, Any],
    refs: list[int],
) -> list[BriefSection]:
    """大纲的顺序：账号结构 > 选题提纲 > 创意三段式。

    以前无论哪条路径都是「为什么现在写 / 核心判断 / 怎么用」，模型会把它们
    原样写成三个小标题 —— 论证文骨架，与「场景 → 跑题 → 判断 → 落回」正好相反。
    """
    beats = structure or [str(item) for item in (topic_brief.get("outline") or []) if item]
    if len(beats) >= 3:
        total = 1500
        each = max(200, total // len(beats))
        hook = getattr(idea, "hook", "") or idea.one_liner or idea.title
        keys = [
            hook,
            idea.angle,
            idea.thesis,
            idea.first_step,
            idea.differentiation,
            idea.why_now,
        ]
        sections: list[BriefSection] = []
        for index, beat in enumerate(beats[:6]):
            focus = keys[index % len(keys)] if keys else ""
            heading = _split_head(focus or idea.title, 22) or f"第 {index + 1} 节"
            points = [item for item in (focus, idea.one_liner) if item]
            sections.append(
                BriefSection(
                    heading=heading,
                    purpose=(
                        f"按「{beat[:120]}」这个叙事节拍推进："
                        f"{focus[:120] or idea.one_liner[:120]}"
                    ),
                    key_points=points[:5] or [idea.thesis[:120]],
                    evidence_refs=refs[index : index + 1] or refs,
                    est_chars=each,
                )
            )
        return sections

    why = _split_head(idea.why_now or idea.angle or "现在的位置", 22) or "现在的位置"
    thesis = _split_head(idea.thesis or "核心判断", 22) or "核心判断"
    action = _split_head(idea.first_step or "一个动作", 22) or "一个动作"
    return [
        BriefSection(
            heading=why,
            purpose="读者会问：这件事为什么现在值得看？",
            key_points=[idea.why_now, idea.one_liner][:5],
            evidence_refs=refs,
            est_chars=500,
        ),
        BriefSection(
            heading=thesis,
            purpose="读者会问：这个判断凭什么成立？",
            key_points=[idea.thesis, idea.differentiation][:5],
            evidence_refs=refs,
            est_chars=900,
        ),
        BriefSection(
            heading=action,
            purpose="读者会问：我明天能做什么？",
            key_points=[idea.first_step, f"注意：{idea.risk}"][:5],
            evidence_refs=[],
            est_chars=500,
        ),
    ]


def _brief_from_idea(
    idea: CreativeIdea,
    *,
    evidence_indices: list[int] | None = None,
    style: str = "",
    cta: str = "",
    topic_brief: dict[str, Any] | None = None,
    structure: list[str] | None = None,
    rule: TitleRule | None = None,
) -> BriefDoc:
    gap = (idea.asset_gap or {}).get("missing")
    # 编号来自 _link_idea_evidence：简报里的 [n] 与正文里的 [n] 指向同一条
    # topic_events。以前这里把原文抄进要点，看起来有依据、实际不可编号，
    # 写作阶段只能凭常识补完，成稿自然零锚点。
    refs = list(evidence_indices or [])
    brief = topic_brief or {}
    title_options = _title_options(
        idea,
        topic_title=str(brief.get("topic_title") or ""),
        rule=rule or TitleRule(),
    )
    return BriefDoc(
        working_title=idea.title,
        goal=idea.one_liner,
        audience=idea.audience,
        #: 读者状态要用这条创意自己的切面来说，不能是一句对谁都成立的模板。
        #: 原来写的是「他们可能已经听过常见说法，但还没看到这个判断」——
        #: 这句话换成任何一篇都读得通，等于没有告诉写手任何信息。
        audience_state=(
            f"{idea.audience}。他们已经听过常见说法，但还没看到「{idea.angle[:120]}」这个切面。"
        ),
        angle=idea.angle,
        thesis=idea.thesis,
        keywords=[],
        title_options=title_options,
        hook=idea.one_liner,
        outline=_outline_from(
            idea,
            structure=structure or [],
            topic_brief=brief,
            refs=refs,
        ),
        story_beats=[],
        style=style or _BRIEF_STYLE_FALLBACK,
        cta=cta or _BRIEF_CTA_FALLBACK,
        risks=[idea.risk],
        evidence_gaps=[gap] if gap else [],
    )


def _brief_out(row: CreativeBrief, *, version: int = 1) -> CreativeBriefOut:
    return CreativeBriefOut(
        id=row.id,
        idea_id=row.idea_id,
        content_id=row.content_id,
        conversation_id=row.conversation_id,
        brief_message_id=row.brief_message_id,
        brief=BriefDoc.model_validate(row.brief),
        status=row.status,
        created_at=row.created_at,
        updated_at=row.updated_at,
        version=version,
    )


async def _brief_version(session: AsyncSession, row: CreativeBrief) -> int:
    """这份简报产生过几个版本。

    数会话里的 BRIEF 消息而不是在简报行上加计数器：消息本来就是留痕的载体，
    再加一个自增列就有两个真相，迟早对不上（比如某次编辑的消息写入失败）。
    """
    if row.conversation_id is None:
        return 1
    count = await session.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(
            ConversationMessage.conversation_id == row.conversation_id,
            ConversationMessage.kind == "BRIEF",
        )
    )
    return max(int(count or 0), 1)


async def _draft_is_stale(session: AsyncSession, row: CreativeBrief) -> bool:
    """已有的初稿是不是按这份简报的**旧版本**写的。

    ``write_content`` 把整份简报快照进任务入参（见 ``enqueue_draft``），这是
    对的：worker 不该在开写时再读一次库，把「用户确认的是哪一版」变成一个
    可能被并发改写的读。代价是改了简报之后，排队中或已完成的稿子仍然基于
    旧版 —— 不提示的话，用户会以为改简报就等于改稿子。
    """
    if row.conversation_id is None or row.brief_message_id is None:
        return False
    count = await session.scalar(
        select(func.count())
        .select_from(Task)
        .where(
            Task.workspace_id == row.workspace_id,
            Task.task_type == "write_content",
            Task.status.in_(
                (
                    TaskStatus.PENDING,
                    TaskStatus.READY,
                    TaskStatus.RUNNING,
                    TaskStatus.RETRYING,
                    TaskStatus.SUCCEEDED,
                )
            ),
            Task.input["conversation_id"].astext == str(row.conversation_id),
            Task.input["brief_message_id"].astext != str(row.brief_message_id),
        )
    )
    return bool(count)


async def _brief_view(session: AsyncSession, row: CreativeBrief) -> CreativeBriefOut:
    """读一份简报要顺带算的两件事：版本数、稿子是否过期。"""
    out = _brief_out(row, version=await _brief_version(session, row))
    out.draft_is_stale = await _draft_is_stale(session, row)
    return out


async def get_brief(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID
) -> CreativeBriefOut:
    row = await session.scalar(
        select(CreativeBrief).where(
            CreativeBrief.idea_id == idea_id,
            CreativeBrief.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "BRIEF_NOT_FOUND", "这个创意还没有简报")
    return await _brief_view(session, row)


async def update_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    idea_id: UUID,
    user_id: UUID,
    payload: CreativeBriefUpdate,
) -> CreativeBriefOut:
    """人工改简报：合并字段 → 整体校验 → 插一条新版本 → 移动指针。

    先合并再整体校验，而不是逐字段校验后直接写：只有整体校验才能发现
    「每节都合法、但少了两节」这种结构性缺口。``BriefDoc`` 的约束
    （3~6 节、8~12 个标题）本来就是为了拦住「模型偷懒」，人工编辑同样
    没有豁免权。
    """
    row = await session.scalar(
        select(CreativeBrief).where(
            CreativeBrief.idea_id == idea_id,
            CreativeBrief.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "BRIEF_NOT_FOUND", "这个创意还没有简报")

    patch = payload.model_dump(exclude_unset=True, exclude={"change_summary"}, mode="json")
    if not patch:
        raise ApiError(422, "BRIEF_PATCH_EMPTY", "没有提交任何要改的字段")

    merged = {**row.brief, **patch}
    try:
        brief = BriefDoc.model_validate(merged)
    except ValidationError as exc:
        raise ApiError(
            422,
            "BRIEF_INVALID",
            _describe_validation_error(exc),
            details={"errors": exc.errors(include_url=False)[:5]},
        ) from exc

    try:
        current = BriefDoc.model_validate(row.brief)
    except ValidationError:
        # 存量简报形状不合当前契约时不拦人：允许这次编辑把它改回合法形状。
        current = None
    if current is not None and brief == current:
        return await _brief_view(session, row)

    if row.conversation_id is not None:
        message = await conversation_service.edit_brief(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            conversation_id=row.conversation_id,
            payload=BriefEdit(
                brief=brief,
                change_summary=payload.change_summary or "人工修改简报",
            ),
        )
        row.brief_message_id = message.id

    row.brief = brief.model_dump(mode="json")
    # 用数据库时钟，不用进程时钟：created_at 是 DB 的 now()，两边机器有几秒
    # 偏差时，Python 写出的 updated_at 会比 created_at 还早，接口上看起来像
    # 「改完时间倒流」。
    row.updated_at = func.now()
    await session.commit()
    await session.refresh(row)
    return await _brief_view(session, row)


def _describe_validation_error(exc: ValidationError) -> str:
    """把 pydantic 的报错翻成一句人话。

    直接抛 ``str(exc)`` 会让界面弹出一大段带 URL 和 type 的英文，
    用户看完还是不知道自己该改哪一格。
    """
    parts: list[str] = []
    for err in exc.errors(include_url=False)[:3]:
        loc = ".".join(str(x) for x in err.get("loc", ()) if not isinstance(x, int))
        msg = err.get("msg", "")
        parts.append(f"{loc or '简报'}：{msg}")
    return "；".join(parts) or "简报不完整"


async def create_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    idea_id: UUID,
    user_id: UUID,
    content_type: str = "ARTICLE",
) -> CreativeBriefOut:
    idea = await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    if idea.status != IdeaStatus.SELECTED:
        raise ApiError(409, "IDEA_NOT_SELECTED", "先采纳这个创意，再生成简报")

    existing = await session.scalar(
        select(CreativeBrief).where(
            CreativeBrief.idea_id == idea_id,
            CreativeBrief.workspace_id == workspace_id,
        )
    )
    if existing is not None:
        # 已有简报但初稿还没落库时，允许再次「采纳」补排一次写稿任务。
        # 否则用户会卡在一个永远没有 content_id 的简报上，前端只能等到超时。
        if (
            existing.content_id is None
            and existing.conversation_id is not None
            and existing.brief_message_id is not None
        ):
            await conversation_service.enqueue_draft(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                conversation_id=existing.conversation_id,
                payload=DraftRequest(
                    brief_message_id=existing.brief_message_id,
                    content_type=content_type,
                    title=idea.title,
                ),
                origin="CREATIVE",
            )
            await session.commit()
        return await _brief_view(session, existing)

    topic_id = await _ensure_topic_for_idea(session, workspace_id=workspace_id, idea=idea)
    evidence_indices = await _link_idea_evidence(
        session, workspace_id=workspace_id, topic_id=topic_id, idea=idea
    )
    # 简报的语气、结构和标题规则属于这个号，不属于这段模板代码。
    strategy_config = await _strategy_config(session, workspace_id)
    topic = await session.get(Topic, topic_id)
    topic_brief = dict(topic.brief or {}) if topic is not None else {}
    topic_brief["topic_title"] = topic.title if topic is not None else idea.title
    brief = _brief_from_idea(
        idea,
        evidence_indices=evidence_indices,
        style=_style_from_strategy(strategy_config),
        cta=_cta_from_strategy(strategy_config),
        topic_brief=topic_brief,
        rule=title_rule_of(strategy_config),
    )
    conversation = await conversation_service.create(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=ConversationCreate(kind="DRAFT", title=idea.title, topic_id=topic_id),
    )
    message = await conversation_service.edit_brief(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        payload=BriefEdit(
            brief=brief,
            change_summary=f"来自创意 {idea.id}",
        ),
    )
    await conversation_service.enqueue_draft(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        payload=DraftRequest(
            brief_message_id=message.id,
            content_type=content_type,
            title=idea.title,
        ),
        origin="CREATIVE",
    )
    row = CreativeBrief(
        workspace_id=workspace_id,
        idea_id=idea_id,
        conversation_id=conversation.id,
        brief_message_id=message.id,
        brief=brief.model_dump(mode="json"),
        status="READY",
    )
    session.add(row)
    session_row = await session.get(CreativeSession, idea.session_id)
    if session_row is not None:
        session_row.status = SessionStatus.DRAFTED
        session_row.updated_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(row)
    return await _brief_view(session, row)


async def list_feedback(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID
) -> list[CreativeFeedbackOut]:
    """一条创意的完整评价历史，按时间正序。

    采纳率 = ACCEPT / (ACCEPT + REJECT)；编辑不进分母，但保留在历史里，
    因为「改过之后才采纳」和「原样采纳」对出题质量的含义不同。
    """
    await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    rows = (
        await session.scalars(
            select(CreativeFeedback)
            .where(
                CreativeFeedback.workspace_id == workspace_id,
                CreativeFeedback.idea_id == idea_id,
            )
            # created_at 是事务时间，同一请求里的两条反馈可能同一微秒；
            # 再用 uuidv7 兜底，否则历史顺序在并发/批量下不稳定。
            .order_by(CreativeFeedback.created_at.asc(), CreativeFeedback.id.asc())
        )
    ).all()
    return [CreativeFeedbackOut.model_validate(row) for row in rows]


async def delete_session(session: AsyncSession, *, workspace_id: UUID, session_id: UUID) -> None:
    """删掉一个创作会话。

    只删会话自己这一棵树（信号、创意、简报、反馈都靠 CASCADE 跟着走），
    不碰产出的资产：初稿是独立资产，用户在资产库里可能已经继续用了它。
    ``creative_*`` 到 ``contents`` 的外键是 SET NULL，所以删除后资产仍在，
    只是失去「从哪个会话来的」这条线索 —— 这是可接受的损失，反过来
    「删会话顺手删掉一篇已发布的稿子」是不可接受的。
    """
    row = await _get_row(session, workspace_id, session_id)
    await session.delete(row)
    await session.commit()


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


def _default_goal(config: dict[str, Any]) -> str:
    positioning = config.get("positioning")
    if isinstance(positioning, str) and positioning.strip():
        return f"从已有资产里找到能继续写的选题：{positioning.strip()[:120]}"
    account = config.get("account")
    if isinstance(account, dict):
        genre = account.get("genre")
        if isinstance(genre, str) and genre.strip():
            return f"从已有资产里找到能继续写的{genre.strip()}选题"
    return "从已有资产里找到能继续写、且有原文证据支撑的选题"


async def asset_pipeline_stats(
    session: AsyncSession, *, workspace_id: UUID
) -> AssetPipelineOut:
    """资产派生链路的体检数据。

    ``asset_signals / asset_ideas`` 只统计 ASSET / HYBRID 会话；TOPIC 调研产出的
    信号和创意不属于资产派生，混进来会让用户误以为旧文已经被用上了。
    """
    live_assets = (
        select(Content.id)
        .where(
            Content.workspace_id == workspace_id,
            Content.status != "ARCHIVED",
            Content.deleted_at.is_(None),
        )
    )
    assets_total = int(
        await session.scalar(select(func.count()).select_from(live_assets.subquery())) or 0
    )
    assets_with_body = int(
        await session.scalar(
            select(func.count(func.distinct(Content.id)))
            .select_from(Content)
            .join(
                ContentVersion,
                (ContentVersion.content_id == Content.id)
                & (ContentVersion.version_number == Content.current_version_number),
            )
            .where(
                Content.workspace_id == workspace_id,
                Content.status != "ARCHIVED",
                Content.deleted_at.is_(None),
            )
        )
        or 0
    )

    atom_rows = (
        await session.execute(
            select(KnowledgeItem.source_asset_id, func.count())
            .join(Content, Content.id == KnowledgeItem.source_asset_id)
            .where(
                KnowledgeItem.workspace_id == workspace_id,
                KnowledgeItem.source_asset_id.isnot(None),
                Content.deleted_at.is_(None),
                Content.status != "ARCHIVED",
            )
            .group_by(KnowledgeItem.source_asset_id)
        )
    ).all()
    assets_with_atoms = len({row[0] for row in atom_rows if row[1]})
    atoms_total = sum(int(row[1]) for row in atom_rows)

    atom_ids = select(KnowledgeItem.source_asset_id).where(
        KnowledgeItem.workspace_id == workspace_id,
        KnowledgeItem.source_asset_id.isnot(None),
    )
    missing_condition = (
        Content.workspace_id == workspace_id,
        Content.status != "ARCHIVED",
        Content.deleted_at.is_(None),
        Content.id.not_in(atom_ids),
    )
    missing_atom_count = int(
        await session.scalar(
            select(func.count()).select_from(Content).where(*missing_condition)
        )
        or 0
    )
    missing_rows = (
        (
            await session.execute(
                select(Content.id)
                .where(*missing_condition)
                .order_by(Content.updated_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    missing_ids = [str(value) for value in missing_rows]

    asset_session_ids = select(CreativeSession.id).where(
        CreativeSession.workspace_id == workspace_id,
        CreativeSession.research_mode.in_(("ASSET", "HYBRID")),
    )
    asset_sessions = int(
        await session.scalar(select(func.count()).select_from(asset_session_ids.subquery())) or 0
    )
    asset_signals = int(
        await session.scalar(
            select(func.count())
            .select_from(CreativeSignal)
            .where(
                CreativeSignal.workspace_id == workspace_id,
                CreativeSignal.session_id.in_(asset_session_ids),
            )
        )
        or 0
    )
    asset_ideas = int(
        await session.scalar(
            select(func.count())
            .select_from(CreativeIdea)
            .where(
                CreativeIdea.workspace_id == workspace_id,
                CreativeIdea.status.in_((IdeaStatus.PROPOSED, IdeaStatus.SELECTED)),
                CreativeIdea.session_id.in_(asset_session_ids),
            )
        )
        or 0
    )
    latest = (
        await session.execute(
            select(CreativeSession.id, CreativeSession.status)
            .where(
                CreativeSession.workspace_id == workspace_id,
                CreativeSession.research_mode.in_(("ASSET", "HYBRID")),
            )
            .order_by(CreativeSession.created_at.desc())
            .limit(1)
        )
    ).first()

    config = await _strategy_config(session, workspace_id)
    audience = _audience_from_strategy(config) or None
    return AssetPipelineOut(
        assets_total=assets_total,
        assets_with_body=assets_with_body,
        assets_with_atoms=assets_with_atoms,
        atoms_total=atoms_total,
        missing_atom_count=missing_atom_count,
        missing_atom_asset_ids=missing_ids,
        asset_sessions=asset_sessions,
        asset_signals=asset_signals,
        asset_ideas=asset_ideas,
        latest_session_id=latest[0] if latest else None,
        latest_session_status=latest[1] if latest else None,
        default_audience=audience,
        default_goal=_default_goal(config),
    )


async def list_asset_candidates(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 20
) -> list[AssetCandidateOut]:
    """把创意聚合成发现页可读的“资产派生候选”。

    只读 creative_ideas / creative_signals / topics，不新建生产任务。
    """
    ideas = (
        await session.execute(
            select(CreativeIdea)
            .join(CreativeSession, CreativeSession.id == CreativeIdea.session_id)
            .where(
                CreativeIdea.workspace_id == workspace_id,
                CreativeIdea.status.in_((IdeaStatus.PROPOSED, IdeaStatus.SELECTED)),
                # TOPIC 调研的创意属于选题线，不能算作资产派生。
                CreativeSession.research_mode.in_(("ASSET", "HYBRID")),
            )
            .order_by(CreativeIdea.fit_score.desc(), CreativeIdea.created_at.desc())
            .limit(max(limit * 4, 40))
        )
    ).scalars().all()
    if not ideas:
        return []

    content_ids: set[UUID] = set()
    for idea in ideas:
        for raw in idea.source_asset_ids or []:
            try:
                content_ids.add(UUID(str(raw)))
            except (TypeError, ValueError):
                continue
    titles: dict[UUID, str] = {}
    if content_ids:
        titles = {
            row.id: row.title
            for row in (
                await session.execute(
                    select(Content).where(
                        Content.id.in_(content_ids), Content.deleted_at.is_(None)
                    )
                )
            ).scalars()
        }

    promoted = {
        str(idea_id): topic_id
        for topic_id, idea_id in (
            await session.execute(
                select(Topic.id, Topic.brief["idea_id"].as_string()).where(
                    Topic.workspace_id == workspace_id,
                    Topic.brief.isnot(None),
                )
            )
        ).all()
        if idea_id
    }

    rows: list[AssetCandidateOut] = []
    for idea in ideas:
        basis = idea.basis if isinstance(idea.basis, dict) else {}
        signal_types = [str(item) for item in (basis.get("types") or [])]
        sources = [
            {"id": str(raw), "title": titles[UUID(str(raw))]}
            for raw in (idea.source_asset_ids or [])
            if _is_uuid(raw) and UUID(str(raw)) in titles
        ]
        # 来源资产全部已删除的创意不能继续当作「你的旧文派生」。
        if not sources:
            continue
        score = round(
            0.45 * idea.fit_score
            + 0.25 * idea.novelty_score
            + 0.15 * (100 - idea.risk_score)
            + 0.15 * (100 - idea.effort_score),
            2,
        )
        rows.append(
            AssetCandidateOut(
                id=idea.id,
                session_id=idea.session_id,
                title=idea.title,
                one_liner=idea.one_liner,
                thesis=idea.thesis,
                angle=idea.angle,
                why_now=idea.why_now,
                audience=idea.audience,
                fit_score=idea.fit_score,
                novelty_score=idea.novelty_score,
                risk_score=idea.risk_score,
                effort_score=idea.effort_score,
                score=score,
                signal_types=signal_types,
                evidence_count=len(idea.evidence_refs or []),
                source_assets=sources,
                status=idea.status,
                promoted_topic_id=promoted.get(str(idea.id)),
            )
        )
    rows.sort(key=lambda item: item.score, reverse=True)
    return rows[:limit]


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
