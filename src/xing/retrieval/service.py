"""混合检索：向量臂 + 全文臂，一条 SQL 里融合。

## 为什么是一条 SQL 而不是两次查询再在 Python 里加

40+40 条候选搬进 Python 要两轮往返、两次结果序列化，然后再写一个和 SQL 等价的
融合循环 —— 同一个算法有两个实现，改一处忘另一处就是静默的排序错误。放进一条
语句后，「取候选」和「算名次」在同一个快照上发生，不存在「向量臂查完了、全文臂
查的时候数据变了」这种中间态。

``fusion.py`` 里那份 Python 实现仍然保留，它的用途是对拍（见那个模块的注释）。

## 两个必须显式设置的 HNSW 参数

``hnsw.ef_search = 40`` 是 pgvector 的默认值，而我们的候选池就是 40。两者相等
意味着「HNSW 只找到 40 个，我们全要」—— 一旦加上 ``WHERE workspace_id = ...``
（还有 kinds 过滤），PG 会走 post-filter：先在全局图里取 40 个近邻，再筛掉不属于
本租户的，返回条数随租户数据占比塌陷，极端情况返回 0 条且不报错。

所以这里做两件事：

- ``ef_search`` 抬到 100：候选集要显著大于「我们要的 40 条」，过滤才有余量。
- ``iterative_scan = relaxed_order``：0.8.0+ 才有的能力 —— 命中不足时在图上继续
  迭代，直到凑够 LIMIT 或扫完。``relaxed_order`` 不保证全局最优的 k 条，但保证
  「有这么多就返回这么多」。对 RRF 来说，名次的小幅偏差远好过某一路整段缺失。

两条都是 ``SET LOCAL``：生命周期是本事务，连接还池时不会把参数带给下一个人。
第二个参数做了存在性探测 —— 低版本的 pgvector 上没有这个 GUC，直接 SET 会让
事务进入 aborted 状态，后面所有查询一起失败。
"""

from __future__ import annotations

from contextvars import ContextVar
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xing.agents.provider import get_embedder
from xing.core.config import settings
from xing.core.errors import ApiError
from xing.knowledge import usage
from xing.knowledge.tokenize import to_tsquery
from xing.retrieval.fusion import BOTH, FTS, RRF_K, VEC, HitPath
from xing.schemas.knowledge import SearchHit

log = structlog.get_logger(__name__)

#: 本次请求的检索是否退回了纯全文。用 ContextVar 而不是模块级变量：检索在
#: 并发请求里同时跑，一个全局标志会把 A 请求的降级算到 B 请求头上。
_DEGRADED: ContextVar[str | None] = ContextVar("retrieval_degraded", default=None)


def degraded_reason() -> str | None:
    """本次请求里检索是否退回了纯全文。``None`` 表示语义路正常。

    存在的理由不是日志，是**回话**：向量路断了但全文路还能命中几条，如果
    不告诉调用方，工具会把「只搜到关键词匹配」说成「知识库只有这些」。
    """
    return _DEGRADED.get()

#: 每一臂取多少候选。等于最终 k 的若干倍：RRF 的价值在于「另一路排得靠前的
#: 也能进最终榜单」，候选池太小就退化成了两个独立榜单的交集。
POOL = 40

#: HNSW 的检索宽度。必须显著大于 POOL —— 见模块注释。
EF_SEARCH = 100

#: 默认返回条数。8 条大约是一屏，也正好是「够一次写作参考」的量。
DEFAULT_K = 8

