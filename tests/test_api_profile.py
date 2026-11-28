"""IP Profile 的 HTTP 层测试。

服务层的用例（``test_profile_service.py``）已经守住了版本化与行锁。这里补的是
**只有经过 HTTP 才会坏**的东西：

1. 丢进路由的那一堆字段里，``change_summary`` 是不是真的必填 —— pydantic 在
   service 之前拦，缺了就是 422 而不是写进一条没有理由的版本。
2. 错误契约是不是 problem+json、``code`` 稳不稳定。前端按 ``code`` 分支，
   状态码对但 code 变了，界面会走到错误的提示上。
3. 换一个用户访问同一个工作区：读得到空、写被拒。RLS 是唯一防线，接口层
   没有额外的成员校验，所以这条只能在 HTTP 上验。

并发递增也在这里再跑一遍（服务层已经有一份）：HTTP 路径上每个请求自己有
会话和连接，两个请求撞不撞得到同一把行锁，是服务层测不出来的。
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.main import app

API = "/api/v1"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"profile-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()

    yield created

    # 三张表都挂了 ON DELETE CASCADE，删工作区就是清干净。
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _create_profile(client: AsyncClient, workspace_id: str, **fields: object) -> dict:
    payload = {
        "display_name": "王志远",
        "headline": "独立开发者",
        "bio": "写了十年后端，现在做 AI 工具",
        "positioning": "写给需要做判断的人",
        "voice": {"tone": "克制", "banned": ["赋能", "闭环"]},
        **fields,
    }
    response = await client.post(f"{API}/workspaces/{workspace_id}/ip-profiles", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_lands_v1_and_current_returns_pillars(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    created = await _create_profile(client, workspace_id, change_summary="首次建立档案")

    assert created["current_version_number"] == 1
    assert created["current_version"]["version_number"] == 1
    assert created["current_version"]["change_summary"] == "首次建立档案"
    # 主表字段与快照必须一致，否则「保存成功但读出来是旧值」。
    assert created["display_name"] == created["current_version"]["snapshot"]["display_name"]

    current = await client.get(f"{API}/workspaces/{workspace_id}/ip-profiles/current")
    assert current.status_code == 200, current.text
    body = current.json()
    assert body["id"] == created["id"]
    # 支柱在同一个响应里 ——— 界面只有一个加载点，不会先后画两次。
    assert body["pillars"] == []


async def test_second_profile_is_conflict(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    await _create_profile(client, workspace_id)

    response = await client.post(
        f"{API}/workspaces/{workspace_id}/ip-profiles", json={"display_name": "另一个人"}
    )
    assert response.status_code == 409, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == "PROFILE_EXISTS"


async def test_missing_profile_is_404(client: AsyncClient, workspace: dict) -> None:
    response = await client.get(f"{API}/workspaces/{workspace['id']}/ip-profiles/current")
    assert response.status_code == 404
    assert response.json()["code"] == "PROFILE_NOT_FOUND"


async def test_patch_writes_new_version_and_keeps_untouched_fields(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    created = await _create_profile(client, workspace_id)
    profile_id = created["id"]

    response = await client.patch(
        f"{API}/workspaces/{workspace_id}/ip-profiles/{profile_id}",
        json={"positioning": "只做 AI 落地这一件事", "change_summary": "收紧定位"},
    )
    assert response.status_code == 200, response.text
    updated = response.json()

    assert updated["current_version_number"] == 2
    assert updated["positioning"] == "只做 AI 落地这一件事"
    # 没传的字段不能被清空 —— 「只改一项」是最常见的改法。
    assert updated["headline"] == created["headline"]
    assert updated["voice"] == created["voice"]

    versions = await client.get(
        f"{API}/workspaces/{workspace_id}/ip-profiles/{profile_id}/versions"
    )
    assert versions.status_code == 200, versions.text
    items = versions.json()
    assert [item["version_number"] for item in items] == [2, 1]
    # is_current 由服务端判定，前端不拿指针自己比。
    assert [item["is_current"] for item in items] == [True, False]
    assert items[1]["snapshot"]["positioning"] == created["positioning"]


async def test_patch_requires_change_summary(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await _create_profile(client, workspace_id)

    response = await client.patch(
        f"{API}/workspaces/{workspace_id}/ip-profiles/{created['id']}",
        json={"positioning": "没有理由的改动"},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"


async def test_patch_rejects_null_required_field(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await _create_profile(client, workspace_id)

    response = await client.patch(
        f"{API}/workspaces/{workspace_id}/ip-profiles/{created['id']}",
        json={"display_name": None, "change_summary": "试图清空名字"},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "FIELD_REQUIRED"


async def test_pillars_lifecycle(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    created = await _create_profile(client, workspace_id)
    base = f"{API}/workspaces/{workspace_id}/ip-profiles/{created['id']}/pillars"

    first = await client.post(base, json={"name": "AI 工具实测", "weight": 0.4})
    assert first.status_code == 201, first.text
    pillar = first.json()
    assert pillar["status"] == "ACTIVE"

    # 同名必须拒绝：fit_reason 要能把选题指到「某一个」支柱上。
    duplicate = await client.post(base, json={"name": "AI 工具实测"})
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "PILLAR_EXISTS"

    updated = await client.patch(f"{base}/{pillar['id']}", json={"weight": 0.8})
    assert updated.status_code == 200, updated.text
    assert float(updated.json()["weight"]) == 0.8

    archived = await client.delete(f"{base}/{pillar['id']}")
    assert archived.status_code == 204, archived.text

    listed = await client.get(base)
    assert listed.json() == []

    everything = await client.get(f"{base}?include_archived=true")
    assert [row["status"] for row in everything.json()] == ["ARCHIVED"]

    # 归档是幂等的：点两次不该报错。
    assert (await client.delete(f"{base}/{pillar['id']}")).status_code == 204


async def test_other_user_sees_nothing_and_cannot_write(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    await _create_profile(client, workspace_id)

    other = await client.post(
        f"{API}/dev/users", json={"email": f"ip-other-{uuid4()}@xing.test", "display_name": "Other"}
    )
    assert other.status_code == 201, other.text
    headers = {"X-User-ID": other.json()["id"]}

    # 读：RLS 过滤成「没有档案」。不返回 403 —— 那等于承认这里有一条。
    current = await client.get(
        f"{API}/workspaces/{workspace_id}/ip-profiles/current", headers=headers
    )
    assert current.status_code == 404
    assert current.json()["code"] == "PROFILE_NOT_FOUND"

    # 写：WITH CHECK 拒绝（42501 → 403）。
    denied = await client.post(
        f"{API}/workspaces/{workspace_id}/ip-profiles",
        json={"display_name": "蹭进别人的工作区"},
        headers=headers,
    )
    assert denied.status_code == 403, denied.text


async def test_concurrent_patches_get_distinct_versions(
    client: AsyncClient, workspace: dict
) -> None:
    """两个 PATCH 同时到，必须得到 v2 和 v3。

    HTTP 层每个请求自己的会话：如果服务层的 ``SELECT ... FOR UPDATE`` 被
    换成了普通查询，这里会看到两个 v2（第二个撞唯一约束 → 500）。
    """
    workspace_id = workspace["id"]
    created = await _create_profile(client, workspace_id)
    url = f"{API}/workspaces/{workspace_id}/ip-profiles/{created['id']}"

    async def write(text: str) -> int:
        response = await client.patch(
            url, json={"positioning": text, "change_summary": f"并发 {text}"}
        )
        assert response.status_code == 200, response.text
        return response.json()["current_version_number"]

    numbers = await asyncio.gather(write("方向 A"), write("方向 B"))
    assert sorted(numbers) == [2, 3]

    versions = await client.get(f"{url}/versions")
    assert [item["version_number"] for item in versions.json()] == [3, 2, 1]
