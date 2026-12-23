"""评论 → 受众问题：规则预筛（纯函数）+ 抽取接口（stub LLM 走通全链路）。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.test_comment_sync import _account, _create_author, _pair, _sync_one_work
from xing.core.config import settings
from xing.topics import question_mining

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"pytest-cq-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


# ====================================================================== 纯规则


@pytest.mark.parametrize(
    ("text_value", "expected"),
    [
        ("这个到底怎么落地？", True),
        ("请问有没有具体步骤", True),
        ("为什么我照着做没效果", True),
        ("求教：新手应该先学什么", True),
        ("学到了", False),
        ("哈哈哈哈哈哈", False),
        ("太真实了", False),
        ("怎么？", False),  # 太短
    ],
)
def test_looks_like_question(text_value: str, expected: bool) -> None:
    assert question_mining.looks_like_question(text_value) is expected


def test_looks_like_question_rejects_too_long_and_symbol_only() -> None:
    assert question_mining.looks_like_question("怎么" + "啊" * 200) is False
    assert question_mining.looks_like_question("？？？？？？") is False


def test_select_candidates_dedupes_and_keeps_input_order() -> None:
    rows = [
        ("c1", "这个到底怎么落地？", 12),
        ("c2", "学到了", 9),
        ("c3", "这个到底怎么落地?", 5),  # 只差标点：同一条
        ("c4", "为什么我照着做没效果", 3),
    ]
    picked = question_mining.select_candidates(rows)
    assert [c.comment_id for c in picked] == ["c1", "c4"]
    assert picked[0].text == "这个到底怎么落地？"
    assert picked[0].like_count == 12


def test_select_candidates_respects_limit() -> None:
    rows = [(f"c{i}", f"为什么第 {i} 步会失败？", i) for i in range(10)]
    picked = question_mining.select_candidates(rows, limit=3)
    assert len(picked) == 3
    assert [c.comment_id for c in picked] == ["c0", "c1", "c2"]


def test_render_candidates_is_one_based_numbered() -> None:
    rows = [("c1", "这个怎么落地？", 12), ("c2", "为什么没效果", None)]
    rendered = question_mining.render_candidates(question_mining.select_candidates(rows))
    assert rendered.splitlines() == ["1. 这个怎么落地？（赞 12）", "2. 为什么没效果"]


# ====================================================================== API 全链路


async def _seed_comments(client: AsyncClient, workspace: dict) -> tuple[str, dict[str, str]]:
    ws = workspace["id"]
    device_id, token = await _pair(client, ws)
    await _account(client, ws, device_id)
    author_id = await _create_author(ws)
    headers = {"Authorization": f"Bearer {token}"}
    await _sync_one_work(client, headers)
    await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/sync", params={"limit": 1}
    )
    job = (await client.post(f"{API}/browser-agent/comment-sync/claim", headers=headers)).json()
    done = await client.post(
        f"{API}/browser-agent/comment-sync/{job['id']}/complete",
        headers=headers,
        json={
            "lease_id": job["lease_id"],
            "fencing_token": job["fencing_token"],
            "outcome": "SUCCEEDED",
            "items": [
                {"comment_id": "c1", "text": "这个到底怎么落地？", "like_count": 12},
                {"comment_id": "c2", "text": "学到了", "like_count": 9},
                {"comment_id": "c3", "text": "为什么我照着做没效果", "like_count": 3},
            ],
            "has_more": False,
        },
    )
    assert done.status_code == 200, done.text
    return str(author_id), headers


async def test_extract_questions_writes_audience_questions(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    author_id, _ = await _seed_comments(client, workspace)

    response = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/extract-questions"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scanned"] == 3
    assert body["candidates"] == 2  # 「学到了」被规则筛掉
    # stub LLM 合成 3 条相同问题 → 校验后按问题去重只剩 1 条
    assert body["extracted"] == 1
    assert body["created"] == 1
    assert body["merged"] == 0
    assert body["questions"][0]["comment_ids"] == ["c1"]

    questions = await client.get(f"{API}/workspaces/{ws}/topic-ledger/questions")
    assert questions.status_code == 200
    items = questions.json()
    assert len(items) == 1
    assert items[0]["source"] == "COMMENT"
    assert items[0]["frequency"] == 1
    assert items[0]["source_ref"]["comment_ids"] == ["c1"]
    assert items[0]["source_ref"]["author_id"] == author_id
    assert items[0]["source_ref"]["owner"] == "competitor"  # 默认：不是「自己的号」

    # 再抽一次：同一个问题只累加 frequency，不新开一行
    again = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/extract-questions"
    )
    assert again.status_code == 200, again.text
    assert again.json()["created"] == 0
    assert again.json()["merged"] == 1
    after = (await client.get(f"{API}/workspaces/{ws}/topic-ledger/questions")).json()
    assert len(after) == 1
    assert after[0]["frequency"] == 2


async def test_own_account_marks_extracted_questions_as_self(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    author_id, _ = await _seed_comments(client, workspace)
    patched = await client.patch(
        f"{API}/workspaces/{ws}/authors/{author_id}", json={"is_own_account": True}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["is_own_account"] is True

    response = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/extract-questions"
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] == 1

    items = (
        await client.get(f"{API}/workspaces/{ws}/topic-ledger/questions")
    ).json()
    assert items[0]["source_ref"]["owner"] == "self"


async def test_list_questions_filters_by_owner(client: AsyncClient, workspace: dict) -> None:
    ws = workspace["id"]
    base = f"{API}/workspaces/{ws}/topic-ledger/questions"
    mine = await client.post(
        base,
        json={
            "question": "读者问我的一个问题",
            "source": "COMMENT",
            "source_ref": {"owner": "self"},
        },
    )
    assert mine.status_code == 201, mine.text
    theirs = await client.post(
        base,
        json={
            "question": "对标号读者在问的问题",
            "source": "COMMENT",
            "source_ref": {"owner": "competitor"},
        },
    )
    assert theirs.status_code == 201, theirs.text

    only_self = await client.get(base, params={"owner": "self"})
    assert only_self.status_code == 200
    assert [q["question"] for q in only_self.json()] == ["读者问我的一个问题"]

    only_other = await client.get(base, params={"owner": "competitor"})
    assert [q["question"] for q in only_other.json()] == ["对标号读者在问的问题"]

    everyone = await client.get(base)
    assert len(everyone.json()) == 2


async def test_extract_questions_without_candidates_is_a_noop(
    client: AsyncClient, workspace: dict
) -> None:
    ws = workspace["id"]
    author_id, _ = await _seed_comments(client, workspace)
    # 用一个不存在评论的作品过滤 → 扫到 0 条，不调模型
    response = await client.post(
        f"{API}/workspaces/{ws}/authors/{author_id}/comments/extract-questions",
        params={"work_id": str(uuid4())},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "scanned": 0,
        "candidates": 0,
        "extracted": 0,
        "created": 0,
        "merged": 0,
        "questions": [],
    }


async def test_extract_questions_unknown_author_is_404(
    client: AsyncClient, workspace: dict
) -> None:
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/authors/{uuid4()}/comments/extract-questions"
    )
    assert response.status_code == 404
    assert response.json()["code"] == "AUTHOR_NOT_FOUND"
