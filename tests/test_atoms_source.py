"""内容原子：来源二选一，且真的能被检索到。

0024 之前 ``knowledge_items.asset_id`` 非空，原子只能来自上传的资料。洞察引擎
要挖的却是**用户自己写过的东西**，所以这一列改成可空，另加 ``source_asset_id``
指向 ``contents``。

这个文件钉住四件事：

1. 只挂内容资产的原子能写入、能经接口读出来（``asset_id`` 为 null 不炸序列化）
2. 两个来源都空 → 数据库拒绝。「说不清从哪读出来的」不该存在
3. 有来源却没有版本号 → 数据库拒绝。引文要靠版本号才能机检回原文
4. 这种原子能被检索到 —— 检索 SQL 里原本是 ``JOIN knowledge_assets``，
   INNER JOIN 会静默丢掉它们：检索看起来一切正常，只是永远搜不到

第 4 条是这组测试里最关键的。前三条只证明「能写」，第四条证明「写了有用」。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.knowledge.tokenize import tsv_source
from xing.retrieval.service import search_by_vector

API = "/api/v1"
DIM = 1024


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
    response = await client.post(f"{API}/workspaces", json={"name": f"atom-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()

    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


def _vec(*components: float, dim: int = DIM) -> list[float]:
    vector = [0.0] * dim
    for index, value in enumerate(components):
        vector[index] = value
    return vector


async def _create_content(client: AsyncClient, workspace_id: str) -> dict:
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/contents",
        json={
            "title": f"签字权的真空-{uuid4().hex[:6]}",
            "body": "签字不是技术判断，是把风险转嫁给流程。",
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _seed_content_atom(
    workspace_id: str,
    content_id: str,
    *,
    body: str = "签字是免责盾牌，不是技术判断",
    quote: str | None = "签字不是技术判断，是把风险转嫁给流程。",
    version: int | None = 1,
) -> UUID:
    async with privileged_worker_session() as session:
        item_id = await session.scalar(
            text(
                "insert into knowledge_items "
                "(workspace_id, source_asset_id, source_version_number, kind, body, "
                " evidence_quote) "
                "values (:ws, :content, :version, 'OPINION', :body, :quote) returning id"
            ),
            {
                "ws": workspace_id,
                "content": content_id,
                "version": version,
                "body": body,
                "quote": quote,
            },
        )
        await session.commit()
    return item_id


async def _add_chunk(workspace_id: str, item_id: UUID, content: str, vector: list[float]) -> UUID:
    """内容原子的切片：``asset_id`` 必须为空 —— 它挂不上任何知识资产。"""
    async with privileged_worker_session() as session:
        chunk_id = await session.scalar(
            text(
                "insert into knowledge_chunks "
                "(workspace_id, item_id, asset_id, seq, content, content_tokens, "
                " token_count, embedding) "
                "values (:ws, :item, NULL, 0, :content, :tokens, :n, CAST(:vec AS vector)) "
                "returning id"
            ),
            {
                "ws": workspace_id,
                "item": item_id,
                "content": content,
                "tokens": tsv_source(content),
                "n": len(content),
                "vec": "[" + ",".join(map(str, vector)) + "]",
            },
        )
        await session.commit()
    return chunk_id


async def test_content_atom_round_trips_through_api(
    client: AsyncClient, workspace: dict
) -> None:
    """asset_id 为 null 的条目能列表、能看详情 —— 不炸响应模型。"""
    content = await _create_content(client, workspace["id"])
    item_id = await _seed_content_atom(workspace["id"], content["id"])

    listed = await client.get(f"{API}/workspaces/{workspace['id']}/knowledge/items")
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json() if item["id"] == str(item_id))
    assert row["asset_id"] is None, "内容原子没有知识资产"
    assert row["source_asset_id"] == content["id"]

    detail = await client.get(f"{API}/workspaces/{workspace['id']}/knowledge/items/{item_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["source_version_number"] == 1
    assert body["evidence_quote"] == "签字不是技术判断，是把风险转嫁给流程。"


async def test_atom_without_any_source_is_rejected(workspace: dict) -> None:
    """说不清从哪读出来的东西不该存在 —— 约束在库里，不在服务层。"""
    async with privileged_worker_session() as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "insert into knowledge_items (workspace_id, kind, body) "
                    "values (:ws, 'OPINION', '无源之谈')"
                ),
                {"ws": workspace["id"]},
            )
            await session.flush()
        await session.rollback()


async def test_content_atom_without_version_is_rejected(
    client: AsyncClient, workspace: dict
) -> None:
    """有来源却没版本号：改一次稿，引文就再也机检不了。"""
    content = await _create_content(client, workspace["id"])
    async with privileged_worker_session() as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "insert into knowledge_items "
                    "(workspace_id, source_asset_id, kind, body) "
                    "values (:ws, :content, 'OPINION', '没有版本号')"
                ),
                {"ws": workspace["id"], "content": content["id"]},
            )
            await session.flush()
        await session.rollback()


async def test_content_atom_is_searchable(
    client: AsyncClient, workspace: dict, session: AsyncSession
) -> None:
    """检索不能把内容原子静默丢掉。

    这是 INNER JOIN 的经典失败模式：SQL 不报错，结果里少几行，没人发现。
    ``filename`` 回退到内容标题，前端才有东西可显示。
    """
    content = await _create_content(client, workspace["id"])
    atom_id = await _seed_content_atom(workspace["id"], content["id"])
    chunk_id = await _add_chunk(
        workspace["id"], atom_id, "签字是免责盾牌，不是技术判断。", _vec(1)
    )

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace["id"]),
        query="签字",
        vector=_vec(1),
    )

    hit = next((item for item in hits if item.chunk_id == chunk_id), None)
    assert hit is not None, "内容原子被检索 SQL 丢掉了"
    assert hit.asset_id is None
    assert hit.source_asset_id == UUID(content["id"])
    assert hit.filename == content["title"]



async def test_atom_with_two_sources_is_rejected(
    client: AsyncClient, workspace: dict
) -> None:
    """同时挂资料和内容也不行：检索取文件名、版本号指内容，来源会自相矛盾。"""
    content = await _create_content(client, workspace["id"])
    async with privileged_worker_session() as session:
        asset_id = await session.scalar(
            text(
                "insert into knowledge_assets "
                "(workspace_id, filename, mime, size_bytes, sha256, storage_key, status) "
                "values (:ws, :name, 'text/markdown', 100, :sha, :key, 'READY') returning id"
            ),
            {
                "ws": workspace["id"],
                "name": f"{uuid4()}.md",
                "sha": uuid4().hex,
                "key": f"test/{uuid4()}.md",
            },
        )
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "insert into knowledge_items "
                    "(workspace_id, asset_id, source_asset_id, source_version_number, "
                    " kind, body) "
                    "values (:ws, :asset, :content, 1, 'OPINION', '两个出处')"
                ),
                {
                    "ws": workspace["id"],
                    "asset": asset_id,
                    "content": content["id"],
                },
            )
            await session.flush()
        await session.rollback()
