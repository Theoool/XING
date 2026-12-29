"""改写域的 helper（原 ``agents/rewriter.py`` 的 helper 部分，G1 搬到这里）。

``rewrite_segment`` / ``rewrite_content`` 只剩图实现（worker/graph_rewrite.py）；
本模块是它们仍要用到的取数 / 分段 / 合并 / 落库 helper。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.content import segments as segment_tools
from xing.content.evidence import load_citable_evidence
from xing.content.length import guide_for
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.editorial.gates import check_grounding
from xing.models.content import Content, ContentVersion
from xing.models.conversation import ASSISTANT, SEGMENT, TEXT, ConversationMessage
from xing.models.core import WorkspaceMember, WorkspaceRole
from xing.schemas.brief import BriefDoc
from xing.schemas.task import TaskCreate
from xing.services import content_service, task_service, voice_service
from xing.worker.context import TaskContext

log = structlog.get_logger(__name__)

AGENT_NAME = "rewriter"


async def _style_block(task: TaskContext, content_type: str) -> str:
    """改写时的风格包：硬约束 + 整篇原文范文。取不到就空串，不阻断改写。

    与写稿主链路用同一个 ``style_pack``：改写最容易把作者语感改没，
    只给统计习惯和禁令救不回来，必须让模型读到作者本人写的整篇原文。
    """
    try:
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
            async with WorkerSession() as session:
                return (
                    await voice_service.style_pack(
                        session,
                        workspace_id=task.workspace_id,
                        content_type=content_type,
                    )
                    or ""
                )
    except Exception as exc:  # noqa: BLE001 —— 风格取不到不能挡住改写
        log.warning(
            "agent.rewrite_style_unavailable",
            task_id=str(task.id),
            error=str(exc)[:200],
        )
        return ""


async def _voice_shape(task: TaskContext, content_type: str) -> Any:
    """改写时也要知道作者的段落/小标题形态，否则改一次就被体裁模板改回报告体。"""
    try:
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
            async with WorkerSession() as session:
                return await voice_service.voice_shape(
                    session, workspace_id=task.workspace_id, content_type=content_type
                )
    except Exception as exc:  # noqa: BLE001 —— 取不到就按体裁模板原样改
        log.warning(
            "agent.rewrite_voice_shape_unavailable",
            task_id=str(task.id),
            error=str(exc)[:200],
        )
        return None


async def _capture_rewrite_style(
    task: TaskContext,
    *,
    content_id: UUID,
    actor_id: UUID,
    base_version: int,
    new_version: int,
) -> None:
    """把「按用户要求改写出来的这一版」记成一条弱信号。

    ``origin=SELECTION`` 而不是 ``USER_REVISION``：文本是模型写的，用户只是
    提出了方向并保留了结果。它先入库用于审计与以后的 GEPA，但 ``derive_voice``
    只消费人亲手改的稿子 —— 否则模型会把自己的口吻当成作者的习惯学回去。

    与 ``content_service._capture_style_feedback`` 一样，失败只记日志：
    改写已经落库，学习是附带的。
    """
    try:
        with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
            async with WorkerSession() as session:
                await task_service.create_task(
                    session,
                    workspace_id=task.workspace_id,
                    created_by=actor_id,
                    payload=TaskCreate(
                        task_type="capture_style_feedback",
                        priority=30,
                        input={
                            "content_id": str(content_id),
                            "base_version": base_version,
                            "new_version": new_version,
                            "origin": "SELECTION",
                        },
                        dedup_key=f"{content_id}:v{new_version}:rewrite-style",
                    ),
                )
    except Exception as exc:  # noqa: BLE001 —— 学习失败不能挡住改写
        log.warning(
            "agent.rewrite_style_skipped",
            content_id=str(content_id),
            version=new_version,
            error=str(exc)[:200],
        )


def _ordinal_of(segments: list[segment_tools.Segment], index: int) -> int | None:
    """切分下标 → 用户口中的「第几段」：标题与分隔线不算。"""
    seen = 0
    for segment in segments:
        if segment.kind in (segment_tools.HEADING, segment_tools.RULE):
            continue
        seen += 1
        if segment.index == index:
            return seen
    return None


def _split(*, body: str, content_id: UUID) -> list[segment_tools.Segment]:
    parsed = segment_tools.split(body)
    if not segment_tools.verify(body, parsed):
        # 切分器与原文不自洽：继续改下去可能动到别的段。这类错误只可能是
        # 切分逻辑本身退化（改坏了），宁可整次失败也不要产出脏版本。
        raise NonRetryableError(f"正文切分与原文不自洽: {content_id}", code="SEGMENT_SPLIT_INVALID")
    if not parsed:
        raise NonRetryableError(f"正文是空的，没有可改的段: {content_id}", code="EMPTY_BODY")
    return parsed


def _merge(*, body: str, index: int, text: str, expect_hash: str) -> str:
    try:
        return segment_tools.replace(body, index, text, expect_hash=expect_hash)
    except ValueError as exc:
        # 合并后的三道断言失败：改写污染了别处，或新文本改变了段数。
        raise NonRetryableError(str(exc), code="SEGMENT_MERGE_REJECTED") from exc


async def _existing_rewrite(
    task: TaskContext, *, content_id: UUID, segment_index: int | None
) -> dict[str, Any] | None:
    """租约失代重跑时复用同一任务已提交的版本，不重复调模型/发消息。"""
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            row = (
                await session.execute(
                    select(
                        ContentVersion.version_number,
                        ContentVersion.extra_metadata,
                    ).where(
                        ContentVersion.workspace_id == task.workspace_id,
                        ContentVersion.content_id == content_id,
                        ContentVersion.source_task_id == task.id,
                    )
                )
            ).first()
    if row is None:
        return None
    meta = row.extra_metadata or {}
    output: dict[str, Any] = {
        "content_id": str(content_id),
        "version_number": int(row.version_number),
        "reused": True,
    }
    if segment_index is not None:
        output["segment_index"] = segment_index
    if meta.get("run_id"):
        output["run_id"] = str(meta["run_id"])
    return output


async def _load_snapshot(
    task: TaskContext, *, content_id: UUID, version_number: int
) -> tuple[Any, str]:
    """一次取回「那一版的正文 / 溯源」和「这篇的类型」。

    返回 ``row`` 而不是 ORM 对象：会话一关，ORM 实例的可访问属性就是
    「碰巧还没过期的那些」—— 那种依赖在加一个字段时立刻变成 MissingGreenlet。
    """
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            row = (
                await session.execute(
                    select(
                        ContentVersion.version_number,
                        ContentVersion.body,
                        ContentVersion.extra_metadata,
                        Content.content_type,
                    )
                    .join(Content, Content.id == ContentVersion.content_id)
                    .where(
                        ContentVersion.content_id == content_id,
                        ContentVersion.workspace_id == task.workspace_id,
                        ContentVersion.version_number == version_number,
                        Content.deleted_at.is_(None),
                    )
                )
            ).first()
    if row is None:
        raise NonRetryableError(
            f"版本不存在: {content_id} v{version_number}", code="VERSION_NOT_FOUND"
        )
    return row, str(row.content_type)


def _brief_of(version: Any) -> BriefDoc | None:
    raw = (version.extra_metadata or {}).get("brief_doc")
    if not isinstance(raw, dict):
        return None
    try:
        return BriefDoc.model_validate(raw)
    except Exception:
        # 简报读不出来不该阻止改一段：给模型的全局感会少一点，但改动仍然落得下。
        return None


async def _grounding_metadata(task: TaskContext, *, content_id: UUID, body: str) -> dict[str, Any]:
    """重算这一版的接地指标。

    改写版如果没有 ``grounding``，G6 会判「缺少机检结果」，于是每一次修订都
    注定再触发一轮修订 —— 两轮额度烧完，稿子却没被真正检查过。指标必须跟着
    正文一起写进版本，而不是只在初稿上算一次。
    """
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            topic_id = await session.scalar(
                select(Content.topic_id).where(
                    Content.id == content_id, Content.workspace_id == task.workspace_id
                )
            )
    evidence = await load_citable_evidence(workspace_id=task.workspace_id, topic_id=topic_id)
    report = check_grounding(
        body=body,
        evidence_count=len(evidence),
        evidence_chars=sum(len(item.body) for item in evidence),
        valid_indices={item.index for item in evidence},
        chars=len("".join(body.split())),
    )
    return report.as_dict()


async def _save_version(
    task: TaskContext,
    *,
    content_id: UUID,
    body: str,
    actor_id: UUID,
    run_id: UUID,
    index: int,
    instruction: str,
    previous: Any,
) -> int:
    """新版本走 ``content_service.add_version``：版本号必须在行锁内递增。"""
    parsed = segment_tools.split(body)
    grounding = await _grounding_metadata(task, content_id=content_id, body=body)
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            updated = await content_service.add_version(
                session,
                workspace_id=task.workspace_id,
                content_id=content_id,
                user_id=actor_id,
                body=body,
                title=None,
                change_summary=f"改写第 {index + 1} 段：{instruction}"[:200],
                source_task_id=task.id,
                extra_metadata={
                    "task_id": str(task.id),
                    "run_id": str(run_id),
                    "agent": AGENT_NAME,
                    # 沿用上一版的溯源信息：只改一段不该丢掉「这版照哪份简报写的」。
                    "brief_doc": (previous.extra_metadata or {}).get("brief_doc"),
                    "evidence_event_ids": (previous.extra_metadata or {}).get("evidence_event_ids"),
                    "char_count": len("".join(body.split())),
                    "rewritten_segment": index,
                    "base_version": previous.version_number,
                    "grounding": grounding,
                    # 段落快照：前端据此渲染「每段的铅笔」，也用它的 hash 做漂移检测。
                    "segments": [
                        {"index": s.index, "kind": s.kind, "hash": s.hash, "text": s.text}
                        for s in parsed
                    ],
                },
            )
    return updated.current_version_number


async def _save_revised(
    task: TaskContext,
    *,
    content_id: UUID,
    body: str,
    actor_id: UUID,
    run_id: UUID,
    instruction: str,
    previous: Any,
    content_type: str,
) -> int:
    """整篇改写的新版本。结构与 ``_save_version`` 一致，差异只在溯源字段：
    标记 ``rewritten_scope=document``，让「这一版是整篇重来的」可查。
    """
    parsed = segment_tools.split(body)
    grounding = await _grounding_metadata(task, content_id=content_id, body=body)
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            updated = await content_service.add_version(
                session,
                workspace_id=task.workspace_id,
                content_id=content_id,
                user_id=actor_id,
                body=body,
                title=None,
                change_summary=f"整篇改写：{instruction}"[:200],
                source_task_id=task.id,
                extra_metadata={
                    "task_id": str(task.id),
                    "run_id": str(run_id),
                    "agent": AGENT_NAME,
                    "brief_doc": (previous.extra_metadata or {}).get("brief_doc"),
                    "evidence_event_ids": (previous.extra_metadata or {}).get("evidence_event_ids"),
                    "char_count": len("".join(body.split())),
                    "length_floor": guide_for(content_type, _max_chars(task)).floor,
                    "length_target": guide_for(content_type, _max_chars(task)).target,
                    "length_ceiling": guide_for(content_type, _max_chars(task)).ceiling,
                    "max_chars": _max_chars(task),
                    "rewritten_scope": "document",
                    "base_version": previous.version_number,
                    "grounding": grounding,
                    "segments": [
                        {"index": s.index, "kind": s.kind, "hash": s.hash, "text": s.text}
                        for s in parsed
                    ],
                },
            )
    return updated.current_version_number


async def _note_in_conversation(
    task: TaskContext,
    *,
    content_id: UUID,
    version_number: int,
    index: int | None,
    text: str,
    ordinal: int | None = None,
) -> None:
    """对话里留一条记录。没关联会话时跳过 —— 编辑器里直接改也走这条路。

    ``index`` 为空表示整篇改写：此时不把整篇文章塞进对话（那会把消息流
    变成正文的第二份副本），只留一句「存成第几版」。

    按段改也只留一句「已改第 N 段」。这条消息的用处是**让用户知道刚才那次
    改动落地了、落在哪一版**，而不是再读一遍新段落 —— 新段落就在正文里，
    对话里再贴一遍只会把消息流撑长，在窄栏里尤其难读。
    """
    conversation_id = _uuid(task.input.get("conversation_id"))
    if conversation_id is None:
        return
    whole = index is None
    shown = ordinal if ordinal is not None else (None if index is None else index + 1)
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            session.add(
                ConversationMessage(
                    workspace_id=task.workspace_id,
                    conversation_id=conversation_id,
                    role=ASSISTANT,
                    kind=TEXT if whole else SEGMENT,
                    content=(
                        f"已按你的要求整篇改了一版，存为 v{version_number}。"
                        if whole
                        else f"已改第 {shown} 段，存为 v{version_number}。旧版留在版本历史里。"
                    ),
                    extra_metadata={
                        "content_id": str(content_id),
                        "version_number": version_number,
                        "segment_index": index,
                        "segment_ordinal": None if whole else shown,
                        "scope": "document" if whole else "segment",
                        "preview": str(text)[:280],
                        "task_id": str(task.id),
                    },
                    task_id=task.id,
                )
            )
            await session.flush()


async def _resolve_actor(task: TaskContext) -> UUID:
    """谁做的这次改写：优先入参，其次工作区 OWNER。

    与 writer 同一策略 —— ``content_versions.created_by`` 要挂到真实用户，
    否则「Agent 写的」和「人写的」在审计里分不开。
    """
    raw = task.input.get("actor_id")
    if raw:
        return UUID(str(raw))

    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            owner = await session.scalar(
                select(WorkspaceMember.user_id).where(
                    WorkspaceMember.workspace_id == task.workspace_id,
                    WorkspaceMember.role == WorkspaceRole.OWNER,
                )
            )
    if owner is None:
        raise NonRetryableError("工作区没有 OWNER，无法记录改写人", code="NO_ACTOR")
    return owner


def _max_output_tokens(task: TaskContext, content_type: str) -> int:
    raw = task.input.get("max_output_tokens")
    if raw is not None:
        return int(raw)
    # 只改一段，给整篇的预算太浪费；按类型档位的一半，够写出最长的一节。
    return max(800, guide_for(content_type, _max_chars(task)).max_tokens // 2)


def _max_chars(task: TaskContext) -> int | None:
    raw = task.input.get("max_chars")
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 200 else None


async def _citable_evidence(
    task: TaskContext, *, content_id: UUID
) -> list[Any]:
    with bind_worker_tenant(workspace_id=task.workspace_id, user_id=task.created_by):
        async with WorkerSession() as session:
            topic_id = await session.scalar(
                select(Content.topic_id).where(
                    Content.id == content_id, Content.workspace_id == task.workspace_id
                )
            )
    return await load_citable_evidence(
        workspace_id=task.workspace_id, topic_id=topic_id
    )


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise NonRetryableError(f"需要整数: {value!r}", code="BAD_INPUT") from exc


def _decimal(raw: Any, default: str) -> Decimal:
    return Decimal(str(raw)) if raw is not None else Decimal(default)


def _uuid(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None


__all__ = ["AGENT_NAME"]
