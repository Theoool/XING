"""选题决策账本（topic ledger）：纯规则 + API 流程 + 租户隔离。

纯规则（``xing.topics.ledger``）不起库；API 用例走 ``client``（dev 身份）在一个
新建工作区里跑完整流程：录问题 → 建卡 → 流转 → promote 出 expand_topics 任务。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.topics import ledger

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-ledger-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    try:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"), {"id": created["id"]}
            )
        await admin.dispose()
    except Exception:
        pass


def _base(workspace: dict) -> str:
    return f"{API}/workspaces/{workspace['id']}/topic-ledger"


# ====================================================================== 纯规则


def test_question_key_normalizes_whitespace_punctuation_and_case() -> None:
    a = ledger.question_key("  AI 到底会不会替代我的工作？ ")
    b = ledger.question_key("AI到底会不会替代我的工作")
    assert a == b
    assert ledger.question_key("AI 会不会替代我的工作") != a


def test_question_key_only_strips_edge_punctuation() -> None:
    # 中间的标点不动：把「会不会」和「会不会，」当成两个问题，比错误合并更安全。
    assert ledger.question_key("A？B") != ledger.question_key("AB")


@pytest.mark.parametrize(
    ("current", "target", "allowed"),
    [
        ("SUGGESTED", "SHORTLISTED", True),
        ("SUGGESTED", "SPIKED", True),
        ("SHORTLISTED", "SUGGESTED", True),
        ("SHORTLISTED", "SPIKED", True),
        ("EXPIRED", "SUGGESTED", True),
        # SELECTED 只能走 promote
        ("SUGGESTED", "SELECTED", False),
        ("SHORTLISTED", "SELECTED", False),
        # 终态不收回头
        ("SPIKED", "SHORTLISTED", False),
        ("SPIKED", "SUGGESTED", False),
        ("SELECTED", "SUGGESTED", False),
        ("SPIKED", "SELECTED", False),
    ],
)
def test_transition_matrix(current: str, target: str, allowed: bool) -> None:
    assert ledger.can_transition(current, target) is allowed


def test_check_transition_raises_with_current_and_target() -> None:
    with pytest.raises(ledger.TransitionError) as excinfo:
        ledger.check_transition("SPIKED", "SHORTLISTED")
    assert excinfo.value.current == "SPIKED"
    assert excinfo.value.target == "SHORTLISTED"


def test_default_expiry_only_for_trigger() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert ledger.default_expires_at("TRIGGER", now) == now + timedelta(hours=72)
    assert ledger.default_expires_at("DEMAND", now) is None
    assert ledger.default_expires_at("ASSET", now) is None


def test_is_overdue_only_applies_to_active_cards() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    past = now - timedelta(hours=1)
    future = now + timedelta(hours=1)
    assert ledger.is_overdue(past, now, status="SUGGESTED") is True
    assert ledger.is_overdue(past, now, status="SHORTLISTED") is True
    assert ledger.is_overdue(past, now, status="SELECTED") is False
    assert ledger.is_overdue(past, now, status="SPIKED") is False
    assert ledger.is_overdue(future, now, status="SUGGESTED") is False
    assert ledger.is_overdue(None, now, status="SUGGESTED") is False


def test_health_warns_when_hot_dependent_and_no_evergreen() -> None:
    health = ledger.build_health(
        window_days=30,
        by_origin={"TRIGGER": 5},
        by_status={"SUGGESTED": 5},
        oldest_pending_days=1.0,
        overdue=0,
    )
    codes = [w.code for w in health.warnings]
    assert "HOT_DEPENDENCY" in codes
    assert "NO_EVERGREEN" in codes
    assert health.hot_dependency == 1.0
    assert health.evergreen_share == 0.0
    assert health.pending == 5


def test_health_balanced_ledger_has_no_warning() -> None:
    health = ledger.build_health(
        window_days=30,
        by_origin={"DEMAND": 3, "ASSET": 2, "TRIGGER": 1},
        by_status={"SELECTED": 3, "SUGGESTED": 2, "SPIKED": 1},
        oldest_pending_days=2.0,
        overdue=0,
    )
    assert health.warnings == []
    assert health.total == 6
    assert health.spike_rate == pytest.approx(0.25)
    assert health.evergreen_share == pytest.approx(5 / 6, abs=1e-4)


def test_health_on_empty_ledger_does_not_invent_ratios() -> None:
    health = ledger.build_health(
        window_days=30, by_origin={}, by_status={}, oldest_pending_days=None, overdue=0
    )
    assert health.total == 0
    assert health.hot_dependency == 0.0
    assert health.spike_rate is None
    assert health.warnings == []


def test_health_flags_backlog_and_overdue() -> None:
    health = ledger.build_health(
        window_days=30,
        by_origin={"DEMAND": 3, "ASSET": 3},
        by_status={"SUGGESTED": 3, "SHORTLISTED": 3},
        oldest_pending_days=20.0,
        overdue=2,
    )
    codes = [w.code for w in health.warnings]
    assert "BACKLOG" in codes
    assert "EXPIRY_OVERDUE" in codes


def test_direction_from_card_carries_judgment() -> None:
    text = ledger.direction_from_card(
        title="强制 AI 写周报", judgment="这不是效率工具，是新的留痕制度", audience="职场人"
    )
    assert "强制 AI 写周报" in text
    assert "判断：这不是效率工具，是新的留痕制度" in text
    assert "受众：职场人" in text


# ====================================================================== API 流程


async def _add_question(client: AsyncClient, workspace: dict, question: str = "AI 会不会替代我？"):
    return await client.post(f"{_base(workspace)}/questions", json={"question": question})


def _card_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "origin": "ASSET",
        "title": "强制 AI 写周报这件事",
        "judgment": "强制 AI 写周报不是效率工具，是新的留痕制度",
    }
    payload.update(overrides)
    return payload


async def test_question_dedupe_accumulates_frequency(client: AsyncClient, workspace: dict) -> None:
    first = await _add_question(client, workspace, "AI 会不会替代我的工作？")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["frequency"] == 1
    assert body["status"] == "OPEN"

    # 只差空白与句末标点：仍是同一个问题 → 累加 frequency，同一行
    again = await _add_question(client, workspace, "  AI 会不会替代我的工作 ")
    assert again.status_code == 201, again.text
    assert again.json()["id"] == body["id"]
    assert again.json()["frequency"] == 2

    listing = await client.get(f"{_base(workspace)}/questions")
    assert listing.status_code == 200
    items = listing.json()
    assert len(items) == 1
    assert items[0]["frequency"] == 2


async def test_question_status_can_be_marked_answered(
    client: AsyncClient, workspace: dict
) -> None:
    created = (await _add_question(client, workspace)).json()
    patched = await client.patch(
        f"{_base(workspace)}/questions/{created['id']}", json={"status": "ANSWERED"}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "ANSWERED"


async def test_demand_card_requires_question_id(client: AsyncClient, workspace: dict) -> None:
    response = await client.post(
        f"{_base(workspace)}/cards",
        json=_card_payload(origin="DEMAND", title="没有问题的卡", judgment="没有问题的判断句"),
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "QUESTION_ID_REQUIRED"


async def test_demand_card_is_idempotent_per_question(
    client: AsyncClient, workspace: dict
) -> None:
    question = (await _add_question(client, workspace)).json()
    payload = _card_payload(
        origin="DEMAND",
        question_id=question["id"],
        title="AI 会不会替代我",
        judgment="会替代的是任务，不是人",
    )
    first = await client.post(f"{_base(workspace)}/cards", json=payload)
    assert first.status_code == 201, first.text
    card = first.json()
    assert card["status"] == "SUGGESTED"
    assert card["expires_at"] is None  # 需求侧 = 常青
    assert card["dedupe_key"] == f"demand:{question['id']}"
    assert card["question_id"] == question["id"]

    second = await client.post(f"{_base(workspace)}/cards", json=payload)
    assert second.status_code == 201, second.text
    assert second.json()["id"] == card["id"]  # 同键重放 → 同一张卡


async def test_card_in_another_workspace_cannot_reference_foreign_question(
    client: AsyncClient, workspace: dict
) -> None:
    question = (await _add_question(client, workspace)).json()
    other = await client.post(f"{API}/workspaces", json={"name": f"pytest-ledger-{uuid4()}"})
    other_ws = other.json()
    try:
        response = await client.post(
            f"{_base(other_ws)}/cards",
            json=_card_payload(
                origin="DEMAND", question_id=question["id"], title="越权", judgment="越权的判断"
            ),
        )
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "QUESTION_NOT_FOUND"
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"), {"id": other_ws["id"]}
            )
        await admin.dispose()


async def test_trigger_card_gets_ttl_and_expires_on_read(
    client: AsyncClient, workspace: dict
) -> None:
    created = await client.post(
        f"{_base(workspace)}/cards", json=_card_payload(origin="TRIGGER")
    )
    assert created.status_code == 201, created.text
    card = created.json()
    assert card["expires_at"] is not None

    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    overdue = await client.post(
        f"{_base(workspace)}/cards",
        json=_card_payload(origin="TRIGGER", title="已经过期的热点", expires_at=past),
    )
    assert overdue.status_code == 201, overdue.text
    assert overdue.json()["status"] == "SUGGESTED"  # 建卡时没人看它，还没沉底

    listing = await client.get(f"{_base(workspace)}/cards")
    assert listing.status_code == 200
    by_id = {item["id"]: item for item in listing.json()}
    assert by_id[overdue.json()["id"]]["status"] == "EXPIRED"
    assert by_id[card["id"]]["status"] == "SUGGESTED"


async def test_spike_requires_reason_and_is_terminal(client: AsyncClient, workspace: dict) -> None:
    card = (await client.post(f"{_base(workspace)}/cards", json=_card_payload())).json()

    shortlisted = await client.patch(
        f"{_base(workspace)}/cards/{card['id']}", json={"status": "SHORTLISTED"}
    )
    assert shortlisted.status_code == 200, shortlisted.text

    without_reason = await client.patch(
        f"{_base(workspace)}/cards/{card['id']}", json={"status": "SPIKED"}
    )
    assert without_reason.status_code == 422, without_reason.text
    assert without_reason.json()["code"] == "SPIKE_REASON_REQUIRED"

    spiked = await client.patch(
        f"{_base(workspace)}/cards/{card['id']}",
        json={"status": "SPIKED", "reason": "和账号定位不一致"},
    )
    assert spiked.status_code == 200, spiked.text
    assert spiked.json()["status"] == "SPIKED"
    assert spiked.json()["spike_reason"] == "和账号定位不一致"
    assert spiked.json()["decided_at"] is not None

    redo = await client.patch(
        f"{_base(workspace)}/cards/{card['id']}", json={"status": "SUGGESTED"}
    )
    assert redo.status_code == 409, redo.text
    assert redo.json()["code"] == "CARD_TRANSITION_NOT_ALLOWED"


async def test_selected_is_only_reachable_through_promote(
    client: AsyncClient, workspace: dict
) -> None:
    card = (await client.post(f"{_base(workspace)}/cards", json=_card_payload())).json()
    direct = await client.patch(
        f"{_base(workspace)}/cards/{card['id']}", json={"status": "SELECTED"}
    )
    assert direct.status_code == 409, direct.text
    assert direct.json()["code"] == "CARD_TRANSITION_NOT_ALLOWED"


async def test_reviving_an_expired_trigger_card_restarts_its_ttl(
    client: AsyncClient, workspace: dict
) -> None:
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    card = (
        await client.post(
            f"{_base(workspace)}/cards",
            json=_card_payload(origin="TRIGGER", expires_at=past),
        )
    ).json()
    # 读一次 → 沉底
    await client.get(f"{_base(workspace)}/cards/{card['id']}")
    revived = await client.patch(
        f"{_base(workspace)}/cards/{card['id']}", json={"status": "SUGGESTED"}
    )
    assert revived.status_code == 200, revived.text
    body = revived.json()
    assert body["status"] == "SUGGESTED"
    assert body["expires_at"] > datetime.now(UTC).isoformat()
    # 再读一次不能被立刻打回 EXPIRED
    again = await client.get(f"{_base(workspace)}/cards/{card['id']}")
    assert again.json()["status"] == "SUGGESTED"


async def test_promote_creates_expand_task_once(client: AsyncClient, workspace: dict) -> None:
    card = (
        await client.post(f"{_base(workspace)}/cards", json=_card_payload(origin="ASSET"))
    ).json()
    await client.patch(f"{_base(workspace)}/cards/{card['id']}", json={"status": "SHORTLISTED"})

    promoted = await client.post(f"{_base(workspace)}/cards/{card['id']}/promote")
    assert promoted.status_code == 200, promoted.text
    body = promoted.json()
    assert body["card"]["status"] == "SELECTED"
    assert body["card"]["expand_task_id"] == body["task_id"]
    assert body["task_type"] == "expand_topics"

    task = await client.get(f"{API}/workspaces/{workspace['id']}/tasks/{body['task_id']}")
    assert task.status_code == 200, task.text
    task_body = task.json()
    assert task_body["task_type"] == "expand_topics"
    assert task_body["input"]["seed_type"] == "direction"
    assert "强制 AI 写周报" in task_body["input"]["direction"]
    assert "判断：" in task_body["input"]["direction"]

    again = await client.post(f"{_base(workspace)}/cards/{card['id']}/promote")
    assert again.status_code == 200, again.text
    assert again.json()["task_id"] == body["task_id"]

    tasks = await client.get(
        f"{API}/workspaces/{workspace['id']}/tasks", params={"task_type": "expand_topics"}
    )
    assert tasks.status_code == 200
    assert len([t for t in tasks.json() if t["task_type"] == "expand_topics"]) == 1


async def test_promote_refuses_spiked_card(client: AsyncClient, workspace: dict) -> None:
    card = (await client.post(f"{_base(workspace)}/cards", json=_card_payload())).json()
    await client.patch(
        f"{_base(workspace)}/cards/{card['id']}",
        json={"status": "SPIKED", "reason": "不想写"},
    )
    promoted = await client.post(f"{_base(workspace)}/cards/{card['id']}/promote")
    assert promoted.status_code == 409, promoted.text
    assert promoted.json()["code"] == "CARD_NOT_PROMOTABLE"


async def test_list_cards_filters_by_origin_and_status(
    client: AsyncClient, workspace: dict
) -> None:
    await client.post(f"{_base(workspace)}/cards", json=_card_payload(origin="ASSET"))
    await client.post(
        f"{_base(workspace)}/cards",
        json=_card_payload(origin="TRIGGER", title="热点卡", judgment="热点卡的判断句"),
    )

    only_trigger = await client.get(f"{_base(workspace)}/cards", params={"origin": "TRIGGER"})
    assert only_trigger.status_code == 200
    assert [c["origin"] for c in only_trigger.json()] == ["TRIGGER"]

    only_shortlisted = await client.get(
        f"{_base(workspace)}/cards", params={"status": "SHORTLISTED"}
    )
    assert only_shortlisted.json() == []


async def test_health_endpoint_reports_origin_mix(client: AsyncClient, workspace: dict) -> None:
    question = (await _add_question(client, workspace)).json()
    await client.post(
        f"{_base(workspace)}/cards",
        json=_card_payload(
            origin="DEMAND",
            question_id=question["id"],
            title="常青卡",
            judgment="常青卡的判断句",
        ),
    )
    for i in range(4):
        await client.post(
            f"{_base(workspace)}/cards",
            json=_card_payload(
                origin="TRIGGER",
                title=f"热点卡 {i}",
                judgment=f"热点卡的判断句 {i}",
            ),
        )

    health = await client.get(f"{_base(workspace)}/health")
    assert health.status_code == 200, health.text
    body = health.json()
    assert body["total"] == 5
    assert body["by_origin"]["TRIGGER"] == 4
    assert body["by_origin"]["DEMAND"] == 1
    assert body["hot_dependency"] == pytest.approx(0.8)
    assert body["evergreen_share"] == pytest.approx(0.2)
    assert body["pending"] == 5
    assert "HOT_DEPENDENCY" in [w["code"] for w in body["warnings"]]


async def test_ledger_is_scoped_to_its_workspace(client: AsyncClient, workspace: dict) -> None:
    await client.post(f"{_base(workspace)}/cards", json=_card_payload())
    other = await client.post(f"{API}/workspaces", json={"name": f"pytest-ledger-{uuid4()}"})
    other_ws = other.json()
    try:
        other_cards = await client.get(f"{_base(other_ws)}/cards")
        assert other_cards.status_code == 200
        assert other_cards.json() == []
        other_questions = await client.get(f"{_base(other_ws)}/questions")
        assert other_questions.json() == []
        other_health = await client.get(f"{_base(other_ws)}/health")
        assert other_health.json()["total"] == 0
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(
                text("delete from workspaces where id = :id"), {"id": other_ws["id"]}
            )
        await admin.dispose()
