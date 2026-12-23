"""系列（topic_series）与排期日历的 service。

规则（区间校验、逐日展开、待排期判定）在 ``xing.topics.schedule``（纯函数）；
这里只做取数、事务与闸门：

* 系列：建 / 改 / 列出（带卡数统计）；同名 → 409 ``SERIES_NAME_TAKEN``；
* 排期：``PUT /cards/{id}/plan`` 全量替换 ``series_id`` + ``scheduled_for``；
* 日历：区间内按天分组的已排期卡 + 待排期（已入选 / 已选定但没日期）的卡。

服务只 ``flush()``，不 ``commit()``：事务边界由 session context 拥有。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.models.topic_ledger import TopicCard, TopicSeries
from xing.schemas.topic_ledger import TopicCardOut
from xing.schemas.topic_series import (
    CalendarCardOut,
    CalendarDayOut,
    LedgerCalendarOut,
    TopicCardPlanIn,
    TopicSeriesCreate,
    TopicSeriesOut,
    TopicSeriesUpdate,
)
from xing.services import topic_ledger_service
from xing.topics import ledger, schedule

#: 日历上不出现的状态：已经不在候选池里的卡。
_HIDDEN_IN_CALENDAR: tuple[str, ...] = (
    ledger.CardStatus.SPIKED,
    ledger.CardStatus.EXPIRED,
    ledger.CardStatus.ARCHIVED,
)


def _now() -> datetime:
    return datetime.now(UTC)


def _today() -> date:
    return datetime.now(UTC).date()


async def get_series_row(
    session: AsyncSession, *, workspace_id: UUID, series_id: UUID
) -> TopicSeries:
    row = await session.scalar(
        select(TopicSeries).where(
            TopicSeries.id == series_id,
            TopicSeries.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "SERIES_NOT_FOUND", "系列不存在")
    return row


async def _stats_by_series(
    session: AsyncSession, *, workspace_id: UUID
) -> dict[UUID, dict[str, int]]:
    """按系列数卡：总数 / 待处理 / 已排期 / 已选定（一条 GROUP BY 查完）。"""
    rows = (
        await session.execute(
            select(
                TopicCard.series_id,
                func.count(),
                func.count().filter(TopicCard.status.in_(ledger.CardStatus.ACTIVE)),
                func.count().filter(TopicCard.scheduled_for.is_not(None)),
                func.count().filter(TopicCard.status == ledger.CardStatus.SELECTED),
            )
            .where(
                TopicCard.workspace_id == workspace_id,
                TopicCard.series_id.is_not(None),
            )
            .group_by(TopicCard.series_id)
        )
    ).all()
    stats: dict[UUID, dict[str, int]] = {}
    for series_id, total, open_, scheduled, selected in rows:
        if series_id is None:
            continue
        stats[series_id] = {
            "cards_total": int(total),
            "cards_open": int(open_),
            "cards_scheduled": int(scheduled),
            "cards_selected": int(selected),
        }
    return stats


def _series_out(row: TopicSeries, stats: dict[str, int] | None = None) -> TopicSeriesOut:
    out = TopicSeriesOut.model_validate(row)
    return out.model_copy(update=stats or {})


async def list_series(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    status: str | None = None,
) -> list[TopicSeriesOut]:
    stmt = select(TopicSeries).where(TopicSeries.workspace_id == workspace_id)
    if status:
        stmt = stmt.where(TopicSeries.status == status)
    stmt = stmt.order_by(TopicSeries.created_at.asc(), TopicSeries.id.asc())
    rows = (await session.execute(stmt)).scalars().all()
    stats = await _stats_by_series(session, workspace_id=workspace_id)
    return [_series_out(row, stats.get(row.id)) for row in rows]


async def get_series(
    session: AsyncSession, *, workspace_id: UUID, series_id: UUID
) -> TopicSeriesOut:
    row = await get_series_row(session, workspace_id=workspace_id, series_id=series_id)
    stats = await _stats_by_series(session, workspace_id=workspace_id)
    return _series_out(row, stats.get(row.id))


async def create_series(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    payload: TopicSeriesCreate,
    created_by: UUID | None = None,
) -> TopicSeriesOut:
    name = payload.name.strip()
    existing = await session.scalar(
        select(TopicSeries.id).where(
            TopicSeries.workspace_id == workspace_id,
            TopicSeries.name == name,
        )
    )
    if existing is not None:
        raise ApiError(409, "SERIES_NAME_TAKEN", f"已经有一个叫「{name}」的系列了")
    row = TopicSeries(
        workspace_id=workspace_id,
        name=name,
        description=(payload.description or None),
        pillar_id=payload.pillar_id or None,
        status="ACTIVE",
        cadence_per_week=payload.cadence_per_week,
        created_by=created_by,
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return _series_out(row)


async def update_series(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    series_id: UUID,
    payload: TopicSeriesUpdate,
) -> TopicSeriesOut:
    row = await get_series_row(session, workspace_id=workspace_id, series_id=series_id)
    fields = payload.model_fields_set
    if "name" in fields and payload.name is not None:
        name = payload.name.strip()
        if name != row.name:
            taken = await session.scalar(
                select(TopicSeries.id).where(
                    TopicSeries.workspace_id == workspace_id,
                    TopicSeries.name == name,
                    TopicSeries.id != row.id,
                )
            )
            if taken is not None:
                raise ApiError(409, "SERIES_NAME_TAKEN", f"已经有一个叫「{name}」的系列了")
        row.name = name
    if "description" in fields:
        row.description = payload.description or None
    if "pillar_id" in fields:
        row.pillar_id = payload.pillar_id or None
    if "cadence_per_week" in fields and payload.cadence_per_week is not None:
        row.cadence_per_week = payload.cadence_per_week
    if "status" in fields and payload.status is not None:
        row.status = payload.status
    row.updated_at = _now()
    await session.flush()
    stats = await _stats_by_series(session, workspace_id=workspace_id)
    return _series_out(row, stats.get(row.id))


# ------------------------------------------------------------------ 排期


async def set_card_plan(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    card_id: UUID,
    payload: TopicCardPlanIn,
) -> TopicCardOut:
    """整卡排期：``PUT /cards/{id}/plan`` 全量替换系列归属 + 排期日。"""
    row = await session.scalar(
        select(TopicCard).where(
            TopicCard.id == card_id,
            TopicCard.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise ApiError(404, "CARD_NOT_FOUND", "选题卡不存在")
    if payload.series_id is not None:
        await get_series_row(session, workspace_id=workspace_id, series_id=payload.series_id)
    row.series_id = payload.series_id
    row.scheduled_for = payload.scheduled_for
    row.updated_at = _now()
    await session.flush()
    return TopicCardOut.model_validate(row)


def _calendar_card(row: TopicCard, series_names: dict[UUID, str]) -> CalendarCardOut:
    return CalendarCardOut(
        id=row.id,
        title=row.title,
        judgment=row.judgment,
        status=row.status,
        origin=row.origin,
        series_id=row.series_id,
        series_name=series_names.get(row.series_id) if row.series_id else None,
        pillar_id=row.pillar_id,
        scheduled_for=row.scheduled_for,
    )


async def calendar(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    start: date | None = None,
    end: date | None = None,
    today: date | None = None,
) -> LedgerCalendarOut:
    """排期日历：区间内每天一列 + 待排期（已入选 / 已选定但没日期）的卡。"""
    moment = today or _today()
    if start is None and end is None:
        start, end = schedule.default_range(moment)
    elif start is None:
        assert end is not None
        start = end - timedelta(days=schedule.DEFAULT_CALENDAR_DAYS - 1)
    elif end is None:
        end = start + timedelta(days=schedule.DEFAULT_CALENDAR_DAYS - 1)
    try:
        days = schedule.calendar_days(start, end)
    except schedule.CalendarRangeError as exc:
        raise ApiError(422, "CALENDAR_RANGE_INVALID", str(exc)) from exc

    await topic_ledger_service.expire_due(session, workspace_id=workspace_id)

    series_names = {
        row_id: name
        for row_id, name in (
            await session.execute(
                select(TopicSeries.id, TopicSeries.name).where(
                    TopicSeries.workspace_id == workspace_id
                )
            )
        ).all()
    }

    scheduled_rows = (
        (
            await session.execute(
                select(TopicCard)
                .where(
                    TopicCard.workspace_id == workspace_id,
                    TopicCard.scheduled_for.is_not(None),
                    TopicCard.scheduled_for >= start,
                    TopicCard.scheduled_for <= end,
                    TopicCard.status.not_in(_HIDDEN_IN_CALENDAR),
                )
                .order_by(TopicCard.scheduled_for.asc(), TopicCard.created_at.asc())
            )
        )
        .scalars()
        .all()
    )

    unscheduled_rows = (
        (
            await session.execute(
                select(TopicCard)
                .where(
                    TopicCard.workspace_id == workspace_id,
                    TopicCard.scheduled_for.is_(None),
                    TopicCard.status.in_(schedule.UNSCHEDULED_STATUSES),
                )
                .order_by(TopicCard.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    by_day: dict[date, list[CalendarCardOut]] = defaultdict(list)
    for row in scheduled_rows:
        if row.scheduled_for is not None:
            by_day[row.scheduled_for].append(_calendar_card(row, series_names))

    return LedgerCalendarOut(
        start=start,
        end=end,
        days=[CalendarDayOut(day=day, cards=by_day.get(day, [])) for day in days],
        unscheduled=[_calendar_card(row, series_names) for row in unscheduled_rows],
        total_scheduled=len(scheduled_rows),
    )


__all__ = [
    "calendar",
    "create_series",
    "get_series",
    "get_series_row",
    "list_series",
    "set_card_plan",
    "update_series",
]
