"""ASK 对话：RAG 问答、引用、保存为资产。

与写作会话分开：``conversations.kind=ASK``，不进入
``conversation_service`` 的简报/正文动作链。问答是同步的：用户正等着回答。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls
from xing.llm import task_runtime as runtime
from xing.llm.provider import chunk_text
from xing.models.content import Content
from xing.models.conversation import (
    ASK,
    ASSISTANT,
    OPEN,
    TEXT,
    USER,
    Conversation,
    ConversationMessage,
)
from xing.models.runtime import LlmPurpose
from xing.retrieval import content as content_retrieval
from xing.retrieval import service as retrieval
from xing.schemas.ask import AskCitation, AskConversationCreate, AskSendOut
from xing.schemas.asset import AssetCreate, AssetOut
from xing.schemas.conversation import (
    ConversationDetail,
    ConversationOut,
    MessageOut,
)
from xing.services import activity_service, asset_service, query_record_service

log = structlog.get_logger(__name__)

MAX_HISTORY = 10
MAX_CONTEXT_HITS = 8
_ASK_MAX_COST = Decimal("1.0")

_SYSTEM = """你是 XING 的内容资产助理。
只根据用户提供的资料回答，不要使用资料之外的事实。
每个关键结论后必须标注来源编号，例如 [1]、[2]。
如果资料不足以回答，直接说「我在你的内容里没有找到足够依据」，不要编造。
回答用中文，先给结论，再给依据。"""


def _conversation_out(conversation: Conversation) -> ConversationOut:
    return ConversationOut.model_validate(conversation)


def _message_out(message: ConversationMessage) -> MessageOut:
    return MessageOut.model_validate(message)


async def _load_ask(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID
) -> Conversation:
    conversation = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.workspace_id == workspace_id,
                Conversation.kind == ASK,
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise ApiError(404, "CONVERSATION_NOT_FOUND", "对话不存在")
    return conversation


async def create_conversation(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: AskConversationCreate,
) -> ConversationOut:
    if payload.scope_type == "ASSET":
        status = await session.scalar(
            select(Content.status).where(
                Content.id == payload.scope_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if status is None:
            raise ApiError(404, "ASSET_NOT_FOUND", "资产不存在")
        if status == "ARCHIVED":
            raise ApiError(409, "ASSET_ARCHIVED", "资产已归档，恢复后才能对话")

    conversation = Conversation(
        workspace_id=workspace_id,
        kind=ASK,
        scope_type=payload.scope_type,
        scope_id=payload.scope_id,
        title=payload.title,
        status=OPEN,
        created_by=user_id,
    )
    session.add(conversation)
    await session.commit()
    await session.refresh(conversation)
    return _conversation_out(conversation)


async def list_conversations(
    session: AsyncSession, *, workspace_id: UUID, limit: int = 50
) -> list[ConversationOut]:
    rows = (
        (
            await session.execute(
                select(Conversation)
                .where(
                    Conversation.workspace_id == workspace_id,
                    Conversation.kind == ASK,
                )
                .order_by(Conversation.updated_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [_conversation_out(row) for row in rows]


async def get_conversation(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID
) -> ConversationDetail:
    conversation = await _load_ask(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    messages = (
        (
            await session.execute(
                select(ConversationMessage)
                .where(
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.workspace_id == workspace_id,
                )
                .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    return ConversationDetail(
        conversation=_conversation_out(conversation),
        messages=[_message_out(message) for message in messages],
        has_more=False,
        current_brief=None,
    )


async def _retrieve(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    conversation: Conversation,
    query: str,
    actor_id: UUID | None = None,
    k: int = MAX_CONTEXT_HITS,
) -> tuple[list[AskCitation], str, UUID | None]:
    """检索并把这次「问」写进 ``query_records``。

    返回第三个值是台账 id：``send_message`` 要把它挂到助手消息的 metadata 上，
    等用户点「保存为资产」时才能回填 ``outcome=SAVED_AS_ASSET``。

    **不变式**：``hits`` 必须等于实际喂给模型的那批分块。所以这里不是在检索
    之后另算一遍命中集，而是在拼 ``citations`` / ``lines`` 的同一个循环里顺手
    记一条 —— 两处各算一遍，迟早会不一致，而不一致不会报错，只会悄悄把用户
    带到一段从未被验证过的上下文上。
    """
    timer = query_record_service.Timer()
    merged: list[tuple[float, str, Any]] = []

    if conversation.scope_type == "ASSET":
        content_hits = await content_retrieval.search_content(
            session,
            workspace_id=workspace_id,
            query=query,
            k=k * 2,
            asset_id=conversation.scope_id,
        )
        for rank, content_hit in enumerate(content_hits):
            merged.append((1.0 / (60 + rank + 1), "CONTENT", content_hit))
    else:
        # 两路检索共用同一个向量：一次提问只向量化一次。embed_query 的结果与
        # 「查哪张表」无关，分两次调用算出的数组逐位相同，纯属重复计算。
        vector = await retrieval.embed_query(query, session=session, workspace_id=workspace_id)
        knowledge_hits = await retrieval.search_by_vector(
            session, workspace_id=workspace_id, query=query, vector=vector, k=k * 2
        )
        content_hits = await content_retrieval.search_content_by_vector(
            session, workspace_id=workspace_id, query=query, vector=vector, k=k * 2
        )
        for rank, knowledge_hit in enumerate(knowledge_hits):
            merged.append((1.0 / (60 + rank + 1), "KNOWLEDGE", knowledge_hit))
        for rank, content_hit in enumerate(content_hits):
            merged.append((1.0 / (60 + rank + 1), "CONTENT", content_hit))

    merged.sort(key=lambda item: item[0], reverse=True)

    citations: list[AskCitation] = []
    lines: list[str] = []
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, UUID]] = set()
    for score, source_type, raw_hit in merged:
        hit: Any = raw_hit
        chunk_id = hit.chunk_id
        key = (source_type, chunk_id)
        if key in seen:
            continue
        seen.add(key)

        if source_type == "CONTENT":
            source_id = hit.content_id
            title = hit.title or "内容资产"
            # ContentHit 只有两个布尔位，形状对齐 SearchHit 的三值枚举
            hit_path = "BOTH" if (hit.in_vec and hit.in_fts) else ("VEC" if hit.in_vec else "FTS")
        else:
            # 内容原子没有知识资产：引用指向来源内容本身。库里 CHECK 保证
            # 两个来源至少有一个非空，这里仍然显式兜一下 —— AskCitation 的
            # source_id 是必填 uuid，漏过去就是一个 500 而不是一条坏引用。
            source_id = hit.asset_id or hit.source_asset_id
            if source_id is None:
                raise ApiError(500, "ATOM_SOURCE_MISSING", "知识条目既没有知识资产也没有来源内容")
            title = hit.item_title or hit.filename or "知识库"
            hit_path = hit.hit_path

        n = len(citations) + 1
        citations.append(
            AskCitation(
                n=n,
                source_type=source_type,  # type: ignore[arg-type]
                source_id=source_id,
                title=title,
                snippet=hit.content[:500],
                chunk_id=chunk_id,
                score=score,
            )
        )
        hits.append(
            query_record_service.hit_entry(
                rank=n,
                chunk_id=chunk_id,
                source_type=source_type,
                source_id=source_id,
                score=score,
                hit_path=hit_path,
            )
        )
        lines.append(f"[{n}] {title}\n{hit.content}")
        if len(citations) >= k:
            break

    scope = query_record_service.scope_of(conversation.scope_type, conversation.scope_id)
    snapshot = await query_record_service.capture_snapshot(
        session, workspace_id=workspace_id, scope=scope
    )
    record_id = await query_record_service.record(
        session,
        workspace_id=workspace_id,
        origin_type=query_record_service.ORIGIN_ASK,
        origin_id=conversation.id,
        actor_id=actor_id,
        intent_text=query,
        scope=scope,
        plan={
            "arms": ["VEC", "FTS"],
            "k": k,
            # ASSET 范围只有一路内容检索，没有跨源融合
            "cross_source_fusion": conversation.scope_type != "ASSET",
            "kinds": None,
            "min_score": None,
        },
        hits=hits,
        snapshot=snapshot,
        latency_ms=timer.ms,
    )

    return citations, "\n\n".join(lines), record_id


def _history_text(messages: list[ConversationMessage]) -> str:
    recent = [m for m in messages if m.content.strip()][-MAX_HISTORY:]
    return "\n".join(f"{m.role}: {m.content}" for m in recent)


async def send_message(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    conversation_id: UUID,
    user_id: UUID,
    content: str,
) -> AskSendOut:
    conversation = await _load_ask(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    history_rows = (
        (
            await session.execute(
                select(ConversationMessage)
                .where(
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.workspace_id == workspace_id,
                )
                .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
                .limit(MAX_HISTORY)
            )
        )
        .scalars()
        .all()
    )
    history = list(reversed(history_rows))

    citations, context, query_record_id = await _retrieve(
        session,
        workspace_id=workspace_id,
        conversation=conversation,
        query=content,
        actor_id=user_id,
    )

    run_id: UUID | None = None
    if citations:
        prompt = (
            f"资料：\n{context}\n\n"
            f"最近对话：\n{_history_text(history) or '（无）'}\n\n"
            f"问题：{content}\n\n"
            "请先给结论，再列依据。"
        )
        run_id = await runtime.start_run(
            runtime.RunSpec(
                workspace_id=workspace_id,
                agent_name="content_ask",
                goal=f"回答内容问题：{content[:300]}",
                max_steps=1,
                max_cost=_ASK_MAX_COST,
            )
        )
        try:
            response = await runtime.call_model(
                run_id,
                purpose=LlmPurpose.GENERATE,
                step_no=0,
                system=_SYSTEM,
                prompt=prompt,
                max_output_tokens=1200,
            )
            answer = response.text.strip()
        except BaseException as exc:
            await runtime.close_run_safely(run_id, exc)
            raise
    else:
        archived_count = await session.scalar(
            select(func.count())
            .select_from(Content)
            .where(
                Content.workspace_id == workspace_id,
                Content.status == "ARCHIVED",
                Content.deleted_at.is_(None),
            )
        )
        if archived_count:
            answer = (
                f"我在你的内容里没有找到足够依据。你有 {archived_count} 篇已归档资产，"
                "归档资产默认不参与检索；恢复后再试，或换一种问法。"
            )
        else:
            answer = "我在你的内容里没有找到足够依据。可以再导入一些相关资产，或换一种问法。"

    user_message = ConversationMessage(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        role=USER,
        kind=TEXT,
        content=content,
        extra_metadata={},
        created_by=user_id,
    )
    assistant_message = ConversationMessage(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        role=ASSISTANT,
        kind=TEXT,
        content=answer,
        extra_metadata={
            "citations": [citation.model_dump(mode="json") for citation in citations],
            "scope_type": conversation.scope_type,
            # 跨表引用用软关联，不给 conversation_messages 加列：这条 metadata
            # 只在「保存为资产」那一步被读一次，为它做一次迁移不值得。
            "query_record_id": str(query_record_id) if query_record_id else None,
        },
        created_by=user_id,
        run_id=run_id,
    )
    session.add_all([user_message, assistant_message])
    conversation.updated_at = datetime.now(UTC)
    if not conversation.title:
        conversation.title = content[:30]
    await session.flush()
    await activity_service.record(
        session,
        workspace_id=workspace_id,
        actor_id=user_id,
        source="ASK",
        event_type="ask.asked",
        importance=1,
        entity_type="conversation_message",
        entity_id=user_message.id,
        payload={
            "conversation_id": str(conversation_id),
            "query_record_id": str(query_record_id) if query_record_id else None,
            "hits": len(citations),
        },
        dedupe_key=f"ask:{user_message.id}",
    )
    await session.commit()
    await session.refresh(user_message)
    await session.refresh(assistant_message)

    if run_id is not None:
        await runtime.finish_run(run_id, output={"citations": len(citations)})

    return AskSendOut(
        user_message=_message_out(user_message),
        assistant_message=_message_out(assistant_message),
    )


async def stream_message(
    *,
    workspace_id: UUID,
    conversation_id: UUID,
    user_id: UUID,
    content: str,
) -> AsyncIterator[dict[str, Any]]:
    """ASK 流式问答：``citations`` → ``delta``* → ``done``；异常以 ``error`` 收尾。

    与 :func:`send_message` 同一条链路（检索 → 模型 → 落库），只是把模型输出
    按增量推给前端。检索与写库各是短事务，模型调用期间不持数据库连接；
    用户消息在检索阶段就落库 —— 模型中途失败时用户仍看得到自己问过什么。
    """
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    run_id: UUID | None = None
    finished = False

    async def emit(event: dict[str, Any]) -> None:
        await queue.put(event)

    async def work() -> None:
        nonlocal run_id, finished
        try:
            # ---- 1. 检索 + 落用户消息（短事务）-------------------------
            async with SessionLocal() as session:
                await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
                conversation = await _load_ask(
                    session, workspace_id=workspace_id, conversation_id=conversation_id
                )
                history_rows = (
                    (
                        await session.execute(
                            select(ConversationMessage)
                            .where(
                                ConversationMessage.conversation_id == conversation_id,
                                ConversationMessage.workspace_id == workspace_id,
                            )
                            .order_by(
                                ConversationMessage.created_at.desc(),
                                ConversationMessage.id.desc(),
                            )
                            .limit(MAX_HISTORY)
                        )
                    )
                    .scalars()
                    .all()
                )
                history = list(reversed(history_rows))
                citations, context, query_record_id = await _retrieve(
                    session,
                    workspace_id=workspace_id,
                    conversation=conversation,
                    query=content,
                    actor_id=user_id,
                )
                archived_count = 0
                if not citations:
                    archived_count = int(
                        await session.scalar(
                            select(func.count())
                            .select_from(Content)
                            .where(
                                Content.workspace_id == workspace_id,
                                Content.status == "ARCHIVED",
                                Content.deleted_at.is_(None),
                            )
                        )
                        or 0
                    )

                scope_type = conversation.scope_type
                prompt = (
                    f"资料：\n{context}\n\n"
                    f"最近对话：\n{_history_text(history) or '（无）'}\n\n"
                    f"问题：{content}\n\n"
                    "请先给结论，再列依据。"
                )
                user_message = ConversationMessage(
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    role=USER,
                    kind=TEXT,
                    content=content,
                    extra_metadata={},
                    created_by=user_id,
                )
                session.add(user_message)
                conversation.updated_at = datetime.now(UTC)
                if not conversation.title:
                    conversation.title = content[:30]
                await session.flush()
                await session.refresh(user_message)
                user_message_id = user_message.id
                user_out = _message_out(user_message).model_dump(mode="json")
                await session.commit()

            await emit(
                {
                    "type": "citations",
                    "citations": [citation.model_dump(mode="json") for citation in citations],
                }
            )

            # ---- 2. 模型调用（流式，不持 DB 连接）-----------------------
            if citations:
                run_id = await runtime.start_run(
                    runtime.RunSpec(
                        workspace_id=workspace_id,
                        agent_name="content_ask",
                        goal=f"回答内容问题：{content[:300]}",
                        max_steps=1,
                        max_cost=_ASK_MAX_COST,
                    )
                )

                async def on_delta(text: str) -> None:
                    await emit({"type": "delta", "text": text})

                response = await runtime.call_model_stream(
                    run_id,
                    purpose=LlmPurpose.GENERATE,
                    step_no=0,
                    system=_SYSTEM,
                    prompt=prompt,
                    max_output_tokens=1200,
                    on_delta=on_delta,
                )
                answer = response.text.strip()
            else:
                if archived_count:
                    answer = (
                        f"我在你的内容里没有找到足够依据。你有 {archived_count} 篇已归档资产，"
                        "归档资产默认不参与检索；恢复后再试，或换一种问法。"
                    )
                else:
                    answer = (
                        "我在你的内容里没有找到足够依据。"
                        "可以再导入一些相关资产，或换一种问法。"
                    )
                # 没有模型调用也要走 delta：前端只有一种渲染路径。
                for piece in chunk_text(answer):
                    await emit({"type": "delta", "text": piece})

            # ---- 3. 落助手消息（短事务）--------------------------------
            async with SessionLocal() as session:
                await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
                conversation = await _load_ask(
                    session, workspace_id=workspace_id, conversation_id=conversation_id
                )
                assistant_message = ConversationMessage(
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    role=ASSISTANT,
                    kind=TEXT,
                    content=answer,
                    extra_metadata={
                        "citations": [
                            citation.model_dump(mode="json") for citation in citations
                        ],
                        "scope_type": scope_type,
                        "query_record_id": str(query_record_id) if query_record_id else None,
                    },
                    created_by=user_id,
                    run_id=run_id,
                )
                session.add(assistant_message)
                conversation.updated_at = datetime.now(UTC)
                if not conversation.title:
                    conversation.title = content[:30]
                await session.flush()
                await activity_service.record(
                    session,
                    workspace_id=workspace_id,
                    actor_id=user_id,
                    source="ASK",
                    event_type="ask.asked",
                    importance=1,
                    entity_type="conversation_message",
                    entity_id=user_message_id,
                    payload={
                        "conversation_id": str(conversation_id),
                        "query_record_id": str(query_record_id) if query_record_id else None,
                        "hits": len(citations),
                    },
                    dedupe_key=f"ask:{user_message_id}",
                )
                await session.commit()
                await session.refresh(assistant_message)
                assistant_out = _message_out(assistant_message).model_dump(mode="json")

            if run_id is not None:
                await runtime.finish_run(run_id, output={"citations": len(citations)})
            finished = True
            await emit(
                {
                    "type": "done",
                    "user_message": user_out,
                    "assistant_message": assistant_out,
                }
            )
        except BaseException as exc:
            if run_id is not None and not finished:
                await runtime.close_run_safely(run_id, exc)
            if isinstance(exc, Exception):
                await emit({"type": "error", "message": str(exc)[:500]})
            else:
                raise
        finally:
            await queue.put(None)

    worker = asyncio.create_task(work())
    try:
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event
    finally:
        if not worker.done():
            worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker


async def save_answer_as_asset(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    conversation_id: UUID,
    message_id: UUID,
    user_id: UUID,
) -> AssetOut:
    await _load_ask(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    message = (
        await session.execute(
            select(ConversationMessage).where(
                ConversationMessage.id == message_id,
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if message is None:
        raise ApiError(404, "MESSAGE_NOT_FOUND", "消息不存在")
    if message.role != ASSISTANT:
        raise ApiError(409, "NOT_ASSISTANT_MESSAGE", "只能保存助手回答为资产")

    title = (message.content.strip().splitlines() or ["对话回答"])[0][:80]
    asset = await asset_service.create_asset(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=AssetCreate(
            title=title or "对话回答",
            body=message.content,
            asset_type="NOTE",
            asset_kind="DERIVED",
            summary=message.content[:200],
            source_type="CHAT",
            source_ref=f"conversation:{conversation_id}",
        ),
    )

    # 结局只有走到这里才知道：一次 ASK 在生成时只能是 HIT 或 EMPTY，
    # 「这段回答最后被存成了资产」是用户后面按的。台账里那行要跟着变，
    # 否则复用率与产出率两个统计都会偏低。
    raw_record_id = (message.extra_metadata or {}).get("query_record_id")
    if raw_record_id:
        try:
            await query_record_service.mark_outcome(
                session, UUID(str(raw_record_id)), query_record_service.OUTCOME_SAVED
            )
            # create_asset 自己 commit 过一次，这行是第二个事务 —— 回填失败
            # 不能影响「资产已经存好」这个事实，所以单独提交、单独吞异常。
            await session.commit()
        except (ValueError, TypeError):
            log.warning("ask.query_record_id_invalid", raw=str(raw_record_id))

    return asset


__all__ = [
    "create_conversation",
    "get_conversation",
    "list_conversations",
    "save_answer_as_asset",
    "send_message",
    "stream_message",
]
