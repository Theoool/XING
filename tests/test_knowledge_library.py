"""K3 分区与 K4 记账的落库行为。

这里刻意走 SQL 直插而不是 API：要控制的是「库里这一列到底是什么」，
不是「接口能不能改它」。接口那一段由 ``test_api_knowledge.py`` 覆盖。

读用 worker 连接（BYPASSRLS）：断言的是数据形状。租户收口由
``test_rls_context.py`` 负责；新表也建了同名 policy（迁移内），但不在这里重复测。
"""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.knowledge import usage
from xing.knowledge.tokenize import tsv_source
from xing.retrieval.service import search_by_vector
from xing.worker import queue, runner

API = "/api/v1"
DIM = 1024


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    """worker 连接池跨事件循环复用会在 close 阶段炸 loop closed。"""
    yield
    await dispose_worker()


@pytest.fixture
async def session(workspace: dict) -> AsyncSession:
    # 让 session 在 workspace 清理前先提交/关闭。
    async with privileged_worker_session() as instance:
        yield instance


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"lib-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from xing.core.config import settings

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


def _vec(*components: float) -> list[float]:
    vector = [0.0] * DIM
    for index, value in enumerate(components):
        vector[index] = value
    return vector


async def _seed_item(
    session: AsyncSession,
    workspace_id: str,
    *,
    body: str = "定价不是成本加成。",
    content: str | None = None,
    kind: str = "KNOWLEDGE",
    library: str | None = None,
    granularity: str | None = None,
    source_grade: str | None = None,
    evidence_quote: str | None = None,
    vector: list[float] | None = None,
) -> UUID:
    """一个资产 + 一个条目 +（可选）一个切片。"""
    asset_id = await session.scalar(
        text(
            "insert into knowledge_assets "
            "(workspace_id, filename, mime, size_bytes, sha256, storage_key, status) "
            "values (:ws, :name, 'text/markdown', 100, :sha, :key, 'READY') returning id"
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
            "(workspace_id, asset_id, kind, body, library, granularity, source_grade, "
            " evidence_quote) "
            "values (:ws, :asset, :kind, :body, coalesce(:library, 'MATERIAL'), "
            "        coalesce(:granularity, 'ATOM'), :grade, :quote) returning id"
        ),
        {
            "ws": workspace_id,
            "asset": asset_id,
            "kind": kind,
            "body": body,
            "library": library,
            "granularity": granularity,
            "grade": source_grade,
            "quote": evidence_quote,
        },
    )
    if vector is not None:
        chunk = content if content is not None else body
        await session.execute(
            text(
                "insert into knowledge_chunks "
                "(workspace_id, item_id, asset_id, seq, content, content_tokens, "
                " token_count, embedding) "
                "values (:ws, :item, :asset, 0, :content, :tokens, :tokens_n, "
                "        CAST(:vec AS vector))"
            ),
            {
                "ws": workspace_id,
                "item": item_id,
                "asset": asset_id,
                "content": chunk,
                "tokens": tsv_source(chunk),
                "tokens_n": len(chunk),
                "vec": "[" + ",".join(map(str, vector)) + "]",
            },
        )
    await session.commit()
    return item_id


# --- source_rank：可信度是可排序的数值，不是字符串 ---------------------------


async def test_source_rank_is_generated_from_grade(
    session: AsyncSession, workspace: dict
) -> None:
    """一手 = 1、传闻 = 5。生成列保证 ``source_grade`` 与排序值永不漂移。"""
    workspace_id = workspace["id"]
    grades = ["PRIMARY", "AUTHORITY", "MEDIA", "EXPERIENCE", "RUMOR"]
    ids = [
        await _seed_item(session, workspace_id, source_grade=grade, body=f"{grade} 的来源")
        for grade in grades
    ]

    rows = (
        await session.execute(
            text(
                "select id, source_rank from knowledge_items "
                "where id = any(:ids) order by source_rank"
            ),
            {"ids": ids},
        )
    ).all()

    assert [row.source_rank for row in rows] == [1, 2, 3, 4, 5]
    assert [row.id for row in rows] == ids

    # 没有等级就是 NULL，不是 0。0 会让「不过滤」和「只要最差来源」撞在一起。
    unknown = await _seed_item(session, workspace_id, body="没有来源等级")
    assert (
        await session.scalar(
            text("select source_rank from knowledge_items where id = :id"), {"id": unknown}
        )
        is None
    )