_SQL = text(
    """
    WITH vec_cand AS MATERIALIZED (
        SELECT id, embedding <=> CAST(:vec AS vector) AS dist
          FROM knowledge_chunks
         WHERE workspace_id = CAST(:ws AS uuid)
           AND (
                (:kinds_csv = '' AND :libraries_csv = '' AND CAST(:max_rank AS smallint) IS NULL)
                OR item_id IN (
                    SELECT i.id FROM knowledge_items i
                     WHERE i.workspace_id = CAST(:ws AS uuid)
                       AND (:kinds_csv = ''
                            OR i.kind = ANY(string_to_array(CAST(:kinds_csv AS text), ',')))
                       AND (:libraries_csv = ''
                            OR i.library = ANY(
                                string_to_array(CAST(:libraries_csv AS text), ',')))
                       AND (CAST(:max_rank AS smallint) IS NULL
                            OR i.source_rank <= CAST(:max_rank AS smallint))
                )
           )
         ORDER BY dist, id
         LIMIT :vec_pool
    ),
    fts_cand AS MATERIALIZED (
        SELECT id, ts_rank_cd(tsv, q) AS rk
          FROM knowledge_chunks, to_tsquery('simple', CAST(:tsq AS text)) AS q
         WHERE workspace_id = CAST(:ws AS uuid)
           AND tsv @@ q
           AND (
                (:kinds_csv = '' AND :libraries_csv = '' AND CAST(:max_rank AS smallint) IS NULL)
                OR item_id IN (
                    SELECT i.id FROM knowledge_items i
                     WHERE i.workspace_id = CAST(:ws AS uuid)
                       AND (:kinds_csv = ''
                            OR i.kind = ANY(string_to_array(CAST(:kinds_csv AS text), ',')))
                       AND (:libraries_csv = ''
                            OR i.library = ANY(
                                string_to_array(CAST(:libraries_csv AS text), ',')))
                       AND (CAST(:max_rank AS smallint) IS NULL
                            OR i.source_rank <= CAST(:max_rank AS smallint))
                )
           )
         ORDER BY rk DESC, id
         LIMIT :pool
    ),
    ranked AS (
        SELECT id,
               1.0 / (:rrf_k + row_number() OVER (ORDER BY dist, id)) AS s,
               'VEC' AS src
          FROM vec_cand
        UNION ALL
        SELECT id,
               1.0 / (:rrf_k + row_number() OVER (ORDER BY rk DESC, id)) AS s,
               'FTS' AS src
          FROM fts_cand
    ),
    merged AS (
        SELECT id,
               SUM(s) AS score,
               bool_or(src = 'VEC') AS in_vec,
               bool_or(src = 'FTS') AS in_fts
          FROM ranked
         GROUP BY id
    )
    SELECT m.id AS chunk_id, m.score, m.in_vec, m.in_fts,
           c.content, c.seq, c.item_id, c.asset_id, c.token_count,
           i.kind AS item_kind, i.title AS item_title, i.source_asset_id,
           COALESCE(a.filename, ct.title, '') AS filename
      FROM merged m
      JOIN knowledge_chunks c ON c.id = m.id
      JOIN knowledge_items i ON i.id = c.item_id
      -- LEFT JOIN：从自己写的内容里抽出的原子没有知识资产。
      -- 用 INNER JOIN 的话它们会被**静默丢掉** —— 检索看起来一切正常，
      -- 只是永远搜不到，这是最难报错的一类失败。
      LEFT JOIN knowledge_assets a ON a.id = c.asset_id
      LEFT JOIN contents ct ON ct.id = i.source_asset_id
     WHERE m.score >= :min_score
       AND (i.source_asset_id IS NULL OR ct.deleted_at IS NULL)
     ORDER BY m.score DESC, m.id
     LIMIT :k
    """
)


