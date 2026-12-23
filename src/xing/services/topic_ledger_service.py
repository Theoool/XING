"""选题决策账本的 service：取数、事务、权限之外的编排都在这里。

规则本身（状态机、过期、归一化、健康度）在 ``xing.topics.ledger`` —— 纯函数，
不碰数据库。本模块只做三件事：

1. **取数**：按 ``workspace_id``（RLS 已限定租户）读写 ``audience_questions`` /
   ``topic_cards``；
2. **落仓**：把 ORM 行折成 ``schemas.topic_ledger`` 的输出模型；
3. **闸门**：非法流转 409、缺问题 404、DEMAND 没挂问题 422 —— 都是 ``ApiError``。

服务只 ``flush()``，不 ``commit()``：事务边界由 session context 拥有。
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import case, func, nullslast, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.topic_ledger import AudienceQuestion, TopicCard, TopicSeries
from xing.schemas.task import TaskCreate
from xing.schemas.topic_ledger import (
    AudienceQuestionCreate,
    AudienceQuestionOut,
    HealthWarningOut,
    LedgerHealthOut,
    TopicCardCreate,
    TopicCardOut,
    TopicCardPromoteOut,
)
from xing.services import task_service
from xing.topics import ledger

#: 一次能取回的问题 / 卡片上限（API 的 Query 上限与此一致）。
MAX_LIMIT = 100

#: 体检默认窗口：最近 30 天创建的卡。
DEFAULT_HEALTH_WINDOW_DAYS = 30

#: 健康度里「最老待处理」的起点：没有任何待处理时返回 None。
_ACTIVE_STATUSES = ledger.CardStatus.ACTIVE


def _now() -> datetime:
    return datetime.now(UTC)


def _question_out(row: AudienceQuestion) -> AudienceQuestionOut:
    return AudienceQuestionOut.model_validate(row)


def _card_out(row: TopicCard) -> TopicCardOut:
    return TopicCardOut.model_validate(row)


# ------------------------------------------------------------------ 受众问题


async def add_question(
    session: AsyncSession, *, workspace_id: UUID, payload: AudienceQuestionCreate
) -> AudienceQuestionOut:
    """录一条受众问题。

    同一个问题（归一化后同一个 ``question_key``）再录一次**只累加 frequency**，
    不新开一行 —— 这恰好让「被问次数」自然浮上来（同问的人越多，越该写）。
    """
    key = ledger.question_key(payload.question)
    now = _now()
    existing = (
        await session.execute(
            select(AudienceQuestion)
            .where(
                AudienceQuestion.workspace_id == workspace_id,
                AudienceQuestion.question_key == key,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.frequency += 1
        existing.last_asked_at = now
        existing.updated_at = now
        if payload.audience and not existing.audience:
            existing.audience = payload.audience
        await session.flush()
        return _question_out(existing)

    row = AudienceQuestion(
        workspace_id=workspace_id,
        question=payload.question.strip(),
        question_key=key,
        audience=payload.audience,
        source=payload.source,
        source_ref=dict(payload.source_ref),
        frequency=1,
        status=ledger.QuestionStatus.OPEN,
        first_asked_at=now,
        last_asked_at=now,
    )
    session.add(row)
    await session.flush()
    return _question_out(row)


async def list_questions(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    status: str | None = None,
    owner: str | None = None,
    limit: int = 50,
) -> list[AudienceQuestionOut]:
    stmt = select(AudienceQuestion).where(AudienceQuestion.workspace_id == workspace_id)
    if status:
        stmt = stmt.where(AudienceQuestion.status == status)
    if owner:
        # source_ref.owner 由评论抽题时写入：self = 自己的号，competitor = 对标号。
        stmt = stmt.where(AudienceQuestion.source_ref["owner"].astext == owner)
    stmt = stmt.order_by(
        AudienceQuestion.frequency.desc(), AudienceQuestion.last_asked_at.desc()
    ).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [_question_out(row) for row in rows]


async def get_question(
    session: AsyncSession, *, workspace_id: UUID, question_id: UUID
) -> AudienceQuestion:
    row = await session.scalar(
        select(AudienceQuestion).where(
            AudienceQuestion.id == question_id,
            AudienceQuestion.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "QUESTION_NOT_FOUND", "受众问题不存在")
    return row


async def set_question_status(
    session: AsyncSession, *, workspace_id: UUID, question_id: UUID, status: str
) -> AudienceQuestionOut:
    row = await get_question(session, workspace_id=workspace_id, question_id=question_id)
    if row.status != status:
        row.status = status
        row.updated_at = _now()
    await session.flush()
    return _question_out(row)


# ------------------------------------------------------------------ 选题卡


def _derive_dedupe_key(payload: TopicCardCreate) -> str:
    """幂等键：显式给了就用；否则按来源对象或「标题 + 判断」的摘要派生。

    DEMAND 卡挂在问题上，用 ``demand:{question_id}`` 最自然：同一个问题只会长出
    一张候选卡。其余来源没有稳定外键，退回到标题 + 判断的摘要（确定性、可重放）。
    """
    if payload.dedupe_key and payload.dedupe_key.strip():
        return payload.dedupe_key.strip()
    if payload.origin == ledger.CardOrigin.DEMAND and payload.question_id is not None:
        return f"demand:{payload.question_id}"
    digest = hashlib.sha256(
        f"{payload.title.strip()}|{payload.judgment.strip()}".encode()
    ).hexdigest()[:24]
    return f"{payload.origin.lower()}:{digest}"


async def create_card(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload: TopicCardCreate,
    created_by: UUID | None = None,
) -> TopicCardOut:
    """建一张选题卡。``(workspace_id, dedupe_key)`` 唯一 → 同键重放返回已存在的卡。"""
    now = _now()
    if payload.origin == ledger.CardOrigin.DEMAND and payload.question_id is None:
        raise ApiError(
            422,
            "QUESTION_ID_REQUIRED",
            "DEMAND 卡必须挂一个受众问题（question_id）",
        )
    if payload.question_id is not None:
        question = await session.scalar(
            select(AudienceQuestion).where(
                AudienceQuestion.id == payload.question_id,
                AudienceQuestion.workspace_id == workspace_id,
            )
        )
        if question is None:
            raise ApiError(404, "QUESTION_NOT_FOUND", "受众问题不存在")
    if payload.series_id is not None:
        series = await session.scalar(
            select(TopicSeries.id).where(
                TopicSeries.id == payload.series_id,
                TopicSeries.workspace_id == workspace_id,
            )
        )
        if series is None:
            raise ApiError(404, "SERIES_NOT_FOUND", "系列不存在")

    dedupe_key = _derive_dedupe_key(payload)
    existing = await session.scalar(
        select(TopicCard).where(
            TopicCard.workspace_id == workspace_id,
            TopicCard.dedupe_key == dedupe_key,
        )
    )
    if existing is not None:
        return _card_out(existing)

    expires_at = (
        payload.expires_at
        if payload.expires_at is not None
        else ledger.default_expires_at(payload.origin, now)
    )
    row = TopicCard(
        workspace_id=workspace_id,
        origin=payload.origin,
        dedupe_key=dedupe_key,
        origin_ref=dict(payload.origin_ref),
        question_id=payload.question_id,
        pillar_id=payload.pillar_id,
        series_id=payload.series_id,
        title=payload.title.strip(),
        judgment=payload.judgment.strip(),
        counter=payload.counter,
        boundary=payload.boundary,
        stakes=payload.stakes,
        audience=payload.audience,
        why_me=payload.why_me,
        why_now=payload.why_now,
        evidence_need=list(payload.evidence_need),
        status=ledger.CardStatus.SUGGESTED,
        expires_at=expires_at,
        scheduled_for=payload.scheduled_for,
        created_by=created_by,
    )
    session.add(row)
    await session.flush()
    return _card_out(row)


async def expire_due(
    session: AsyncSession, *, workspace_id: UUID, now: datetime | None = None
) -> int:
    """把 ACTIVE 且已到期的卡沉底为 EXPIRED。返回改了行数。

    读路径（列表 / 详情）每次都顺手跑一次：过期是**读时的确定性规则**，
    不需要定时任务——只要有人看这个账本，过期的就不会挡在前面。
    """
    moment = now or _now()
    result = await session.execute(
        update(TopicCard)
        .where(
            TopicCard.workspace_id == workspace_id,
            TopicCard.status.in_(_ACTIVE_STATUSES),
            TopicCard.expires_at.is_not(None),
            TopicCard.expires_at <= moment,
        )
        .values(status=ledger.CardStatus.EXPIRED, updated_at=moment)
    )
    await session.flush()
    # execute() 的静态类型是 Result（没有 rowcount）；DML 实际返回 CursorResult。
    return int(getattr(result, "rowcount", 0) or 0)


#: 列表顺序：待处理状态在前（SUGGESTED → SHORTLISTED → 其余），再按最快到期
#: （常青卡的 NULL 排最后），最后按创建时间倒序。
_STATUS_RANK = {"SUGGESTED": 0, "SHORTLISTED": 1}


async def list_cards(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    status: str | None = None,
    origin: str | None = None,
    series_id: UUID | None = None,
    limit: int = 50,
) -> list[TopicCardOut]:
    await expire_due(session, workspace_id=workspace_id)
    stmt = select(TopicCard).where(TopicCard.workspace_id == workspace_id)
    if status:
        stmt = stmt.where(TopicCard.status == status)
    if origin:
        stmt = stmt.where(TopicCard.origin == origin)
    if series_id is not None:
        stmt = stmt.where(TopicCard.series_id == series_id)
    stmt = stmt.order_by(
        _status_order(),
        nullslast(TopicCard.expires_at.asc()),
        TopicCard.created_at.desc(),
    ).limit(limit)
    rows = (await session.execute(stmt)).scalars().all()
    return [_card_out(row) for row in rows]


def _status_order():
    """``CASE WHEN status='SUGGESTED' THEN 0 ... ELSE 2 END`` 的可读写法。"""
    whens = [(TopicCard.status == key, rank) for key, rank in _STATUS_RANK.items()]
    return case(*whens, else_=2)


async def _get_card_row(session: AsyncSession, *, workspace_id: UUID, card_id: UUID) -> TopicCard:
    row = await session.scalar(
        select(TopicCard).where(
            TopicCard.id == card_id,
            TopicCard.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "CARD_NOT_FOUND", "选题卡不存在")
    return row


async def get_card(session: AsyncSession, *, workspace_id: UUID, card_id: UUID) -> TopicCardOut:
    await expire_due(session, workspace_id=workspace_id)
    return _card_out(await _get_card_row(session, workspace_id=workspace_id, card_id=card_id))


async def transition_card(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    card_id: UUID,
    target: str,
    reason: str | None = None,
) -> TopicCardOut:
    """状态流转（PATCH）。SELECTED 不在这里——只能走 :func:`promote_card`。"""
    row = await _get_card_row(session, workspace_id=workspace_id, card_id=card_id)
    try:
        ledger.check_transition(row.status, target)
    except ledger.TransitionError as exc:
        raise ApiError(
            409,
            "CARD_TRANSITION_NOT_ALLOWED",
            f"选题卡不能从 {exc.current} 流转到 {exc.target}",
            details={"current": exc.current, "target": exc.target},
        ) from exc

    now = _now()
    previous = row.status
    if target == ledger.CardStatus.SPIKED:
        cleaned = (reason or "").strip()
        if not cleaned:
            raise ApiError(422, "SPIKE_REASON_REQUIRED", "放弃一张选题卡必须写明原因")
        row.spike_reason = cleaned
        row.decided_at = now
    if previous == ledger.CardStatus.EXPIRED and target == ledger.CardStatus.SUGGESTED:
        # 复活：之前的放弃原因与决策时间不再成立；已经过期的时效重新起算
        # （否则下一次读路径的 expire_due 会立刻把它又打回 EXPIRED，复活就白做）。
        row.spike_reason = None
        row.decided_at = None
        if row.expires_at is not None and row.expires_at <= now:
            row.expires_at = ledger.default_expires_at(row.origin, now)
    row.status = target
    row.updated_at = now
    await session.flush()
    return _card_out(row)


async def promote_card(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    card_id: UUID,
    user_id: UUID,
) -> TopicCardPromoteOut:
    """选定一张卡，并把它推进选题七环的第一步（``expand_topics``）。

    幂等：同一张卡再次 promote 返回既有任务与卡（``expand_task_id`` 已写）。
    """
    row = await _get_card_row(session, workspace_id=workspace_id, card_id=card_id)
    if row.expand_task_id is not None:
        return TopicCardPromoteOut(card=_card_out(row), task_id=row.expand_task_id)
    if not ledger.can_promote(row.status):
        raise ApiError(
            409,
            "CARD_NOT_PROMOTABLE",
            f"当前状态 {row.status} 不能 promote（只有 SUGGESTED / SHORTLISTED 可以）",
            details={"status": row.status},
        )

    direction = ledger.direction_from_card(
        title=row.title, judgment=row.judgment, audience=row.audience
    )
    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,
        payload=TaskCreate(
            task_type="expand_topics",
            priority=20,
            input={
                "seed_type": "direction",
                "direction": direction,
                "card_id": str(row.id),
            },
            assigned_agent="expander",
            dedup_key=ledger.promote_dedupe_key(row.id),
        ),
        created_by=user_id,
    )
    now = _now()
    row.status = ledger.CardStatus.SELECTED
    row.expand_task_id = task.id
    row.decided_at = now
    row.updated_at = now
    await session.flush()
    return TopicCardPromoteOut(card=_card_out(row), task_id=task.id)


# ------------------------------------------------------------------ 健康度


async def ledger_health(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    window_days: int = DEFAULT_HEALTH_WINDOW_DAYS,
    now: datetime | None = None,
) -> LedgerHealthOut:
    """组合平衡体检：看的是「最近窗口内建的卡」的来源与状态分布。

    这是**体检**不是配额：只报数、只提示，不拦任何操作。
    """
    moment = now or _now()
    since = moment - timedelta(days=window_days)

    grouped = (
        await session.execute(
            select(TopicCard.origin, TopicCard.status, func.count())
            .where(
                TopicCard.workspace_id == workspace_id,
                TopicCard.created_at >= since,
            )
            .group_by(TopicCard.origin, TopicCard.status)
        )
    ).all()

    by_origin: dict[str, int] = defaultdict(int)
    by_status: dict[str, int] = defaultdict(int)
    for origin, status, count in grouped:
        by_origin[str(origin)] += int(count)
        by_status[str(status)] += int(count)

    oldest_pending = await session.scalar(
        select(func.min(TopicCard.created_at)).where(
            TopicCard.workspace_id == workspace_id,
            TopicCard.status.in_(_ACTIVE_STATUSES),
        )
    )
    oldest_days: float | None = None
    if oldest_pending is not None:
        oldest_days = round((moment - oldest_pending).total_seconds() / 86400.0, 1)

    overdue = await session.scalar(
        select(func.count()).where(
            TopicCard.workspace_id == workspace_id,
            TopicCard.status.in_(_ACTIVE_STATUSES),
            TopicCard.expires_at.is_not(None),
            TopicCard.expires_at <= moment,
        )
    )

    health = ledger.build_health(
        window_days=window_days,
        by_origin=by_origin,
        by_status=by_status,
        oldest_pending_days=oldest_days,
        overdue=int(overdue or 0),
    )
    return LedgerHealthOut(
        window_days=health.window_days,
        total=health.total,
        by_origin=health.by_origin,
        by_status=health.by_status,
        pending=health.pending,
        oldest_pending_days=health.oldest_pending_days,
        overdue=health.overdue,
        hot_dependency=health.hot_dependency,
        evergreen_share=health.evergreen_share,
        spike_rate=health.spike_rate,
        warnings=[
            HealthWarningOut(code=w.code, message=w.message, value=w.value)
            for w in health.warnings
        ],
    )


__all__ = [
    "add_question",
    "create_card",
    "expire_due",
    "get_card",
    "get_question",
    "ledger_health",
    "list_cards",
    "list_questions",
    "promote_card",
    "set_question_status",
    "transition_card",
]
