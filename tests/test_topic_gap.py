"""内容缺口视图：竞品在问（competitor + OPEN）、我还没答的问题。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.topics import gap

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-gap-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


# ====================================================================== 纯规则


def test_similarity_matches_rephrased_question_and_rejects_unrelated() -> None:
    same = gap.similarity("为什么我照着做没效果？", "为什么照着做没效果")
    assert same >= gap.SIMILARITY_THRESHOLD
    assert gap.similarity("怎么才能接到广告", "广告报价怎么定") < gap.SIMILARITY_THRESHOLD
    assert gap.similarity("", "任何问题") == 0.0
    assert gap.similarity("同一个问题？", "同一个问题") == 1.0


def test_owner_of_tolerates_missing_and_non_string() -> None:
    assert gap.owner_of({"owner": "self"}) == "self"
    assert gap.owner_of({"owner": "competitor"}) == "competitor"
    assert gap.owner_of({}) is None
    assert gap.owner_of({"owner": 3}) is None
    assert gap.owner_of(None) is None


def test_is_gap_is_true_when_coverage_is_empty() -> None:
    assert gap.coverage_similarity("为什么没效果", []) == 0.0
    assert gap.is_gap("为什么没效果", []) is True
    assert gap.is_gap("为什么我照着做没效果", ["为什么照着做没效果"]) is False


# ====================================================================== API


async def _add_question(
    client: AsyncClient,
    ws: str,
    question: str,
    *,
    owner: str | None = None,
    comment_ids: list[str] | None = None,
) -> dict:
    source_ref: dict[str, object] = {}
    if owner is not None:
        source_ref["owner"] = owner
    if comment_ids is not None:
        source_ref["comment_ids"] = comment_ids
    response = await client.post(
        f"{API}/workspaces/{ws}/topic-ledger/questions",
        json={"question": question, "source": "COMMENT", "source_ref": source_ref},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_gaps_lists_competitor_questions_not_yet_covered(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    # 竞品：被问两次，但「我的」问题里已有近似的 → 被覆盖
    for _ in range(2):
        await _add_question(
            client, ws, "为什么我照着做没效果？", owner="competitor", comment_ids=["c1"]
        )
    await _add_question(client, ws, "为什么照着做没效果", owner="self")
    # 竞品：没人答过、也不在我的覆盖集 → 缺口
    await _add_question(client, ws, "怎么才能接到广告？", owner="competitor", comment_ids=["c7"])
    # 竞品：已经 ANSWERED → 不算 open，也算覆盖
    answered = await _add_question(client, ws, "有没有推荐的剪辑软件", owner="competitor")
    patched = await client.patch(
        f"{API}/workspaces/{ws}/topic-ledger/questions/{answered['id']}",
        json={"status": "ANSWERED"},
    )
    assert patched.status_code == 200, patched.text

    response = await client.get(f"{API}/workspaces/{ws}/topic-ledger/gaps")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["competitor_total"] == 3
    assert body["open"] == 2
    assert body["covered"] == 1
    assert body["gaps"] == 1
    item = body["items"][0]
    assert item["question"] == "怎么才能接到广告？"
    assert item["frequency"] == 1
    assert item["similarity"] < gap.SIMILARITY_THRESHOLD
    assert item["comment_ids"] == ["c7"]


async def test_gaps_ranks_by_frequency_and_respects_min_frequency(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    for _ in range(3):
        await _add_question(client, ws, "怎么才能接到广告？", owner="competitor")
    await _add_question(client, ws, "报价一般怎么定？", owner="competitor")

    all_gaps = await client.get(f"{API}/workspaces/{ws}/topic-ledger/gaps")
    items = all_gaps.json()["items"]
    assert [i["question"] for i in items] == ["怎么才能接到广告？", "报价一般怎么定？"]
    assert items[0]["frequency"] == 3

    only_frequent = await client.get(
        f"{API}/workspaces/{ws}/topic-ledger/gaps", params={"min_frequency": 2}
    )
    body = only_frequent.json()
    assert body["gaps"] == 1
    assert [i["question"] for i in body["items"]] == ["怎么才能接到广告？"]


async def test_gaps_on_empty_workspace_is_all_zero(client: AsyncClient, workspace: dict) -> None:
    response = await client.get(f"{API}/workspaces/{workspace['id']}/topic-ledger/gaps")
    assert response.status_code == 200
    assert response.json() == {
        "competitor_total": 0,
        "open": 0,
        "covered": 0,
        "gaps": 0,
        "items": [],
    }
