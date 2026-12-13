"""Briefer：把一句「我想写点什么」变成一份可以被人改的简报。

## 为什么简报要单独一个 Agent

写正文的模型已经在想「这句话怎么说」了，此时让它同时决定「这篇文章该完成
什么」，它会给出一份和正文风格一致的简报 —— 也就是事后合理化。分成两个
任务之后，简报阶段的产出物是一份**文档**：用户可以在上面直接指着第三节说
「这个论证是错的」，而不必等到 1800 字写出来才说「不像我」。

## 为什么产出落在 conversation_messages 而不是自有表

简报是对话里的一条消息（``kind=BRIEF``，正文在 ``metadata.brief``）。
它天生是「一次来回中的一个回合」：可以有好几版，用户能看到自己改过什么，
指针 ``conversations.current_brief_message_id`` 指向最新确认的那一份。
为它单开一张表会立刻出现第二个「哪份简报是当前版」的答案。

## 幂等

租约丢失后重跑是常态路径。同一 ``task.id`` 已经产出过 BRIEF 消息就直接复用，
不重复调模型、不重复插行 —— 否则一次重跑会让对话框里出现两份一模一样的简报，
而用户会以为模型改了主意。
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select, update

from xing.agents import runtime
from xing.content.evidence import load_citable_evidence
from xing.context import builder as context_builder
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.models.content import ContentType
from xing.models.conversation import ASSISTANT, BRIEF, Conversation, ConversationMessage
from xing.models.runtime import LlmPurpose
from xing.prompts import compose
from xing.schemas.brief import BRIEF_SHAPE, BriefDoc
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "briefer"

_SYSTEM_PROMPT = compose.brief_system()

#: 简报是长 JSON（8~12 个标题 + 3~6 节大纲），1600 token 会在 outline 中途截断。
_DEFAULT_MAX_TOKENS = 4000


@handler("generate_brief")
async def generate_brief(task: TaskContext) -> dict[str, Any]:
    conversation_id = _uuid(task.input.get("conversation_id"))
    if conversation_id is None:
        raise NonRetryableError("generate_brief 需要 input.conversation_id", code="MISSING_BRIEF")

    goal = str(task.input.get("goal") or "").strip()
    if not goal:
        raise NonRetryableError("generate_brief 需要 input.goal", code="MISSING_GOAL")

    content_type = str(task.input.get("content_type") or ContentType.ARTICLE)
    instruction = str(task.input.get("instruction") or "").strip() or None

    reused = await _find_existing(task)
    if reused is not None:
        message_id, brief = reused
        log.info(
            "agent.brief_reused",
            task_id=str(task.id),
            message_id=str(message_id),
        )
        return {
            "conversation_id": str(conversation_id),
            "message_id": str(message_id),
            "brief": brief.model_dump(mode="json"),
            "reused": True,
        }

    conversation = await _load_conversation(task, conversation_id)
    # 证据与正文阶段共用一份实现：简报里写 [3]，正文里 [3] 必须是同一条。
    evidence = await load_citable_evidence(
        workspace_id=task.workspace_id, topic_id=conversation.topic_id
    )
    # 背景段同样要按选题取：这个会话挂着选题时，简报看到的「外部事实」如果
    # 是按时间取的最近几条，大纲就会围绕一批与选题无关的材料设计节次。
    context = await _load_context(
        task,
        goal=goal,
        topic_id=conversation.topic_id,
        cited_event_ids=[item.event_id for item in evidence],
    )

    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=goal,
            task_id=task.id,
            attempt=task.attempt,
            parent_run_id=_uuid(task.input.get("parent_run_id")),
            max_cost=_decimal(task.input.get("max_cost"), "0.6"),
        )
    )

    try:
        step_no = await runtime.begin_step(run_id)
        system, prompt = compose.compose_brief(
            goal=goal,
            content_type=content_type,
            context=context,
            instruction=instruction,
            evidence=evidence,
        )
        brief = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.PLAN,
            step_no=step_no,
            system=system or _SYSTEM_PROMPT,
            prompt=prompt,
            schema=BriefDoc,
            shape=BRIEF_SHAPE,
            max_output_tokens=_max_output_tokens(task),
        )
        message_id = await _save_brief(
            task,
            conversation_id=conversation_id,
            brief=brief,
            run_id=run_id,
        )
        output = {
            "conversation_id": str(conversation_id),
            "message_id": str(message_id),
            "brief": brief.model_dump(mode="json"),
        }
        await runtime.finish_run(run_id, output=output)
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise

    log.info(
        "agent.brief_done",
        task_id=str(task.id),
        message_id=str(message_id),
        sections=len(brief.outline),
    )
    return {**output, "run_id": str(run_id)}


async def _find_existing(task: TaskContext) -> tuple[UUID, BriefDoc] | None:
    """这道任务是否已经产出过简报。按 ``task_id`` 查，不按内容查。"""
    async with WorkerSession() as session:
        row = await session.scalar(
            select(ConversationMessage).where(
                ConversationMessage.task_id == task.id,
                ConversationMessage.kind == BRIEF,
            )
        )
    if row is None:
        return None
    raw = (row.extra_metadata or {}).get("brief")
    if not isinstance(raw, dict):
        # 消息在但简报读不出来：让重跑真的重算一遍，而不是返回一个空简报。
        return None
    try:
        return row.id, BriefDoc.model_validate(raw)
    except Exception:
        log.warning("agent.brief_metadata_unreadable", message_id=str(row.id))
        return None


async def _load_conversation(task: TaskContext, conversation_id: UUID) -> Conversation:
    async with WorkerSession() as session:
        conversation = await session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.workspace_id == task.workspace_id,
            )
        )
    if conversation is None:
        raise NonRetryableError(
            f"会话不存在或不属于该工作区: {conversation_id}", code="CONVERSATION_NOT_FOUND"
        )
    return conversation


async def _save_brief(
    task: TaskContext,
    *,
    conversation_id: UUID,
    brief: BriefDoc,
    run_id: UUID,
) -> UUID:
    """插一条 BRIEF 消息并把会话指针移过去。两张表在同一个事务里改。

    指针和消息必须同事务：先插消息再改指针时崩溃，会留下一份「存在但没人指向」
    的简报；反过来会指向一行不存在的数据。两种都不会报错，只会在界面上表现为
    「简报没了」或「点写正文说没有简报」。
    """
    async with WorkerSession() as session:
        message = ConversationMessage(
            workspace_id=task.workspace_id,
            conversation_id=conversation_id,
            role=ASSISTANT,
            kind=BRIEF,
            # 正文列存工作标题：列表与检索只需要一个可读的摘要，
            # 整份简报在 metadata 里，两边都存一遍迟早会不一致。
            content=brief.working_title,
            extra_metadata={
                "brief": brief.model_dump(mode="json"),
                "agent": AGENT_NAME,
                "run_id": str(run_id),
                "task_id": str(task.id),
            },
            task_id=task.id,
            run_id=run_id,
        )
        session.add(message)
        await session.flush()
        message_id = message.id

        await session.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(current_brief_message_id=message_id)
        )
        await session.commit()

    return message_id


async def _load_context(
    task: TaskContext,
    *,
    goal: str,
    topic_id: UUID | str | None = None,
    cited_event_ids: Sequence[UUID] = (),
):
    """写简报时也要知道「我是谁」。失败降级 —— 简报比背景材料重要。

    ``topic_id`` 是会话挂着的选题。它决定背景段装谁的证据：给了就只用这道
    选题采过的材料，没给才是「按时间取最近几条」。简报阶段的编号证据来自
    ``load_citable_evidence``，所以 ``cited_event_ids`` 要把那批排掉。
    """
    try:
        async with WorkerSession() as session:
            return await context_builder.build(
                session,
                workspace_id=task.workspace_id,
                query=goal,
                purpose="brief",
                topic_id=_uuid(str(topic_id)) if topic_id else None,
                exclude_event_ids=cited_event_ids,
            )
    except Exception as exc:  # noqa: BLE001
        log.warning("agent.brief_context_unavailable", task_id=str(task.id), error=str(exc)[:200])
        return None


def _max_output_tokens(task: TaskContext) -> int:
    raw = task.input.get("max_output_tokens")
    return int(raw) if raw is not None else _DEFAULT_MAX_TOKENS


def _decimal(raw: Any, default: str) -> Decimal:
    return Decimal(str(raw)) if raw is not None else Decimal(default)


def _uuid(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None


__all__ = ["AGENT_NAME", "generate_brief"]
