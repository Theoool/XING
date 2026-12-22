"""对话服务：一次写作来回的服务端逻辑。

## 三条写路径，没有 UPDATE

``conversation_messages`` 是 append-only（迁移 0016 里对
``conversation_messages`` 收回了 ``xing_app`` 的 UPDATE/DELETE）。所以：

    改简报   → 插一条新的 BRIEF 消息 + 移动 conversations 指针
    重写段落 → 插一条新的 SEGMENT 消息 + 产一个新 content_version
    聊天     → 插 user + assistant 两条

「改」在任何地方都不是 UPDATE。这不是洁癖：简报被改过五次之后，用户要能
看到「第二版说了什么」—— 而 UPDATE 之后这件事就只剩下记忆。

## 为什么聊天是同步的，简报与正文是队列

聊天不产出资产：它只产生一条消息，用户正盯着它等。走队列要等 worker
（可能没在线）、要轮询、要处理「任务排不上」的中间态 —— 而它本来只需要
一次模型调用。简报和正文都要落库、要计费、可能跑几十秒，那是队列的活。

## 幂等键怎么选

``brief`` 去重键用「请求时最后一条消息的 id」：同一状态下连点两次只排一个
任务；等简报真的产出了（多了新消息），再点就是一次真正的重生成。

``draft`` 去重键用简报消息 id：同一份简报重复点「写正文」只产一版，
改了简报自然是新任务 —— 这正是我们要的语义，不需要额外的「是否已写过」判断。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.content import intent
from xing.content import segments as segment_tools
from xing.content.length import VALID_CONTENT_TYPES
from xing.core.errors import ApiError
from xing.db.session import SessionLocal, bind_rls, commit_phase
from xing.graphs.chat import GRAPH as CHAT_GRAPH
from xing.graphs.runtime import invoke_graph, stream_graph
from xing.llm.direct import DeltaCallback
from xing.models.content import Content, ContentVersion
from xing.models.conversation import (
    ARCHIVED,
    ASSISTANT,
    BRIEF,
    NOTICE,
    OPEN,
    TEXT,
    USER,
    Conversation,
    ConversationMessage,
)
from xing.models.task import Task, TaskStatus
from xing.models.topic import Topic
from xing.prompts import compose, render
from xing.schemas.brief import BriefDoc
from xing.schemas.content import ContentRevise
from xing.schemas.conversation import (
    BriefEdit,
    BriefGenerate,
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    DraftRequest,
    MessageCreate,
    MessageOut,
    SegmentRewriteRequest,
    TaskRef,
)
from xing.schemas.task import TaskCreate
from xing.services import content_service, task_service

log = structlog.get_logger(__name__)

#: 一页消息条数。聊天面板一次显示 50 条足够；再多用户也不会往回翻。
PAGE_SIZE = 50

#: 标题自动取首条用户消息的前 N 字 —— 与 ChatGPT 一致的习惯，
#: 用户不必先想标题才能开始聊。
TITLE_CHARS = 30


def _to_out(conversation: Conversation) -> ConversationOut:
    return ConversationOut.model_validate(conversation)


def _message_out(message: ConversationMessage) -> MessageOut:
    return MessageOut.model_validate(message)


async def create(
    session: AsyncSession, *, workspace_id: UUID, user_id: UUID, payload: ConversationCreate
) -> ConversationOut:
    """建会话。

    ``content_id`` 存在时校验归属：跨租户的 content_id 在这里挡掉，
    否则后面「对着别人的文章改」会以「文章不存在」的形式在更远的地方失败。
    """
    if payload.content_id is not None:
        exists = await session.scalar(
            select(Content.id).where(
                Content.id == payload.content_id,
                Content.workspace_id == workspace_id,
                Content.deleted_at.is_(None),
            )
        )
        if exists is None:
            raise ApiError(404, "CONTENT_NOT_FOUND", "文章不存在")

    if payload.topic_id is not None:
        # 与 content_id 同一条纪律：跨租户的引用在这里挡掉。不挡的话，
        # 「从别人的选题开写」会一直走到 worker 取不到选题才失败，那时
        # 任务已经落库、已经计过费了。
        topic_exists = await session.scalar(
            select(Topic.id).where(Topic.id == payload.topic_id, Topic.workspace_id == workspace_id)
        )
        if topic_exists is None:
            raise ApiError(404, "TOPIC_NOT_FOUND", "选题不存在")

    conversation = Conversation(
        workspace_id=workspace_id,
        content_id=payload.content_id,
        topic_id=payload.topic_id,
        kind=payload.kind,
        title=payload.title,
        status=OPEN,
        created_by=user_id,
    )
    session.add(conversation)
    await session.flush()
    await session.refresh(conversation)
    return _to_out(conversation)


async def list_conversations(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID | None = None, limit: int = 30
) -> list[ConversationOut]:
    """按最近活动排序。归档的不进列表 —— 它们要靠显式查询才看得到。"""
    query = select(Conversation).where(
        Conversation.workspace_id == workspace_id, Conversation.status != ARCHIVED
    )

    if content_id is not None:
        query = query.where(Conversation.content_id == content_id)
    rows = (
        (await session.execute(query.order_by(Conversation.updated_at.desc()).limit(limit)))
        .scalars()
        .all()
    )
    return [_to_out(row) for row in rows]


async def get_detail(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID, before: UUID | None = None
) -> ConversationDetail:
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )

    query = select(ConversationMessage).where(
        ConversationMessage.conversation_id == conversation_id,
        ConversationMessage.workspace_id == workspace_id,
    )
    if before is not None:
        # 游标是「比这条更早」。(created_at, id) 二元组比较：同一毫秒内的两条
        # 消息不能因为时间戳相同就反复出现在两页里。uuidv7 单调，id 可作次序。
        anchor = await session.scalar(
            select(ConversationMessage).where(ConversationMessage.id == before)
        )
        if anchor is not None:
            query = query.where(
                (ConversationMessage.created_at < anchor.created_at)
                | (
                    (ConversationMessage.created_at == anchor.created_at)
                    & (ConversationMessage.id < anchor.id)
                )
            )

    rows = (
        (
            await session.execute(
                query.order_by(
                    ConversationMessage.created_at.desc(), ConversationMessage.id.desc()
                ).limit(PAGE_SIZE + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > PAGE_SIZE
    page = list(rows[:PAGE_SIZE])
    page.reverse()  # 渲染要旧→新，游标要新→旧

    return ConversationDetail(
        conversation=_to_out(conversation),
        messages=[_message_out(row) for row in page],
        has_more=has_more,
        current_brief=await _current_brief(session, conversation),
    )


async def archive(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID
) -> ConversationOut:
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    conversation.status = ARCHIVED
    await session.flush()
    await session.refresh(conversation)
    return _to_out(conversation)


async def rename(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID, title: str
) -> ConversationOut:
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    conversation.title = title.strip()[:200] or None
    await session.flush()
    await session.refresh(conversation)
    return _to_out(conversation)


# --- 聊天 ------------------------------------------------------------------


async def add_message(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    payload: MessageCreate,
) -> list[MessageOut]:
    """插用户消息 + 同步取一条助手回复。返回两条（顺序：用户、助手）。

    助手回复失败时**不抛错**：用户那条消息已经存下了，丢掉它才是更糟的。
    失败以一条 ``NOTICE`` 消息的形式留在对话里 —— 用户看得到「这一轮没答上来」，
    也能接着问，而不是面对一个空白的输入框怀疑自己没发出去。
    """
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )

    user_message = ConversationMessage(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        role=USER,
        kind=TEXT,
        content=payload.content.strip(),
        extra_metadata={},
        created_by=user_id,
    )
    session.add(user_message)
    if conversation.title is None:
        conversation.title = payload.content.strip()[:TITLE_CHARS]
    await commit_phase(session)
    await session.refresh(user_message)

    reply = await _act_or_chat(
        session,
        conversation=conversation,
        user_id=user_id,
        payload=payload,
    )
    session.add(reply)
    await session.flush()
    await session.refresh(reply)
    return [_message_out(user_message), _message_out(reply)]


async def stream_add_message(
    *,
    workspace_id: UUID,
    conversation_id: UUID,
    user_id: UUID,
    payload: MessageCreate,
) -> AsyncIterator[dict[str, Any]]:
    """对话修订的流式版：``delta``* → ``done``；异常以 ``error`` 收尾。

    意图是「排动作」时（改段落/整篇改写）没有模型文本，事件直接以 ``done``
    收尾 —— 前端只有一条渲染路径，不需要区分两条事件协议。助手失败依旧是
    NOTICE 消息（用户那条已经落库，不丢）。
    """
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    async def emit(event: dict[str, Any]) -> None:
        await queue.put(event)

    async def work() -> None:
        try:
            async with SessionLocal() as session:
                await bind_rls(session, user_id=user_id, workspace_id=workspace_id)
                conversation = await _require(
                    session, workspace_id=workspace_id, conversation_id=conversation_id
                )
                user_message = ConversationMessage(
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    role=USER,
                    kind=TEXT,
                    content=payload.content.strip(),
                    extra_metadata={},
                    created_by=user_id,
                )
                session.add(user_message)
                if conversation.title is None:
                    conversation.title = payload.content.strip()[:TITLE_CHARS]
                await commit_phase(session)
                await session.refresh(user_message)
                user_out = _message_out(user_message).model_dump(mode="json")

                async def on_delta(text: str) -> None:
                    await emit({"type": "delta", "text": text})

                reply = await _act_or_chat(
                    session,
                    conversation=conversation,
                    user_id=user_id,
                    payload=payload,
                    on_delta=on_delta,
                )
                session.add(reply)
                await session.flush()
                await session.refresh(reply)
                await emit(
                    {
                        "type": "done",
                        "user_message": user_out,
                        "assistant_message": _message_out(reply).model_dump(mode="json"),
                    }
                )
        except BaseException as exc:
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


async def _act_or_chat(
    session: AsyncSession,
    *,
    conversation: Conversation,
    user_id: UUID,
    payload: MessageCreate,
    on_delta: DeltaCallback | None = None,
) -> ConversationMessage:
    """一句话要么落成动作，要么就是聊天。

    这是「对话没反应」的修法：以前每一句都走同一个生成调用，所以「把第三段
    改短」只会得到一段关于第三段的建议。现在先读意图 —— 读得出来就排任务
    并把任务挂在这条消息上，前端据此显示「正在改第 3 段」；读不出来才聊天。

    动作失败（比如那一段已经不存在）时**不抛错**：用户那条消息已经在库里了，
    抛错会让整个请求失败、输入框被清空，而用户并不知道发生了什么。
    失败以一条 NOTICE 返回，把原因摆在他面前。
    """
    prompt = payload.content.strip()
    plan = _plan_of(payload) or intent.parse(prompt)
    if plan is not None and conversation.content_id is not None:
        try:
            acted = await _run_action(
                session,
                conversation=conversation,
                user_id=user_id,
                plan=plan,
                payload=payload,
            )
        except ApiError as exc:
            return _notice(
                conversation,
                user_id=user_id,
                text=f"这个改动没能排上：{exc.message}",
                error=exc.code,
            )
        if acted is not None:
            return acted

    return await _chat_reply(
        session,
        conversation=conversation,
        user_id=user_id,
        prompt=prompt,
        on_delta=on_delta,
    )


def _plan_of(payload: MessageCreate) -> intent.Action | None:
    """客户端已经指明了段落：不用再解析自然语言。

    这条路径比正则可靠得多 —— 用户在正文里点的是第几个块，前端就是从
    ``metadata.segments`` 里拿的同一个下标。让服务端再猜一次「第 3 段」指的是
    哪一块，只会多一个出错的地方。
    """
    if payload.segment_index is None:
        return None
    return intent.Action(
        kind=intent.REWRITE_SEGMENT,
        instruction=payload.content.strip(),
        explicit_index=payload.segment_index,
    )


async def _run_action(
    session: AsyncSession,
    *,
    conversation: Conversation,
    user_id: UUID,
    plan: intent.Action,
    payload: MessageCreate,
) -> ConversationMessage | None:
    content_id = conversation.content_id
    if content_id is None:
        return None

    body, version_number = await _current_body(
        session, workspace_id=conversation.workspace_id, content_id=content_id
    )
    segments = segment_tools.split(body)

    if plan.kind == intent.REWRITE_SEGMENT:
        target = _locate(segments, plan)
        if target is None:
            total = len(_body_segments(body))
            asked = plan.segment_index or (plan.explicit_index or 0) + 1
            return _notice(
                conversation,
                user_id=user_id,
                text=f"这篇正文只有 {total} 段，没有第 {asked} 段。",
                error="SEGMENT_OUT_OF_RANGE",
            )
        ordinal = _ordinal_of(segments, target.index)
        ref = await enqueue_segment_rewrite(
            session,
            workspace_id=conversation.workspace_id,
            user_id=user_id,
            conversation_id=conversation.id,
            payload=SegmentRewriteRequest(
                # 客户端说「我看着 v3 点的」就按 v3 定位：worker 据此比对 hash。
                base_version=payload.base_version or version_number,
                segment_index=target.index,
                segment_hash=payload.segment_hash or target.hash,
                instruction=plan.instruction,
            ),
        )
        action = {
            "kind": plan.kind,
            "segment_index": target.index,
            "segment_ordinal": ordinal,
            "base_version": payload.base_version or version_number,
        }
        text = plan.describe(ordinal)
    else:
        ref = await content_service.revise_content(
            session,
            workspace_id=conversation.workspace_id,
            user_id=user_id,
            content_id=content_id,
            payload=ContentRevise(instruction=plan.instruction, base_version=version_number),
            conversation_id=conversation.id,
        )
        action = {"kind": intent.REVISE_DOCUMENT, "base_version": version_number}
        text = plan.describe()

    return ConversationMessage(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        role=ASSISTANT,
        kind=TEXT,
        content=text,
        extra_metadata={"action": {**action, "task_id": str(ref.task_id)}},
        task_id=ref.task_id,
        created_by=user_id,
    )


def _notice(
    conversation: Conversation, *, user_id: UUID, text: str, error: str
) -> ConversationMessage:
    return ConversationMessage(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        role=ASSISTANT,
        kind=NOTICE,
        content=text,
        extra_metadata={"error": error},
        created_by=user_id,
    )


async def _current_body(
    session: AsyncSession, *, workspace_id: UUID, content_id: UUID
) -> tuple[str, int]:
    """取当前版本的正文与版号。动作要按「用户正看着的那一版」定位。"""
    row = (
        await session.execute(
            select(ContentVersion.body, ContentVersion.version_number)
            .join(Content, Content.id == ContentVersion.content_id)
            .where(
                Content.id == content_id,
                Content.workspace_id == workspace_id,
                ContentVersion.version_number == Content.current_version_number,
                Content.deleted_at.is_(None),
            )
        )
    ).first()
    if row is None:
        raise ApiError(404, "CONTENT_NOT_FOUND", "这篇文章还没有正文版本")
    return str(row.body), int(row.version_number)


def _body_segments(body: str) -> list[segment_tools.Segment]:
    """用户口中的「段」不含标题和分隔线。

    切分器把 ``# 标题`` 也算一段（它确实是一个独立的块），但没人会说「第一段
    是标题」。所以数段时跳过 heading 与 rule —— 否则用户说「第二段」时会被
    定位到第一段正文的末尾。
    """
    return [
        segment
        for segment in segment_tools.split(body)
        if segment.kind not in (segment_tools.HEADING, segment_tools.RULE)
    ]


def _locate(
    segments: list[segment_tools.Segment], plan: intent.Action
) -> segment_tools.Segment | None:
    """把动作落到一个具体的段上。

    两条路：客户端给了切分下标（用户在正文里点的），或者用户自己说了「第 N 段」。
    前者直接取，后者按正文序号取。两条路都拒绝标题与分隔线 —— 客户端不会派发
    它们，但直连 API 可能传上来，改标题和改论证不是一个动作。
    """
    if plan.explicit_index is not None:
        if not 0 <= plan.explicit_index < len(segments):
            return None
        segment = segments[plan.explicit_index]
        return None if segment.kind in (segment_tools.HEADING, segment_tools.RULE) else segment

    if plan.segment_index is not None:
        body = [s for s in segments if s.kind not in (segment_tools.HEADING, segment_tools.RULE)]
        if 1 <= plan.segment_index <= len(body):
            return body[plan.segment_index - 1]
    return None


def _ordinal_of(segments: list[segment_tools.Segment], index: int) -> int | None:
    """切分下标 → 用户看到的「第几段」。"""
    seen = 0
    for segment in segments:
        if segment.kind in (segment_tools.HEADING, segment_tools.RULE):
            continue
        seen += 1
        if segment.index == index:
            return seen
    return None


async def _chat_reply(
    session: AsyncSession,
    *,
    conversation: Conversation,
    user_id: UUID,
    prompt: str,
    on_delta: DeltaCallback | None = None,
) -> ConversationMessage:
    """一次对话调用（``graphs/chat.py`` 单节点图）。历史取最近 20 条，含刚插进去的那条用户消息。"""
    history = await _recent_history(session, conversation.id)
    system, text = compose.compose_chat(history=history)
    run_id: UUID | None = None
    try:
        if on_delta is None:
            out = await invoke_graph(
                CHAT_GRAPH,
                None,
                workspace_id=conversation.workspace_id,
                user_id=user_id,
                agent_name="chat",
                input={"system": system, "prompt": text},
                goal=prompt[:500],
                max_cost=_CHAT_MAX_COST,
            )
            run_id = UUID(str(out["run_id"]))
            answer = str(out.get("answer") or "").strip()
        else:
            parts: list[str] = []
            async for event in stream_graph(
                CHAT_GRAPH,
                None,
                workspace_id=conversation.workspace_id,
                user_id=user_id,
                agent_name="chat",
                input={"system": system, "prompt": text},
                goal=prompt[:500],
                max_cost=_CHAT_MAX_COST,
            ):
                if event.run_id and run_id is None:
                    run_id = UUID(event.run_id)
                if event.type == "delta" and event.content:
                    parts.append(event.content)
                    await on_delta(event.content)
                elif event.type == "error":
                    raise RuntimeError(event.message or "模型调用失败")
            answer = "".join(parts).strip()
        content = answer or "（模型没有返回内容）"
        kind = TEXT
        metadata: dict[str, Any] = {"run_id": str(run_id) if run_id else None}
    except Exception as exc:  # noqa: BLE001  —— 聊天失败不该把用户消息一起丢掉
        log.warning("chat.turn_failed", conversation_id=str(conversation.id), error=str(exc)[:200])
        content = f"这一轮没能答上来：{exc}"[:1000]
        kind = NOTICE
        metadata = {"error": str(exc)[:500]}

    return ConversationMessage(
        workspace_id=conversation.workspace_id,
        conversation_id=conversation.id,
        role=ASSISTANT,
        kind=kind,
        content=content,
        extra_metadata=metadata,
        created_by=user_id,
    )

_CHAT_MAX_COST = Decimal("0.2")


async def _recent_history(session: AsyncSession, conversation_id: UUID) -> list[tuple[str, str]]:
    rows = (
        (
            await session.execute(
                select(ConversationMessage)
                .where(
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.kind == TEXT,
                )
                .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    return [(row.role, row.content) for row in reversed(rows)]


# --- 简报 ------------------------------------------------------------------


async def enqueue_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    payload: BriefGenerate,
) -> TaskRef:
    """排一个生成简报的任务。

    ``goal`` 取自会话里最近一条用户消息：用户开头说的那句「我想写一篇关于 X 的」
    就是目标，不需要在点「生成简报」时再填一遍。没有用户消息时用会话标题兜底，
    两者都没有才报 422。
    """
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    if payload.content_type not in VALID_CONTENT_TYPES:
        raise ApiError(422, "BAD_CONTENT_TYPE", f"未知 content_type: {payload.content_type}")

    goal = await _goal_for(session, conversation)
    tail = await _tail_message_id(session, conversation.id)

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type="generate_brief",
            input={
                "conversation_id": str(conversation.id),
                "goal": goal,
                "content_type": payload.content_type,
                "instruction": payload.instruction,
            },
            dedup_key=await _retry_aware_key(
                session,
                workspace_id=workspace_id,
                base=_dedup("brief", conversation.id, tail or conversation.id),
            ),
            assigned_agent="briefer",
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def edit_brief(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    payload: BriefEdit,
) -> MessageOut:
    """改简报 = 插一条新的 BRIEF 消息 + 移动指针。

    ``role`` 用 ``assistant`` 而不是 ``user``：对话框里只有一种「简报气泡」，
    前端不必为「人改的」和「模型给的」写两套渲染。是谁改的记在
    ``metadata.source`` / ``metadata.edited_by`` 里 —— 这是审计信息，
    不该由气泡的样式来承担。
    """
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )

    message = ConversationMessage(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        role=ASSISTANT,
        kind=BRIEF,
        content=payload.brief.working_title,
        extra_metadata={
            "brief": payload.brief.model_dump(mode="json"),
            "source": "human",
            "edited_by": str(user_id),
            "change_summary": payload.change_summary,
        },
        created_by=user_id,
    )
    session.add(message)
    await session.flush()
    conversation.current_brief_message_id = message.id
    await session.flush()
    await session.refresh(message)
    return _message_out(message)


async def enqueue_draft(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    payload: DraftRequest,
    origin: str | None = None,
) -> TaskRef:
    """按某份简报排一个写正文的任务。

    ``brief_doc`` 整个塞进任务入参：worker 不该为了读简报再查一次库
    （那会把「用户确认的是哪一版」变成一次可能被并发改写的读）。
    """
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    if payload.content_type not in VALID_CONTENT_TYPES:
        raise ApiError(422, "BAD_CONTENT_TYPE", f"未知 content_type: {payload.content_type}")

    brief_message_id = payload.brief_message_id or conversation.current_brief_message_id
    if brief_message_id is None:
        raise ApiError(409, "NO_BRIEF", "还没有确认过的简报，先让模型写一份")

    brief = await _brief_of(session, workspace_id=workspace_id, message_id=brief_message_id)
    title = (payload.title or brief.working_title).strip()[:200]

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type="write_content",
            input={
                "title": title,
                "brief": render.format_brief(brief),
                "brief_doc": brief.model_dump(mode="json"),
                "brief_message_id": str(brief_message_id),
                "content_type": payload.content_type,
                "conversation_id": str(conversation.id),
                "topic_id": str(conversation.topic_id) if conversation.topic_id else None,
                # 入口标记：审计脚本靠它区分「选题链」与「对话/创意链」。
                # 用 topic_id 判断入口会在创意卡有了选题之后失效。
                "origin": origin or "CHAT",
            },
            dedup_key=await _retry_aware_key(
                session,
                workspace_id=workspace_id,
                base=_dedup("draft", conversation.id, brief_message_id),
            ),
            assigned_agent="writer",
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


async def enqueue_segment_rewrite(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    payload: SegmentRewriteRequest,
) -> TaskRef:
    """排一个「重写第 N 段」的任务。

    ``segment_hash`` 原样带进任务：真正的比对发生在 worker 里（它要重新切分
    当前版本）。放在这里比对没有意义 —— 从这次请求到 worker 真正开始改之间，
    别人依然可能存一版新稿。
    """
    conversation = await _require(
        session, workspace_id=workspace_id, conversation_id=conversation_id
    )
    if conversation.content_id is None:
        raise ApiError(409, "NO_CONTENT", "这个会话还没有成稿，先按简报写一版正文")

    task = await task_service.create_task(
        session,
        workspace_id=workspace_id,

        created_by=user_id,
        payload=TaskCreate(
            task_type="rewrite_segment",
            input={
                "content_id": str(conversation.content_id),
                "base_version": payload.base_version,
                "segment_index": payload.segment_index,
                "segment_hash": payload.segment_hash,
                "instruction": payload.instruction,
                "conversation_id": str(conversation.id),
                "actor_id": str(user_id),
            },
            # 幂等键带上 hash 与指令：同一段、同一版本、同一句要求点两次只排一个；
            # 换了说法就是一次新的改写。
            dedup_key=await _retry_aware_key(
                session,
                workspace_id=workspace_id,
                base=(
                    f"segment:{conversation.id}:{payload.base_version}:"
                    f"{payload.segment_index}:{payload.segment_hash}:"
                    f"{_hash(payload.instruction)}"
                ),
            ),
            assigned_agent="rewriter",
        ),
    )
    return TaskRef(task_id=task.id, dedup_key=task.dedup_key)


# --- 内部 ------------------------------------------------------------------


async def _require(
    session: AsyncSession, *, workspace_id: UUID, conversation_id: UUID
) -> Conversation:
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.workspace_id == workspace_id
        )
    )
    if conversation is None:
        raise ApiError(404, "CONVERSATION_NOT_FOUND", "会话不存在")
    return conversation


async def _current_brief(session: AsyncSession, conversation: Conversation) -> BriefDoc | None:
    if conversation.current_brief_message_id is None:
        return None
    raw = await session.scalar(
        select(ConversationMessage.extra_metadata).where(
            ConversationMessage.id == conversation.current_brief_message_id
        )
    )
    return _parse_brief(raw)


async def _brief_of(session: AsyncSession, *, workspace_id: UUID, message_id: UUID) -> BriefDoc:
    raw = await session.scalar(
        select(ConversationMessage.extra_metadata).where(
            ConversationMessage.id == message_id,
            ConversationMessage.workspace_id == workspace_id,
        )
    )
    if raw is None:
        raise ApiError(404, "BRIEF_NOT_FOUND", "简报不存在")
    brief = _parse_brief(raw)
    if brief is None:
        raise ApiError(409, "BRIEF_UNREADABLE", "这条消息里没有可用的简报")
    return brief


def _parse_brief(raw: Any) -> BriefDoc | None:
    if not isinstance(raw, dict):
        return None
    payload = raw.get("brief")
    if not isinstance(payload, dict):
        return None
    try:
        return BriefDoc.model_validate(payload)
    except Exception:
        # 简报契约变过之后，旧消息里的 brief 可能读不出来。这不该让整个会话
        # 详情 500 —— 前端拿到 current_brief=null 会退回「再生成一份」。
        return None


async def _goal_for(session: AsyncSession, conversation: Conversation) -> str:
    """这次要写的目标。最近一条用户消息优先，其次标题。"""
    content = await session.scalar(
        select(ConversationMessage.content)
        .where(
            ConversationMessage.conversation_id == conversation.id,
            ConversationMessage.role == USER,
        )
        .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
        .limit(1)
    )
    goal = (content or "").strip() or (conversation.title or "").strip()
    if not goal:
        raise ApiError(422, "NO_GOAL", "先说一句要写什么，再生成简报")
    return goal


async def _tail_message_id(session: AsyncSession, conversation_id: UUID) -> UUID | None:
    return await session.scalar(
        select(ConversationMessage.id)
        .where(ConversationMessage.conversation_id == conversation_id)
        .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
        .limit(1)
    )


def _dedup(kind: str, conversation_id: UUID, anchor: UUID) -> str:
    """幂等键：种类 + 会话 + 锚点。

    锚点是「这次请求基于的最后一个已知状态」。同一状态下重复点得到同一个键；
    状态变了（多了一条消息）就是新键 —— 不需要额外的「是否已生成过」判断。
    长度压在 200 以内（``dedup_key`` 列的契约）。
    """
    return f"{kind}:{conversation_id}:{anchor}"


#: 这两个状态意味着「这条任务不会再自己往前走了」。只有它们才允许换键重排 ——
#: SUCCEEDED 重排会让一份简报写两遍正文，RUNNING 重排会让两个 worker 同时改同一篇。
_DEAD_STATUSES = (TaskStatus.FAILED, TaskStatus.CANCELLED)


async def _retry_aware_key(session: AsyncSession, *, workspace_id: UUID, base: str) -> str:
    """失败过的任务换一个键重排，其余情况沿用原键。

    ``dedup_key`` 是唯一索引，``create_task`` 撞键时返回**既有行** —— 不看状态。
    于是「模型网关抖了一下，简报任务 FAILED」之后，用户再点「生成简报」拿到的
    还是那条失败任务，界面表现为「点了没反应」。这一步就是为了让重试真的重试。

    后缀用递增数字而不是随机串：同一份简报的第几次重试在库里是可读的，
    排查「为什么重试了五次」时不用猜。
    """
    status = await session.scalar(
        select(Task.status).where(Task.workspace_id == workspace_id, Task.dedup_key == base)
    )
    if status is None or status not in _DEAD_STATUSES:
        return base

    for attempt in range(2, 20):
        candidate = f"{base}#r{attempt}"
        row = await session.scalar(
            select(Task.status).where(
                Task.workspace_id == workspace_id, Task.dedup_key == candidate
            )
        )
        if row is None or row not in _DEAD_STATUSES:
            return candidate

    # 极端情况（重试 18 次全失败）：给一个不会撞键的收尾键。
    return f"{base}#x{uuid4().hex[:8]}"[:200]


def _hash(text: str) -> str:
    """短摘要：只用于幂等键，不用于任何安全判断。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


__all__ = [
    "add_message",
    "archive",
    "create",
    "edit_brief",
    "enqueue_brief",
    "enqueue_draft",
    "enqueue_segment_rewrite",
    "get_detail",
    "list_conversations",
    "rename",
    "stream_add_message",
]
