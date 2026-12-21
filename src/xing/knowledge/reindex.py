"""Reindex exactly one asset's current version (F7 L3 scope)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select

from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.knowledge.chunker import TooManyChunks, split_text
from xing.knowledge.embedding import embed_chunks
from xing.knowledge.tokenize import tsv_source
from xing.llm import task_runtime as runtime
from xing.models.asset import AssetEvent, ContentChunk
from xing.models.content import Content, ContentVersion
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

MAX_COST = Decimal("1.0")


@handler("reindex_content")
async def reindex_content(task: TaskContext) -> dict[str, Any]:
    raw_id = task.input.get("content_id")
    if not raw_id:
        raise NonRetryableError("reindex_content 需要 content_id", code="INVALID_INPUT")
    content_id = UUID(str(raw_id))

    async with WorkerSession() as session:
        content = await session.scalar(
            select(Content).where(
                Content.id == content_id,
                Content.workspace_id == task.workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if content is None:
            raise NonRetryableError("内容不存在", code="CONTENT_NOT_FOUND")
        version = await session.scalar(
            select(ContentVersion)
            .where(
                ContentVersion.content_id == content.id,
                ContentVersion.workspace_id == task.workspace_id,
            )
            .order_by(ContentVersion.version_number.desc())
            .limit(1)
        )
        if version is None:
            raise NonRetryableError("内容没有正文版本", code="CONTENT_EMPTY")

    try:
        chunks = split_text(version.body)
    except TooManyChunks as exc:
        raise NonRetryableError(str(exc), code="TOO_MANY_CHUNKS") from exc
    if not chunks:
        raise NonRetryableError("正文为空，不能建立索引", code="CONTENT_EMPTY")

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name="asset_reindexer",
            goal=f"增量重索资产 {content_id}（v{version.version_number}）",
            task_id=task.id,
            max_steps=1,
            max_cost=MAX_COST,
        )
    )
    try:
        vectors = await embed_chunks(run_id, chunks)
        async with WorkerSession() as session:
            await session.execute(
                delete(ContentChunk).where(
                    ContentChunk.workspace_id == task.workspace_id,
                    ContentChunk.content_id == content_id,
                    ContentChunk.version_number == version.version_number,
                )
            )
            session.add_all(
                [
                    ContentChunk(
                        workspace_id=task.workspace_id,
                        content_id=content_id,
                        version_number=version.version_number,
                        seq=chunk.seq,
                        content=chunk.content,
                        content_tokens=tsv_source(chunk.content),
                        token_count=chunk.token_count,
                        embedding=vector,
                    )
                    for chunk, vector in zip(chunks, vectors, strict=True)
                ]
            )
            session.add(
                AssetEvent(
                    workspace_id=task.workspace_id,
                    content_id=content_id,
                    event_type="REINDEXED",
                    payload={
                        "version": version.version_number,
                        "chunks": len(chunks),
                        "run_id": str(run_id),
                    },
                )
            )
            await session.commit()
        await runtime.finish_run(
            run_id,
            output={
                "content_id": str(content_id),
                "version": version.version_number,
                "chunks": len(chunks),
            },
        )
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise

    return {
        "content_id": str(content_id),
        "version": version.version_number,
        "chunks": len(chunks),
    }