async def embed_query(
    query: str,
    *,
    session: AsyncSession | None = None,
    workspace_id: UUID | None = None,
) -> list[float]:
    """把查询串向量化。

    **必须优先按工作区解析模型。** 向量维度写死在列类型里，而「用哪个模型
    产出这个向量」是按空间配的：同一个空间里写入（切片）走的是连接表里的
    ``text-embedding-v3``，检索却曾经走平台客户端 —— 两条路各用一套模型，
    平台端点没有向量模型时，读路径整条 404，写路径一切正常。这类错最难查，
    因为「写入成功」让人以为配置是对的。

    给了 ``session`` + ``workspace_id`` 就按连接解析；两者都没给时退回平台
    客户端，仅用于**写入侧**已经在别处解析过连接、只需算一次向量的场景。

    **不记账。** ``runtime.embed_texts`` 要求一个 ``run_id``，而 ``agent_runs``
    的语义是「一次 agent 执行」—— 有 task、有 attempt、可重试。一次 HTTP 搜索
    三样都没有，给它建一条 run 会把这本账变成「请求日志」，真正需要审计的执行
    反而被淹没。代价是这笔花费不进 ``llm_calls``：一次查询约 20 token，
    比写那一行的成本还低，token 数记在日志里足以回答「检索花了多少」。
    """
    if session is not None and workspace_id is not None:
        # 延迟导入：``agents.model_resolver`` 会拉进 provider，与这里共用同一份
        # 客户端缓存，直接顶部导入会把「检索 → agents」变成模块级环。
        from xing.agents.model_resolver import embedding_for

        resolved = await embedding_for(session, workspace_id=workspace_id)
        provider = resolved.provider
        model = resolved.model
        dimensions = resolved.dimensions
    else:
        provider = get_embedder()
        model = settings.embedding_model
        dimensions = settings.embedding_dim

    response = await provider.embed(
        model=model,
        texts=[query],
        dimensions=dimensions,
    )
    if len(response.vectors) != 1:
        raise ApiError(500, "EMBEDDING_FAILED", f"向量化返回了 {len(response.vectors)} 条")
    vector = response.vectors[0]
    if len(vector) != dimensions:
        # 配置写 1024、库里列也是 1024，但模型实际吐出别的维度 —— 说明
        # EMBEDDING_MODEL 换过而库没重建。让它在这里停下，而不是让 PG 报
        # 「expected 1024 dimensions, got 768」，那个错指向的是 SQL 而不是配置。
        raise ApiError(
            500,
            "EMBEDDING_DIM_MISMATCH",
            f"模型返回 {len(vector)} 维，但库中列与配置都是 {dimensions} 维",
        )
    log.info(
        "retrieval.query_embedded",
        model=model,
        tokens=response.input_tokens,
        chars=len(query),
    )
    return vector


async def search(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str,
    k: int = DEFAULT_K,
    kinds: list[str] | None = None,
    libraries: list[str] | None = None,
    max_rank: int | None = None,
    min_score: float | None = None,
) -> list[SearchHit]:
    """自然语言查询 → 命中的切片，按融合分数降序。

    向量化失败时**退回纯全文检索**，而不是整条查询失败。理由：全文索引和向量
    索引是两条独立的路，向量路断掉时关键词匹配仍然能给出真实命中；把两者捆成
    「要么都有、要么全无」，会让一个配置错误表现为「知识库是空的」—— 后者是
    谎言，前者是故障。降级会记在 ``degraded_reason()`` 里，由调用方决定是否
    告诉用户「这次只搜了关键词」。
    """
    _DEGRADED.set(None)
    try:
        vector = await embed_query(query, session=session, workspace_id=workspace_id)
    except Exception as exc:  # noqa: BLE001 - 降级比抛错更有用
        reason = f"语义检索不可用（{type(exc).__name__}: {str(exc)[:120]}），仅全文匹配"
        _DEGRADED.set(reason)
        log.warning("retrieval.embed_failed_fallback_fts", error=str(exc)[:200])
        return await search_by_vector(
            session,
            workspace_id=workspace_id,
            query=query,
            vector=None,
            k=k,
            kinds=kinds,
            libraries=libraries,
            max_rank=max_rank,
            min_score=min_score,
        )

    return await search_by_vector(
        session,
        workspace_id=workspace_id,
        query=query,
        vector=vector,
        k=k,
        kinds=kinds,
        libraries=libraries,
        max_rank=max_rank,
        min_score=min_score,
    )