async def test_max_rank_filter_keeps_primary_sources(
    session: AsyncSession, workspace: dict
) -> None:
    """``max_rank=3`` 必须留下 PRIMARY。

    这是 v1 文档里那个 bug 的回归测试：若按 ``source_grade <= 'MEDIA'`` 的
    字典序过滤，``PRIMARY`` 排在 ``MEDIA`` 之后会被整段排除 —— 最可信的来源
    永远搜不到，而且不报错。
    """
    workspace_id = workspace["id"]
    primary = await _seed_item(
        session,
        workspace_id,
        source_grade="PRIMARY",
        body="一手访谈：用户比较的是不买会怎样。",
        content="一手访谈：用户比较的是不买会怎样。",
        vector=_vec(1),
    )
    authority = await _seed_item(
        session,
        workspace_id,
        source_grade="AUTHORITY",
        body="行业报告：定价与替代品强相关。",
        content="行业报告：定价与替代品强相关。",
        vector=_vec(0.9, 0.1),
    )
    rumor = await _seed_item(
        session,
        workspace_id,
        source_grade="RUMOR",
        body="群里说定价要涨。",
        content="群里说定价要涨。",
        vector=_vec(0.8, 0.2),
    )

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=10,
        max_rank=3,
    )

    found = {hit.item_id for hit in hits}
    assert primary in found
    assert authority in found
    assert rumor not in found

    # 接线也在这里验：检索真的把 RETRIEVED 落了账，且落的是过滤后的两条。
    # 只测 usage.record 而不断言「检索调用它」，记账表会永远空着而用例全绿。
    recorded = (
        await session.execute(
            text(
                "select item_id from knowledge_usage_daily "
                "where workspace_id = :ws and stage = 'RETRIEVED' order by item_id"
            ),
            {"ws": workspace_id},
        )
    ).scalars().all()
    assert set(recorded) == {primary, authority}


async def test_library_filter_keeps_only_that_shelf(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    opinion = await _seed_item(
        session,
        workspace_id,
        library="OPINION",
        body="我认为定价不是成本加成。",
        content="我认为定价不是成本加成。",
        vector=_vec(1),
    )
    material = await _seed_item(
        session,
        workspace_id,
        library="MATERIAL",
        body="定价资料：一份成本表。",
        content="定价资料：一份成本表。",
        vector=_vec(0.9, 0.1),
    )

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=10,
        libraries=["OPINION"],
    )

    assert {hit.item_id for hit in hits} == {opinion}
    assert material not in {hit.item_id for hit in hits}


# --- 分区约束 ---------------------------------------------------------------


