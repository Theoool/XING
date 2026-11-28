"""混合检索与上下文预算。

这里不走上传链路：用例要精确控制「哪一块离查询向量近、哪一块含查询词」，
而 stub provider 的向量是文本哈希，没有语义 —— 靠它构造三种 ``hit_path``
等于靠运气。所以直接写库，向量自己给。

代价是这些用例绕过了解析与切块，只测检索本身。切片是否正确由
``test_api_knowledge.py`` 负责，两边不重叠。

读也用 worker 连接（BYPASSRLS）：用例断言的是 SQL 与融合逻辑，租户隔离由
``test_rls_context.py`` 负责。HTTP 那一条用例走的是真实 app 连接，覆盖权限路径。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from xing.context import builder
from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.db.worker import dispose as dispose_worker
from xing.knowledge.tokenize import tsv_source
from xing.main import app
from xing.retrieval import fusion
from xing.retrieval.service import search_by_vector

API = "/api/v1"
DIM = 1024


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def session() -> AsyncSession:
    async with WorkerSession() as instance:
        yield instance


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"ret-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


def _vec(*components: float, dim: int = DIM) -> list[float]:
    """前几维给值的向量。余弦距离只取决于方向，不需要归一化。

    ``_vec(1)`` 与查询同向 → 距离 0；``_vec(0.8, 0.6)`` → 距离 0.2；
    ``_vec(0, 1)`` → 距离 1。三个互不相同的距离让「名次」是确定的，
    否则并列就得靠 id 兜底，断言会变成在测 PG 的排序细节。
    """
    vector = [0.0] * dim
    for index, value in enumerate(components):
        vector[index] = value
    return vector


async def _seed(
    workspace_id: str,
    chunks: list[tuple[str, list[float]]],
    *,
    kind: str = "KNOWLEDGE",
) -> list[UUID]:
    """插一个资产 + 一个条目 + 若干切片，返回切片 id（顺序与入参一致）。"""
    async with WorkerSession() as session:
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
                "values (:ws, :asset, :kind, :body) returning id"
            ),
            {
                "ws": workspace_id,
                "asset": asset_id,
                "kind": kind,
                "body": "\n\n".join(content for content, _ in chunks),
            },
        )
        ids: list[UUID] = []
        for seq, (content, vector) in enumerate(chunks):
            chunk_id = await session.scalar(
                text(
                    "insert into knowledge_chunks "
                    "(workspace_id, item_id, asset_id, seq, content, content_tokens, "
                    " token_count, embedding) "
                    "values (:ws, :item, :asset, :seq, :content, :tokens, :tokens_n, "
                    "        CAST(:vec AS vector)) returning id"
                ),
                {
                    "ws": workspace_id,
                    "item": item_id,
                    "asset": asset_id,
                    "seq": seq,
                    "content": content,
                    "tokens": tsv_source(content),
                    "tokens_n": len(content),
                    "vec": "[" + ",".join(map(str, vector)) + "]",
                },
            )
            ids.append(chunk_id)
        await session.commit()
    return ids


async def test_pure_semantic_hit_survives_without_keyword_match(
    session: AsyncSession, workspace: dict
) -> None:
    """语义命中但正文里没有查询词 —— 向量臂单独救回来。

    这是 hybrid 存在的第一半理由：用户搜「报价」，文档里写的是「不买你会怎样」，
    一个字都不重合，只有向量能连上。
    """
    workspace_id = workspace["id"]
    semantic_id = (
        await _seed(workspace_id, [("这句话讨论的是报价该看什么，而不是成本结构。", _vec(1))])
    )[0]

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=5,
    )

    assert [hit.chunk_id for hit in hits] == [semantic_id]
    assert hits[0].hit_path == "VEC"


async def test_pure_keyword_hit_survives_outside_the_vector_pool(
    session: AsyncSession, workspace: dict
) -> None:
    """用词命中但向量排不进候选池 —— 全文臂单独救回来。

    这是第二半理由，也说明 ``hit_path`` 什么时候才会出现 ``FTS``：只有当库里的
    切片多于向量臂的候选池（40）时，「纯关键词命中」才存在。库里只有两三条时，
    向量臂会把它们全部收进候选，于是每条都是 BOTH —— 那是数据量的事实，
    不是融合写错了。
    """
    workspace_id = workspace["id"]
    # 40 条与查询同向的无关材料把候选池占满，关键词那条距离最远、排在第 41 位。
    chunks = [(f"第{index}段与查询无关的材料。", _vec(1, index * 1e-6)) for index in range(40)]
    chunks.append(("定价不是成本加成，用户在比较的时候看的是不买会怎样。", _vec(0, 1)))
    ids = await _seed(workspace_id, chunks)
    keyword_id = ids[-1]

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=5,
    )

    by_id = {hit.chunk_id: hit for hit in hits}
    keyword = by_id[keyword_id]
    assert keyword.hit_path == "FTS"
    # FTS 第 1 名与 VEC 第 1 名同分（都是 1/61），并列时由 id 兜底。
    # 这里只断言「它在结果里、路径对、分数对」，不断言它一定排第一 ——
    # 两臂等权就不该期待某一路独占榜首。
    assert keyword.score == pytest.approx(1 / (fusion.RRF_K + 1), rel=1e-6)
    assert set(by_id) - {keyword_id} == {hit.chunk_id for hit in hits if hit.hit_path == "VEC"}
    assert len(hits) == 5


async def test_both_paths_fuse_and_outrank_single_path(
    session: AsyncSession, workspace: dict
) -> None:
    """两路都命中的块必须排在只有一路的上面 —— 这是 RRF 的核心断言。

    如果 SQL 里某一臂漏了 ``UNION ALL``（写成 ``UNION`` 会去重掉同一个 id 的
    两行），分数会塌成单路，这条用例就会失败。
    """
    workspace_id = workspace["id"]
    both_id, vec_only_id = await _seed(
        workspace_id,
        [
            ("定价不是成本加成。", _vec(1)),
            ("完全不提那两个字的另一段材料。", _vec(0, 1)),
        ],
    )

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=5,
    )

    assert [hit.chunk_id for hit in hits][:2] == [both_id, vec_only_id]
    assert hits[0].hit_path == "BOTH"
    assert hits[1].hit_path == "VEC"
    # 两路都中 = 1/61 + 1/61；单路在向量臂排第 2，所以是 1/62。
    assert hits[0].score == pytest.approx(2 / (fusion.RRF_K + 1), rel=1e-6)
    assert hits[1].score == pytest.approx(1 / (fusion.RRF_K + 2), rel=1e-6)


async def test_sql_scores_match_the_python_reference(
    session: AsyncSession, workspace: dict
) -> None:
    """SQL 与 ``fusion.fuse`` 必须算出逐条相等的分数。

    生产走 SQL，``fusion.py`` 只是它的规格说明 —— 但两份实现只有在被对拍时
    才互为验证。这条用例拦的是「k 改了但只改一处」「某臂排序方向写反」这类
    只有比数才能发现的问题。
    """
    workspace_id = workspace["id"]
    ids = await _seed(
        workspace_id,
        [
            ("定价不是成本加成。", _vec(1)),
            ("报价该看的是替代方案。", _vec(0.8, 0.6)),
            ("成本结构决定下限。", _vec(0, 1)),
        ],
    )

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=5,
    )

    # 距离 0 / 0.2 / 1 → 名次 1/2/3；FTS 只有第一条含「定价」。
    expected = {
        item.id: item for item in fusion.fuse({"VEC": [ids[0], ids[1], ids[2]], "FTS": [ids[0]]})
    }

    assert set(expected) == {hit.chunk_id for hit in hits}
    for hit in hits:
        assert hit.score == pytest.approx(expected[hit.chunk_id].score, rel=1e-9)
        assert hit.hit_path == expected[hit.chunk_id].hit_path


async def test_kinds_filter_excludes_other_item_types(
    session: AsyncSession, workspace: dict
) -> None:
    """类型过滤要真的缩小候选，而不是在结果里挑。"""
    workspace_id = workspace["id"]
    knowledge_id = (await _seed(workspace_id, [("定价不是成本加成。", _vec(1))]))[0]
    await _seed(workspace_id, [("定价不是成本加成。", _vec(1))], kind="OPINION")

    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=5,
        kinds=["KNOWLEDGE"],
    )
    assert [hit.chunk_id for hit in hits] == [knowledge_id]


async def test_min_score_filters_weak_matches(session: AsyncSession, workspace: dict) -> None:
    """单路命中的分数低于两路，阈值要能把它们分开。"""
    workspace_id = workspace["id"]
    await _seed(
        workspace_id,
        [
            ("定价不是成本加成。", _vec(1)),
            ("报价该看的是替代方案。", _vec(0.8, 0.6)),
        ],
    )

    all_hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=5,
    )
    assert len(all_hits) == 2

    strict = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        vector=_vec(1),
        k=5,
        # 只留两路都命中的那条（约 0.0328），单路约 0.0164。
        min_score=2 / (fusion.RRF_K + 1) * 0.9,
    )
    assert [hit.hit_path for hit in strict] == ["BOTH"]


async def test_empty_query_returns_nothing(session: AsyncSession, workspace: dict) -> None:
    """空查询不该变成「返回全部」。"""
    workspace_id = workspace["id"]
    await _seed(workspace_id, [("定价不是成本加成。", _vec(1))])
    hits = await search_by_vector(
        session,
        workspace_id=UUID(workspace_id),
        query="   ",
        vector=_vec(1),
    )
    assert hits == []


async def test_search_endpoint_returns_hit_path(client: AsyncClient, workspace: dict) -> None:
    """HTTP 层：走完整链路（含真实 query embedding）与 app 角色的权限路径。"""
    workspace_id = workspace["id"]
    await _seed(workspace_id, [("定价不是成本加成。", _vec(1))])

    response = await client.get(
        f"{API}/workspaces/{workspace_id}/knowledge/search", params={"q": "定价"}
    )
    assert response.status_code == 200, response.text
    rows = response.json()
    assert rows, "stub provider 下向量臂总会命中，至少该有一条"
    assert rows[0]["hit_path"] in {"VEC", "FTS", "BOTH"}
    assert rows[0]["filename"].endswith(".md")
    assert rows[0]["item_kind"] == "KNOWLEDGE"


# ------------------------------------------------------------------ 上下文预算


async def test_builder_stops_at_budget_and_reports_drops(
    session: AsyncSession, workspace: dict
) -> None:
    """预算不足时按分数顺序截断，丢弃数如实记录。"""
    workspace_id = workspace["id"]
    await _seed(
        workspace_id,
        [
            ("定价不是成本加成。" * 30, _vec(1)),
            ("报价该看的是替代方案。" * 30, _vec(0.8, 0.6)),
            ("成本结构决定下限。" * 30, _vec(0, 1)),
        ],
    )

    context = await builder.build(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
        # 每块约 270 token，600 装得下两块，第三块被丢。
        budget_tokens=600,
    )

    assert context.used_tokens <= 600
    assert context.knowledge, "第一块至少要装得下"
    assert context.dropped["knowledge"] == 1


async def test_builder_is_deterministic(session: AsyncSession, workspace: dict) -> None:
    """同输入同输出。预算裁剪依赖排序，排序依赖 id 兜底 —— 没有次级键就会抖。"""
    workspace_id = workspace["id"]
    await _seed(
        workspace_id,
        [
            ("定价不是成本加成。" * 20, _vec(1)),
            ("报价该看的是替代方案。" * 20, _vec(0.8, 0.6)),
        ],
    )

    def kwargs() -> dict:
        return {
            "workspace_id": UUID(workspace_id),
            "query": "定价",
            "budget_tokens": 180,
        }

    first = await builder.build(session, **kwargs())  # type: ignore[arg-type]
    second = await builder.build(session, **kwargs())  # type: ignore[arg-type]
    assert [hit.chunk_id for hit in first.knowledge] == [hit.chunk_id for hit in second.knowledge]
    assert first.dropped == second.dropped
    assert first.used_tokens == second.used_tokens


async def test_builder_without_profile_still_returns_knowledge(
    session: AsyncSession, workspace: dict
) -> None:
    """没有 profile 不是错误：知识库可以先建、身份后填。"""
    workspace_id = workspace["id"]
    await _seed(workspace_id, [("定价不是成本加成。", _vec(1))])

    context = await builder.build(
        session,
        workspace_id=UUID(workspace_id),
        query="定价",
    )
    assert context.profile_text == ""
    assert context.pillars == ()
    assert len(context.knowledge) == 1
    assert context.used_tokens > 0
