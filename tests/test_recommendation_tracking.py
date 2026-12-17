"""推荐曝光/点击埋点纯函数测试：自然日边界、去重键、CTR 与入参校验。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.dialects import postgresql

from xing.services import recommendation_tracking as tracking

_SHANGHAI = ZoneInfo("Asia/Shanghai")
_WS = UUID("11111111-1111-1111-1111-111111111111")
_EVENT = "12345678-1234-5678-1234-567812345678"


class _Result:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class _FakeSession:
    def __init__(self, *, rowcount: int = 1) -> None:
        self.rowcount = rowcount
        self.calls: list[object] = []

    async def execute(self, statement):
        self.calls.append(statement)
        return _Result(self.rowcount)

    async def scalar(self, statement):
        self.calls.append(statement)
        return None


class _InsertedSession(_FakeSession):
    async def scalar(self, statement):
        self.calls.append(statement)
        return UUID(_EVENT)


class _NoIoSession:
    async def execute(self, statement):
        raise AssertionError("不应访问数据库")

    async def scalar(self, statement):
        raise AssertionError("不应访问数据库")


def test_day_key_uses_shanghai_calendar_day() -> None:
    # UTC 15:59 仍是上海当天 23:59；UTC 16:00 已跨到次日 00:00
    assert tracking._day_key(datetime(2026, 1, 1, 15, 59, tzinfo=UTC)) == "2026-01-01"
    assert tracking._day_key(datetime(2026, 1, 1, 16, 0, tzinfo=UTC)) == "2026-01-02"
    local = datetime(2026, 1, 1, 23, 30, tzinfo=UTC).astimezone(_SHANGHAI)
    assert tracking._day_key(local) == "2026-01-02"


def test_dedupe_keys_include_day_source_and_item() -> None:
    assert tracking.impression_key("2026-01-01", "MATCH", "e1") == "imp:2026-01-01:MATCH:e1"
    assert tracking.click_key("2026-01-01", "HOT", "h1") == "click:2026-01-01:HOT:h1"


def test_ctr_handles_zero_impressions_and_rounding() -> None:
    assert tracking.ctr(0, 5) is None
    assert tracking.ctr(200, 1) == 0.005
    assert tracking.ctr(100, 5) == 0.05


def test_as_uuid_accepts_valid_and_ignores_invalid() -> None:
    assert str(tracking._as_uuid(_EVENT)) == _EVENT
    assert tracking._as_uuid(None) is None
    assert tracking._as_uuid("") is None
    assert tracking._as_uuid("not-a-uuid") is None


def test_record_impressions_skips_duplicates_within_batch() -> None:
    session = _FakeSession(rowcount=2)
    items = [
        SimpleNamespace(source="MATCH", id="e1", event_id=_EVENT, score=0.9),
        SimpleNamespace(source="MATCH", id="e1", event_id=None, score=0.8),  # 同日重复候选
        SimpleNamespace(source="HOT", id="h1", event_id="bad-id", score=0.7),
    ]
    inserted = asyncio.run(tracking.record_impressions(session, workspace_id=_WS, items=items))
    assert inserted == 2
    assert len(session.calls) == 1
    compiled = str(session.calls[0].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT" in compiled
    assert "DO NOTHING" in compiled


def test_record_impressions_empty_batch_has_no_io() -> None:
    session = _NoIoSession()
    assert asyncio.run(tracking.record_impressions(session, workspace_id=_WS, items=[])) == 0


def test_record_click_rejects_unknown_source_or_empty_item() -> None:
    session = _NoIoSession()
    assert asyncio.run(
        tracking.record_click(session, workspace_id=_WS, source="UFO", item_id="x")
    ) is False
    assert asyncio.run(
        tracking.record_click(session, workspace_id=_WS, source="HOT", item_id="")
    ) is False


def test_record_click_reports_whether_row_was_inserted() -> None:
    conflict = _FakeSession()
    assert (
        asyncio.run(
            tracking.record_click(
                conflict, workspace_id=_WS, source="HOT", item_id="h1", event_id="bad-id"
            )
        )
        is False
    )
    assert len(conflict.calls) == 1

    inserted_session = _InsertedSession()
    assert (
        asyncio.run(
            tracking.record_click(
                inserted_session, workspace_id=_WS, source="HOT", item_id="h1", event_id=_EVENT
            )
        )
        is True
    )
