"""内容主状态 3 值的边界。

0022 之前 `contents.status` 有 7 个值，收敛后只剩 DRAFT / READY / ARCHIVED。
这个文件钉住四件事，防止以后有人「顺手」把旧值加回来：

1. 审批通过 → READY，并同时写入 `ready_at` / `ready_by`（触发器负责）
2. 驳回 → DRAFT，且清掉署名
3. 已定稿后再改正文 → 退回 DRAFT，署名作废（不能出现「READY 但内容已改」）
4. 裸写已删除的值、或不带 `ready_at` 写 READY，都被数据库拒绝

第 4 条是这组测试里最关键的：它保证「谁都能把内容标成定稿」这件事不会
悄悄发生，也保证旧状态值不是「代码里删了、库里还认」的半收敛状态。
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"status-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()

    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _create_content(client: AsyncClient, workspace_id: str) -> dict:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={"title": "状态边界", "body": "初稿正文"},
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _read_row(content_id: str) -> tuple[str, object, object]:
    """直连数据库读 status / ready_at / ready_by。

    API 的 `ContentOut` 不带 ready_* 字段（那是资产接口的视图），
    而「审批是否真的写了署名时间」只能从库里看。
    """
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.connect() as conn:
            row = (
                await conn.execute(
                    text("select status, ready_at, ready_by from contents where id = :id"),
                    {"id": content_id},
                )
            ).one()
        return row[0], row[1], row[2]
    finally:
        await admin.dispose()


async def test_approve_sets_ready_and_stamps_signature(
    client: AsyncClient, workspace: dict
) -> None:
    content = await _create_content(client, workspace["id"])
    assert content["status"] == "DRAFT"

    approved = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/approve",
        json={"comment": "可以发"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "READY"

    status, ready_at, ready_by = await _read_row(content["id"])
    assert status == "READY"
    # 没有 ready_at 的 READY 会被守卫拒绝，所以这两条断言其实是同一个约束的两面
    assert ready_at is not None, "审批通过必须同时落 ready_at"
    assert ready_by is not None, "ready_by 应取自审批人（approvals.reviewer_id）"


async def test_reject_returns_to_draft(client: AsyncClient, workspace: dict) -> None:
    content = await _create_content(client, workspace["id"])

    rejected = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/reject",
        json={"comment": "这个方向不写"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "DRAFT"

    status, ready_at, _ = await _read_row(content["id"])
    assert (status, ready_at) == ("DRAFT", None)


async def test_rework_after_ready_clears_signature(client: AsyncClient, workspace: dict) -> None:
    content = await _create_content(client, workspace["id"])
    await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/approve",
        json={},
    )

    reworked = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/versions",
        json={"body": "发布前又改了一版"},
    )
    assert reworked.status_code == 201, reworked.text
    assert reworked.json()["status"] == "DRAFT"

    # 署名必须一起清掉：留着会出现「READY 的章盖在已改过的正文上」
    assert await _read_row(content["id"]) == ("DRAFT", None, None)


@pytest.mark.parametrize("legacy", ["REVIEW", "APPROVED", "PRODUCING", "PUBLISHED"])
async def test_removed_status_values_are_rejected(
    client: AsyncClient, workspace: dict, legacy: str
) -> None:
    content = await _create_content(client, workspace["id"])
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        with pytest.raises(DBAPIError) as exc:
            async with admin.begin() as conn:
                await conn.execute(
                    text("update contents set status = :s where id = :id"),
                    {"s": legacy, "id": content["id"]},
                )
        assert "contents_status_check" in str(exc.value)
    finally:
        await admin.dispose()


async def test_ready_without_signature_is_rejected(client: AsyncClient, workspace: dict) -> None:
    """守卫的核心判据：READY 必须有 ready_at。

    两条合法路径（审批驱动、手动署名）都会写这个时间戳。
    裸 UPDATE 不写，就必须失败 —— 否则「定稿」这件事没有任何依据。
    """
    content = await _create_content(client, workspace["id"])
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        with pytest.raises(DBAPIError) as exc:
            async with admin.begin() as conn:
                await conn.execute(
                    text("update contents set status = 'READY' where id = :id"),
                    {"id": content["id"]},
                )
        assert "ready_at" in str(exc.value)
    finally:
        await admin.dispose()


async def test_manual_ready_path_does_not_need_approval(
    client: AsyncClient, workspace: dict
) -> None:
    """第二条到达 READY 的路径：作者自己署名，不建审批记录。

    这条是 0022 把守卫判据从「必须有审批」改成「必须有 ready_at」的直接原因。
    如果哪天有人把守卫改回去，这个用例会红。
    """
    created = await client.post(
        f"{API}/workspaces/{workspace['id']}/assets",
        json={
            "title": "作者自己定稿的一篇",
            "body": "正文",
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
        },
    )
    assert created.status_code == 201, created.text
    asset_id = created.json()["id"]

    ready = await client.post(
        f"{API}/workspaces/{workspace['id']}/assets/{asset_id}/ready",
        json={},
    )
    assert ready.status_code == 200, ready.text
    assert ready.json()["status"] == "READY"

    # 全程没有 approvals 记录，但状态合法 —— 依据是 ready_at
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.connect() as conn:
            approval_count = (
                await conn.execute(
                    text("select count(*) from approvals where content_id = :id"),
                    {"id": asset_id},
                )
            ).scalar_one()
        assert approval_count == 0
    finally:
        await admin.dispose()


async def test_pending_approval_is_visible_in_list(
    client: AsyncClient, workspace: dict
) -> None:
    """「有件事在等我」要能一眼看出来。

    它**不是**状态值：``status`` 仍是 DRAFT，待审是 approvals 里的一条记录。
    同一件事不在两处记，正是 0022 收敛要解决的问题；所以这里只加一个布尔旁注，
    状态机不动。

    注意：目前没有「提交审批」的写入路径（``_decide`` 只写 APPROVED/REJECTED），
    所以这条 PENDING 只能直接插库构造。这也意味着真实环境里这个提示暂时不会
    出现 —— 它先就位，等提交审批接上以后自动生效。
    """
    content = await _create_content(client, workspace["id"])

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    try:
        async with admin.begin() as conn:
            await conn.execute(
                text(
                    "insert into approvals (workspace_id, content_id, stage, status) "
                    "values (:ws, :content, 'CONTENT', 'PENDING')"
                ),
                {"ws": workspace["id"], "content": content["id"]},
            )
    finally:
        await admin.dispose()

    listed = await client.get(f"{API}/workspaces/{workspace['id']}/contents")
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json() if item["id"] == content["id"])
    assert row["status"] == "DRAFT", "待审不该改写主状态"
    assert row["pending_approval"] is True

    detail = await client.get(f"{API}/workspaces/{workspace['id']}/contents/{content['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["pending_approval"] is True

    # 处理完之后提示消失，状态由触发器推到 READY
    approved = await client.post(
        f"{API}/workspaces/{workspace['id']}/contents/{content['id']}/approve",
        json={"comment": "可以发"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["pending_approval"] is False
