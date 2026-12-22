"""调用报表与批量归档的落库行为。

这里有两类断言，缺一不可：

1. **口径**：分母只算「入库满期且已归栏目」，`RETRIEVED` 不进分子。这类断言
   防的是「指标看起来好看但没意义」。
2. **接线**：走 HTTP 归档之后，报表里的 ``archived`` 真的变了。只测
   ``usage_rate()`` 这个纯函数，报表可以永远返回 0 而用例全绿。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.knowledge import usage

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def session(workspace: dict) -> AsyncSession:
    # 让 session 在 workspace 清理前先提交/关闭。
    async with privileged_worker_session() as instance:
        yield instance


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"usage-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _seed_pillar(workspace_id: str) -> tuple[UUID, UUID]:
    """建一个 profile + 一个 ACTIVE 栏目。

    **走应用连接**：``ip_profiles`` / ``ip_content_pillars`` 只授权给 xing_app，
    worker 角色（BYPASSRLS）在这里是 permission denied —— 绕过 RLS 不等于绕过
    表级授权。所以要显式 bind 一个用户与 workspace 上下文。

    ``ip_profiles`` 在 workspace 上唯一，用 upsert：同一用例建两次不该炸。
    """
    from xing.core.dev_identity import ensure_dev_identity
    from xing.db.session import SessionLocal, bind_rls

    identity = await ensure_dev_identity()
    assert identity is not None
    async with SessionLocal() as session:
        await bind_rls(session, user_id=identity.user_id, workspace_id=workspace_id)
        profile_id = await session.scalar(
            text(
                "insert into ip_profiles (workspace_id, display_name) values (:ws, '测试档案') "
                "on conflict (workspace_id) do update "
                "set display_name = ip_profiles.display_name returning id"
            ),
            {"ws": workspace_id},
        )
        pillar_id = await session.scalar(
            text(
                "insert into ip_content_pillars "
                "(workspace_id, profile_id, name, weight, status) "
                "values (:ws, :profile, :name, 0.5, 'ACTIVE') returning id"
            ),
            {"ws": workspace_id, "profile": profile_id, "name": f"栏目-{uuid4().hex[:6]}"},
        )
        await session.commit()
    return UUID(str(profile_id)), UUID(str(pillar_id))


async def _seed_item(
    session: AsyncSession,
    workspace_id: str,
    *,
    body: str,
    library: str = "MATERIAL",
    pillar_id: UUID | None = None,
    days: int = 0,
) -> UUID:
    asset_id = await session.scalar(
        text(
            "insert into knowledge_assets "
            "(workspace_id, filename, mime, size_bytes, sha256, storage_key, status) "
            "values (:ws, :name, 'text/markdown', 10, :sha, :key, 'READY') returning id"
        ),
        {
            "ws": workspace_id,
            "name": f"{uuid4()}.md",
            "sha": uuid4().hex,
            "key": f"test/{uuid4()}.md",
        },
    )
    item_id = await session.scalar(
        text(
            "insert into knowledge_items "
            "(workspace_id, asset_id, kind, body, library, granularity, pillar_id, created_at) "
            "values (:ws, :asset, 'KNOWLEDGE', :body, :lib, 'ATOM', :pillar, :created) returning id"
        ),
        {
            "ws": workspace_id,
            "asset": asset_id,
            "body": body,
            "lib": library,
            "pillar": pillar_id,
            "created": datetime.now(UTC) - timedelta(days=days),
        },
    )
    await session.commit()
    return UUID(str(item_id))


def _by_library(summary: dict) -> dict[str, dict]:
    return {row["library"]: row for row in summary["by_library"]}


async def _usage(client: AsyncClient, workspace_id: str, **params: object) -> dict:
    response = await client.get(
        f"{API}/workspaces/{workspace_id}/knowledge/usage", params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- 分母口径 ---------------------------------------------------------------


async def test_usage_rate_denominator_needs_age_and_pillar(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """满 40 天且已归栏目 = 可评估；缺任何一个都不进分母。

    否则「刚入库还没轮到用」和「根本没归档、人找不到」都会被算成没被用过，
    等于用系统自己没做完的事去惩罚调用率。
    """
    ws = workspace["id"]
    _, pillar_id = await _seed_pillar(ws)

    await _seed_item(session, ws, body="满期 / 已归档", pillar_id=pillar_id, days=40)
    await _seed_item(session, ws, body="新入库 / 已归档", pillar_id=pillar_id, days=1)
    await _seed_item(session, ws, body="满期 / 未归档", days=40)

    summary = await _usage(client, ws)
    assert summary["total_items"] == 3
    assert summary["eligible"] == 1
    assert summary["used_eligible"] == 0
    assert summary["usage_rate"] == 0.0
    # 三条都还没归栏目数只有 1 —— 归档状态要能从报表读出来，不然「为什么是 0」
    # 又只能靠翻库。
    assert _by_library(summary)["MATERIAL"]["archived"] == 2


async def test_retrieved_is_not_used(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """被搜到过不等于被用过。RETRIEVED 只进「召回次数」，不进分子。"""
    ws = workspace["id"]
    _, pillar_id = await _seed_pillar(ws)
    item = await _seed_item(
        session, ws, body="被搜到三次但没进过 prompt", pillar_id=pillar_id, days=40
    )

    await usage.record(
        session, workspace_id=UUID(ws), item_ids=[item], stage="RETRIEVED", hits=3
    )
    await session.commit()

    summary = await _usage(client, ws)
    assert summary["eligible"] == 1
    assert summary["used_eligible"] == 0
    assert summary["usage_rate"] == 0.0
    assert _by_library(summary)["MATERIAL"]["retrieved"] == 3


async def test_injected_or_cited_counts_once(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """一条原子同时有 INJECTED 和 CITED，分子只加一次：它是「一条被用过的素材」，
    不是「两次使用」。日聚合表有三行，折叠之后才是一条。"""
    ws = workspace["id"]
    _, pillar_id = await _seed_pillar(ws)
    item = await _seed_item(
        session, ws, body="既进了 prompt 又被引用", pillar_id=pillar_id, days=40
    )

    await usage.record(session, workspace_id=UUID(ws), item_ids=[item], stage="INJECTED")
    await usage.record(session, workspace_id=UUID(ws), item_ids=[item], stage="CITED")
    await session.commit()

    summary = await _usage(client, ws)
    assert summary["eligible"] == 1
    assert summary["used_eligible"] == 1
    assert summary["usage_rate"] == 1.0


async def test_empty_workspace_does_not_divide_by_zero(
    client: AsyncClient, workspace: dict
) -> None:
    """``eligible = 0`` 时给 0.0，但前端必须看 eligible 决定显示「暂无数据」。

    这条用例守的是「没有数据」不被渲染成「0%」——后者会让一个刚建的库看起来
    像资产全废。
    """
    summary = await _usage(client, workspace["id"])
    assert summary["total_items"] == 0
    assert summary["eligible"] == 0
    assert summary["usage_rate"] == 0.0


async def test_maturing_separates_young_from_absent(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """「可评估 0」有两种意思，报表必须能分清。

    真实的坑：212 条原子全部归档之后，``eligible`` 仍然是 0，因为最老的也才入库
    7 天。如果只有 ``eligible`` 一个字段，页面只能显示「暂无数据」，人会以为
    归档没生效，于是再归档一遍 —— 而实际上只差三周。

    ``archived`` / ``maturing`` / ``oldest_archived_days`` 三个数合起来把
    「没归档」和「还没满期」分开。
    """
    ws = workspace["id"]
    _, pillar_id = await _seed_pillar(ws)

    await _seed_item(session, ws, body="满期 / 已归档", pillar_id=pillar_id, days=40)
    await _seed_item(session, ws, body="刚入库 / 已归档", pillar_id=pillar_id, days=1)
    await _seed_item(session, ws, body="入库三天 / 已归档", pillar_id=pillar_id, days=3)
    await _seed_item(session, ws, body="刚入库 / 未归档", days=1)
    await session.commit()

    summary = await _usage(client, ws)
    assert summary["total_items"] == 4
    assert summary["archived"] == 3
    assert summary["eligible"] == 1
    assert summary["maturing"] == 2
    assert summary["oldest_archived_days"] == 40


async def test_unused_list_is_narrow_not_the_whole_library(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """零调用清单只列「已归档 + 满期 + 没用过」。把未归档的也列进来，清单会被
    400 条待归档淹没，「哪条素材该淘汰」这个问题就永远看不到。"""
    ws = workspace["id"]
    _, pillar_id = await _seed_pillar(ws)

    unused = await _seed_item(
        session, ws, body="满期 / 已归档 / 没用过", pillar_id=pillar_id, days=40
    )
    used = await _seed_item(session, ws, body="满期 / 已归档 / 用过", pillar_id=pillar_id, days=40)
    await usage.record(session, workspace_id=UUID(ws), item_ids=[used], stage="INJECTED")
    fresh = await _seed_item(session, ws, body="刚入库 / 已归档", pillar_id=pillar_id, days=1)
    loose = await _seed_item(session, ws, body="满期 / 未归档", days=40)
    await session.commit()

    summary = await _usage(client, ws)
    listed = {row["id"] for row in summary["unused"]}
    assert listed == {str(unused)}
    assert summary["unused_total"] == 1
    assert str(used) not in listed
    assert str(fresh) not in listed
    assert str(loose) not in listed


# --- 批量归档 ---------------------------------------------------------------


async def test_bulk_archive_moves_items_and_summary_reflects_it(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """这是这批改动最重要的一条：归档之后报表的 ``archived`` 必须跟着动。

    只测 ``bulk_archive`` 返回 200 的话，SQL 写错列（比如写成 ``library``）
    也能过 —— 而库里仍然一条没归档。
    """
    ws = workspace["id"]
    _, pillar_id = await _seed_pillar(ws)
    first = await _seed_item(session, ws, body="第一条", days=40)
    second = await _seed_item(session, ws, body="第二条", days=40)

    response = await client.post(
        f"{API}/workspaces/{ws}/knowledge/items/bulk-archive",
        json={"item_ids": [str(first), str(second)], "pillar_id": str(pillar_id)},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 2, "missing": 0}

    summary = await _usage(client, ws)
    assert _by_library(summary)["MATERIAL"]["archived"] == 2
    assert summary["eligible"] == 2
    assert summary["by_pillar"][0]["pillar_id"] == str(pillar_id)
    assert summary["by_pillar"][0]["items"] == 2


async def test_bulk_archive_can_change_library_only(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """只换分区、不动栏目：两个目标字段各自独立。"""
    ws = workspace["id"]
    item = await _seed_item(session, ws, body="进错库的一条", library="MATERIAL")

    response = await client.post(
        f"{API}/workspaces/{ws}/knowledge/items/bulk-archive",
        json={"item_ids": [str(item)], "library": "FACT"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 1

    libraries = _by_library(await _usage(client, ws))
    assert libraries["FACT"]["items"] == 1
    assert "MATERIAL" not in libraries


async def test_bulk_archive_reports_ids_it_cannot_see(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """没找到的 id 单独计数。``updated`` 少几个而不吭声，前端会以为全改完了。"""
    ws = workspace["id"]
    real = await _seed_item(session, ws, body="真实存在的一条")

    response = await client.post(
        f"{API}/workspaces/{ws}/knowledge/items/bulk-archive",
        json={"item_ids": [str(real), str(uuid4())], "library": "FACT"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"updated": 1, "missing": 1}


async def test_bulk_archive_rejects_unknown_pillar(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """栏目不存在的报 404，而不是让外键约束把错误信息拖成一串英文。"""
    ws = workspace["id"]
    item = await _seed_item(session, ws, body="随便一条")

    response = await client.post(
        f"{API}/workspaces/{ws}/knowledge/items/bulk-archive",
        json={"item_ids": [str(item)], "pillar_id": str(uuid4())},
    )
    assert response.status_code == 404


async def test_bulk_archive_requires_a_target(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    """两个目标都不给 = 不知道该改什么，直接 422。静默返回 updated=0 会让前端
    以为「操作成功但没变化」。"""
    ws = workspace["id"]
    item = await _seed_item(session, ws, body="随便一条")

    response = await client.post(
        f"{API}/workspaces/{ws}/knowledge/items/bulk-archive",
        json={"item_ids": [str(item)]},
    )
    assert response.status_code == 422


async def test_bulk_archive_caps_batch_size(
    client: AsyncClient, workspace: dict
) -> None:
    """一次最多 200 条。没有上限的批量更新在误选时无法收场。"""
    response = await client.post(
        f"{API}/workspaces/{workspace['id']}/knowledge/items/bulk-archive",
        json={"item_ids": [str(uuid4()) for _ in range(201)], "library": "FACT"},
    )
    assert response.status_code == 422
