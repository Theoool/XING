"""给没有检索切片的条目补建 ``knowledge_chunks``。

## 为什么需要这个脚本

切片只有两个入口，而它们覆盖的不是同一批条目：

``embed_knowledge``      上传资产走这条，按 ``asset_id`` 写切片。
``reindex_content``      自己写的稿走这条，写的是 ``content_chunks``，**不是**知识切片。

于是从稿件里抽出来的原子（``origin='CONTENT'``、``asset_id IS NULL``）从来没有
被切过 —— 条目在库里、有栏目、有来源等级，检索却永远命中不到它们。检索走的是
``knowledge_chunks``，没有切片等于不存在，而列表页看起来一切正常。

## 为什么不用 ``runtime.embed_texts``

那个函数要求一个真实的 ``agent_run``：它的记账语义是「一次可重试的执行」。
回填是一次性运维动作，没有 attempt、没有预算、也不该出现在成本报表的执行明细
里。这里直接走 ``embedding_for`` 拿连接，按供应商批次限制分批。

## 用法

    python scripts/db/backfill_chunks.py                 # 只统计，不写库
    python scripts/db/backfill_chunks.py --apply         # 真写
    python scripts/db/backfill_chunks.py --workspace <id> --apply
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.db.worker import privileged_worker_session
from xing.knowledge.chunker import TooManyChunks, split_text
from xing.knowledge.tokenize import tsv_source
from xing.llm.model_resolver import embedding_for
from xing.models.knowledge import KnowledgeChunk, KnowledgeItem

#: 与 ``knowledge.embedding`` 同一上限：供应商的硬限制，不是调优。
EMBED_BATCH = 10

#: 每攒够这么多条就提交一次。太大则一次失败要重跑很久，太小则事务开销压过收益。
COMMIT_EVERY = 50


async def _embed_all(provider, model: str, dimensions: int, texts: list[str]):
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBED_BATCH):
        response = await provider.embed(
            model=model,
            texts=texts[start : start + EMBED_BATCH],
            dimensions=dimensions,
        )
        vectors.extend(response.vectors)
    return vectors


async def _pending(session: AsyncSession, only: UUID | None) -> list[tuple[UUID, UUID, str]]:
    """没有切片的条目：``(workspace_id, item_id, body)``。"""
    stmt = (
        select(KnowledgeItem.workspace_id, KnowledgeItem.id, KnowledgeItem.body)
        .where(
            ~select(KnowledgeChunk.id)
            .where(KnowledgeChunk.item_id == KnowledgeItem.id)
            .exists()
        )
        .order_by(KnowledgeItem.workspace_id, KnowledgeItem.id)
    )
    if only is not None:
        stmt = stmt.where(KnowledgeItem.workspace_id == only)
    rows = (await session.execute(stmt)).all()
    return [(row[0], row[1], row[2]) for row in rows]


async def run(*, apply: bool, only: UUID | None) -> int:
    stats: Counter[str] = Counter()

    async with privileged_worker_session() as session:
        pending = await _pending(session, only)

    by_workspace: dict[UUID, list[tuple[UUID, str]]] = defaultdict(list)
    for workspace_id, item_id, body in pending:
        by_workspace[workspace_id].append((item_id, body))

    print(f"待补切片：{len(pending)} 条，分布在 {len(by_workspace)} 个工作区")
    if not apply:
        for workspace_id, items in by_workspace.items():
            print(f"  {workspace_id}  {len(items)} 条")
        print("\n这是 dry-run。加 --apply 才写库。")
        return 0

    for workspace_id, items in by_workspace.items():
        resolved = await embedding_for_detached(workspace_id)
        if resolved is None:
            print(f"  {workspace_id}  跳过：没有可用的向量化连接")
            stats["skipped_workspace"] += 1
            continue

        provider, model, dimensions = resolved
        planned: list[tuple[UUID, int, str, str]] = []
        for item_id, body in items:
            try:
                chunks = split_text(body)
            except TooManyChunks:
                # 超长条目不切片，但要说出来：它是「检索不到」的已知原因之一。
                stats["too_many_chunks"] += 1
                print(f"  {item_id}  跳过：切出来超过上限")
                continue
            if not chunks:
                stats["empty_body"] += 1
                continue
            planned.extend(
                (item_id, chunk.seq, chunk.content, tsv_source(chunk.content))
                for chunk in chunks
            )

        if not planned:
            continue

        vectors = await _embed_all(
            provider, model, dimensions, [row[2] for row in planned]
        )
        if len(vectors) != len(planned):
            print(f"  {workspace_id}  向量条数对不上（{len(vectors)}/{len(planned)}），跳过")
            stats["dim_mismatch"] += 1
            continue

        async with privileged_worker_session() as session:
            await session.execute(
                delete(KnowledgeChunk).where(
                    KnowledgeChunk.item_id.in_([item_id for item_id, _ in items])
                )
            )
            session.add_all(
                [
                    KnowledgeChunk(
                        workspace_id=workspace_id,
                        item_id=item_id,
                        # 原子来自稿件，没有资产行；检索 SQL 里是 LEFT JOIN，
                        # 所以 NULL 不会被丢掉（用 INNER JOIN 才会静默消失）。
                        asset_id=None,
                        seq=seq,
                        content=content,
                        content_tokens=tokens,
                        token_count=chunk_tokens(content),
                        embedding=vector,
                    )
                    for (item_id, seq, content, tokens), vector in zip(
                        planned, vectors, strict=True
                    )
                ]
            )
            await session.commit()

        stats["items"] += len(items)
        stats["chunks"] += len(planned)
        print(f"  {workspace_id}  {len(items)} 条 → {len(planned)} 个切片")

    print(
        f"\n完成：{stats['items']} 条条目，{stats['chunks']} 个切片"
        + (f"，跳过 {stats['skipped_workspace']} 个工作区" if stats["skipped_workspace"] else "")
        + (f"，{stats['too_many_chunks']} 条超长" if stats["too_many_chunks"] else "")
    )
    return 0


def chunk_tokens(text: str) -> int:
    from xing.knowledge.chunker import estimate_tokens

    return estimate_tokens(text)


async def embedding_for_detached(workspace_id: UUID):
    """单独开会话解析连接：解析结果要跨多次写事务复用，不能挂在一个会话上。"""
    async with privileged_worker_session() as session:
        resolved = await embedding_for(session, workspace_id=workspace_id)
    return resolved.provider, resolved.model, resolved.dimensions


def main() -> int:
    parser = argparse.ArgumentParser(description="给没有切片的条目补建 knowledge_chunks")
    parser.add_argument("--apply", action="store_true", help="真写库；默认只统计")
    parser.add_argument("--workspace", type=UUID, default=None, help="只处理一个工作区")
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply, only=args.workspace))


if __name__ == "__main__":
    raise SystemExit(main())
