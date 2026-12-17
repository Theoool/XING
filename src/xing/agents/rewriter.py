"""Segment rewriter：只改一段，别的字一个不动。

## 为什么这件事必须由服务端定位

「把第三段改得更口语」如果交给模型自己数段落，它数错的时候不会报错 ——
只会安静地改掉另一段。所以这里是三条硬约束叠在一起：

1. **坐标只来自服务端**：``segment_index`` 由前端从当前版本的
   ``metadata.segments`` 里取，服务端重新切分后按同一个下标定位。模型拿到的
   是「第 3 / 7 段的原文」，它没有机会重新数。
2. **合并前比对 hash**：``segment_hash`` 由前端回传。不匹配说明「用户看着
   v3 的第 3 段点了重写，而别人已经存了 v4」—— 这时改下去会改错段，
   所以直接失败，让前端刷新。
3. **合并后重新切分再断言**：段数不变、非目标段 hash 全等。前两条防的是
   「改错段」，这一条防的是「改对了段却动了别处」。

## 为什么产出是新版本而不是原地改

``content_versions`` 是不可变快照。原地改会让「上一版说了什么」消失，
而用户点「重写第三段」之后最想做的事就是对比 —— 没有旧版就没有对比。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import select

from xing.agents import runtime
from xing.content import segments as segment_tools
from xing.content.evidence import load_citable_evidence
from xing.content.length import guide_for
from xing.core.errors import NonRetryableError
from xing.db.worker import WorkerSession
from xing.editorial.gates import check_grounding
from xing.models.content import Content, ContentVersion
from xing.models.conversation import ASSISTANT, SEGMENT, TEXT, ConversationMessage
from xing.models.core import WorkspaceMember, WorkspaceRole
from xing.models.runtime import LlmPurpose
from xing.prompts import compose
from xing.schemas.brief import BriefDoc
from xing.schemas.task import TaskCreate
from xing.services import content_service, task_service, voice_service
from xing.worker.context import TaskContext
from xing.worker.handlers import handler

log = structlog.get_logger(__name__)

AGENT_NAME = "rewriter"


@handler("rewrite_segment")
async def rewrite_segment(task: TaskContext) -> dict[str, Any]:
    content_id = _uuid(task.input.get("content_id"))
    if content_id is None:
        raise NonRetryableError("rewrite_segment 需要 input.content_id", code="MISSING_CONTENT")

    base_version = _int(task.input.get("base_version"))
    index = _int(task.input.get("segment_index"))
    expect_hash = str(task.input.get("segment_hash") or "").strip() or None
    instruction = str(task.input.get("instruction") or "").strip()
    if not instruction:
        raise NonRetryableError(
            "rewrite_segment 需要 input.instruction", code="MISSING_INSTRUCTION"
        )

    reused = await _existing_rewrite(task, content_id=content_id, segment_index=index)
    if reused is not None:
        return reused

    snapshot = await _load_snapshot(task, content_id=content_id, version_number=base_version)
    version, content_type = snapshot
    brief = _brief_of(version)

    parsed = _split(body=version.body, content_id=content_id)
    if not 0 <= index < len(parsed):
        raise NonRetryableError(f"段落下标越界: {index} / {len(parsed)}", code="SEGMENT_NOT_FOUND")
    target = parsed[index]
    if expect_hash is not None and target.hash != expect_hash:
        raise NonRetryableError(
            f"段落已变化（期望 {expect_hash}，实际 {target.hash}）", code="SEGMENT_DRIFT"
        )

    actor_id = await _resolve_actor(task)
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"改写第 {index + 1} 段：{instruction}"[:500],
            task_id=task.id,
            attempt=task.attempt,
            parent_run_id=_uuid(task.input.get("parent_run_id")),
            max_cost=_decimal(task.input.get("max_cost"), "0.3"),
        )
    )

    try:
        step_no = await runtime.begin_step(run_id)
        system, prompt = compose.compose_segment(
            position=index,
            total=len(parsed),
            target_text=target.text,
            instruction=instruction,
            brief=brief,
            segments=[segment.text for segment in parsed],
            profile=await _style_block(task, content_type),
        )
        response = await runtime.call_model(
            run_id,
            purpose=LlmPurpose.GENERATE,
            step_no=step_no,
            system=system,
            prompt=prompt,
            max_output_tokens=_max_output_tokens(task, content_type),
        )

        merged = _merge(body=version.body, index=index, text=response.text, expect_hash=target.hash)
        if merged == version.body:
            # 模型原样返回：不产新版本。产一版一模一样的会让版本列表充满噪声，
            # 而用户点「重写」得到的反馈应该是「有变化」或「明确失败」。
            raise NonRetryableError("改写结果与原文相同，没有产生新版本", code="NO_CHANGE")

    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise

    version_number = await _save_version(
        task,
        content_id=content_id,
        body=merged,
        actor_id=actor_id,
        run_id=run_id,
        index=index,
        instruction=instruction,
        previous=version,
    )
    await _capture_rewrite_style(
        task,
        content_id=content_id,
        actor_id=actor_id,
        base_version=int(version.version_number),
        new_version=version_number,
    )
    await _note_in_conversation(
        task,
        content_id=content_id,
        version_number=version_number,
        index=index,
        text=response.text.strip(),
        ordinal=_ordinal_of(parsed, index),
    )
    output = {
        "content_id": str(content_id),
        "version_number": version_number,
        "segment_index": index,
    }
    await runtime.finish_run(run_id, output=output)
    log.info(
        "agent.segment_rewritten", content_id=str(content_id), version=version_number, index=index
    )
    return {**output, "run_id": str(run_id)}


@handler("rewrite_content")
async def rewrite_content(task: TaskContext) -> dict[str, Any]:
    """整篇改写：按一句要求把整篇重写一遍，产出新版本。

    与 ``rewrite_segment`` 的区别不是「改多改少」，而是**允许动结构**：
    用户说「重写成更短的评论」时，段落数就该变。所以这里不做段数断言，
    只保留「旧版不动、新版另存」这一条 —— 不满意可以回到上一版。
    """
    content_id = _uuid(task.input.get("content_id"))
    if content_id is None:
        raise NonRetryableError("rewrite_content 需要 input.content_id", code="MISSING_CONTENT")

    base_version = _int(task.input.get("base_version"))
    instruction = str(task.input.get("instruction") or "").strip()
    if not instruction:
        raise NonRetryableError(
            "rewrite_content 需要 input.instruction", code="MISSING_INSTRUCTION"
        )

    reused = await _existing_rewrite(task, content_id=content_id, segment_index=None)
    if reused is not None:
        return reused

    version, content_type = await _load_snapshot(
        task, content_id=content_id, version_number=base_version
    )
    if not version.body.strip():
        raise NonRetryableError("正文是空的，没有可改的内容", code="EMPTY_BODY")
    brief = _brief_of(version)
    evidence = await _citable_evidence(task, content_id=content_id)
    max_chars = _max_chars(task)

    actor_id = await _resolve_actor(task)
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=task.workspace_id,
            agent_name=AGENT_NAME,
            goal=f"整篇改写：{instruction}"[:500],
            task_id=task.id,
            attempt=task.attempt,
            parent_run_id=_uuid(task.input.get("parent_run_id")),
            max_cost=_decimal(task.input.get("max_cost"), "1.0"),
        )
    )

    try:
        step_no = await runtime.begin_step(run_id)
        system, prompt = compose.compose_revise(
            body=version.body,
            instruction=instruction,
            brief=brief,
            profile=await _style_block(task, content_type),
            evidence=evidence,
            max_chars=max_chars,
        )
        response = await runtime.call_model(
            run_id,
            purpose=LlmPurpose.GENERATE,
            step_no=step_no,
            system=system,
            prompt=prompt,
            # 整篇要给足篇幅预算：按半篇给会让「改完整篇」每次都被截断。
            max_output_tokens=max(
                1600, guide_for(content_type, max_chars).max_tokens
            ),
        )
        rewritten = response.text.strip()
        if not rewritten:
            raise NonRetryableError("模型返回空正文", code="EMPTY_COMPLETION")
        if rewritten == version.body.strip():
            output = {
                "content_id": str(content_id),
                "version_number": int(version.version_number),
                "changed": False,
                "no_change": True,
                "reason": "本轮修订未产生变化",
                "run_id": str(run_id),
            }
            # 自动修订里「没有变化」不是系统故障：保留当前稿，交给人工决定
            # 继续改还是按现状送审。手工改写仍然报错，避免用户以为保存成功。
            if task.input.get("auto_revision"):
                await runtime.finish_run(run_id, output=output)
                return output
            raise NonRetryableError("改写结果与原文相同，没有产生新版本", code="NO_CHANGE")
    except BaseException as exc:
        await runtime.close_run_safely(run_id, exc)
        raise

    version_number = await _save_revised(
        task,
        content_id=content_id,
        body=rewritten,
        actor_id=actor_id,
        run_id=run_id,
        instruction=instruction,
        previous=version,
        content_type=content_type,
    )
    await _capture_rewrite_style(
        task,
        content_id=content_id,
        actor_id=actor_id,
        base_version=int(version.version_number),
        new_version=version_number,
    )
    await _note_in_conversation(
        task,
        content_id=content_id,
        version_number=version_number,
        index=None,
        text=rewritten,
    )
    output = {"content_id": str(content_id), "version_number": version_number}
    await runtime.finish_run(run_id, output=output)
    log.info("agent.content_revised", content_id=str(content_id), version=version_number)
    return {**output, "run_id": str(run_id)}


async def _style_block(task: TaskContext, content_type: str) -> str:
    """改写时的作者档案 + 风格三段。取不到就空串，不阻断改写。"""
    try:
        async with WorkerSession() as session:
            return (
                await voice_service.style_section(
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
        await session.commit()


async def _resolve_actor(task: TaskContext) -> UUID:
    """谁做的这次改写：优先入参，其次工作区 OWNER。

    与 writer 同一策略 —— ``content_versions.created_by`` 要挂到真实用户，
    否则「Agent 写的」和「人写的」在审计里分不开。
    """
    raw = task.input.get("actor_id")
    if raw:
        return UUID(str(raw))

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


__all__ = ["AGENT_NAME", "rewrite_segment"]
