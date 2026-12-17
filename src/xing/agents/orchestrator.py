"""Agent loop: observe -> decide -> act -> answer.

The model is never given raw database access. It chooses a tool by name from a
per-intent catalog; the harness validates the call, runs it under the user's
RLS-bound session, and feeds a truncated result back.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from pydantic import BaseModel, Field

from xing.agents import run_notes, runtime
from xing.agents.provider import chunk_text
from xing.agents.tools import AgentToolContext, list_tools
from xing.agents.tools.registry import execute_tool
from xing.core.config import settings
from xing.models.runtime import LlmPurpose
from xing.services import context_service

log = structlog.get_logger(__name__)

MAX_READ_CALLS_PER_STEP = 2
MAX_RETRIEVAL_ROUNDS = 4
Emit = Callable[[dict[str, Any]], Awaitable[None]]


class ToolCallIntent(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class AgentDecision(BaseModel):
    action: Literal["tool", "answer", "ask_user"]
    calls: list[ToolCallIntent] = Field(default_factory=list)
    reason: str = ""
    answer: str | None = None


_DECISION_SHAPE = {
    "action": "enum:tool|answer|ask_user",
    "calls": [{"tool": "str", "args": {}}],
    "reason": "str",
    "answer": "str",
}

_ORCHESTRATOR_SYSTEM = (
    "你是系统级工作助理。只使用工具返回的事实；"
    "run_notes 是本次任务的持久底稿：REJECTED 里的角度不要再提，"
    "INSTRUCTION 优先级最高，GAP 优先补。"
    "资料不足时换一个 query 再查；不要编造工具结果。"
)

_JSON_DECISION_TAIL = (
    "只输出一个 JSON 对象：\n"
    '{"action": "tool|answer|ask_user", "'
    'calls": [{"tool": "工具名", "args": {}}], "'
    'reason": "一句话理由", "answer": "最终回答或要向人确认的问题"}'
    "action=tool 时提供 calls；action=answer 时提供 answer；"
    "关键 GAP 连续几轮补不上时用 ask_user 向人确认。"
)

#: 允许纯文本回答时的指令：把「最终回答」从 JSON 里解放出来，才能逐 token 流式下发。
_STREAM_DECISION_TAIL = (
    "输出规则：\n"
    "1) 需要调用工具或向人确认时，只输出一个 JSON 对象：\n"
    '{"action": "tool|ask_user", "calls": [{"tool": "工具名", "args": {}}], '
    '"reason": "一句话理由", "answer": "要向人确认的问题"}。'
    "action=tool 时提供 calls；关键 GAP 连续几轮补不上时用 ask_user 向人确认。\n"
    "2) 资料已经足够、准备给出最终回答时，不要输出 JSON，不要 Markdown 代码块，"
    "直接输出给用户看的最终回答正文。"
)


def _probe_output_kind(text: str) -> str | None:
    """判断这一步输出是 JSON 决策还是纯文本回答；还看不出来时返回 None。

    允许模型直接回答之后，流式通道里这两种形态混在一条流里：以 ``{`` 开头
    （或代码围栏包着的 JSON）按老的结构化决策走，其余当最终回答。开头可能
    是空白或短前缀，所以先攒一小段再看；攒出来就立刻放行，不拖延首字。
    """
    stripped = text.lstrip()
    if not stripped:
        return None
    if stripped.startswith("{"):
        return "json"
    if stripped.startswith("```"):
        if "\n" not in stripped:
            return None
        body = stripped.split("\n", 1)[1].lstrip()
        if not body:
            return None
        return "json" if body.startswith("{") else "answer"
    if "{" in stripped[:32]:
        return "json"
    if len(stripped) >= 32:
        return "answer"
    return None


async def _emit_answer_text(emit: Emit, text: str) -> None:
    """把完整答案按增量推给前端（JSON 决策里的 answer 也走打字机）。"""
    for piece in chunk_text(text):
        await emit({"type": "delta", "text": piece})


async def _decide_step(
    *,
    run_id: UUID,
    step_no: int,
    system: str,
    prompt_base: str,
    stream_plain: bool,
    emit: Emit | None,
) -> tuple[AgentDecision | None, str | None]:
    """做一步决策，返回 ``(决定, 流式答案)`` 二选一。

    ``stream_plain=True`` 时允许模型直接输出纯文本最终回答：边收边把增量以
    ``delta`` 事件推给前端，返回 ``(None, answer)``。若模型仍输出 JSON 决策
    （工具调用 / ask_user / 老式 answer），按首字符判别后交回 ``(decision, None)``。
    JSON 解析不过时退回 :func:`runtime.call_structured` 走同一套 repair。
    """
    if not stream_plain:
        decision = await runtime.call_structured(
            run_id,
            purpose=LlmPurpose.TOOL_DECISION,
            step_no=step_no,
            system=system,
            prompt=prompt_base + _JSON_DECISION_TAIL,
            schema=AgentDecision,
            shape=_DECISION_SHAPE,
            max_output_tokens=900,
        )
        return decision, None

    chunks: list[str] = []
    mode: str | None = None

    async def push_delta(text: str) -> None:
        if emit is not None and text:
            await emit({"type": "delta", "text": text})

    async def on_delta(piece: str) -> None:
        nonlocal mode
        chunks.append(piece)
        if mode is None:
            probe = _probe_output_kind("".join(chunks))
            if probe is None:
                return
            mode = probe
            if mode == "answer":
                await push_delta("".join(chunks))
            return
        if mode == "answer":
            await push_delta(piece)

    response = await runtime.call_model_stream(
        run_id,
        purpose=LlmPurpose.TOOL_DECISION,
        step_no=step_no,
        system=system,
        prompt=prompt_base + _STREAM_DECISION_TAIL,
        max_output_tokens=900,
        on_delta=on_delta,
    )
    text = response.text
    if mode is None:
        mode = _probe_output_kind(text) or "answer"
        if mode == "answer" and text:
            await push_delta(text)

    if mode == "answer":
        answer_text = text.strip()
        if answer_text:
            return None, answer_text
    else:
        parsed, error = runtime._try_parse(AgentDecision, text)
        if parsed is not None:
            return parsed, None
        log.warning(
            "agent.stream_decision_invalid",
            run_id=str(run_id),
            step=step_no,
            error=error.partition("\n")[0],
        )

    # 空输出或 JSON 解析不过：退回结构化通道（自带 repair），行为与老路径一致。
    decision = await runtime.call_structured(
        run_id,
        purpose=LlmPurpose.TOOL_DECISION,
        step_no=step_no,
        system=system,
        prompt=prompt_base + _JSON_DECISION_TAIL,
        schema=AgentDecision,
        shape=_DECISION_SHAPE,
        max_output_tokens=900,
    )
    return decision, None


@dataclass
class AgentReply:
    answer: str
    citations: list[dict[str, str]] = field(default_factory=list)
    run_id: UUID | None = None
    intent: str = "LOOKUP"
    steps: int = 0
    tools: list[str] = field(default_factory=list)


def _today_bounds() -> tuple[datetime, datetime]:
    tz = ZoneInfo(settings.digest_timezone)
    start = datetime.combine(datetime.now(tz).date(), datetime.min.time(), tzinfo=tz)
    return start, start + timedelta(days=1)


def _deterministic_calls(
    intent: str, query: str, *, allow_write: bool = False
) -> list[ToolCallIntent]:
    start, end = _today_bounds()
    iso_start, iso_end = start.isoformat(), end.isoformat()
    if intent == "STATUS":
        return [
            ToolCallIntent(
                tool="activity.read",
                args={"from": iso_start, "to": iso_end, "limit": 50},
            ),
            ToolCallIntent(
                tool="task.list",
                args={"status": ["READY", "RUNNING", "FAILED"], "limit": 30},
            ),
            ToolCallIntent(
                tool="approval.list",
                args={"status": "PENDING", "limit": 20},
            ),
        ]
    if intent == "PLAN":
        return [
            ToolCallIntent(tool="system.read_state", args={}),
            ToolCallIntent(
                tool="task.list",
                args={"status": ["READY", "RUNNING", "FAILED"], "limit": 30},
            ),
            ToolCallIntent(
                tool="activity.read",
                args={"from": iso_start, "to": iso_end, "limit": 30},
            ),
        ]
    if intent in {"CREATE", "EDIT", "REVIEW"}:
        calls = [
            ToolCallIntent(tool="memory.recall", args={"query": query, "limit": 6}),
            ToolCallIntent(tool="profile.get", args={}),
        ]
        if allow_write and intent == "CREATE":
            calls.append(
                ToolCallIntent(
                    tool="task.create",
                    args={
                        "task_type": "plan_content",
                        "input": {"goal": query},
                    },
                )
            )
        return calls
    if intent == "CHITCHAT":
        return []
    return [
        ToolCallIntent(tool="memory.recall", args={"query": query, "limit": 6}),
        ToolCallIntent(tool="knowledge.search", args={"query": query, "k": 6}),
        ToolCallIntent(tool="content.search", args={"query": query, "k": 6}),
    ]


def _collect_citations(scratch: list[dict[str, Any]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str]] = set()
    result: list[dict[str, str]] = []
    for entry in scratch:
        for citation in entry.get("citations", []):
            key = (citation.get("type", ""), citation.get("id", ""))
            if key in seen:
                continue
            seen.add(key)
            result.append(citation)
    return result[:12]


def _compose_answer(intent: str, query: str, scratch: list[dict[str, Any]]) -> str:
    by_tool = {entry["tool"]: entry for entry in scratch}

    if intent == "STATUS":
        lines: list[str] = []
        activity = by_tool.get("activity.read", {}).get("data") or []
        tasks = by_tool.get("task.list", {}).get("data") or []
        approvals = by_tool.get("approval.list", {}).get("data") or []
        lines.append(f"今天记录到 {len(activity)} 条活动。")
        if tasks:
            failed = sum(1 for task in tasks if task.get("status") == "FAILED")
            lines.append(f"当前有 {len(tasks)} 个未完成任务，其中失败 {failed} 个。")
            preview = "、".join(str(task.get("task_type")) for task in tasks[:5])
            lines.append(f"任务类型：{preview}。")
        if approvals:
            lines.append(f"有 {len(approvals)} 条内容等待审批。")
        if len(lines) == 1:
            lines.append("没有发现未完成任务或待审批。")
        return "\n".join(lines)

    if intent == "PLAN":
        state = by_tool.get("system.read_state", {}).get("data") or {}
        tasks = by_tool.get("task.list", {}).get("data") or []
        failed_tasks = [task for task in tasks if task.get("status") == "FAILED"]
        ready_tasks = [task for task in tasks if task.get("status") == "READY"]
        lines = [
            f"当前待审批 {state.get('pending_approvals', 0)} 条，"
            f"今日活动 {state.get('today_events', 0)} 条。"
        ]
        if failed_tasks:
            lines.append(f"建议先重试 {len(failed_tasks)} 个失败任务，避免阻塞后续链路。")
        if ready_tasks:
            lines.append(f"队列里还有 {len(ready_tasks)} 个任务等待执行。")
        if not failed_tasks and not ready_tasks:
            lines.append("当前没有阻塞项，可以推进新的创作或选题。")
        return "\n".join(lines)

    if intent == "LOOKUP":
        hits: list[str] = []
        for entry in scratch:
            if entry["tool"] not in {"knowledge.search", "content.search"}:
                continue
            for item in (entry.get("data") or [])[:3]:
                text = item.get("content") or ""
                title = item.get("title") or ""
                if text:
                    hits.append(f"- {title}：{text[:160]}")
        memories = by_tool.get("memory.recall", {}).get("data") or []
        for hit in memories[:3]:
            memory = hit.get("memory") or {}
            if memory.get("content"):
                hits.append(f"- 记忆：{memory['content'][:160]}")
        if hits:
            return "找到这些相关内容：\n" + "\n".join(hits[:8])
        return "我在你的内容里没有找到足够依据。可以换一种问法，或先导入相关资料。"

    if intent in {"CREATE", "EDIT", "REVIEW"}:
        memories = by_tool.get("memory.recall", {}).get("data") or []
        profile = by_tool.get("profile.get", {}).get("data")
        lines = ["我已经读取了你的画像和记忆。"]
        if profile and profile.get("positioning"):
            lines.append(f"当前定位：{profile['positioning']}")
        if memories:
            lines.append(f"相关记忆 {len(memories)} 条，可作为写作约束。")
        created = by_tool.get("task.create", {}).get("data")
        if created:
            lines.append(
                f"已创建任务 {created.get('task_type')}（{created.get('id')}），"
                f"当前状态 {created.get('status')}。"
            )
        else:
            lines.append("下一步可以基于这些上下文创建任务。")
        return "\n".join(lines)

    return "你好，我可以查今天做了什么、任务进度、待审批和内容资料。"


#: 成功执行后值得记成 DECISION 的写工具。写操作本身就是一次选择，
#: 长跑后段不该忘记「已经决定过什么」。
_WRITE_TOOLS = frozenset({"task.create", "task.retry", "task.cancel", "knowledge.link"})


async def _persist_result_notes(
    ctx: AgentToolContext, tool_name: str, result
) -> None:
    """把工具结果里的缺口和写决策落成 run 笔记。

    失败只告警：笔记是增强，不是回答的前置条件。但成功时它让后续步骤看见
    「还缺什么、已经决定了什么」，而不是只靠 ``scratch[-6:]`` 的记忆。
    """
    gaps = list(result.gaps)
    if result.coverage == "partial" and not gaps and result.ok:
        gaps.append("工具只返回了部分结果")
    if not result.ok and not gaps:
        gaps.append("工具执行失败")

    try:
        wrote = False
        for gap in gaps:
            await run_notes.add_note(
                ctx.session,
                workspace_id=ctx.workspace_id,
                run_id=ctx.run_id,
                kind="GAP",
                content=f"{tool_name}: {gap}",
                commit=False,
            )
            wrote = True

        if result.ok and tool_name in _WRITE_TOOLS:
            data = result.data if isinstance(result.data, dict) else {}
            label = data.get("task_type") or data.get("relation") or "写入完成"
            raw_ref = data.get("item_id") or data.get("id")
            ref_id = UUID(str(raw_ref)) if raw_ref else None
            await run_notes.add_note(
                ctx.session,
                workspace_id=ctx.workspace_id,
                run_id=ctx.run_id,
                kind="DECISION",
                content=f"{tool_name}: {label}",
                ref_id=ref_id,
                pinned=True,
                commit=False,
            )
            wrote = True

        if wrote:
            await ctx.session.commit()
    except Exception:  # noqa: BLE001 - 笔记失败不能把回答带崩
        log.warning("agent.run_notes_persist_failed", tool=tool_name, exc_info=True)
        await ctx.session.rollback()


async def _execute_calls(
    ctx: AgentToolContext,
    calls: list[ToolCallIntent],
    scratch: list[dict[str, Any]],
    *,
    allow_write: bool,
    emit: Emit | None = None,
) -> None:
    allowed = {spec.name for spec in list_tools(allow_write=allow_write)}
    for call in calls[:MAX_READ_CALLS_PER_STEP]:
        if call.tool not in allowed:
            scratch.append(
                {
                    "tool": call.tool,
                    "ok": False,
                    "data": {"error": "tool not allowed for this intent"},
                    "citations": [],
                    "gaps": ["工具不在允许列表"],
                }
            )
            continue
        if emit is not None:
            await emit({"type": "tool", "tool": call.tool, "status": "running"})
        result = await execute_tool(ctx, call.tool, call.args)
        entry = {"tool": call.tool, **result.to_dict()}
        scratch.append(entry)
        if emit is not None:
            await emit(
                {
                    "type": "tool_result",
                    "tool": call.tool,
                    "ok": result.ok,
                    "citations": len(result.citations),
                }
            )
        log.info(
            "agent.tool_called",
            tool=call.tool,
            ok=result.ok,
            coverage=result.coverage,
        )
        await _persist_result_notes(ctx, call.tool, result)


async def run_agent(
    session,
    *,
    workspace_id: UUID,
    user_id: UUID,
    conversation_id: UUID,
    query: str,
    intent: str,
    max_steps: int = 6,
    allow_write: bool = False,
    emit: Emit | None = None,
) -> AgentReply:
    deterministic = settings.llm_provider == "stub"
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=workspace_id,
            agent_name="orchestrator",
            goal=query[:300],
            conversation_id=conversation_id,
            max_steps=max_steps,
            max_cost=Decimal("0.5"),
        )
    )
    ctx = AgentToolContext(
        session=session,
        workspace_id=workspace_id,
        user_id=user_id,
        run_id=run_id,
        conversation_id=conversation_id,
    )
    scratch: list[dict[str, Any]] = []
    tools_used: list[str] = []

    try:
        if deterministic:
            calls = _deterministic_calls(intent, query, allow_write=allow_write)
            for call in calls:
                if call.tool not in {spec.name for spec in list_tools(allow_write=allow_write)}:
                    continue
                if emit is not None:
                    await emit({"type": "tool", "tool": call.tool, "status": "running"})
                result = await execute_tool(ctx, call.tool, call.args)
                scratch.append({"tool": call.tool, **result.to_dict()})
                tools_used.append(call.tool)
                await _persist_result_notes(ctx, call.tool, result)
                if emit is not None:
                    await emit(
                        {
                            "type": "tool_result",
                            "tool": call.tool,
                            "ok": result.ok,
                            "citations": len(result.citations),
                        }
                    )
            answer = _compose_answer(intent, query, scratch)
            citations = _collect_citations(scratch)
            if emit is not None:
                await _emit_answer_text(emit, answer)
                await emit({"type": "answer", "text": answer, "citations": citations})
            await runtime.finish_run(
                run_id,
                output={"intent": intent, "tools": tools_used, "deterministic": True},
            )
            return AgentReply(
                answer=answer,
                citations=citations,
                run_id=run_id,
                intent=intent,
                steps=len(tools_used),
                tools=tools_used,
            )

        specs = list_tools(allow_write=allow_write)
        catalog = [
            {
                "name": spec.name,
                "description": spec.description,
                "side_effect": spec.side_effect,
                "input_schema": spec.input_schema,
            }
            for spec in specs
        ]
        answered = False
        retrieval_rounds = 0
        for _ in range(max_steps):
            step_no = await runtime.begin_step(run_id)
            bundle = await context_service.compile(
                session,
                workspace_id=workspace_id,
                user_id=user_id,
                conversation_id=conversation_id,
                query=query,
                intent=intent,
            )
            try:
                notes = await run_notes.list_notes(
                    session,
                    workspace_id=workspace_id,
                    run_id=run_id,
                    limit=12,
                )
            except Exception:  # noqa: BLE001 - 笔记读取失败不该阻断决策
                notes = []
            notes_text = run_notes.render_notes(notes) or "（暂无）"
            prompt_base = (
                f"{bundle.render()}\n\n"
                f"<tools>\n{json.dumps(catalog, ensure_ascii=False)}\n</tools>\n\n"
                f"<run_notes>\n{notes_text}\n</run_notes>\n\n"
                "<observations>\n"
                f"{json.dumps(scratch[-6:], ensure_ascii=False, default=str)}\n"
                "</observations>\n\n"
                f"用户问题：{query}\n"
            )
            # STATUS/LOOKUP 在拿到第一条引用前不接受「无引用回答」：这两轮仍走
            # 结构化决策（只有它能返回「先检索」的工具调用），之后才允许模型
            # 直接以纯文本给出最终回答 —— 只有纯文本才能逐 token 流式下发。
            stream_plain = not (
                intent in {"STATUS", "LOOKUP"}
                and not _collect_citations(scratch)
                and retrieval_rounds == 0
            )
            decision, streamed_answer = await _decide_step(
                run_id=run_id,
                step_no=step_no,
                system=_ORCHESTRATOR_SYSTEM,
                prompt_base=prompt_base,
                stream_plain=stream_plain,
                emit=emit,
            )
            if streamed_answer is not None:
                answer = streamed_answer
                citations = _collect_citations(scratch)
                if emit is not None:
                    await emit({"type": "answer", "text": answer, "citations": citations})
                answered = True
                break
            assert decision is not None
            if decision.action == "tool" and decision.calls:
                await _execute_calls(
                    ctx,
                    decision.calls,
                    scratch,
                    allow_write=allow_write,
                    emit=emit,
                )
                tools_used.extend(call.tool for call in decision.calls)
                retrieval_rounds += 1
                if retrieval_rounds >= MAX_RETRIEVAL_ROUNDS:
                    # 补查次数用完：用已有观察合成一个回答。以前这里只置了
                    # answered=True 却没有给 answer 赋值，真实模型走满 4 轮会
                    # 以 UnboundLocalError 收场。
                    answer = _compose_answer(intent, query, scratch)
                    citations = _collect_citations(scratch)
                    if emit is not None:
                        await _emit_answer_text(emit, answer)
                        await emit(
                            {"type": "answer", "text": answer, "citations": citations}
                        )
                    answered = True
                    break
                continue
            if decision.action == "ask_user" and decision.answer:
                answer = decision.answer.strip()
                citations = _collect_citations(scratch)
                if emit is not None:
                    await _emit_answer_text(emit, answer)
                    await emit({"type": "answer", "text": answer, "citations": citations})
                answered = True
                break
            if decision.action == "answer" and decision.answer:
                if (
                    intent in {"STATUS", "LOOKUP"}
                    and not _collect_citations(scratch)
                    and retrieval_rounds == 0
                ):
                    # One forced retrieval before accepting a citation-free answer.
                    for call in _deterministic_calls(intent, query)[:1]:
                        result = await execute_tool(ctx, call.tool, call.args)
                        scratch.append({"tool": call.tool, **result.to_dict()})
                        tools_used.append(call.tool)
                    retrieval_rounds += 1
                    continue
                answer = decision.answer.strip()
                citations = _collect_citations(scratch)
                if emit is not None:
                    await _emit_answer_text(emit, answer)
                    await emit({"type": "answer", "text": answer, "citations": citations})
                answered = True
                break

        if not answered:
            answer = _compose_answer(intent, query, scratch)
            citations = _collect_citations(scratch)
        await runtime.finish_run(
            run_id, output={"intent": intent, "tools": tools_used, "steps": len(tools_used)}
        )
        return AgentReply(
            answer=answer,
            citations=citations,
            run_id=run_id,
            intent=intent,
            steps=len(tools_used),
            tools=tools_used,
        )
    except BaseException as exc:
        # 含 CancelledError（用户点「停止」/ 客户端断开）：run 也要收尾成
        # FAILED，不能留一条永远 RUNNING 的僵尸记录。
        await runtime.close_run_safely(run_id, exc)
        raise


__all__ = ["AgentDecision", "AgentReply", "run_agent"]
