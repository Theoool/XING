"""content_chunks 的混合检索。

与 knowledge 的检索保持同一套 RRF 结构，只把候选源换成 content_chunks。
不重写 SQL 融合器：这里复用同一个 ``to_tsquery``、HNSW hint 和 RRF 参数。
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.knowledge.tokenize import to_tsquery
from xing.retrieval.service import (
    DEFAULT_K,
    POOL,
    RRF_K,
    _set_planner_hints,
    embed_query,
)

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ContentHit:
    chunk_id: UUID
    score: float
    content: str
    seq: int
    token_count: int
    content_id: UUID
    title: str
    in_vec: bool
    in_fts: bool


_SQL = text(
    """
    WITH vec_cand AS MATERIALIZED (
        SELECT c.id, c.embedding <=> CAST(:vec AS vector) AS dist
          FROM content_chunks c
          JOIN contents ct ON ct.id = c.content_id
         WHERE c.workspace_id = CAST(:ws AS uuid)
           AND c.version_number = ct.current_version_number
           AND ct.status <> 'ARCHIVED'
           AND ct.deleted_at IS NULL
           AND (CAST(:asset_id AS uuid) IS NULL OR c.content_id = CAST(:asset_id AS uuid))
         ORDER BY dist, c.id
         LIMIT :vec_pool
    ),
    fts_cand AS MATERIALIZED (
        SELECT c.id, ts_rank_cd(c.tsv, q) AS rk
          FROM content_chunks c
          JOIN contents ct ON ct.id = c.content_id
          CROSS JOIN to_tsquery('simple', CAST(:tsq AS text)) AS q
         WHERE c.workspace_id = CAST(:ws AS uuid)
           AND c.version_number = ct.current_version_number
           AND ct.status <> 'ARCHIVED'
           AND ct.deleted_at IS NULL
           AND c.tsv @@ q
           AND (CAST(:asset_id AS uuid) IS NULL OR c.content_id = CAST(:asset_id AS uuid))
         ORDER BY rk DESC, c.id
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
           c.content, c.seq, c.token_count, c.content_id, ct.title
      FROM merged m
      JOIN content_chunks c ON c.id = m.id
      JOIN contents ct ON ct.id = c.content_id
     ORDER BY m.score DESC, m.id
     LIMIT :k
    """
)


async def search_content(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str,
    k: int = DEFAULT_K,
    asset_id: UUID | None = None,
) -> list[ContentHit]:
    if not query.strip():
        return []
    # 按工作区解析模型，与知识检索同源：内容检索和知识检索是两条 SQL，
    # 但必须用同一个向量模型，否则两路分数不可比（Ask 会把它们融合在一起）。
    try:
        vector = await embed_query(query, session=session, workspace_id=workspace_id)
    except Exception:  # noqa: BLE001 - 与知识检索同一条降级策略
        # 内容库几乎每条都有 tsv，语义路断掉时关键词仍能给出真实命中；
        # 让它整条失败会把「向量不可用」报成「内容库里没有这条」。
        log.warning("retrieval.content_embed_failed_fallback_fts", exc_info=True)
        vector = None
    return await search_content_by_vector(
        session,
        workspace_id=workspace_id,
        query=query,
        vector=vector,
        k=k,
        asset_id=asset_id,
    )


async def search_content_by_vector(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    query: str,
    vector: list[float] | None,
    k: int = DEFAULT_K,
    asset_id: UUID | None = None,
) -> list[ContentHit]:
    """``vector=None`` 表示只走全文：把语义臂候选池设为 0，融合公式不变。"""
    if not query.strip():
        return []
    await _set_planner_hints(session)
    vec_literal = (
        "[" + ",".join(map(str, vector)) + "]"
        if vector is not None
        else "[" + ",".join(["0"] * settings.embedding_dim) + "]"
    )
    rows = (
        await session.execute(
            _SQL,
            {
                "vec": vec_literal,
                "vec_pool": POOL if vector is not None else 0,
                "ws": str(workspace_id),
                "tsq": to_tsquery(query),
                "asset_id": str(asset_id) if asset_id else None,
                "pool": POOL,
                "rrf_k": RRF_K,
                "k": k,
            },
        )
    ).all()
    return [
        ContentHit(
            chunk_id=row.chunk_id,
            score=float(row.score),
            content=row.content,
            seq=row.seq,
            token_count=row.token_count,
            content_id=row.content_id,
            title=row.title,
            in_vec=bool(row.in_vec),
            in_fts=bool(row.in_fts),
        )
        for row in rows
    ]


__all__ = ["ContentHit", "search_content", "search_content_by_vector"]
