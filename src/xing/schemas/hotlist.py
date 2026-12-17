"""热榜接口的出参。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class HotlistPlatformOut(BaseModel):
    platform: str
    name: str
    category: str
    enabled: bool
    item_count: int = 0
    #: OK / STALE / ERROR / PAUSED。由 last_ok_at 与 last_error 推出，不落库。
    status: str
    updated_at: datetime | None = None
    last_error: str | None = None


class HotlistItemOut(BaseModel):
    id: str
    rank: int
    title: str
    url: str
    heat: int | None = None
    heat_text: str | None = None
    is_new: bool = False
    prev_rank: int | None = None
    published_at: datetime | None = None
    #: 以下为 1 小时窗口的势头读数：没有历史参照时为空。
    momentum: float | None = None
    rank_change: int | None = None
    heat_change: float | None = None
    new_in_window: bool = False


class HotlistBoardOut(BaseModel):
    platform: str
    name: str
    category: str
    updated_at: datetime | None = None
    items: list[HotlistItemOut]


class HotlistResearchOut(BaseModel):
    """把一条热榜推进调研后的回执。

    ``created`` 表示这条事件是不是第一次进入该 workspace —— 重复点按钮
    会复用同一条 ``external_events`` 与同一个任务（dedup_key）。
    """

    event_id: str
    task_id: str
    created: bool
