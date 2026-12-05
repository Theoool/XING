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

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.content import Content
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
from xing.models.taxonomy import ContentAssetTag, ContentCollectionItem
from xing.schemas.brief import BriefDoc, BriefSection
from xing.schemas.conversation import BriefEdit, ConversationCreate, DraftRequest, TaskRef
from xing.schemas.creative import (
    MAX_SCOPE_ASSETS,
    CreativeBriefOut,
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
from xing.services import conversation_service, task_service

TASK_TYPE = "mine_signals"
IDEA_TASK_TYPE = "generate_ideas"
_PRIORITY = 10


async def resolve_scope(
    session: AsyncSession, *, workspace_id: UUID, scope: ScopeIn
) -> list[UUID]:
    """把范围声明解析成内容 id 列表。超过上限直接报错，不静默截断。"""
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


async def _signal_counts(
    session: AsyncSession, session_ids: list[UUID]
) -> dict[UUID, int]:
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
        resolved_count=len(row.resolved_asset_ids or []),
        signal_count=signal_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def create_session(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: SessionCreate,
) -> SessionOut:
    asset_ids = await resolve_scope(
        session, workspace_id=workspace_id, scope=payload.source_scope
    )
    row = CreativeSession(
        workspace_id=workspace_id,
        created_by=user_id,
        goal=payload.goal.strip(),
        audience=payload.audience.strip(),
        format=payload.format.strip(),
        constraints=payload.constraints,
        source_scope=payload.source_scope.model_dump(mode="json"),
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
    asset_ids = {
        UUID(item["asset_id"]) for row in rows for item in (row.evidences or [])
    }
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
                    title=titles.get(UUID(item["asset_id"])),
                )
                for item in (row.evidences or [])
            ],
            created_at=row.created_at,
        )
        for row in rows
    ]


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
    if not (row.resolved_asset_ids or []):
        raise ApiError(409, "SESSION_NO_ASSETS", "这次会话没有选中任何资产")

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type=TASK_TYPE,
            priority=_PRIORITY,
            input={"session_id": str(session_id)},
            dedup_key=await task_service.retry_aware_key(
                session,
                workspace_id=workspace_id,
                base=f"mine:{session_id}" + (":force" if force else ""),
            ),
            assigned_agent="signal_miner",
        ),
    )
    row.status = SessionStatus.MINING
    row.updated_at = datetime.now(UTC)
    await session.commit()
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
        raise ApiError(
            409, "SESSION_NO_SIGNALS", "这次会话还没有信号，先挖掘一次再出题"
        )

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

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type=IDEA_TASK_TYPE,
            priority=_PRIORITY,
            input={"session_id": str(session_id), "from_status": row.status},
            dedup_key=await task_service.retry_aware_key(
                session,
                workspace_id=workspace_id,
                base=f"ideas:{session_id}" + (":force" if force else ""),
            ),
            assigned_agent="idea_generator",
        ),
    )
    row.status = SessionStatus.GENERATING
    row.updated_at = datetime.now(UTC)
    await session.commit()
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
        UUID(str(item["asset_id"]))
        for row in rows
        for item in (row.evidence_refs or [])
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
                    title=titles.get(UUID(item["asset_id"])),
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


async def get_idea(
    session: AsyncSession, *, workspace_id: UUID, idea_id: UUID
) -> IdeaOut:
    row = await _get_idea_row(session, workspace_id=workspace_id, idea_id=idea_id)
    ideas = await list_ideas(
        session, workspace_id=workspace_id, session_id=row.session_id
    )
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


def _brief_from_idea(idea: CreativeIdea) -> BriefDoc:
    gap = (idea.asset_gap or {}).get("missing")
    # 创意的引文来自用户资产，不是 topic_events 里的编号证据。写稿链路
    # 没有这组证据的编号，硬塞 [1] 会让模型引用一个不存在的来源；
    # 这里把原文直接写进小节要点，至少保证「依据」可见、可核对。
    quotes = [
        f"原文依据：{str(ref.get('quote') or '').strip()}"
        for ref in (idea.evidence_refs or [])[:3]
        if str(ref.get("quote") or "").strip()
    ]
    title_options = [
        idea.title,
        f"{idea.title}：一个更具体的切面",
        f"{idea.title}：为什么现在值得重写",
        f"{idea.title}：从{idea.audience}说起",
        f"{idea.title}：被忽略的变量",
        f"重新理解{idea.title}",
        f"{idea.title}的代价",
        f"{idea.title}：一个反常识的判断",
    ]
    return BriefDoc(
        working_title=idea.title,
        goal=idea.one_liner,
        audience=idea.audience,
        audience_state=f"{idea.audience}。他们可能已经听过常见说法，但还没看到这个判断。",
        angle=idea.angle,
        thesis=idea.thesis,
        keywords=[],
        title_options=title_options,
        hook=idea.one_liner,
        outline=[
            BriefSection(
                heading="为什么现在写",
                purpose="读者会问：这件事为什么现在值得看？",
                key_points=[idea.why_now, idea.one_liner, *quotes][:5],
                evidence_refs=[],
                est_chars=500,
            ),
            BriefSection(
                heading="核心判断",
                purpose="读者会问：这个判断凭什么成立？",
                key_points=[idea.thesis, idea.differentiation, *quotes][:5],
                evidence_refs=[],
                est_chars=900,
            ),
            BriefSection(
                heading="怎么用",
                purpose="读者会问：我明天能做什么？",
                key_points=[idea.first_step, f"注意：{idea.risk}"][:5],
                evidence_refs=[],
                est_chars=500,
            ),
        ],
        story_beats=[],
        style="冷静、具体、以判断为主",
        cta="关注这个系列，下一期继续拆解。",
        risks=[idea.risk],
        evidence_gaps=[gap] if gap else [],
    )


def _brief_out(row: CreativeBrief) -> CreativeBriefOut:
    return CreativeBriefOut(
        id=row.id,
        idea_id=row.idea_id,
        content_id=row.content_id,
        conversation_id=row.conversation_id,
        brief_message_id=row.brief_message_id,
        brief=BriefDoc.model_validate(row.brief),
        status=row.status,
        created_at=row.created_at,
    )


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
    return _brief_out(row)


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
        return _brief_out(existing)

    brief = _brief_from_idea(idea)
    conversation = await conversation_service.create(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=ConversationCreate(kind="DRAFT", title=idea.title),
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
    return _brief_out(row)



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
            .order_by(CreativeFeedback.created_at.asc())
        )
    ).all()
    return [CreativeFeedbackOut.model_validate(row) for row in rows]