async def test_library_defaults_to_material_and_rejects_unknown(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    default_id = await _seed_item(session, workspace_id, body="默认分区")
    assert (
        await session.scalar(
            text("select library from knowledge_items where id = :id"), {"id": default_id}
        )
        == "MATERIAL"
    )

    with pytest.raises(IntegrityError):
        await _seed_item(session, workspace_id, library="SCRAPBOOK")
    await session.rollback()


async def test_granularity_rejects_unknown(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    with pytest.raises(IntegrityError):
        await _seed_item(session, workspace_id, granularity="CHAPTER")
    await session.rollback()


# --- K4 记账 ----------------------------------------------------------------


async def test_usage_accumulates_per_stage_and_dedupes(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    item_id = await _seed_item(session, workspace_id, body="被反复用到的素材")

    assert await usage.record(
        session, workspace_id=UUID(workspace_id), item_ids=[item_id], stage="RETRIEVED"
    )
    await session.commit()
    await usage.record(
        session,
        workspace_id=UUID(workspace_id),
        item_ids=[item_id, item_id, item_id],
        stage="RETRIEVED",
    )
    await session.commit()

    # 同一档一天累加；同一次调用里重复传入只算一次 —— 一条长文切 20 片
    # 不该比切 2 片看起来更受欢迎。
    hits = await session.scalar(
        text(
            "select hits from knowledge_usage_daily "
            "where workspace_id = :ws and item_id = :item and stage = 'RETRIEVED' and day = :day"
        ),
        {"ws": workspace_id, "item": item_id, "day": usage._today()},
    )
    assert hits == 2

    await usage.record(
        session, workspace_id=UUID(workspace_id), item_ids=[item_id], stage="INJECTED"
    )
    await session.commit()
    stages = (
        await session.execute(
            text(
                "select stage, hits from knowledge_usage_daily "
                "where workspace_id = :ws and item_id = :item order by stage"
            ),
            {"ws": workspace_id, "item": item_id},
        )
    ).all()
    assert [(row.stage, row.hits) for row in stages] == [("INJECTED", 1), ("RETRIEVED", 2)]


async def test_usage_rejects_unknown_stage() -> None:
    with pytest.raises(ValueError):
        await usage.record(
            None,  # type: ignore[arg-type] - 参数校验发生在触库之前
            workspace_id=uuid4(),
            item_ids=[uuid4()],
            stage="VIEWED",
        )


async def test_cited_needs_a_real_substring(session: AsyncSession, workspace: dict) -> None:
    """三档里唯一能便宜地做到准确的一档：照抄才算引用。

    完全改写的转述不算 —— 宁可漏记，不可错记。分子虚高会让一堆没被用过的
    素材看起来像主力。
    """
    workspace_id = workspace["id"]
    quote = "用户在比较的时候比的不是你的成本而是不买你会怎样"
    quoted = await _seed_item(session, workspace_id, body=quote, evidence_quote=quote)
    short = await _seed_item(session, workspace_id, body="这很关键", evidence_quote="这很关键")
    imported_text = "定价要看不买会怎样，而不是成本结构。这句话决定了整个报价体系。"
    imported = await _seed_item(session, workspace_id, body=imported_text)

    body = (
        "## 定价\n\n"
        f"{quote}。这句话决定了整个报价体系。\n\n"
        "这很关键。\n\n"
        f"{imported_text}\n"
    )
    cited = await usage.cited_item_ids(
        session,
        item_ids=[quoted, short, imported],
        body=body,
        snippets=[(imported, imported_text)],
    )

    assert quoted in cited
    # 六个字的句子在任何稿子里撞上都可能是巧合。
    assert short not in cited
    # 没有 evidence_quote 的导入资料用切片开头兜底匹配。
    assert imported in cited

    paraphrased = await usage.cited_item_ids(
        session,
        item_ids=[quoted],
        body="用户买的不是产品，是不买之后的麻烦。",
    )
    assert paraphrased == []


# --- 标签：受控词表，不新建自由标签 -----------------------------------------


async def test_item_tag_is_unique_per_item_and_tag(
    session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    item_id = await _seed_item(session, workspace_id, body="带标签的素材")
    # 标签表只有应用角色能写（worker 拿到的是读权限之外的有限授权），
    # 所以这一条走应用连接 + 显式 RLS 上下文，而不是测试常用的 worker 连接。
    from xing.core.dev_identity import ensure_dev_identity
    from xing.db.session import SessionLocal, bind_rls

    identity = await ensure_dev_identity()
    assert identity is not None
    async with SessionLocal() as app_session:
        await bind_rls(
            app_session, user_id=identity.user_id, workspace_id=workspace_id
        )
        tag_id = await app_session.scalar(
            text(
                "insert into content_tags (workspace_id, dimension, name) "
                "values (:ws, 'TOPIC', :name) returning id"
            ),
            {"ws": workspace_id, "name": f"定价-{uuid4().hex[:8]}"},
        )
        await app_session.commit()
    await session.execute(
        text(
            "insert into knowledge_item_tags (workspace_id, item_id, tag_id) "
            "values (:ws, :item, :tag)"
        ),
        {"ws": workspace_id, "item": item_id, "tag": tag_id},
    )
    await session.commit()

    with pytest.raises(IntegrityError):
        await session.execute(
            text(
                "insert into knowledge_item_tags (workspace_id, item_id, tag_id) "
                "values (:ws, :item, :tag)"
            ),
            {"ws": workspace_id, "item": item_id, "tag": tag_id},
        )
    await session.rollback()


# --- 导入的一份文档不是一个原子 ---------------------------------------------


async def _upload(client: AsyncClient, workspace_id: str, data: bytes, filename: str) -> dict:
    presign = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/presign",
        json={"filename": filename, "size_bytes": len(data), "mime": "text/markdown"},
    )
    assert presign.status_code == 201, presign.text
    ticket = presign.json()
    async with httpx.AsyncClient(timeout=30) as direct:
        put = await direct.put(ticket["upload_url"], content=data, headers=ticket["headers"])
    assert put.status_code == 200, put.text
    commit = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/{ticket['asset_id']}/commit"
    )
    assert commit.status_code == 200, commit.text
    return commit.json()


async def _drain(workspace_id: str, max_tasks: int = 10) -> None:
    for _ in range(max_tasks):
        async with privileged_worker_session() as session:
            task = await queue.claim_one(
                session, worker_id="lib-test", workspace_id=workspace_id
            )
            await session.commit()
        if task is None:
            return
        outcome = await runner.run_task(task.id, worker_id="lib-test")
        assert outcome.status in {"SUCCEEDED", "SKIPPED"}, outcome


async def test_imported_document_is_marked_document_not_atom(
    client: AsyncClient, workspace: dict
) -> None:
    """整份 PDF 落一条 ``DOCUMENT`` 且进 INBOX。

    不标 granularity，按「原子」算调用率时这一行会被当成一条素材：分母
    多算一条、分子几乎不可能命中，指标会随导入量增大而系统性变差。
    """
    workspace_id = workspace["id"]
    text_body = "第一段：定价不是成本加成。\n\n第二段：用户比的是不买会怎样。\n"
    await _upload(client, workspace_id, text_body.encode(), "pricing.md")
    await _drain(workspace_id)

    deadline = asyncio.get_running_loop().time() + 15
    while True:
        rows = (await client.get(f"{API}/workspaces/{workspace_id}/knowledge/items")).json()
        if rows:
            break
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("解析没有在 15s 内产出条目")
        await asyncio.sleep(0.5)

    item = rows[0]
    assert item["granularity"] == "DOCUMENT"
    assert item["library"] == "INBOX"
