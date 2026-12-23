"""系列 + 排期日历：纯规则（``xing.topics.schedule``）+ API 流程。

纯规则不起库；API 用例在一个新建工作区里跑：建系列 → 建卡挂系列 → 排期 →
日历（按天分组 + 待排期）→ 区间校验 → 租户隔离。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.topics import schedule

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-series-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    try:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
        await admin.dispose()
    except Exception:
        pass


def _base(workspace: dict) -> str:
    return f"{API}/workspaces/{workspace['id']}/topic-ledger"


# ====================================================================== 纯规则


def test_calendar_days_includes_both_ends() -> None:
    days = schedule.calendar_days(date(2026, 12, 28), date(2026, 12, 30))
    assert days == [date(2026, 12, 28), date(2026, 12, 29), date(2026, 12, 30)]


def test_calendar_days_rejects_backwards_and_too_long_ranges() -> None:
    with pytest.raises(schedule.CalendarRangeError):
        schedule.calendar_days(date(2026, 12, 30), date(2026, 12, 28))
    with pytest.raises(schedule.CalendarRangeError):
        schedule.calendar_days(
            date(2026, 1, 1), date(2026, 1, 1) + timedelta(days=schedule.MAX_CALENDAR_DAYS)
        )
    # 上限本身是合法的
    edge = schedule.calendar_days(
        date(2026, 1, 1), date(2026, 1, 1) + timedelta(days=schedule.MAX_CALENDAR_DAYS - 1)
    )
    assert len(edge) == schedule.MAX_CALENDAR_DAYS


def test_default_range_is_two_weeks_from_today() -> None:
    start, end = schedule.default_range(date(2026, 12, 24))
    assert start == date(2026, 12, 24)
    assert end == date(2026, 12, 24) + timedelta(days=13)


def test_only_shortlisted_and_selected_are_unscheduled_backlog() -> None:
    assert schedule.is_unscheduled("SHORTLISTED") is True
    assert schedule.is_unscheduled("SELECTED") is True
    assert schedule.is_unscheduled("SUGGESTED") is False
    assert schedule.is_unscheduled("SPIKED") is False


# ====================================================================== API 流程


def _series_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": f"系列-{uuid4().hex[:8]}",
        "description": "一句话定位：这一栏长期回答什么",
        "cadence_per_week": 2,
    }
    payload.update(overrides)
    return payload


def _card_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "origin": "ASSET",
        "title": f"卡-{uuid4().hex[:6]}",
        "judgment": "一句可被反驳的判断",
    }
    payload.update(overrides)
    return payload


async def test_series_create_update_and_stats(client: AsyncClient, workspace: dict) -> None:
    created = await client.post(
        f"{_base(workspace)}/series", json=_series_payload(name="AI 工具拆解")
    )
    assert created.status_code == 201, created.text
    series = created.json()
    assert series["status"] == "ACTIVE"
    assert series["cadence_per_week"] == 2
    assert series["cards_total"] == 0

    duplicate = await client.post(
        f"{_base(workspace)}/series", json=_series_payload(name="AI 工具拆解")
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["code"] == "SERIES_NAME_TAKEN"

    patched = await client.patch(
        f"{_base(workspace)}/series/{series['id']}",
        json={"cadence_per_week": 3, "status": "PAUSED"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["cadence_per_week"] == 3
    assert patched.json()["status"] == "PAUSED"
    assert patched.json()["description"] == "一句话定位：这一栏长期回答什么"  # 没传的字段不动

    await client.post(f"{_base(workspace)}/cards", json=_card_payload(series_id=series["id"]))
    detail = await client.get(f"{_base(workspace)}/series/{series['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["cards_total"] == 1
    assert detail.json()["cards_open"] == 1
    assert detail.json()["cards_selected"] == 0

    listing = await client.get(f"{_base(workspace)}/series", params={"status": "PAUSED"})
    assert [row["id"] for row in listing.json()] == [series["id"]]


async def test_plan_sets_series_and_schedule_and_clears_both(
    client: AsyncClient, workspace: dict
) -> None:
    series = (await client.post(f"{_base(workspace)}/series", json=_series_payload())).json()
    card = (await client.post(f"{_base(workspace)}/cards", json=_card_payload())).json()
    assert card["series_id"] is None
    assert card["scheduled_for"] is None

    planned = await client.put(
        f"{_base(workspace)}/cards/{card['id']}/plan",
        json={"series_id": series["id"], "scheduled_for": "2026-12-28"},
    )
    assert planned.status_code == 200, planned.text
    assert planned.json()["series_id"] == series["id"]
    assert planned.json()["scheduled_for"] == "2026-12-28"

    filtered = await client.get(f"{_base(workspace)}/cards", params={"series_id": series["id"]})
    assert [row["id"] for row in filtered.json()] == [card["id"]]

    cleared = await client.put(
        f"{_base(workspace)}/cards/{card['id']}/plan",
        json={"series_id": None, "scheduled_for": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["series_id"] is None
    assert cleared.json()["scheduled_for"] is None
    assert (
        await client.get(f"{_base(workspace)}/cards", params={"series_id": series["id"]})
    ).json() == []


async def test_plan_rejects_unknown_series(client: AsyncClient, workspace: dict) -> None:
    card = (await client.post(f"{_base(workspace)}/cards", json=_card_payload())).json()
    response = await client.put(
        f"{_base(workspace)}/cards/{card['id']}/plan",
        json={"series_id": str(uuid4()), "scheduled_for": None},
    )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "SERIES_NOT_FOUND"


async def test_calendar_groups_by_day_and_lists_unscheduled(
    client: AsyncClient, workspace: dict
) -> None:
    series = (
        await client.post(f"{_base(workspace)}/series", json=_series_payload(name="排期栏"))
    ).json()
    scheduled = (
        await client.post(
            f"{_base(workspace)}/cards",
            json=_card_payload(title="排期卡", series_id=series["id"], scheduled_for="2026-12-29"),
        )
    ).json()
    backlog = (
        await client.post(f"{_base(workspace)}/cards", json=_card_payload(title="待排卡"))
    ).json()
    await client.patch(f"{_base(workspace)}/cards/{backlog['id']}", json={"status": "SHORTLISTED"})
    spiked = (
        await client.post(f"{_base(workspace)}/cards", json=_card_payload(title="放弃卡"))
    ).json()
    await client.patch(
        f"{_base(workspace)}/cards/{spiked['id']}",
        json={"status": "SPIKED", "reason": "不写"},
    )

    response = await client.get(
        f"{_base(workspace)}/calendar", params={"start": "2026-12-28", "end": "2026-12-30"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [day["day"] for day in body["days"]] == ["2026-12-28", "2026-12-29", "2026-12-30"]
    assert body["days"][0]["cards"] == []
    assert [c["id"] for c in body["days"][1]["cards"]] == [scheduled["id"]]
    assert body["days"][1]["cards"][0]["series_name"] == "排期栏"
    assert [c["id"] for c in body["unscheduled"]] == [backlog["id"]]
    assert body["total_scheduled"] == 1
    # 放弃的卡既不进日历，也不进待排期
    everything = [c["id"] for day in body["days"] for c in day["cards"]] + [
        c["id"] for c in body["unscheduled"]
    ]
    assert spiked["id"] not in everything


async def test_calendar_defaults_to_two_weeks(client: AsyncClient, workspace: dict) -> None:
    response = await client.get(f"{_base(workspace)}/calendar")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["days"]) == schedule.DEFAULT_CALENDAR_DAYS
    today = datetime.now(UTC).date()
    assert body["start"] == today.isoformat()
    assert body["end"] == (today + timedelta(days=schedule.DEFAULT_CALENDAR_DAYS - 1)).isoformat()


async def test_calendar_rejects_invalid_range(client: AsyncClient, workspace: dict) -> None:
    backwards = await client.get(
        f"{_base(workspace)}/calendar", params={"start": "2026-12-30", "end": "2026-12-28"}
    )
    assert backwards.status_code == 422, backwards.text
    assert backwards.json()["code"] == "CALENDAR_RANGE_INVALID"

    too_long = await client.get(
        f"{_base(workspace)}/calendar", params={"start": "2026-01-01", "end": "2026-06-01"}
    )
    assert too_long.status_code == 422
    assert too_long.json()["code"] == "CALENDAR_RANGE_INVALID"


async def test_series_is_workspace_scoped(client: AsyncClient, workspace: dict) -> None:
    series = (await client.post(f"{_base(workspace)}/series", json=_series_payload())).json()
    other = await client.post(f"{API}/workspaces", json={"name": f"pytest-series-{uuid4()}"})
    other_ws = other.json()
    try:
        assert (await client.get(f"{_base(other_ws)}/series")).json() == []
        missing = await client.get(f"{_base(other_ws)}/series/{series['id']}")
        assert missing.status_code == 404, missing.text
        assert missing.json()["code"] == "SERIES_NOT_FOUND"
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"), {"id": other_ws["id"]}
            )
        await admin.dispose()
