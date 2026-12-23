"""系列（topic_series）与排期日历的请求 / 响应契约。

设计见 ``docs/TOPIC_DECISION_SYSTEM.md`` §12：

* 系列 = 能长期运营的栏目：一句话定位 + 内容支柱对齐 + 每周节奏 + 状态；
* 卡挂系列（``topic_cards.series_id``）、排期（``topic_cards.scheduled_for``）；
* 日历 = 区间内按天分组的已排期卡 + 待排期（已入选/已选定但还没日期）的卡。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

SeriesStatusLiteral = Literal["ACTIVE", "PAUSED", "ARCHIVED"]

#: 排期日历单次最多看多少天（两个月多一点）。
MAX_CALENDAR_DAYS = 62


class TopicSeriesCreate(BaseModel):
    """建一个系列。"""

    name: str = Field(min_length=2, max_length=120, description="系列名（如「AI 工具拆解」）")
    description: str | None = Field(
        default=None, max_length=600, description="一句话定位：这一栏长期回答什么 / 给谁看"
    )
    pillar_id: str | None = Field(default=None, max_length=100, description="对齐内容支柱 id")
    cadence_per_week: int = Field(
        default=0, ge=0, le=21, description="每周节奏（0 = 不定量，上限 21）"
    )


class TopicSeriesUpdate(BaseModel):
    """改系列（只改传上来的字段）。``status`` 用来暂停 / 归档。"""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=600)
    pillar_id: str | None = Field(default=None, max_length=100)
    cadence_per_week: int | None = Field(default=None, ge=0, le=21)
    status: SeriesStatusLiteral | None = None


class TopicSeriesOut(BaseModel):
    """系列 + 当前账本里的几张数：总卡数 / 待处理 / 已排期 / 已选定。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str | None = None
    pillar_id: str | None = None
    status: str
    cadence_per_week: int
    created_at: datetime
    updated_at: datetime
    cards_total: int = 0
    cards_open: int = 0
    cards_scheduled: int = 0
    cards_selected: int = 0


class TopicCardPlanIn(BaseModel):
    """整卡排期：``PUT /cards/{id}/plan`` 全量替换这两个字段（没传 = 清空）。"""

    series_id: UUID | None = Field(default=None, description="挂进哪个系列；null = 移出系列")
    scheduled_for: date | None = Field(default=None, description="排期日；null = 取消排期")


class CalendarCardOut(BaseModel):
    """日历上的一张卡（已排期 / 待排期共用）。"""

    id: UUID
    title: str
    judgment: str
    status: str
    origin: str
    series_id: UUID | None = None
    series_name: str | None = None
    pillar_id: str | None = None
    scheduled_for: date | None = None


class CalendarDayOut(BaseModel):
    day: date
    cards: list[CalendarCardOut] = Field(default_factory=list)


class LedgerCalendarOut(BaseModel):
    """排期日历：区间内每天一列 + 待排期（已入选/已选定但还没有日期）的卡。"""

    start: date
    end: date
    days: list[CalendarDayOut] = Field(default_factory=list)
    unscheduled: list[CalendarCardOut] = Field(default_factory=list)
    total_scheduled: int = 0


__all__ = [
    "MAX_CALENDAR_DAYS",
    "CalendarCardOut",
    "CalendarDayOut",
    "LedgerCalendarOut",
    "SeriesStatusLiteral",
    "TopicCardPlanIn",
    "TopicSeriesCreate",
    "TopicSeriesOut",
    "TopicSeriesUpdate",
]