async def search_by_vector(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str,
    vector: list[float] | None,
    k: int = DEFAULT_K,
    kinds: list[str] | None = None,
    libraries: list[str] | None = None,
    max_rank: int | None = None,
    min_score: float | None = None,
) -> list[SearchHit]:
    """已有查询向量时的检索。单独一层是为了能绕过 embedding 测融合逻辑。

    测试里要断言「纯语义命中」「纯关键词命中」「两者都命中」三种 ``hit_path``，
    而 stub provider 给出的向量是文本哈希，没有语义 —— 靠它构造这三种情形等于
    靠运气。把「向量化」和「检索」拆开，测试就能直接喂一个受控的向量。

    ``vector=None`` 表示**只走全文**（降级路径）。实现上不是另写一条 SQL，而是
    把语义臂的候选池设成 0：融合公式、分数口径、``hit_path`` 的判定全部不变，
    降级结果与「向量恰好没命中」在结构上完全一致 —— 另写一条 SQL 则要维护两套
    排序逻辑，迟早有一套会漂移。
    """
    if not query.strip():
        return []

    await _set_planner_hints(session)

    # 空向量会让 pgvector 报「至少一维」，而维度不足又会报 cast 错误；
    # 用全零 1024 维占位最省事：它不会被返回（候选池为 0），只负责让 SQL 的类型
    # 推断通过。
    vec_literal = (
        "[" + ",".join(map(str, vector)) + "]"
        if vector is not None
        else "[" + ",".join(["0"] * settings.embedding_dim) + "]"
    )

    rows = (
        await session.execute(
            _SQL,
            {
                # pgvector 接受 ``[1,2,3]`` 文本形式；用 repr 保证浮点是 round-trip
                # 精确的（9 位有效数字的格式化会悄悄丢精度）。
                "vec": vec_literal,
                # 0 = 语义臂关闭。LIMIT 0 让 vec_cand 返回空集，融合自然退化成单路。
                "vec_pool": POOL if vector is not None else 0,
                "ws": str(workspace_id),
                "tsq": to_tsquery(query),
                "kinds_csv": ",".join(kinds) if kinds else "",
                "libraries_csv": ",".join(libraries) if libraries else "",
                # 0 是合法等级（没有来源等级的概念时不该用 0 表示「不过滤」）：
                # 过滤开关是 NULL，不是 0。
                "max_rank": max_rank,
                "pool": POOL,
                "rrf_k": RRF_K,
                "min_score": min_score if min_score is not None else 0.0,
                "k": k,
            },
        )
    ).all()

    hits = [
        SearchHit(
            chunk_id=row.chunk_id,
            score=float(row.score),
            hit_path=_hit_path(row.in_vec, row.in_fts),
            content=row.content,
            seq=row.seq,
            token_count=row.token_count,
            item_id=row.item_id,
            item_kind=row.item_kind,
            item_title=row.item_title,
            asset_id=row.asset_id,
            source_asset_id=row.source_asset_id,
            filename=row.filename,
        )
        for row in rows
    ]
    log.info(
        "retrieval.search",
        workspace_id=str(workspace_id),
        query_chars=len(query),
        hits=len(hits),
        vec_hits=sum(1 for hit in hits if hit.hit_path != FTS),
        fts_hits=sum(1 for hit in hits if hit.hit_path != VEC),
    )
    if hits:
        # RETRIEVED 一档的记账点就在这 —— 唯一「确定命中了」的位置。
        # 独立短事务：检索是读路径，调用方回滚不该抹掉「被搜到过」这件事。
        # 同一条原子的多个切片在 usage 内部去重。
        await usage.record_detached(
            workspace_id=workspace_id,
            item_ids=[hit.item_id for hit in hits],
            stage="RETRIEVED",
        )
    return hits


def _hit_path(in_vec: bool, in_fts: bool) -> HitPath:
    """命中路径是结果的一部分：调不调得准，用户得能看见。"""
    if in_vec and in_fts:
        return BOTH
    return VEC if in_vec else FTS


async def _set_planner_hints(session: AsyncSession) -> None:
    """设置 HNSW 的检索宽度与迭代扫描。见模块注释。"""
    # SET 不支持绑定参数（PG 的 SET 不是普通语句），值是模块常量，不来自输入。
    await session.execute(text(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}"))
    supported = await session.scalar(text("SELECT current_setting('hnsw.iterative_scan', true)"))
    if supported is not None:
        await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))


__all__ = [
    "DEFAULT_K",
    "EF_SEARCH",
    "POOL",
    "degraded_reason",
    "embed_query",
    "search",
    "search_by_vector",
]
