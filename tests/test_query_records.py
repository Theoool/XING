"""查询台账：意图归一化、三处埋点、以及那条最贵的不变式。

这里只有一条不能退让的断言：

    ``hits`` 必须等于实际喂给模型的那批分块。

如果记的和用的不一致，将来开启复用就会把用户带到一段从未被验证过的上下文上 ——
这种错误**不会报错，只会悄悄答错**。所以 ``test_ask_hits_match_citations``
逐条比对 chunk_id、rank、source_id 三个字段，而不是只比条数。

读库走 ``WorkerSession``（BYPASSRLS）：用例断言的是「写了什么」，租户隔离
由 ``test_records_are_isolated_per_workspace`` 单独覆盖。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.dev_identity import ensure_dev_identity
from xing.db.session import SessionLocal, bind_rls
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.llm.embedding import get_embedder
from xing.services.query_record_service import (
    classify_intent,
    intent_hash,
    normalize_intent,
)

API = "/api/v1"
DIM = 1024


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"qr-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        # query_records.workspace_id 是 ON DELETE CASCADE，删工作区就一并清掉
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _rows(workspace_id: str) -> list[dict]:
    async with privileged_worker_session() as session:
        result = await session.execute(
            text(
                "select id, origin_type, origin_id, actor_id, intent_kind, intent_text, "
                "       intent_norm, intent_hash, scope, plan, hits, hit_count, snapshot, "
                "       outcome, reuse_of, latency_ms "
                "  from query_records where workspace_id = :ws order by created_at"
            ),
            {"ws": workspace_id},
        )
        return [dict(row._mapping) for row in result]


async def _import_asset(client: AsyncClient, workspace_id: str) -> str:
    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={
            "title": "内容资产的核心",
            "text": (
                "内容资产的核心不是生成，而是判断。"
                "判断需要三个东西：我是谁、我凭什么说、别人在怎么说。"
                "没有这三样，生成越快，废话越多。"
            )
            * 20,
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
            "source_type": "PASTE",
        },
    )
    assert imported.status_code == 201, imported.text
    return imported.json()["asset"]["id"]


async def _seed_hit(workspace_id: str, query: str, content: str) -> tuple[UUID, UUID]:
    """插一个命中查询的分块。

    向量直接用 stub provider 对 ``query`` 算出来的那个 —— stub 的向量是文本哈希，
    同一串永远同一个向量，所以这次查询的 VEC 臂距离必然是 0，命中是确定的，
    不靠运气。
    """
    response = await get_embedder().embed(
        model=settings.embedding_model, texts=[query], dimensions=settings.embedding_dim
    )
    vector = "[" + ",".join(map(str, response.vectors[0])) + "]"

    async with privileged_worker_session() as session:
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
                "insert into knowledge_items (workspace_id, asset_id, kind, body) "
                "values (:ws, :asset, 'KNOWLEDGE', :body) returning id"
            ),
            {"ws": workspace_id, "asset": asset_id, "body": content},
        )
        chunk_id = await session.scalar(
            text(
                "insert into knowledge_chunks "
                "(workspace_id, item_id, asset_id, seq, content, content_tokens, "
                " token_count, embedding) "
                "values (:ws, :item, :asset, 0, :content, :content, :n, CAST(:vec AS vector)) "
                "returning id"
            ),
            {
                "ws": workspace_id,
                "item": item_id,
                "asset": asset_id,
                "content": content,
                "n": len(content),
                "vec": vector,
            },
        )
        await session.commit()
    return item_id, chunk_id


# ---------------------------------------------------------------- 意图层


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("A 和 B 的区别是什么", "COMPARE"),
        ("把这两版对比一下", "COMPARE"),
        ("我写过的定价观点帮我总结一下", "SYNTHESIZE"),
        ("梳理一下我的立场", "SYNTHESIZE"),
        ("我有没有写过反对这个的", "VERIFY"),
        ("这个数据是否属实", "VERIFY"),
        ("写一段开头", "DRAFT_INPUT"),
        ("把这段改成帖子", "DRAFT_INPUT"),
        ("上次那个案例叫什么", "LOOKUP"),
    ],
)
def test_classify_intent(text: str, expected: str) -> None:
    assert classify_intent(text) == expected


def test_compare_wins_over_synthesize() -> None:
    """规则顺序即优先级：「对比之后总结」是在比，不是在总结。

    分类判错的成本很低，但排序错了会让 COMPARE 这个桶永远空着 ——
    统计上看起来「没人做对比」，实际是都被算进了 SYNTHESIZE。
    """
    assert classify_intent("帮我对比一下这两版，然后总结") == "COMPARE"


def test_normalize_strips_politeness_and_tail() -> None:
    # 前缀与句末被剥掉，动词保留 —— 归一化不删词，删词会制造错误合并。
    assert normalize_intent("请帮我总结一下这个项目的定价策略？") == "总结这个项目的定价策略"


def test_normalize_folds_verbs() -> None:
    # 「咋」先折成「怎么」，「怎么写」再折成「如何写」—— 单遍之内走完，
    # 否则对结果再跑一次会继续变，归一化就不幂等了。
    assert normalize_intent("这个东西咋写") == "这个东西如何写"
    assert normalize_intent("怎么写开头") == "如何写开头"


def test_normalize_converts_fullwidth() -> None:
    assert normalize_intent("ＡＢＣ　定价") == "ABC 定价"


def test_normalize_does_not_reorder() -> None:
    """不排序、不删词：中文语序承载语义。

    「猫追狗」和「狗追猫」排序后会合并成一条，那是最危险的一类错误 ——
    看起来省了一次检索，实际答非所问。
    """
    assert normalize_intent("猫追狗") != normalize_intent("狗追猫")
    assert normalize_intent("猫追狗") == "猫追狗"


@pytest.mark.parametrize(
    "text",
    [
        "请帮我把这个总结一下吗？",
        "  我 有没有  写过  ",
        "ＡＢＣ 的 定价 ？",
        "咋写",
        "",
    ],
)
def test_normalize_is_idempotent(text: str) -> None:
    once = normalize_intent(text)
    assert normalize_intent(once) == once


def test_intent_hash_is_stable_text() -> None:
    first = intent_hash("定价怎么写才不像广告")
    assert first == intent_hash("定价怎么写才不像广告")
    assert len(first) == 64
    assert first != intent_hash("定价内容怎么避免像广告")


# ---------------------------------------------------------------- 埋点


async def test_search_writes_one_record_with_hits(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    query = "缓存失效判据"
    content = "缓存失效判据决定复用是否正确，命中率不是核心指标。"
    item_id, chunk_id = await _seed_hit(workspace_id, query, content)

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/knowledge/search", params={"q": query}
    )
    assert response.status_code == 200, response.text
    hits = response.json()
    assert hits, "种下去的分块应当被检索到"

    rows = await _rows(workspace_id)
    assert len(rows) == 1, "一次检索只该留一行台账"

    row = rows[0]
    assert row["origin_type"] == "SEARCH"
    assert row["origin_id"] is None
    assert row["intent_text"] == query
    assert row["intent_kind"] == "LOOKUP"
    assert row["outcome"] == "HIT"
    assert row["hit_count"] == len(hits)
    # 记下来的必须就是返回给用户的那批分块
    assert [hit["chunk_id"] for hit in row["hits"]] == [str(hit["chunk_id"]) for hit in hits]
    assert [hit["rank"] for hit in row["hits"]] == list(range(1, len(hits) + 1))
    assert {hit["source_type"] for hit in row["hits"]} == {"KNOWLEDGE"}
    assert row["hits"][0]["source_id"] == str(item_id)
    assert row["hits"][0]["chunk_id"] == str(chunk_id)


async def test_search_records_snapshot(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    await client.get(f"{API}/workspaces/{workspace_id}/knowledge/search", params={"q": "随便"})

    row = (await _rows(workspace_id))[0]
    snapshot = row["snapshot"]
    # 五个内容的键 + 两个知识的键：只盯 contents 会在知识库变化时给出假命中
    assert set(snapshot) == {
        "max_updated_at",
        "chunk_count",
        "archived_count",
        "deleted_count",
        "scope_hash",
        "knowledge_max_updated_at",
        "knowledge_chunk_count",
    }
    assert row["scope"]["type"] == "WORKSPACE"
    assert len(snapshot["scope_hash"]) == 64


async def test_empty_result_records_empty_outcome(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    response = await client.get(
        f"{API}/workspaces/{workspace_id}/knowledge/search", params={"q": "完全没有的东西"}
    )
    assert response.status_code == 200
    assert response.json() == []

    row = (await _rows(workspace_id))[0]
    assert row["outcome"] == "EMPTY"
    assert row["hits"] == []
    assert row["hit_count"] == 0


async def test_ask_hits_match_citations(client: AsyncClient, workspace: dict) -> None:
    """那条不能退让的不变式：记的和用的必须是同一批。"""
    workspace_id = workspace["id"]
    asset_id = await _import_asset(client, workspace_id)

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"title": "问内容", "scope_type": "WORKSPACE"},
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]

    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages",
        json={"content": "内容资产的核心是什么？"},
    )
    assert sent.status_code == 200, sent.text
    citations = sent.json()["assistant_message"]["metadata"]["citations"]
    assert citations, "RAG 回答必须有引用"

    rows = await _rows(workspace_id)
    assert len(rows) == 1, "一次提问只该留一行台账"

    row = rows[0]
    assert row["origin_type"] == "ASK"
    assert row["origin_id"] == UUID(conversation_id)
    assert row["outcome"] == "HIT"
    assert row["intent_kind"] == "LOOKUP"
    assert row["plan"]["cross_source_fusion"] is True
    assert row["scope"] == {"type": "WORKSPACE", "ids": []}

    # 三个字段逐条对齐，不是只比条数
    assert [hit["chunk_id"] for hit in row["hits"]] == [str(c["chunk_id"]) for c in citations]
    assert [hit["rank"] for hit in row["hits"]] == [c["n"] for c in citations]
    assert [hit["source_id"] for hit in row["hits"]] == [c["source_id"] for c in citations]
    assert row["hits"][0]["source_id"] == asset_id
    assert row["latency_ms"] >= 0


async def test_ask_asset_scope_records_scope_id(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    asset_id = await _import_asset(client, workspace_id)

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"title": "问单篇", "scope_type": "ASSET", "scope_id": asset_id},
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]

    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages",
        json={"content": "这篇讲了什么"},
    )
    assert sent.status_code == 200, sent.text

    row = (await _rows(workspace_id))[0]
    assert row["scope"] == {"type": "ASSET", "ids": [asset_id]}
    # 单篇范围只有一路内容检索，没有跨源融合
    assert row["plan"]["cross_source_fusion"] is False


async def test_save_answer_marks_outcome_saved(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    await _import_asset(client, workspace_id)

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"title": "存成资产", "scope_type": "WORKSPACE"},
    )
    conversation_id = created.json()["id"]
    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages",
        json={"content": "内容资产的核心是什么？"},
    )
    assistant = sent.json()["assistant_message"]
    assert (await _rows(workspace_id))[0]["outcome"] == "HIT"

    saved = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages/"
        f"{assistant['id']}/save-as-asset"
    )
    assert saved.status_code == 201, saved.text

    row = (await _rows(workspace_id))[0]
    assert row["outcome"] == "SAVED_AS_ASSET"
    assert row["reuse_of"] is None


async def test_records_are_isolated_per_workspace(
    client: AsyncClient, workspace: dict
) -> None:
    """RLS：另一个工作区读不到这一行的台账。"""
    workspace_id = workspace["id"]
    await client.get(f"{API}/workspaces/{workspace_id}/knowledge/search", params={"q": "定价"})

    other = await client.post(f"{API}/workspaces", json={"name": f"qr-other-{uuid4()}"})
    other_id = other.json()["id"]
    identity = await ensure_dev_identity()
    assert identity is not None

    try:
        async with SessionLocal() as session:
            await bind_rls(session, user_id=identity.user_id, workspace_id=other_id)
            leaked = await session.scalar(
                text("select count(*) from query_records where workspace_id = :ws"),
                {"ws": workspace_id},
            )
        assert leaked == 0, "跨租户读到了别人的查询台账"
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": other_id})
        await admin.dispose()


async def test_reuse_of_requires_reused_outcome(workspace: dict) -> None:
    """``reuse_of`` 与 ``outcome='REUSED'`` 必须同时成立。

    只写 ``reuse_of`` 的话，统计会把一条新查询算成复用，复用率从此不可信 ——
    所以这条约束放在库里，不放应用层。
    """
    workspace_id = workspace["id"]
    identity = await ensure_dev_identity()
    assert identity is not None

    # 用应用角色 + RLS 上下文写：worker 只有 SELECT（后台不该写台账），
    # 而这条约束本来就该对「真正的写入方」生效。
    async with SessionLocal() as session:
        await bind_rls(session, user_id=identity.user_id, workspace_id=workspace_id)
        first = await session.scalar(
            text(
                "insert into query_records "
                "(workspace_id, origin_type, intent_kind, intent_text, intent_norm, "
                " intent_hash, outcome) "
                "values (:ws, 'SEARCH', 'LOOKUP', '一', '一', 'h1', 'EMPTY') returning id"
            ),
            {"ws": workspace_id},
        )
        await session.commit()

        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "insert into query_records "
                    "(workspace_id, origin_type, intent_kind, intent_text, intent_norm, "
                    " intent_hash, outcome, reuse_of) "
                    "values (:ws, 'SEARCH', 'LOOKUP', '二', '二', 'h2', 'HIT', :reuse)"
                ),
                {"ws": workspace_id, "reuse": first},
            )
        await session.rollback()


async def test_invalid_intent_kind_rejected(workspace: dict) -> None:
    workspace_id = workspace["id"]
    identity = await ensure_dev_identity()
    assert identity is not None

    async with SessionLocal() as session:
        await bind_rls(session, user_id=identity.user_id, workspace_id=workspace_id)
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "insert into query_records "
                    "(workspace_id, origin_type, intent_kind, intent_text, intent_norm, "
                    " intent_hash, outcome) "
                    "values (:ws, 'SEARCH', 'GUESS', 'x', 'x', 'h', 'HIT')"
                ),
                {"ws": workspace_id},
            )
        await session.rollback()
