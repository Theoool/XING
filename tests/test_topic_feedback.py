"""反馈回流：纯规则（``xing.topics.feedback``）+ API 流程。

API 流程走真实链路：选题卡 → promote 出 ``expand_topics`` 任务 → 任务长出
topics（``seed_task_id``）→ 内容挂 ``topic_id`` → 发布登记 → 录指标 → 反馈。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.topics import feedback

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-feedback-{uuid4()}"})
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


@pytest.fixture
async def session(workspace: dict) -> AsyncSession:
    # 让 session 在 workspace 清理前先提交 / 关闭。
    async with privileged_worker_session() as instance:
        yield instance
        await instance.rollback()


def _base(workspace: dict) -> str:
    return f"{API}/workspaces/{workspace['id']}/topic-ledger"


# ====================================================================== 纯规则


def test_bucket_preference_is_settled_first() -> None:
    order = [feedback.bucket_rank(bucket) for bucket in ("7D", "30D", "24H", "6H", "1H")]
    assert order == sorted(order)
    assert feedback.bucket_rank("7D") == 0
    assert feedback.bucket_rank("72H") == len(feedback.BUCKET_PREFERENCE)


def test_percentile_ranks_spread_from_bottom_to_top() -> None:
    ranks = feedback.percentile_ranks([1.0, 2.0, 3.0])
    assert ranks[0] == pytest.approx(1 / 6)
    assert ranks[1] == pytest.approx(0.5)
    assert ranks[2] == pytest.approx(5 / 6)


def test_percentile_ranks_ties_and_single_sample() -> None:
    assert feedback.percentile_ranks([5.0, 5.0]) == [0.5, 0.5]
    # 只有一篇时是中位，不把它当成最好
    assert feedback.percentile_ranks([0.9]) == [0.5]
    assert feedback.percentile_ranks([]) == []


def test_shrunk_outcome_starts_at_midpoint_and_moves_slowly() -> None:
    assert feedback.shrunk_outcome([]) == 0.5
    one_hit = feedback.shrunk_outcome([1.0])
    assert 0.5 < one_hit < 0.6  # 一篇爆款也只能把先验往右挪一点
    heavy = feedback.shrunk_outcome([1.0] * 30)
    assert heavy > 0.8


def test_factor_is_bounded_to_85_115() -> None:
    assert feedback.factor_for(0.0) == feedback.MIN_FACTOR
    assert feedback.factor_for(0.5) == pytest.approx(1.0)
    assert feedback.factor_for(1.0) == feedback.MAX_FACTOR
    assert feedback.factor_for(2.0) == feedback.MAX_FACTOR
    assert feedback.factor_for(-1.0) == feedback.MIN_FACTOR


def test_performance_score_prefers_engagement_then_completion() -> None:
    assert feedback.performance_score(engagement_rate=0.08, completion_rate=0.4) == 0.08
    assert feedback.performance_score(engagement_rate=None, completion_rate=0.4) == 0.4
    assert feedback.performance_score(engagement_rate=None, completion_rate=None) is None


# ====================================================================== API 流程


async def _publish_card(
    client: AsyncClient,
    session: AsyncSession,
    workspace: dict,
    *,
    title: str,
    views: int,
    likes: int,
    bucket: str = "7D",
    series_id: str | None = None,
) -> tuple[UUID, UUID]:
    """建卡 → promote → 长出 topic → 建内容并挂 topic → 发布 → 录指标。"""
    workspace_id = workspace["id"]
    card = (
        await client.post(
            f"{_base(workspace)}/cards",
            json={"origin": "ASSET", "title": title, "judgment": "一句可被反驳的判断"},
        )
    ).json()
    if series_id is not None:
        await client.put(
            f"{_base(workspace)}/cards/{card['id']}/plan",
            json={"series_id": series_id, "scheduled_for": None},
        )
    promoted = await client.post(f"{_base(workspace)}/cards/{card['id']}/promote")
    assert promoted.status_code == 200, promoted.text
    task_id = promoted.json()["task_id"]

    topic_id = await session.scalar(
        text(
            "insert into topics (workspace_id, title, seed_task_id) "
            "values (:ws, :title, :task) returning id"
        ),
        {"ws": workspace_id, "title": f"选题：{title}", "task": task_id},
    )
    await session.commit()

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": title, "content_type": "ARTICLE", "body": "正文内容"},
    )
    assert created.status_code == 201, created.text
    content_id = created.json()["id"]
    await session.execute(
        text("update contents set topic_id = :topic where id = :content"),
        {"topic": topic_id, "content": content_id},
    )
    await session.commit()

    publication = await client.post(
        f"{API}/workspaces/{workspace_id}/contents/{content_id}/publish",
        json={"platform": "WECHAT", "publish_url": f"https://example.com/{uuid4()}"},
    )
    assert publication.status_code == 201, publication.text
    publication_id = publication.json()["id"]
    metrics = await client.post(
        f"{API}/workspaces/{workspace_id}/publications/{publication_id}/metrics",
        json={"age_bucket": bucket, "views": views, "likes": likes, "comments": 2, "shares": 1},
    )
    assert metrics.status_code == 200, metrics.text
    return UUID(card["id"]), UUID(publication_id)


async def test_feedback_aggregates_published_cards_by_series_and_origin(
    client: AsyncClient, workspace: dict, session: AsyncSession
) -> None:
    series = (
        await client.post(
            f"{_base(workspace)}/series",
            json={"name": f"反馈栏-{uuid4().hex[:6]}", "cadence_per_week": 1},
        )
    ).json()
    hot, _ = await _publish_card(
        client, session, workspace, title="爆款卡", views=1000, likes=200, series_id=series["id"]
    )
    cold, _ = await _publish_card(client, session, workspace, title="冷门卡", views=1000, likes=10)
    # 同一张卡再发一条：取同卡合并（这里找一张没发过的卡验证「无发布不进列表」）
    draft = (
        await client.post(
            f"{_base(workspace)}/cards",
            json={"origin": "ASSET", "title": "没发布", "judgment": "一句可被反驳的判断"},
        )
    ).json()
    promoted = await client.post(f"{_base(workspace)}/cards/{draft['id']}/promote")
    assert promoted.status_code == 200

    response = await client.get(f"{_base(workspace)}/feedback")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["published_cards"] == 2
    assert body["total_views"] == 2000
    card_ids = [row["card_id"] for row in body["cards"]]
    assert card_ids == [str(hot), str(cold)]  # 表现好的在前
    assert body["cards"][0]["outcome"] > body["cards"][1]["outcome"]
    assert body["cards"][0]["series_name"].startswith("反馈栏")
    assert body["cards"][0]["views"] == 1000
    assert body["cards"][0]["engagement_rate"] == pytest.approx(203 / 1000)

    by_series = {row["key"]: row for row in body["by_series"]}
    assert series["id"] in by_series
    assert by_series[series["id"]]["published"] == 1
    assert feedback.MIN_FACTOR <= by_series[series["id"]]["factor"] <= feedback.MAX_FACTOR

    by_origin = {row["key"]: row for row in body["by_origin"]}
    assert by_origin["ASSET"]["published"] == 2
    assert by_origin["ASSET"]["factor"] >= feedback.MIN_FACTOR


async def test_feedback_prefers_settled_bucket_over_early_snapshot(
    client: AsyncClient, workspace: dict, session: AsyncSession
) -> None:
    card_id, publication_id = await _publish_card(
        client, session, workspace, title="成熟快照卡", views=1000, likes=100
    )
    # 再录一个不成熟的桶（1H）：只该取 7D
    early = await client.post(
        f"{API}/workspaces/{workspace['id']}/publications/{publication_id}/metrics",
        json={"age_bucket": "1H", "views": 10, "likes": 1},
    )
    assert early.status_code == 200, early.text

    body = (await client.get(f"{_base(workspace)}/feedback")).json()
    card = next(row for row in body["cards"] if row["card_id"] == str(card_id))
    assert card["views"] == 1000  # 用的是 7D，不是 1H 的 10


async def test_feedback_is_empty_before_anything_is_published(
    client: AsyncClient, workspace: dict
) -> None:
    body = (await client.get(f"{_base(workspace)}/feedback")).json()
    assert body["published_cards"] == 0
    assert body["cards"] == []
    assert body["by_series"] == []
    assert body["avg_engagement_rate"] is None
