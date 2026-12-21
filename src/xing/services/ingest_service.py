"""文本导入：一次事务内创建资产、版本、切片与审计事件。

P0 先做粘贴文本。文件/URL 复用同一套 ``split_text`` + ``embed_chunks``，
只是把「取文本」换成 parser；这里不重复实现分块和向量化。
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.knowledge.chunker import TooManyChunks, split_text
from xing.knowledge.embedding import embed_chunks
from xing.knowledge.parser import ParseFailed, fetch_html, parse_document
from xing.knowledge.tokenize import tsv_source
from xing.llm import task_runtime as runtime
from xing.models.asset import AssetEvent, ContentChunk
from xing.models.content import Content, ContentStatus, ContentVersion
from xing.models.taxonomy import ContentCollection
from xing.schemas.asset import AssetImport, AssetImportOut, AssetUrlImport, AssetVisibility
from xing.services import asset_service, voice_service

log = structlog.get_logger(__name__)

_INDEX_MAX_COST = Decimal("1.0")


def _content_type_for(asset_type: str) -> str:
    return {
        "SCRIPT": "VIDEO_SCRIPT",
        "AUDIO": "AUDIO",
        "POST": "POST",
    }.get(asset_type, "ARTICLE")


async def _assert_parent(session: AsyncSession, workspace_id: UUID, parent_id: UUID) -> None:
    exists = (
        await session.execute(
            select(Content.id).where(
                Content.id == parent_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if exists is None:
        raise ApiError(404, "PARENT_ASSET_NOT_FOUND", "父资产不存在")


async def import_text(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: AssetImport,
) -> AssetImportOut:
    try:
        chunks = split_text(payload.text)
    except TooManyChunks as exc:
        raise ApiError(422, "TOO_MANY_CHUNKS", str(exc)) from exc
    if not chunks:
        raise ApiError(422, "EMPTY_TEXT", "文本为空，无法建立索引")

    if payload.parent_asset_id is not None:
        await _assert_parent(session, workspace_id, payload.parent_asset_id)
    if payload.collection_id is not None:
        collection_exists = await session.scalar(
            select(ContentCollection.id).where(
                ContentCollection.id == payload.collection_id,
                ContentCollection.workspace_id == workspace_id,
                ContentCollection.status == "ACTIVE",
            )
        )
        if collection_exists is None:
            raise ApiError(404, "COLLECTION_NOT_FOUND", "集合不存在或已归档")

    content = Content(
        workspace_id=workspace_id,
        title=payload.title,
        asset_type=payload.asset_type,
        asset_kind=payload.asset_kind,
        summary=payload.summary,
        content_type=_content_type_for(payload.asset_type),
        status=ContentStatus.DRAFT,
        visibility=payload.visibility,
        language=payload.language,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        parent_asset_id=payload.parent_asset_id,
        collection_id=payload.collection_id,
        current_version_number=1,
        lock_version=0,
        created_by=user_id,
    )
    session.add(content)
    await session.flush()

    session.add(
        ContentVersion(
            workspace_id=workspace_id,
            content_id=content.id,
            version_number=1,
            title=payload.title,
            body=payload.text,
            change_summary="import",
            extra_metadata={"source_type": payload.source_type},
            created_by=user_id,
        )
    )
    session.add(
        AssetEvent(
            workspace_id=workspace_id,
            content_id=content.id,
            event_type="CREATED",
            actor_id=user_id,
            payload={"asset_type": payload.asset_type, "source_type": payload.source_type},
        )
    )

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name="asset_indexer",
            goal=f"索引资产 {content.id}（{len(chunks)} 块）",
            max_steps=1,
            max_cost=_INDEX_MAX_COST,
        )
    )

    try:
        vectors = await embed_chunks(run_id, chunks)
        session.add_all(
            [
                ContentChunk(
                    workspace_id=workspace_id,
                    content_id=content.id,
                    version_number=1,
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
                workspace_id=workspace_id,
                content_id=content.id,
                event_type="INDEXED",
                actor_id=user_id,
                payload={"chunks": len(chunks), "version": 1},
            )
        )
        await session.commit()
    except BaseException as exc:
        await session.rollback()
        await runtime.close_run_safely(run_id, exc)
        raise

    await runtime.finish_run(
        run_id, output={"asset_id": str(content.id), "chunks": len(chunks)}
    )
    # 导入完成就重算一次档案：存量文章是风格学习最主要的信源，等用户
    # 手动点「重新学习」会把这段空窗期拖得很长。失败不阻断导入。
    try:
        await voice_service.enqueue_rebuild(
            session,
            workspace_id=workspace_id,
            created_by=user_id,
            source="auto",
        )
    except Exception as exc:  # noqa: BLE001 —— 学习是附带的
        log.warning(
            "asset.voice_rebuild_skipped",
            workspace_id=str(workspace_id),
            content_id=str(content.id),
            error=str(exc)[:200],
        )
    asset = await asset_service.get_asset(
        session, workspace_id=workspace_id, content_id=content.id
    )
    return AssetImportOut(asset=asset, chunks=len(chunks))



async def import_url(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: AssetUrlImport,
) -> AssetImportOut:
    """抓网页正文，再复用 import_text 的资产/分块/向量化链路。"""
    try:
        page = await fetch_html(payload.url)
        parsed = await asyncio.to_thread(
            parse_document, page.html, filename="webpage.html", mime="text/html"
        )
    except ParseFailed as exc:
        raise ApiError(422, "IMPORT_FAILED", str(exc)) from exc

    return await import_text(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=AssetImport(
            title=(payload.title or parsed.title or "网页导入")[:300],
            text=parsed.text,
            asset_type=payload.asset_type,
            asset_kind=payload.asset_kind,
            summary=payload.summary,
            source_type="URL",
            source_ref=page.final_url,
            parent_asset_id=payload.parent_asset_id,
            collection_id=payload.collection_id,
            visibility=payload.visibility,
            language=payload.language,
        ),
    )


async def import_file(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    filename: str,
    mime: str,
    data: bytes,
    title: str | None = None,
    summary: str | None = None,
    collection_id: UUID | None = None,
    parent_asset_id: UUID | None = None,
    visibility: AssetVisibility = "WORKSPACE",
    language: str = "zh",
) -> AssetImportOut:
    """解析上传文件，再复用 import_text。"""
    try:
        parsed = await asyncio.to_thread(parse_document, data, filename=filename, mime=mime)
    except ParseFailed as exc:
        raise ApiError(422, "IMPORT_FAILED", str(exc)) from exc

    return await import_text(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=AssetImport(
            title=(title or parsed.title or filename)[:300],
            text=parsed.text,
            asset_type="ARTICLE",
            asset_kind="SOURCE",
            summary=summary,
            source_type="UPLOAD",
            source_ref=filename,
            parent_asset_id=parent_asset_id,
            collection_id=collection_id,
            visibility=visibility,
            language=language,
        ),
    )


__all__ = ["import_file", "import_text", "import_url"]
