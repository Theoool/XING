"""排期日历的纯逻辑：区间合法性、逐日展开、待排期判定。

排期只回答一个问题：**哪天发**。它不改变卡的状态（入选 → 选定仍走账本状态机），
只是给卡加一个 ``scheduled_for`` 日期，然后在日历上按天排开。
"""

from __future__ import annotations

from datetime import date, timedelta

#: 排期日历单次最多看多少天（与 ``schemas.topic_series.MAX_CALENDAR_DAYS`` 一致）。
MAX_CALENDAR_DAYS = 62

#: 不传 start / end 时默认看今天起的两周。
DEFAULT_CALENDAR_DAYS = 14

#: 「已经值得排期、但还没有日子」的状态：已入选 / 已选定（已排产）。
UNSCHEDULED_STATUSES: tuple[str, ...] = ("SHORTLISTED", "SELECTED")


class CalendarRangeError(ValueError):
    """区间非法（倒挂 / 过长）。service 捕获后转 422 ``CALENDAR_RANGE_INVALID``。"""


def calendar_days(start: date, end: date) -> list[date]:
    """区间内每天（含两端）。倒挂或超过上限 → :class:`CalendarRangeError`。"""
    if end < start:
        raise CalendarRangeError("end 不能早于 start")
    span = (end - start).days + 1
    if span > MAX_CALENDAR_DAYS:
        raise CalendarRangeError(f"一次最多看 {MAX_CALENDAR_DAYS} 天（收到 {span} 天）")
    return [start + timedelta(days=offset) for offset in range(span)]


def default_range(today: date) -> tuple[date, date]:
    """没给 start / end 时：今天起两周（含两端）。"""
    return today, today + timedelta(days=DEFAULT_CALENDAR_DAYS - 1)


def is_unscheduled(status: str) -> bool:
    """已入选 / 已选定且还没有日期 → 待排期。"""
    return status in UNSCHEDULED_STATUSES
