"""orchestrator：助手对话图（agent ↔ tools 双节点 + 审批中断 + 流式，E1 / E2 / E3）。

一次对话轮次的流程画成图：

    START → prepare → agent ─┬─(有 tool_calls)─→ tools ─→ agent   （循环，有上限）
                             ├─(写工具未批准)──→ approve ─┬─→ tools
                             │                            └─→ answer
                             └─(直接回答)────→ answer → END

三件事靠这张图落实：

- **E1**：``agent`` 用原生 tool calling（``bind_tools``）选工具，``tools`` 节点执行并
  把结果作为 ``ToolMessage`` 回喂；工具清单来自 :class:`ToolBridge`（16 个）。
- **E2**：写工具先过 ``approve`` 节点，里面是 ``interrupt(payload)`` —— 图带
  checkpointer（``thread_id = conversation_id``）时进程会停在这里，人批准后用
  ``Command(resume={"approved": True})`` 从同一点恢复。
- **E3**：节点不拼 SSE。``tools`` 里写 ``stream_writer``（custom 流），
  ``xing.graphs.runtime.stream_graph`` 再统一翻成 :class:`RunEvent`。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import operator
from datetime import datetime, timedelta
from typing import Annotated, Any, TypedDict
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from xing.core.config import settings
from xing.graphs.state import GraphContext
from xing.graphs.tools import tools_for
from xing.graphs.ui_blocks import (
    approval_card_block,
    blocks_from_citations,
    blocks_from_tool_result,
)
from xing.models.runtime import LlmPurpose
from xing.prompts.orchestrator import SYSTEM_PROMPT
from xing.services import agent_approval_service, agent_notes_service, context_service

log = structlog.get_logger(__name__)

AGENT_NAME = "orchestrator"

#: 一轮对话最多几个「决策→工具」步。到顶就用手里的观察合成回答。
MAX_STEPS = 6

#: 单个 step 最多执行几个工具调用（模型一次吐出一堆也只认前两个）。
MAX_TOOL_CALLS_PER_STEP = 2

#: stub 环境走确定性工具调用（与旧 orchestrator 同口径）；测试可 monkeypatch 关掉走模型路径。
STUB_DETERMINISTIC = True

#: 回喂给模型的工具结果最大字符数（与旧 execute_tool 的截断口径一致）。
MAX_TOOL_RESULT_CHARS = 8000

class OrchestratorState(TypedDict, total=False):
    """一轮对话的图状态。全部可序列化（带 checkpointer 时要落库）。"""

    query: str
    intent: str
    allow_write: bool
    #: 写工具名单（prepare 时从 ToolBridge 取一次，路由函数要读它）
    write_tools: list[str]
    messages: Annotated[list[AnyMessage], add_messages]
    scratch: Annotated[list[dict[str, Any]], operator.add]
    tools_used: Annotated[list[str], operator.add]
    steps: int
    approved: bool
    #: 本轮决策来自离线确定性路径（stub）；工具调用数不套模型的单步上限。
    deterministic: bool
    answer: str
    citations: list[dict[str, str]]
    #: 本轮产出的 UI block（``ui`` 事件已发过的同一批；落库进 message.metadata.blocks）
    ui_blocks: Annotated[list[dict[str, Any]], operator.add]


# ---------------------------------------------------------------- 节点


async def prepare(state: OrchestratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """把「上下文 + run 笔记 + 用户问题」拼成初始消息。"""
    ctx = runtime.context
    if ctx.user_id is None:
        raise ValueError("orchestrator 需要 user_id：对话必须有人发起")
    async with ctx.session() as session:
        bundle = await context_service.compile(
            session,
            workspace_id=ctx.workspace_id,
            user_id=ctx.user_id,
            conversation_id=ctx.conversation_id,
            query=str(state.get("query") or ""),
            intent=str(state.get("intent") or "LOOKUP"),
        )
        notes = await agent_notes_service.render_for_prompt(
            session, workspace_id=ctx.workspace_id, run_id=ctx.run_id
        )
    prompt = (
        f"{bundle.render()}\n\n"
        f"<run_notes>\n{notes or '（暂无）'}\n</run_notes>\n\n"
        f"用户问题：{state.get('query') or ''}\n"
    )
    write_tools: list[str] = []
    bridge = ctx.tools
    if bridge is not None:
        write_tools = [
            spec.name
            for spec in bridge.specs(allow_write=True)
            if getattr(spec, "side_effect", "read") == "write"
        ]
    return {
        "messages": [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=prompt)],
        "steps": 0,
        "approved": False,
        "write_tools": write_tools,
    }


async def agent(state: OrchestratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """决策节点：模型带工具清单作答（要么给 tool_calls，要么直接回答）。"""
    ctx = runtime.context
    messages = list(state.get("messages") or [])
    if settings.llm_provider == "stub" and STUB_DETERMINISTIC:
        # 离线/测试环境：确定性调用（不花模型）——与旧 orchestrator 的 stub 链路同口径，
        # 这样「查一下知识库」在 stub 下也会真的去调检索工具、产出缺口笔记。
        # 看过工具结果之后就给文本回答，让 agent↔tools 循环收敛。
        seen_result = any(item.type == "tool" for item in messages)
        if seen_result:
            message = AIMessage(
                content=_compose_answer(
                    str(state.get("intent") or ""),
                    str(state.get("query") or ""),
                    list(state.get("scratch") or []),
                )
            )
        else:
            message = _deterministic_message(state)
        update: dict[str, Any] = {
            "messages": [message],
            "steps": int(state.get("steps") or 0) + 1,
            "deterministic": True,
        }
        if not seen_result:
            # 与旧 orchestrator 的 stub 链路同口径：离线确定性路径的写工具直接执行，
            # 不进入人工审批中断；真实模型路径仍由 route_after_agent 送 approve。
            update["approved"] = True
        return update
    chat = ctx.model(LlmPurpose.TOOL_DECISION)
    tools = tools_for(ctx.tools, allow_write=bool(state.get("allow_write")))
    llm = chat.llm.bind_tools(tools) if tools else chat.llm
    message = await llm.ainvoke(messages, config=chat.config())
    return {"messages": [message], "steps": int(state.get("steps") or 0) + 1}


async def run_tools(state: OrchestratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """执行节点：按 tool_calls 逐个跑工具，结果作为 ``ToolMessage`` 回喂。"""
    ctx = runtime.context
    messages = list(state.get("messages") or [])
    last = messages[-1] if messages else None
    calls = list(getattr(last, "tool_calls", None) or [])
    out_messages: list[ToolMessage] = []
    scratch: list[dict[str, Any]] = []
    used: list[str] = []
    blocks: list[dict[str, Any]] = []
    bounded = calls if state.get("deterministic") else calls[:MAX_TOOL_CALLS_PER_STEP]
    for call in bounded:
        name = str(call.get("name") or "")
        args = dict(call.get("args") or {})
        _emit(runtime, {"type": "tool", "tool": name})
        if ctx.tools is None:
            result: dict[str, Any] = {
                "ok": False,
                "data": {"error": "没有可用的工具"},
                "citations": [],
                "coverage": "none",
                "gaps": ["工具桥未注入"],
                "truncated": False,
            }
        else:
            result = await ctx.tools.execute(ctx, name, args)
        scratch.append({"tool": name, **result})
        used.append(name)
        await _persist_tool_notes(ctx, name, result)
        _emit(
            runtime,
            {
                "type": "tool_result",
                "tool": name,
                "ok": bool(result.get("ok")),
                "citations": len(result.get("citations") or []),
            },
        )
        for block in blocks_from_tool_result(name, result):
            _emit(runtime, {"type": "ui", "block": block})
            blocks.append(block)
        out_messages.append(
            ToolMessage(
                content=_render_tool_result(result),
                tool_call_id=str(call.get("id") or f"call_{len(out_messages)}"),
                name=name,
            )
        )
    return {
        "messages": out_messages,
        "scratch": scratch,
        "tools_used": used,
        "ui_blocks": blocks,
    }


async def request_approval(
    state: OrchestratorState, runtime: Runtime[GraphContext]
) -> dict[str, Any]:
    """写工具的人机审批闸门（``interrupt()`` ↔ ``agent_approvals(PENDING)``）。

    恢复时这个节点会被**整段重放**，所以建单必须幂等（service 里按 run 唯一）。
    ``interrupt`` 之前不能有任何不可重入的副作用 —— 这里只有一条 upsert。
    """
    ctx = runtime.context
    messages = list(state.get("messages") or [])
    last = messages[-1] if messages else None
    pending = [
        {"tool": str(call.get("name") or ""), "args": dict(call.get("args") or {})}
        for call in (getattr(last, "tool_calls", None) or [])
    ]
    payload = {
        "type": "approval_request",
        "run_id": str(ctx.run_id),
        "calls": pending,
        "question": "以下写操作需要你确认后才会执行",
    }
    # 审批卡是唯一交互块：挂起前先发给前端（同 id 重发 = 覆盖）。
    pending_block = approval_card_block(
        run_id=str(ctx.run_id), calls=pending, question=str(payload["question"])
    )
    if pending_block is not None:
        _emit(runtime, {"type": "ui", "block": pending_block})
    thread_id = str(ctx.conversation_id or ctx.run_id)
    async with ctx.session() as session:
        await agent_approval_service.open_pending(
            session,
            workspace_id=ctx.workspace_id,
            run_id=ctx.run_id,
            thread_id=thread_id,
            payload=payload,
        )
    decision = interrupt(payload)
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    async with ctx.session() as session:
        await agent_approval_service.decide(
            session, workspace_id=ctx.workspace_id, run_id=ctx.run_id, approved=approved
        )
    # 裁决后的同一张卡（同 id；state: pending → approved / rejected）。
    # 落进 state：resume 收尾写 message.metadata.blocks 时以它为准。
    decided_block = approval_card_block(
        run_id=str(ctx.run_id),
        calls=pending,
        question=str(payload["question"]),
        state="approved" if approved else "rejected",
    )
    return {"approved": approved, "ui_blocks": [decided_block] if decided_block else []}


async def write_answer(state: OrchestratorState, runtime: Runtime[GraphContext]) -> dict[str, Any]:
    """收尾节点：拿到最终回答文本与引用（不调模型）。"""
    messages = list(state.get("messages") or [])
    last_ai = next((item for item in reversed(messages) if item.type == "ai"), None)
    text = str(getattr(last_ai, "content", "") or "").strip()
    if not text:
        text = _fallback_answer(state, last_ai)
    citations = _collect_citations(list(state.get("scratch") or []))
    source_blocks = blocks_from_citations(citations)
    for block in source_blocks:
        _emit(runtime, {"type": "ui", "block": block})
    _emit(runtime, {"type": "answer", "text": text, "citations": citations})
    return {"answer": text, "citations": citations, "ui_blocks": source_blocks}



#: 成功执行后值得记成 DECISION 的写工具（与旧 orchestrator 同一张表）。
_WRITE_TOOLS = frozenset({"task.create", "task.retry", "task.cancel", "knowledge.link"})


def _today_bounds() -> tuple[datetime, datetime]:
    tz = ZoneInfo(settings.digest_timezone)
    start = datetime.combine(datetime.now(tz).date(), datetime.min.time(), tzinfo=tz)
    return start, start + timedelta(days=1)


def _deterministic_calls(intent: str, query: str, *, allow_write: bool) -> list[dict[str, Any]]:
    """stub 环境下的确定性工具调用（按意图固定）。返回 [{name, args}]。"""
    start, end = _today_bounds()
    iso_start, iso_end = start.isoformat(), end.isoformat()
    if intent == "STATUS":
        return [
            {"name": "activity.read", "args": {"from": iso_start, "to": iso_end, "limit": 50}},
            {"name": "task.list", "args": {"status": ["READY", "RUNNING", "FAILED"], "limit": 30}},
            {"name": "approval.list", "args": {"status": "PENDING", "limit": 20}},
        ]
    if intent == "PLAN":
        return [
            {"name": "system.read_state", "args": {}},
            {"name": "task.list", "args": {"status": ["READY", "RUNNING", "FAILED"], "limit": 30}},
            {"name": "activity.read", "args": {"from": iso_start, "to": iso_end, "limit": 30}},
        ]
    if intent in {"CREATE", "EDIT", "REVIEW"}:
        calls = [
            {"name": "memory.recall", "args": {"query": query, "limit": 6}},
            {"name": "profile.get", "args": {}},
        ]
        if allow_write and intent == "CREATE":
            calls.append(
                {
                    "name": "task.create",
                    "args": {"task_type": "plan_content", "input": {"goal": query}},
                }
            )
        return calls
    if intent == "CHITCHAT":
        return []
    return [
        {"name": "memory.recall", "args": {"query": query, "limit": 6}},
        {"name": "knowledge.search", "args": {"query": query, "k": 6}},
        {"name": "content.search", "args": {"query": query, "k": 6}},
    ]


def _deterministic_message(state: OrchestratorState) -> AIMessage:
    calls = _deterministic_calls(
        str(state.get("intent") or "LOOKUP"),
        str(state.get("query") or ""),
        allow_write=bool(state.get("allow_write")),
    )
    if not calls:
        return AIMessage(content="你好，我可以查今天做了什么、任务进度、待审批和内容资料。")
    return AIMessage(
        content="",
        tool_calls=[
            {"name": item["name"], "args": item["args"], "id": f"det_{index}", "type": "tool_call"}
            for index, item in enumerate(calls)
        ],
    )


def _compose_answer(intent: str, query: str, scratch: list[dict[str, Any]]) -> str:
    """stub 确定性路径的回答合成（与旧 orchestrator 同口径）。"""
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


async def _persist_tool_notes(
    ctx: GraphContext, tool_name: str, result: dict[str, Any]
) -> None:
    """把工具结果的缺口与写决策落成 run 笔记（失败只告警，不挡回答）。"""
    gaps = list(result.get("gaps") or [])
    ok = bool(result.get("ok"))
    if str(result.get("coverage") or "full") == "partial" and not gaps and ok:
        gaps.append("工具只返回了部分结果")
    if not ok and not gaps:
        gaps.append("工具执行失败")
    if not gaps and not (ok and tool_name in _WRITE_TOOLS):
        return
    try:
        async with ctx.session() as session:
            for gap in gaps:
                await agent_notes_service.add_note(
                    session,
                    workspace_id=ctx.workspace_id,
                    run_id=ctx.run_id,
                    kind="GAP",
                    content=f"{tool_name}: {gap}",
                    commit=False,
                )
            if ok and tool_name in _WRITE_TOOLS:
                raw_data = result.get("data")
                data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
                label = str(data.get("task_type") or data.get("relation") or "写入完成")
                raw_ref = data.get("item_id") or data.get("id")
                ref_id = UUID(str(raw_ref)) if raw_ref else None
                await agent_notes_service.add_note(
                    session,
                    workspace_id=ctx.workspace_id,
                    run_id=ctx.run_id,
                    kind="DECISION",
                    content=f"{tool_name}: {label}",
                    ref_id=ref_id,
                    pinned=True,
                    commit=False,
                )
            await session.flush()
    except Exception:  # noqa: BLE001 - 笔记失败不能把回答带崩
        log.warning("agent.run_notes_persist_failed", tool=tool_name, exc_info=True)

# ---------------------------------------------------------------- 路由


def route_after_agent(state: OrchestratorState) -> str:
    """有工具调用 → 执行或审批；没有 → 收尾。循环有上限（``MAX_STEPS``）。"""
    messages = list(state.get("messages") or [])
    last = messages[-1] if messages else None
    calls = list(getattr(last, "tool_calls", None) or [])
    if not calls:
        return "answer"
    if int(state.get("steps") or 0) >= MAX_STEPS:
        return "answer"
    if _needs_approval(state, calls):
        return "approve"
    return "tools"


def route_after_approval(state: OrchestratorState) -> str:
    return "tools" if state.get("approved") else "answer"


def _needs_approval(state: OrchestratorState, calls: list[Any]) -> bool:
    if state.get("approved"):
        return False
    wrote = {str(call.get("name") or "") for call in calls}
    return bool(wrote & set(state.get("write_tools") or []))


# ---------------------------------------------------------------- 小工具


def _emit(runtime: Runtime[GraphContext], payload: dict[str, Any]) -> None:
    """往 custom 流写一条事件。不流式（invoke）时 ``stream_writer`` 是空操作。"""
    # 流式通道可有可无，写失败绝不能把节点带崩。
    with contextlib.suppress(Exception):
        runtime.stream_writer(payload)


def _render_tool_result(result: dict[str, Any]) -> str:
    text = json.dumps(result.get("data"), ensure_ascii=False, default=str)
    return text[:MAX_TOOL_RESULT_CHARS]


def _collect_citations(scratch: list[dict[str, Any]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str]] = set()
    result: list[dict[str, str]] = []
    for entry in scratch:
        for citation in entry.get("citations") or []:
            key = (str(citation.get("type", "")), str(citation.get("id", "")))
            if key in seen:
                continue
            seen.add(key)
            result.append(citation)
    return result[:12]


def _fallback_answer(state: OrchestratorState, last_ai: Any) -> str:
    calls = list(getattr(last_ai, "tool_calls", None) or [])
    if calls and state.get("approved") is False:
        names = "、".join(str(call.get("name")) for call in calls)
        return f"以下操作需要你确认后才会执行：{names}。"
    if calls:
        return "这一步没能得出结论，可以换个说法再问一次。"
    return "已收到。"


# ---------------------------------------------------------------- 构图


def build_graph(
    *, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[OrchestratorState, GraphContext, OrchestratorState, OrchestratorState]:
    """编译对话图。带 ``checkpointer`` 才能 ``interrupt`` / ``Command(resume=...)``。"""
    graph: StateGraph[OrchestratorState, GraphContext, OrchestratorState, OrchestratorState] = (
        StateGraph(OrchestratorState, context_schema=GraphContext)
    )
    graph.add_node("prepare", prepare)
    graph.add_node("agent", agent)
    graph.add_node("tools", run_tools)
    graph.add_node("approve", request_approval)
    graph.add_node("answer", write_answer)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "agent")
    graph.add_conditional_edges(
        "agent",
        route_after_agent,
        {"tools": "tools", "approve": "approve", "answer": "answer"},
    )
    graph.add_edge("tools", "agent")
    graph.add_conditional_edges(
        "approve", route_after_approval, {"tools": "tools", "answer": "answer"}
    )
    graph.add_edge("answer", END)
    return graph.compile(checkpointer=checkpointer)


#: 不带 checkpointer 的对话图（一次性问答 / 测试用）。
ORCHESTRATOR_GRAPH = build_graph()

_chat_graph: (
    CompiledStateGraph[OrchestratorState, GraphContext, OrchestratorState, OrchestratorState] | None
) = None
_chat_loop: Any | None = None


async def chat_graph() -> CompiledStateGraph[
    OrchestratorState, GraphContext, OrchestratorState, OrchestratorState
]:
    """带 Postgres checkpointer 的对话图（``thread_id = conversation_id``）。进程内缓存。

    checkpointer 绑事件循环 → 换 loop 时图也要重建（见 ``graphs/checkpointer.py``）。
    """
    global _chat_graph, _chat_loop
    loop = asyncio.get_running_loop()
    if _chat_graph is None or _chat_loop is not loop:
        from xing.graphs.checkpointer import get_checkpointer

        _chat_graph = build_graph(checkpointer=await get_checkpointer())
        _chat_loop = loop
    return _chat_graph


async def resume_chat(
    *,
    run_id: UUID,
    workspace_id: UUID,
    user_id: UUID | None,
    conversation_id: UUID,
    approved: bool,
) -> dict[str, Any]:
    """从 ``interrupt()`` 处恢复一轮对话（``Command(resume=...)``，规范 §12）。

    挂起时 ``invoke_graph`` **没有**收尾 run（它仍 RUNNING），所以这里的账本回调
    还能继续记账；恢复走完由 ``finish_run`` 收尾。
    """
    from langgraph.types import Command

    from xing.db.worker import WorkerSession, reset_worker_tenant, set_worker_tenant
    from xing.graphs.state import reset_context, set_context
    from xing.llm.factory import resolve_model
    from xing.llm.ledger import LedgerCallback, close_run_safely, finish_run
    from xing.llm.observability import configure_langsmith, trace_metadata, trace_tags

    graph = await chat_graph()
    tenant_token = set_worker_tenant(workspace_id=workspace_id, user_id=user_id)
    try:
        async with WorkerSession() as session:
            spec = await resolve_model(session, workspace_id=workspace_id, user_id=user_id)
        ctx = GraphContext(
            workspace_id=workspace_id,
            run_id=run_id,
            agent_name=AGENT_NAME,
            user_id=user_id,
            conversation_id=conversation_id,
            model_spec=spec,
            tools=_default_tools(),
        )
        config: RunnableConfig = {
            "run_name": AGENT_NAME,
            "tags": trace_tags(agent_name=AGENT_NAME, task_type="agent_chat"),
            "metadata": trace_metadata(run_id=run_id, workspace_id=workspace_id),
            "callbacks": [LedgerCallback()],
            "recursion_limit": MAX_STEPS + 8,
            "configurable": {
                "thread_id": str(conversation_id),
                "run_id": str(run_id),
                "workspace_id": str(workspace_id),
            },
        }
        configure_langsmith()
        token = set_context(ctx)
        try:
            resume: Command[Any] = Command(resume={"approved": approved})
            out = await graph.ainvoke(resume, config=config, context=ctx)
        except BaseException as exc:  # noqa: BLE001 - run 必须收尾
            await close_run_safely(run_id, exc)
            raise
        finally:
            reset_context(token)
        result = dict(out)
        if not result.get("__interrupt__"):
            await finish_run(
                run_id,
                output={"answer": result.get("answer"), "citations": result.get("citations") or []},
            )
        return result
    finally:
        reset_worker_tenant(tenant_token)


def _default_tools() -> Any:
    """对话图的默认工具桥（延迟导入：bridges 依赖旧注册表，别拖慢模块导入）。"""
    from xing.graphs.tools.bridge import RegistryToolBridge
    from xing.graphs.tools.delegate import DelegatingToolBridge

    return DelegatingToolBridge(RegistryToolBridge())


def reset_chat_graph() -> None:
    """测试用：丢掉缓存（换 checkpointer 后重建）。"""
    global _chat_graph, _chat_loop
    _chat_graph = None
    _chat_loop = None


__all__ = [
    "AGENT_NAME",
    "MAX_STEPS",
    "ORCHESTRATOR_GRAPH",
    "SYSTEM_PROMPT",
    "OrchestratorState",
    "build_graph",
    "chat_graph",
    "reset_chat_graph",
    "resume_chat",
]
